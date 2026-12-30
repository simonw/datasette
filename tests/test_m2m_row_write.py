"""
Tests for the ``m2m`` key of the row update and row insert APIs, which
change a row and its many-to-many links in one transaction.
"""

import json
import time

import pytest
import pytest_asyncio

from datasette.app import Datasette
from datasette.utils.sqlite import supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(),
    reason="Many-to-many relationships, and Datasette's permission checks, need SQLite's JSON functions",
)

SCHEMA = """
create table posts (
    id integer primary key,
    title text check (title is null or title != 'fail')
);
create table tags (id integer primary key, name text);
create table people (id integer primary key, name text);
create table post_tags (
    post_id integer not null references posts(id),
    tag_id integer not null references tags(id),
    primary key (post_id, tag_id)
);
-- role is required, and cannot be 'bad'
create table post_people (
    post_id integer not null references posts(id),
    person_id integer not null references people(id),
    role text not null check (role != 'bad'),
    primary key (post_id, person_id)
);
insert into posts values (1, 'One'), (2, 'Two');
insert into tags values (1, 'red'), (2, 'green'), (3, 'blue');
insert into people values (1, 'Ann'), (2, 'Bo');
insert into post_tags values (1, 1), (1, 2);
insert into post_people values (1, 1, 'Author');
"""


@pytest_asyncio.fixture
async def ds():
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_row_write", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


def _token(ds, everywhere=None, tables=None):
    to_sign = {"a": "root", "token": "dstok", "t": int(time.time())}
    if everywhere is not None or tables is not None:
        to_sign["_r"] = {"a": everywhere or [], "r": {"data": tables or {}}}
    return "dstok_{}".format(ds.sign(to_sign, namespace="token"))


async def _post(ds, path, body, token=None):
    return await ds.client.post(
        path,
        json=body,
        headers={
            "Authorization": f"Bearer {token or _token(ds)}",
            "Content-Type": "application/json",
        },
    )


async def _state(ds):
    "Everything the tests write to, to check that a failure changed nothing"
    db = ds.get_database("data")

    async def rows(sql):
        return [tuple(r) for r in (await db.execute(sql)).rows]

    return {
        "posts": await rows("select * from posts order by id"),
        "tags": await rows("select * from tags order by id"),
        "post_tags": await rows("select * from post_tags order by 1, 2"),
        "post_people": await rows("select * from post_people order by 1, 2"),
    }


def _track(ds):
    events = []

    async def track_event(event):
        events.append(event)

    ds.track_event = track_event
    return events


