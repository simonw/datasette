"""
The ``delete-row`` events fired when links are removed: one for each
junction table row deleted, with that row's own primary key, whether the
links are removed with the link API, the ``m2m`` key of row update or by
deleting the row.
"""

import time

import pytest
import pytest_asyncio

from datasette.app import Datasette
from datasette.events import DeleteRowEvent, InsertRowsEvent, UpdateRowEvent
from datasette.utils.sqlite import supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(),
    reason="Many-to-many relationships, and Datasette's permission checks, need SQLite's JSON functions",
)

SCHEMA = """
create table posts (id integer primary key, title text);
create table tags (id integer primary key, name text);
create table labels (id integer primary key, name text);
create table cats (id integer primary key, name text);
create table flags (id integer primary key, name text);
-- A compound primary key, in the opposite order to the columns
create table post_tags (
    post_id integer not null references posts(id),
    tag_id integer not null references tags(id),
    note text,
    primary key (tag_id, post_id)
);
-- An integer id, which allows the same pair to be linked twice
create table post_labels (
    id integer primary key,
    post_id integer not null references posts(id),
    label_id integer not null references labels(id)
);
create table post_cats (
    post_id integer not null references posts(id),
    cat_id integer not null references cats(id),
    primary key (post_id, cat_id)
) without rowid;
-- No primary key at all: rowid
create table post_flags (
    post_id integer references posts(id),
    flag_id integer references flags(id)
);
insert into posts values (1, 'One'), (2, 'Two');
insert into tags values (1, 'red'), (2, 'green'), (3, 'blue');
insert into labels values (1, 'a'), (2, 'b');
insert into cats values (1, 'x'), (2, 'y');
insert into flags values (1, 'f1'), (2, 'f2');
insert into post_tags values (1, 1, null), (1, 2, null), (2, 1, null);
-- 10 and 11 link post 1 to label 1 twice; 12 is post 2's
insert into post_labels values (10, 1, 1), (11, 1, 1), (12, 2, 1), (13, 1, 2);
insert into post_cats values (1, 1), (1, 2), (2, 1);
insert into post_flags (rowid, post_id, flag_id) values
    (5, 1, 1), (6, 2, 1), (7, 1, 2);
"""


@pytest_asyncio.fixture
async def ds():
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_delete_events", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


def _token(ds):
    return "dstok_{}".format(
        ds.sign(
            {"a": "root", "token": "dstok", "t": int(time.time())}, namespace="token"
        )
    )


async def _post(ds, path, body):
    return await ds.client.post(
        path,
        json=body,
        headers={
            "Authorization": f"Bearer {_token(ds)}",
            "Content-Type": "application/json",
        },
    )


def _track(ds):
    events = []

    async def track_event(event):
        events.append(event)

    ds.track_event = track_event
    return events


def _described(events):
    return [(e.name, e.table, getattr(e, "pks", None)) for e in events]


async def _rows(ds, table):
    db = ds.get_database("data")
    return [tuple(r) for r in (await db.execute(f"select * from {table}")).rows]


@pytest.mark.parametrize(
    "relationship,remove,expected",
    (
        # Both values of the compound key, in primary key order: tag_id first
        ("post_tags", [1, 2], [[1, 1], [2, 1]]),
        # Both junction rows that link post 1 to label 1, by their own ids
        ("post_labels", [1], [[10], [11]]),
        ("post_cats", [2, 1], [[1, 2], [1, 1]]),
        ("post_flags", [2, 1], [[7], [5]]),
    ),
)
async def test_link_api_remove_events(ds, relationship, remove, expected):
    events = _track(ds)
    response = await _post(
        ds, f"/data/posts/1/-/m2m/{relationship}", {"remove": remove}
    )
    assert response.status_code == 200, response.text
    assert response.json()["removed"] == len(expected)
    assert _described(events) == [("delete-row", relationship, pks) for pks in expected]
    assert all(isinstance(e, DeleteRowEvent) for e in events)