async def test_update_row_and_links(ds):
    events = _track(ds)
    response = await _post(
        ds,
        "/data/posts/1/-/update",
        {
            "update": {"title": "New title"},
            "return": True,
            "m2m": {
                "post_tags": {"add": [3, {"create": {"name": "noir"}}], "remove": [1]},
                "post_people": {"update": [{"value": 1, "through": {"role": "Lead"}}]},
            },
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["rows"] == [{"id": 1, "title": "New title"}]
    assert list(data["m2m"]) == ["post_tags", "post_people"]
    tags = data["m2m"]["post_tags"]
    # What the link API returns for the same change
    assert {
        key: tags[key]
        for key in ("ok", "added", "removed", "updated", "created", "name")
    } == {
        "ok": True,
        "added": 2,
        "removed": 1,
        "updated": 0,
        "created": [{"value": 4, "label": "noir"}],
        "name": "post_tags",
    }
    assert [i["label"] for i in tags["items"]] == ["noir", "blue", "green"]
    assert tags["total"] == 3
    assert tags["row_path"] == "1"
    assert data["m2m"]["post_people"]["updated"] == 1
    state = await _state(ds)
    assert state["posts"][0] == (1, "New title")
    assert state["post_tags"] == [(1, 2), (1, 3), (1, 4)]
    assert state["post_people"] == [(1, 1, "Lead")]
    # The row's event, then each relationship's, in the order given
    assert [(e.name, e.table) for e in events] == [
        ("update-row", "posts"),
        ("insert-rows", "tags"),
        ("insert-rows", "post_tags"),
        ("delete-row", "post_tags"),
        ("update-row", "post_people"),
    ]


async def test_response_matches_link_api(ds):
    body = {"add": [3], "remove": [1]}
    response = await _post(ds, "/data/posts/1/-/update", {"m2m": {"post_tags": body}})
    combined = response.json()["m2m"]["post_tags"]
    # Undo it, then make the same change with the link API
    await _post(ds, "/data/posts/1/-/m2m/post_tags", {"add": [1], "remove": [3]})
    response = await _post(ds, "/data/posts/1/-/m2m/post_tags", body)
    assert combined == response.json()


@pytest.mark.parametrize("update", (None, {}))
async def test_links_only(ds, update):
    events = _track(ds)
    body = {"m2m": {"post_tags": {"add": [3]}}}
    if update is not None:
        body["update"] = update
    response = await _post(ds, "/data/posts/1/-/update", body)
    assert response.status_code == 200, response.text
    assert response.json()["m2m"]["post_tags"]["added"] == 1
    assert (await _state(ds))["post_tags"] == [(1, 1), (1, 2), (1, 3)]
    # No column changes, so no update-row event for the row
    assert [(e.name, e.table) for e in events] == [("insert-rows", "post_tags")]


async def test_links_only_does_not_need_update_row(ds):
    # view-table on posts and insert-row on the junction table, as for the
    # link API
    token = _token(ds, ["vt"], {"post_tags": ["ir"]})
    response = await _post(
        ds, "/data/posts/1/-/update", {"m2m": {"post_tags": {"add": [3]}}}, token
    )
    assert response.status_code == 200, response.text
    assert (await _state(ds))["post_tags"] == [(1, 1), (1, 2), (1, 3)]
    # Changing a column as well needs update-row
    before = await _state(ds)
    response = await _post(
        ds,
        "/data/posts/1/-/update",
        {"update": {"title": "x"}, "m2m": {"post_tags": {"remove": [3]}}},
        token,
    )
    assert response.status_code == 403
    assert response.json()["errors"] == ["Permission denied"]
    assert await _state(ds) == before
    # Without view-table on the table
    token = _token(ds, [], {"post_tags": ["ir", "vt"], "tags": ["vt"]})
    response = await _post(
        ds, "/data/posts/1/-/update", {"m2m": {"post_tags": {"add": [3]}}}, token
    )
    assert response.status_code == 403
    assert response.json()["errors"] == ["Permission denied"]


async def test_update_primary_key_and_links_on_another_column(ds):
    # The links use pages.slug, so the primary key can change along with them
    await ds.get_database("data").execute_write_script("""
        create table pages (id integer primary key, slug text not null unique);
        create table page_tags (
            page_slug text not null references pages(slug),
            tag_id integer not null references tags(id),
            primary key (page_slug, tag_id)
        );
        insert into pages values (1, 'home');
    """)
    response = await _post(
        ds,
        "/data/pages/1/-/update",
        {"update": {"id": 9}, "return": True, "m2m": {"page_tags": {"add": [3]}}},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["rows"] == [{"id": 9, "slug": "home"}]
    assert data["m2m"]["page_tags"]["row_path"] == "9"
    assert [i["label"] for i in data["m2m"]["page_tags"]["items"]] == ["blue"]


async def test_update_row_without_view_table_and_m2m(ds):
    # update-row is enough to change columns, but changing links through
    # the update API needs view-table too
    token = _token(ds, [], {"posts": ["ur"], "post_tags": ["ir", "vt"], "tags": ["vt"]})
    before = await _state(ds)
    response = await _post(
        ds,
        "/data/posts/1/-/update",
        {"update": {"title": "x"}, "m2m": {"post_tags": {"add": [3]}}},
        token,
    )
    assert response.status_code == 403
    assert response.json()["errors"] == ["Permission denied: need view-table on posts"]
    assert await _state(ds) == before


async def test_insert_row_and_links(ds):
    events = _track(ds)
    response = await _post(
        ds,
        "/data/posts/-/insert",
        {
            "row": {"title": "Three"},
            "m2m": {
                "post_tags": {"add": [1, {"create": {"name": "noir"}}]},
                "post_people": {"add": [{"value": 2, "through": {"role": "Editor"}}]},
            },
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["rows"] == [{"id": 3, "title": "Three"}]
    assert data["m2m"]["post_tags"]["added"] == 2
    assert data["m2m"]["post_tags"]["created"] == [{"value": 4, "label": "noir"}]
    assert data["m2m"]["post_tags"]["row_path"] == "3"
    assert data["m2m"]["post_people"]["items"][0]["links"][0]["through"] == {
        "role": "Editor"
    }
    state = await _state(ds)
    assert state["posts"][-1] == (3, "Three")
    assert [r for r in state["post_tags"] if r[0] == 3] == [(3, 1), (3, 4)]
    assert [r for r in state["post_people"] if r[0] == 3] == [(3, 2, "Editor")]
    assert [(e.name, e.table) for e in events] == [
        ("insert-rows", "posts"),
        ("insert-rows", "tags"),
        ("insert-rows", "post_tags"),
        ("insert-rows", "post_people"),
    ]


async def test_insert_one_item_rows_and_links(ds):
    response = await _post(
        ds,
        "/data/posts/-/insert",
        {"rows": [{"title": "Three"}], "m2m": {"post_tags": {"add": [2]}}},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    # The row is read back to link it, but not returned without return
    assert "rows" not in data
    assert data["m2m"]["post_tags"]["added"] == 1
    assert [r for r in (await _state(ds))["post_tags"] if r[0] == 3] == [(3, 2)]


@pytest.mark.parametrize(
    "path,body,error",
    (
        (
            "/data/posts/-/insert",
            {"rows": [{"title": "a"}, {"title": "b"}], "m2m": {}},
            "m2m can only be used when inserting one row",
        ),
        (
            "/data/posts/-/insert",
            {"row": {"title": "a"}, "ignore": True, "m2m": {}},
            'm2m cannot be used with "ignore" or "replace"',
        ),
        (
            "/data/posts/-/insert",
            {"row": {"id": 1, "title": "a"}, "replace": True, "m2m": {}},
            'm2m cannot be used with "ignore" or "replace"',
        ),
        (
            "/data/posts/-/upsert",
            {"rows": [{"id": 1, "title": "a"}], "m2m": {}},
            "m2m cannot be used with upsert",
        ),
    ),
)
async def test_insert_m2m_refused(ds, path, body, error):
    before = await _state(ds)
    response = await _post(ds, path, body)
    assert response.status_code == 400
    assert response.json()["errors"] == [error]
    assert await _state(ds) == before


UPDATE = "/data/posts/1/-/update"
INSERT = "/data/posts/-/insert"


@pytest.mark.parametrize("path", (UPDATE, INSERT))
@pytest.mark.parametrize(
    "m2m,token_args,status,errors",
    (
        # Bad relationship name
        (
            {"nope": {"add": [1]}},
            None,
            400,
            ["m2m.nope: Invalid _m2m: nope is not a many-to-many table for posts"],
        ),
        # Junction permission denied, and other errors in the same request
        # are reported too
        (
            {"post_tags": {"add": [3]}, "post_people": {"add": [2]}},
            (
                ["vt", "ur"],
                {"posts": ["ir"], "tags": ["ir"], "post_people": ["ir"]},
            ),
            403,
            [
                "m2m.post_tags: Permission denied: need insert-row on post_tags",
                (
                    "m2m.post_people: Cannot add 2 through post_people: column "
                    'role must be set, for example {"value": 2, "through": '
                    '{"role": ...}}'
                ),
            ],
        ),
        # Other table permission denied for create
        (
            {"post_tags": {"add": [{"create": {"name": "noir"}}]}},
            (["vt", "ur"], {"posts": ["ir"], "post_tags": ["ir"]}),
            403,
            ["m2m.post_tags: Permission denied: need insert-row on tags"],
        ),
        # Missing required through column
        (
            {"post_people": {"add": [2]}},
            None,
            400,
            [
                (
                    "m2m.post_people: Cannot add 2 through post_people: column role "
                    'must be set, for example {"value": 2, "through": {"role": ...}}'
                )
            ],
        ),
        # A value that does not exist
        (
            {"post_tags": {"add": [99]}},
            None,
            400,
            ["m2m.post_tags: Values not found in tags.id: 99"],
        ),
        # Not an object
        (
            {"post_tags": [1]},
            None,
            400,
            ["m2m.post_tags: JSON must be a dictionary"],
        ),
        (
            [1],
            None,
            400,
            [
                (
                    "m2m must be an object mapping relationship names to objects "
                    'with "add", "update" and "remove" lists'
                )
            ],
        ),
    ),
)
async def test_errors_change_nothing(ds, path, m2m, token_args, status, errors):
    token = _token(ds, *token_args) if token_args else None
    before = await _state(ds)
    body = {"m2m": m2m}
    if path == UPDATE:
        body["update"] = {"title": "Changed"}
    else:
        body["row"] = {"title": "New"}
    response = await _post(ds, path, body, token)
    assert response.status_code == status, response.text
    assert response.json()["errors"] == errors
    assert await _state(ds) == before


@pytest.mark.parametrize("path", (UPDATE, INSERT))
async def test_failing_column_change_with_valid_links(ds, path):
    before = await _state(ds)
    body = {"m2m": {"post_tags": {"add": [3]}}}
    if path == UPDATE:
        body["update"] = {"title": "fail"}
    else:
        body["row"] = {"title": "fail"}
    response = await _post(ds, path, body)
    assert response.status_code == 400
    # The rest of the message depends on the version of SQLite
    assert [e.split(":")[0] for e in response.json()["errors"]] == [
        "CHECK constraint failed"
    ]
    assert await _state(ds) == before


@pytest.mark.parametrize("path", (UPDATE, INSERT))
async def test_failing_link_with_valid_column_change(ds, path):
    events = _track(ds)
    before = await _state(ds)
    body = {
        "m2m": {
            # Fine, and written before the failure
            "post_tags": {"add": [3, {"create": {"name": "noir"}}], "remove": [1]},
            # Fails inside the write
            "post_people": {"add": [{"value": 2, "through": {"role": "bad"}}]},
        }
    }
    if path == UPDATE:
        body["update"] = {"title": "Changed"}
    else:
        body["row"] = {"title": "New"}
    response = await _post(ds, path, body)
    assert response.status_code == 400
    errors = response.json()["errors"]
    assert len(errors) == 1
    assert errors[0].startswith("m2m.post_people: CHECK constraint failed")
    assert await _state(ds) == before
    assert events == []


async def test_update_not_linked_rolls_back(ds):
    before = await _state(ds)
    response = await _post(
        ds,
        UPDATE,
        {
            "update": {"title": "Changed"},
            "m2m": {
                "post_people": {"update": [{"value": 2, "through": {"role": "x"}}]}
            },
        },
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "m2m.post_people: Cannot update 2: it is not linked to this row"
    ]
    assert await _state(ds) == before


async def test_cannot_change_linking_column_and_links(ds):
    before = await _state(ds)
    response = await _post(
        ds, UPDATE, {"update": {"id": 9}, "m2m": {"post_tags": {"add": [3]}}}
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "m2m.post_tags: Cannot change id and the links that use it in one request"
    ]
    assert await _state(ds) == before


async def test_update_validation(ds):
    response = await _post(ds, UPDATE, {"m2m": {}, "update": 1})
    assert response.status_code == 400
    assert response.json()["errors"] == ["update must be a dictionary"]
    # Without m2m, update is still required
    response = await _post(ds, UPDATE, {})
    assert response.json()["errors"] == ["JSON must contain an update dictionary"]
    # An empty m2m changes nothing
    before = await _state(ds)
    response = await _post(ds, UPDATE, {"m2m": {}})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "m2m": {}}
    assert await _state(ds) == before


async def test_size_cap(ds):
    from datasette.views.m2m_write import M2M_MAX_WRITE_ITEMS

    assert M2M_MAX_WRITE_ITEMS == 1000
    # Removing values that are not linked is allowed, so this is the limit
    # across relationships and lists
    m2m = {
        "post_tags": {"remove": list(range(100, 700))},
        "post_people": {"remove": list(range(100, 500))},
    }
    response = await _post(ds, UPDATE, {"m2m": m2m})
    assert response.status_code == 200, response.text
    m2m["post_people"]["remove"].append(500)
    response = await _post(ds, UPDATE, {"m2m": m2m})
    assert response.status_code == 400
    assert response.json()["errors"] == [
        (
            "A request can have at most 1000 add, update and remove items in all, "
            "got 1001"
        )
    ]


async def test_alter_with_m2m(ds):
    response = await _post(
        ds,
        INSERT,
        {
            "row": {"title": "Three", "subtitle": "New column"},
            "alter": True,
            "m2m": {"post_tags": {"add": [1]}},
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["rows"] == [
        {"id": 3, "title": "Three", "subtitle": "New column"}
    ]
    assert [r for r in (await _state(ds))["post_tags"] if r[0] == 3] == [(3, 1)]
    # A link failure rolls the new column back too
    response = await _post(
        ds,
        UPDATE,
        {
            "update": {"rating": 5},
            "alter": True,
            "m2m": {"post_people": {"add": [{"value": 2, "through": {"role": "bad"}}]}},
        },
    )
    assert response.status_code == 400
    columns = await ds.get_database("data").table_columns("posts")
    assert columns == ["id", "title", "subtitle"]


async def test_link_api_unchanged(ds):
    response = await _post(ds, "/data/posts/1/-/m2m/post_people", {"add": [2]})
    assert response.status_code == 400
    assert response.json()["errors"] == [
        (
            "Cannot add 2 through post_people: column role must be set, for example "
            '{"value": 2, "through": {"role": ...}}'
        )
    ]
    response = await _post(ds, "/data/posts/1/-/m2m/nope", {"add": [2]})
    assert response.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,body",
    (
        ("/data/posts/1/-/m2m/post_tags", {"add": [3]}),
        ("/data/posts/1/-/update", {"update": {}, "m2m": {"post_tags": {"add": [3]}}}),
    ),
)
async def test_writes_fail_loudly_when_detection_fails(ds, monkeypatch, path, body):
    import datasette.m2m

    async def boom(db):
        raise RuntimeError("detection is broken")

    monkeypatch.setattr(datasette.m2m, "_all_foreign_keys", boom)
    before = await _state(ds)
    response = await _post(ds, path, body)
    assert response.status_code == 500
    assert response.json()["ok"] is False
    assert "detection is broken" in response.json()["errors"][0]
    assert await _state(ds) == before


SLUG_SCHEMA = """
create table posts (id integer primary key, slug text unique, title text);
create table tags (id integer primary key, name text);
create table slug_tags (
    post_slug text not null references posts(slug),
    tag_id integer not null references tags(id),
    primary key (post_slug, tag_id)
);
create table slug_notes (
    id integer primary key,
    post_slug text references posts(slug),
    tag_id integer references tags(id)
);
insert into posts values (1, 'one', 'One'), (2, null, 'Two');
insert into tags values (1, 'red'), (2, 'green');
insert into slug_tags values ('one', 1);
"""


@pytest_asyncio.fixture
async def slug_ds():
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_null_near", name="data")
    await db.execute_write_script(SLUG_SCHEMA)
    await ds.invoke_startup()
    return ds


async def _junction_rows(ds):
    db = ds.get_database("data")
    return [
        tuple(r)
        for r in (
            await db.execute(
                "select 'slug_tags', * from slug_tags "
                "union all select 'slug_notes', post_slug, tag_id from slug_notes"
            )
        ).rows
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ("slug_tags", "slug_notes"))
@pytest.mark.parametrize(
    "path,body,prefix",
    (
        ("/data/posts/2/-/m2m/{name}", {"add": [1]}, ""),
        (
            "/data/posts/2/-/update",
            {"update": {"title": "Changed"}, "m2m": {"{name}": {"add": [1]}}},
            "m2m.{name}: ",
        ),
        ("/data/posts/2/-/update", {"m2m": {"{name}": {"add": [1]}}}, "m2m.{name}: "),
        (
            "/data/posts/-/insert",
            {"row": {"title": "New"}, "m2m": {"{name}": {"add": [1]}}},
            "m2m.{name}: ",
        ),
    ),
)
async def test_link_refused_when_linking_value_is_null(
    slug_ds, name, path, body, prefix
):
    before = await _junction_rows(slug_ds)
    posts_before = (
        await slug_ds.get_database("data").execute("select * from posts")
    ).rows
    body = json.loads(json.dumps(body).replace("{name}", name))
    for _ in range(2):
        response = await _post(slug_ds, path.format(name=name), body)
        assert response.status_code == 400, response.text
        assert response.json()["errors"] == [
            prefix.format(name=name) + "Row has no value in slug to link from"
        ]
    assert await _junction_rows(slug_ds) == before
    posts_after = (
        await slug_ds.get_database("data").execute("select * from posts")
    ).rows
    assert [tuple(r) for r in posts_after] == [tuple(r) for r in posts_before]


@pytest.mark.asyncio
async def test_null_linking_value_row_has_no_editor_entry(slug_ds):
    response = await slug_ds.client.get(
        "/data/posts.json?_extra=m2m",
        cookies={"ds_actor": slug_ds.client.actor_cookie({"id": "root"})},
    )
    m2m = response.json()["m2m"]
    # The link editor only offers a field for rows with an entry
    assert "1" in m2m["slug_tags"]["rows"]
    assert "2" not in m2m["slug_tags"]["rows"]


def _after_prepare(monkeypatch, sql):
    "Run ``sql`` once the links have been checked, before they are written"
    from datasette.views.m2m_write import M2MWritePlan

    original = M2MWritePlan.prepare.__func__

    async def prepare(cls, datasette, request, db, *args, **kwargs):
        plan = await original(cls, datasette, request, db, *args, **kwargs)
        await db.execute_write(sql)
        return plan

    monkeypatch.setattr(M2MWritePlan, "prepare", classmethod(prepare))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,body,error",
    (
        (
            "/data/posts/1/-/m2m/post_tags",
            {"add": [3]},
            "Row not found: it was deleted before the links were written",
        ),
        (
            "/data/posts/1/-/update",
            {"m2m": {"post_tags": {"add": [3]}}},
            "Row not found: it was deleted before the links were written",
        ),
    ),
)
async def test_row_deleted_before_links_written(ds, monkeypatch, path, body, error):
    _after_prepare(monkeypatch, "delete from posts where id = 1")
    response = await _post(ds, path, body)
    assert response.status_code == 404, response.text
    assert response.json()["errors"] == [error]
    rows = (await ds.get_database("data").execute("select * from post_tags")).rows
    assert [tuple(r) for r in rows] == [(1, 1), (1, 2)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,body,error",
    (
        (
            "/data/posts/1/-/m2m/post_tags",
            {"add": [3]},
            "Values not found in tags.id: 3",
        ),
        (
            "/data/posts/1/-/update",
            {"update": {"title": "x"}, "m2m": {"post_tags": {"add": [3]}}},
            "m2m.post_tags: Values not found in tags.id: 3",
        ),
    ),
)
async def test_added_value_deleted_before_write(ds, monkeypatch, path, body, error):
    _after_prepare(monkeypatch, "delete from tags where id = 3")
    before = await _state(ds)
    response = await _post(ds, path, body)
    assert response.status_code == 400, response.text
    assert response.json()["errors"] == [error]
    after = await _state(ds)
    assert after["post_tags"] == before["post_tags"]
    assert after["posts"] == before["posts"]


@pytest.mark.asyncio
async def test_added_values_checked_in_batches_inside_transaction(ds):
    db = ds.get_database("data")
    await db.execute_write_script(
        "insert into tags (id, name) select value, 'tag' || value from "
        "(with recursive n(value) as (select 10 union all select value + 1 "
        "from n where value < 709) select value from n)"
    )
    read_queries = []
    original_execute = db.execute

    async def execute(sql, *args, **kwargs):
        read_queries.append(sql)
        return await original_execute(sql, *args, **kwargs)

    db.execute = execute
    statements = []
    await db.execute_write_fn(lambda conn: conn.set_trace_callback(statements.append))
    try:
        values = list(range(10, 710)) + [9999, 8888]
        response = await _post(
            ds, "/data/posts/2/-/m2m/post_tags", {"add": [str(v) for v in values]}
        )
        assert response.status_code == 400, response.text
        assert response.json()["errors"] == [
            'Values not found in tags.id: "9999", "8888"'
        ]
        checks = [s for s in statements if "with v(i, value)" in s]
        # 702 values, 500 per query
        assert len(checks) == 2
        assert not [q for q in read_queries if "from tags" in q.lower()]
        statements.clear()
        response = await _post(
            ds, "/data/posts/2/-/m2m/post_tags", {"add": [str(v) for v in values[:-2]]}
        )
        assert response.status_code == 200, response.text
        assert response.json()["added"] == 700
    finally:
        await db.execute_write_fn(lambda conn: conn.set_trace_callback(None))
        del db.execute
    # Stored as the tags table's own integer values
    rows = await db.execute(
        "select count(*) from post_tags where post_id = 2 and typeof(tag_id) = 'integer'"
    )
    assert rows.first()[0] == 700


async def _ds_with_junctions(count, configured=False):
    tables = ["create table posts (id integer primary key, title text)"]
    for i in range(count):
        tables.append(f"create table other{i} (id integer primary key, name text)")
        tables.append(
            f"create table post_other{i} (post_id integer references posts(id), "
            f"other_id integer references other{i}(id), primary key (post_id, other_id))"
        )
    tables.append("insert into posts values (1, 'One'), (2, 'Two')")
    tables.append("insert into other0 values (1, 'a'), (2, 'b')")
    config = {}
    if configured:
        config = {
            "databases": {
                "data": {
                    "tables": {
                        "posts": {"m2m": [f"post_other{i}" for i in range(count)]}
                    }
                }
            }
        }
    ds = Datasette(memory=True, config=config)
    ds.root_enabled = True
    db = ds.add_memory_database(f"junctions_{time.monotonic_ns()}", name="data")
    await db.execute_write_script(";\n".join(tables))
    await ds.invoke_startup()
    return ds


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", (False, True))
@pytest.mark.parametrize(
    "path,body",
    (
        ("/data/posts/1/-/m2m/post_other0", {"add": [1]}),
        (
            "/data/posts/1/-/update",
            {"update": {}, "m2m": {"post_other0": {"add": [2]}}},
        ),
        ("/data/posts/2/-/delete", {"delete_m2m": ["post_other0"]}),
    ),
)
async def test_write_to_one_relationship_checks_only_that_one(
    monkeypatch, configured, path, body
):
    # A write names one relationship: the other relationships of the table
    # are not resolved, so the number of permission checks does not grow
    # with the number of junction tables
    async def checks(count):
        ds = await _ds_with_junctions(count, configured)
        calls = []
        for method in ("allowed", "allowed_many"):
            original = getattr(Datasette, method)

            def counting(original, method):
                async def wrapper(self, *args, **kwargs):
                    calls.append(method)
                    return await original(self, *args, **kwargs)

                return wrapper

            monkeypatch.setattr(Datasette, method, counting(original, method))
        response = await _post(ds, path, body)
        monkeypatch.undo()
        assert response.status_code == 200, response.text
        return len(calls)

    assert await checks(2) == await checks(12)


FIND_SCHEMA = """
create table posts (id integer primary key, title text);
create table tags (id integer primary key, name text);
create table people (id integer primary key, name text);
create table post_tags (
    post_id integer references posts(id), tag_id integer references tags(id),
    primary key (post_id, tag_id)
);
create table post_people (
    post_id integer references posts(id), person_id integer references people(id),
    role text, primary key (post_id, person_id)
);
-- Self-referential: one relationship for each direction
create table post_links (
    from_id integer references posts(id), to_id integer references posts(id),
    primary key (from_id, to_id)
);
-- Repeatable, indexed, so it is detected
create table reviews (
    id integer primary key, post_id integer references posts(id),
    person_id integer references people(id), stars integer
);
create index reviews_post on reviews(post_id);
-- Three foreign keys: never detected, needs a far column
create table credits (
    post_id integer references posts(id), person_id integer references people(id),
    tag_id integer references tags(id)
);
insert into posts values (1, 'One');
"""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "m2m_config",
    (
        None,
        False,
        ["post_tags", {"name": "reviews", "label": "Reviews"}, "credits.tag_id"],
        [
            {"name": "post_people", "label": "First", "pill_columns": ["role"]},
            {"name": "post_people", "label": "Second"},
            "post_links.to_id",
            "missing",
            "not.a.name",
        ],
    ),
)
@pytest.mark.parametrize("actor", (None, {"id": "root"}))
async def test_find_relation_matches_the_full_list(m2m_config, actor):
    # _find_relation() resolves only the relationship it is asked for: it
    # must give exactly what looking it up in the full list gives, with the
    # configured entry winning over the detected copy of the same junction
    from datasette.m2m import (
        _displayed_from_relation,
        detected_m2m_relations_for_table,
        displayed_m2m_relations_for_table,
        parse_m2m_name,
        resolve_m2m_relation,
    )
    from datasette.utils.asgi import BadRequest, Request
    from datasette.views.m2m_write import (
        M2MWriteError,
        _not_editable_message,
        find_editable_relation,
    )

    config = {}
    if m2m_config is not None:
        config = {"databases": {"data": {"tables": {"posts": {"m2m": m2m_config}}}}}
    ds = Datasette(memory=True, config=config)
    ds.root_enabled = True
    db = ds.add_memory_database(f"find_{time.monotonic_ns()}", name="data")
    await db.execute_write_script(FIND_SCHEMA)
    await ds.invoke_startup()

    def request():
        request = Request.fake("/")
        request.scope["actor"] = actor
        return request

    full = await displayed_m2m_relations_for_table(ds, request(), "data", "posts")
    names = {d.name for d in full}
    names |= {
        d.name
        for d in await detected_m2m_relations_for_table(ds, request(), "data", "posts")
    }
    names |= {
        "post_people",
        "credits",
        "credits.tag_id",
        "credits.person_id",
        "post_links",
        "post_links.from_id",
        "missing",
        "tags",
        "not.a.name",
    }

    async def from_full_list(name):
        # How _find_relation() found a relationship before: in the full list
        # of displayed relationships, then by resolving the name
        displayed = next((d for d in full if d.name == name), None)
        if displayed is None:
            try:
                junction, far_column = parse_m2m_name(name)
                relation = await resolve_m2m_relation(
                    ds, request(), "data", "posts", junction, far_column
                )
            except BadRequest as e:
                return (404, [str(e)])
            displayed = await _displayed_from_relation(ds, request(), db, relation)
            if displayed is None:
                return (404, [f"Invalid m2m relationship: {name}"])
        if not displayed.editable:
            return (400, [_not_editable_message(displayed, "posts")])
        return displayed

    outcomes = set()
    for name in sorted(names):
        try:
            found = await find_editable_relation(ds, request(), db, "posts", name)
        except M2MWriteError as e:
            found = (e.status, e.errors)
        assert found == await from_full_list(name), name
        outcomes.add(found[0] if isinstance(found, tuple) else "found")
    assert "found" in outcomes