async def test_link_api_remove_nothing_linked_fires_nothing(ds):
    events = _track(ds)
    response = await _post(ds, "/data/posts/1/-/m2m/post_tags", {"remove": [3]})
    assert response.json()["removed"] == 0
    assert events == []


async def test_link_api_add_and_update_events(ds):
    events = _track(ds)
    response = await _post(
        ds,
        "/data/posts/1/-/m2m/post_tags",
        {"add": [3], "update": [{"value": 1, "through": {"note": "hi"}}]},
    )
    assert response.status_code == 200, response.text
    # The update names the junction row by its real key, in primary key
    # order; adds are reported as one insert-rows event, as before
    assert [(type(e), e.table) for e in events] == [
        (UpdateRowEvent, "post_tags"),
        (InsertRowsEvent, "post_tags"),
    ]
    assert events[0].pks == [1, 1]
    assert events[1].num_rows == 1


async def test_row_update_m2m_events(ds):
    events = _track(ds)
    response = await _post(
        ds,
        "/data/posts/1/-/update",
        {
            "update": {"title": "Uno"},
            "m2m": {
                "post_labels": {"remove": [1]},
                "post_flags": {"remove": [2]},
                "post_tags": {"remove": [2], "add": [3]},
            },
        },
    )
    assert response.status_code == 200, response.text
    assert _described(events) == [
        ("update-row", "posts", ["1"]),
        ("delete-row", "post_labels", [10]),
        ("delete-row", "post_labels", [11]),
        ("delete-row", "post_flags", [7]),
        ("insert-rows", "post_tags", None),
        ("delete-row", "post_tags", [2, 1]),
    ]


async def test_row_delete_m2m_events(ds):
    events = _track(ds)
    response = await _post(
        ds,
        "/data/posts/1/-/delete",
        {"delete_m2m": ["post_tags", "post_labels", "post_cats", "post_flags"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["m2m_deleted"] == {
        "post_tags": 2,
        "post_labels": 3,
        "post_cats": 2,
        "post_flags": 2,
    }
    assert _described(events) == [
        ("delete-row", "post_tags", [1, 1]),
        ("delete-row", "post_tags", [2, 1]),
        ("delete-row", "post_labels", [10]),
        ("delete-row", "post_labels", [11]),
        ("delete-row", "post_labels", [13]),
        ("delete-row", "post_cats", [1, 1]),
        ("delete-row", "post_cats", [1, 2]),
        ("delete-row", "post_flags", [5]),
        ("delete-row", "post_flags", [7]),
        ("delete-row", "posts", ["1"]),
    ]
    # Post 2's links are untouched
    assert await _rows(ds, "post_labels") == [(12, 2, 1)]


async def test_no_events_when_row_delete_rolls_back(ds):
    db = ds.get_database("data")
    await db.execute_write("""
        create trigger keep_post before delete on posts when old.id = 1
        begin select raise(abort, 'Post stays'); end
    """)
    events = _track(ds)
    response = await _post(
        ds, "/data/posts/1/-/delete", {"delete_m2m": ["post_labels"]}
    )
    assert response.status_code == 400
    assert response.json()["errors"] == ["Post stays"]
    assert events == []
    assert len(await _rows(ds, "post_labels")) == 4


async def test_no_events_when_row_update_rolls_back(ds):
    db = ds.get_database("data")
    # The second relationship fails after the first has deleted its rows
    await db.execute_write("""
        create trigger keep_flag before delete on post_flags
        begin select raise(abort, 'Flags stay'); end
    """)
    events = _track(ds)
    response = await _post(
        ds,
        "/data/posts/1/-/update",
        {"m2m": {"post_labels": {"remove": [1]}, "post_flags": {"remove": [1]}}},
    )
    assert response.status_code == 400
    assert "Flags stay" in response.json()["errors"][0]
    assert events == []
    assert len(await _rows(ds, "post_labels")) == 4
