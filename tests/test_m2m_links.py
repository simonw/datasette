"""
The ``links`` of each related item in the m2m extras - one for each junction
row, with its path and URL - and how long extra column values are cut short
for display.
"""

import time
import uuid

import pytest
from bs4 import BeautifulSoup as Soup

from datasette.app import Datasette
from datasette.m2m import M2M_VALUE_DISPLAY_LENGTH
from datasette.utils.sqlite import supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(),
    reason="Many-to-many relationships, and Datasette's permission checks, need SQLite's JSON functions",
)

SCHEMA = """
create table posts (id integer primary key, title text);
create table tags (tag text primary key);
create table people (id integer primary key, name text);
-- Compound primary key with a text column whose values need tilde-encoding
create table post_tags (
    post_id integer references posts(id),
    tag text references tags(tag),
    primary key (post_id, tag)
);
-- A text primary key of its own, WITHOUT ROWID
create table post_notes (
    code text primary key,
    post_id integer references posts(id),
    person_id integer references people(id),
    note text
) without rowid;
create index post_notes_post on post_notes(post_id);
-- No primary key: rows are found by rowid
create table post_fans (
    post_id integer references posts(id),
    person_id integer references people(id)
);
-- An untyped primary key column needs typed key encoding
create table post_votes (
    post_id integer references posts(id),
    person_id integer references people(id),
    weight,
    primary key (post_id, person_id, weight)
);
-- Long text, for truncation
create table post_reviews (
    id integer primary key,
    post_id integer references posts(id),
    person_id integer references people(id),
    stars integer,
    body text
);
create index post_reviews_post on post_reviews(post_id);
insert into posts values (1, 'One');
insert into tags values ('a/b.c'), ('plain');
insert into people values (1, 'Ann'), (2, 'Bo'), (3, 'Cy');
insert into post_tags values (1, 'a/b.c'), (1, 'plain');
insert into post_notes values ('x.y z', 1, 1, 'hi'), ('n2', 1, 2, null);
insert into post_fans (rowid, post_id, person_id) values (7, 1, 1);
insert into post_votes values (1, 2, 3);
"""

M2M = [
    "post_tags",
    "post_notes",
    "post_fans",
    "post_votes",
    {"name": "post_reviews", "pill_columns": ["stars", "body"]},
]


async def _ds(permissions=None):
    config = {"databases": {"data": {"tables": {"posts": {"m2m": M2M}}}}}
    if permissions:
        config["databases"]["data"]["tables"].update(permissions)
    ds = Datasette(memory=True, config=config)
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_links_" + uuid.uuid4().hex, name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


async def _m2m(ds, path="/data/posts/1.json?_extra=m2m"):
    response = await ds.client.get(path)
    assert response.status_code == 200, response.text
    return response.json()["m2m"]


def _links(m2m, name):
    return {item["value"]: item["links"] for item in m2m[name]["rows"]["1"]["items"]}


async def _assert_links_resolve(ds, links):
    for link in links:
        response = await ds.client.get(link["url"] + ".json")
        assert response.status_code == 200, link
        assert response.json()["ok"] is True


async def test_link_paths_for_each_kind_of_primary_key():
    ds = await _ds()
    m2m = await _m2m(ds)
    # Compound key, with a text value tilde-encoded
    assert _links(m2m, "post_tags") == {
        "plain": [{"path": "1,plain", "url": "/data/post_tags/1,plain"}],
        "a/b.c": [{"path": "1,a~2Fb~2Ec", "url": "/data/post_tags/1,a~2Fb~2Ec"}],
    }
    # WITHOUT ROWID with a text key
    notes = _links(m2m, "post_notes")
    assert notes == {
        2: [
            {
                "path": "n2",
                "url": "/data/post_notes/n2",
                "through": {"code": "n2", "note": None},
            }
        ],
        1: [
            {
                "path": "x~2Ey+z",
                "url": "/data/post_notes/x~2Ey+z",
                "through": {"code": "x.y z", "note": "hi"},
            }
        ],
    }
    # No primary key: the rowid
    assert _links(m2m, "post_fans") == {1: [{"path": "7", "url": "/data/post_fans/7"}]}
    # An untyped key column gets typed encoding, so the URL finds the row
    votes = _links(m2m, "post_votes")
    assert votes[2][0]["path"] == "1,2,i:3"
    for links in (
        list(_links(m2m, "post_tags").values())
        + list(notes.values())
        + list(_links(m2m, "post_fans").values())
        + list(votes.values())
    ):
        await _assert_links_resolve(ds, links)


async def test_link_paths_for_real_and_blob_keys():
    # Junction rows whose primary key has a floating point number or a blob:
    # their values come back exactly, so the paths find the rows
    ds = await _ds()
    db = ds.get_database("data")
    await db.execute_write_script("""
        insert into post_votes values (1, 1, 0.1);
        insert into post_votes values (1, 3, x'00ff');
    """)
    votes = _links(await _m2m(ds), "post_votes")
    paths = {value: [link["path"] for link in links] for value, links in votes.items()}
    assert paths == {
        1: ["1,1,f:0x1~2E999999999999ap-4"],
        2: ["1,2,i:3"],
        3: ["1,3,b:00ff"],
    }
    for links in votes.values():
        await _assert_links_resolve(ds, links)


async def test_relationship_not_shown_without_view_table_on_junction():
    # The relationship, and so every link path and URL, needs view-table on
    # the junction table
    ds = await _ds({"post_tags": {"allow": False}})
    m2m = await _m2m(ds)
    assert "post_tags" not in m2m
    assert "post_fans" in m2m
    html = (await ds.client.get("/data/posts/1")).text
    assert 'data-m2m="post_tags"' not in html
    assert "/data/post_tags/" not in html


@pytest.mark.parametrize(
    "length,cut",
    (
        (M2M_VALUE_DISPLAY_LENGTH - 1, False),
        (M2M_VALUE_DISPLAY_LENGTH, False),
        (M2M_VALUE_DISPLAY_LENGTH + 1, True),
    ),
)
async def test_long_values_are_cut(length, cut):
    assert M2M_VALUE_DISPLAY_LENGTH == 100
    ds = await _ds()
    db = ds.get_database("data")
    body = ("é" * (length - 1)) + "z"
    await db.execute_write(
        "insert into post_reviews (post_id, person_id, stars, body) values (1, 1, 5, ?)",
        [body],
    )
    m2m = await _m2m(ds)
    (link,) = _links(m2m, "post_reviews")[1]
    # Characters, not bytes
    expected = body[:M2M_VALUE_DISPLAY_LENGTH]
    assert link["through"] == {"stars": 5, "body": expected}
    if cut:
        assert link["truncated_columns"] == ["body"]
        assert len(link["through"]["body"]) == 100
        assert link["through"]["body"].endswith("é")
    else:
        assert "truncated_columns" not in link
    # ?_m2m_truncate=0 returns it in full
    m2m = await _m2m(ds, "/data/posts/1.json?_extra=m2m&_m2m_truncate=0")
    (link,) = _links(m2m, "post_reviews")[1]
    assert link["through"]["body"] == body
    assert "truncated_columns" not in link


async def test_only_long_text_is_cut():
    ds = await _ds()
    db = ds.get_database("data")
    long_number = int("9" * 18)
    await db.execute_write_script(f"""
        insert into post_reviews (post_id, person_id, stars, body)
            values (1, 1, {long_number}, x'{"00" * 200}');
        insert into post_reviews (post_id, person_id, stars, body)
            values (1, 2, 3, '{"b" * 150}');
    """)
    m2m = await _m2m(ds)
    links = _links(m2m, "post_reviews")
    # Numbers and blobs are untouched
    assert links[1] == [
        {
            "path": "1",
            "url": "/data/post_reviews/1",
            "through": {"stars": long_number, "body": "<Binary: 200 bytes>"},
        }
    ]
    assert links[2][0]["through"] == {"stars": 3, "body": "b" * 100}
    assert links[2][0]["truncated_columns"] == ["body"]


async def test_labels_are_not_cut():
    ds = await _ds()
    db = ds.get_database("data")
    name = "N" * 300
    await db.execute_write("update people set name = ? where id = 1", [name])
    await db.execute_write(
        "insert into post_reviews (post_id, person_id, stars, body) values (1, 1, 1, ?)",
        ["c" * 300],
    )
    m2m = await _m2m(ds)
    (item,) = [i for i in m2m["post_reviews"]["rows"]["1"]["items"]]
    assert item["label"] == name
    assert item["links"][0]["truncated_columns"] == ["body"]


async def test_cut_values_in_html():
    ds = await _ds()
    db = ds.get_database("data")
    await db.execute_write(
        "insert into post_reviews (post_id, person_id, stars, body) values (1, 1, 4, ?)",
        ["word " * 40],
    )
    for path in ("/data/posts", "/data/posts/1"):
        html = (await ds.client.get(path)).text
        soup = Soup(html, "html.parser")
        extra = soup.select_one(
            '[data-m2m="post_reviews"] .m2m-item-split .m2m-item-extra'
        )
        cut = ("word " * 20).rstrip() + "…"
        assert extra.get_text() == "4 · " + cut
        assert extra["title"] == f"post_reviews row: stars: 4, body: {cut}"
        assert extra["href"] == "/data/post_reviews/1"
        # The page never has the full value
        assert "word " * 21 not in html


def _token(ds):
    return "dstok_{}".format(
        ds.sign({"a": "root", "token": "dstok", "t": int(time.time())}, "token")
    )


async def test_editor_gets_full_values():
    ds = await _ds()
    db = ds.get_database("data")
    body = "x" * 250
    await db.execute_write(
        "insert into post_reviews (post_id, person_id, stars, body) values (1, 1, 4, ?)",
        [body],
    )
    cookies = {"ds_actor": ds.client.actor_cookie({"id": "root"})}
    # The URL the row edit dialog loads the row and its links from, see
    # rowJsonUrl() in edit-tools-rows.js
    response = await ds.client.get(
        "/data/posts/1.json?_extra=columns,column_types,column_details,m2m"
        "&_m2m_size=20&_m2m_truncate=0",
        cookies=cookies,
    )
    (link,) = response.json()["m2m"]["post_reviews"]["rows"]["1"]["items"][0]["links"]
    assert link["through"]["body"] == body
    assert "truncated_columns" not in link
    # Its "Show more" pages use the m2m_through extra, which is never cut
    response = await ds.client.get(
        "/data/people.json?_m2m.post_reviews=1&_extra=m2m_through&_nom2m=1",
        cookies=cookies,
    )
    (entry,) = response.json()["m2m_through"]["rows"].values()
    assert [link["through"] for link in entry["links"]] == [{"stars": 4, "body": body}]
    # The write API response, which the dialog shows after saving
    headers = {
        "Authorization": f"Bearer {_token(ds)}",
        "Content-Type": "application/json",
    }
    response = await ds.client.post(
        "/data/posts/1/-/m2m/post_notes",
        json={"add": [{"value": 3, "through": {"code": "long", "note": body}}]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    notes = {i["value"]: i["links"] for i in response.json()["items"]}
    assert notes[3] == [
        {
            "path": "long",
            "url": "/data/post_notes/long",
            "through": {"code": "long", "note": body},
        }
    ]
    # And the m2m key of the row update API
    response = await ds.client.post(
        "/data/posts/1/-/update",
        json={"update": {"title": "One!"}, "m2m": {"post_reviews": {"add": [2]}}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    items = response.json()["m2m"]["post_reviews"]["items"]
    assert [link["through"]["body"] for i in items for link in i["links"]] == [
        None,
        body,
    ]
    # In the JS, the row JSON URL asks for full values
    js = (await ds.client.get("/-/static/edit-tools-rows.js")).text
    assert 'url.searchParams.set("_m2m_truncate", "0");' in js


@pytest.mark.parametrize(
    "qs,full",
    (
        ("", False),
        ("&_m2m_truncate=0", True),
        ("&_m2m_truncate=", False),
    ),
)
async def test_m2m_truncate_same_on_table_and_row_pages(qs, full):
    ds = await _ds()
    db = ds.get_database("data")
    body = "word " * 40
    await db.execute_write(
        "insert into post_reviews (post_id, person_id, stars, body) values (1, 1, 4, ?)",
        [body],
    )
    for path in ("/data/posts.json?_extra=m2m", "/data/posts/1.json?_extra=m2m"):
        m2m = await _m2m(ds, path + qs)
        (link,) = _links(m2m, "post_reviews")[1]
        assert (link["through"]["body"] == body) is full, path
        assert ("truncated_columns" in link) is not full
    for path in ("/data/posts?", "/data/posts/1?"):
        html = (await ds.client.get(path + qs.lstrip("&"))).text
        assert (body.rstrip() in html) is full, path


@pytest.mark.parametrize("value", ("1", "100", "false", "banana"))
async def test_m2m_truncate_only_takes_0(value):
    ds = await _ds()
    for path in (
        "/data/posts.json?_extra=m2m",
        "/data/posts/1.json?_extra=m2m",
        "/data/posts?",
        "/data/posts/1?",
    ):
        response = await ds.client.get(f"{path}&_m2m_truncate={value}")
        assert response.status_code == 400, path
        assert "_m2m_truncate must be 0" in response.text


async def test_more_than_ten_links_for_one_pair():
    ds = await _ds()
    db = ds.get_database("data")
    # post_reviews can link the same pair more than once
    for i in range(12):
        await db.execute_write(
            "insert into post_reviews (post_id, person_id, stars, body) "
            "values (1, 2, ?, 'ok')",
            [i],
        )
    await db.execute_write(
        "insert into post_reviews (post_id, person_id, stars, body) "
        "values (1, 3, 1, 'one')"
    )
    m2m = await _m2m(ds)
    items = {i["value"]: i for i in m2m["post_reviews"]["rows"]["1"]["items"]}
    assert items[2]["links_truncated"] is True
    assert len(items[2]["links"]) == 10
    url = items[2]["links_url"]
    assert url == "/data/post_reviews?post_id__exact=1&person_id__exact=2"
    data = (await ds.client.get(url.replace("?", ".json?"))).json()
    assert len(data["rows"]) == 12
    assert "links_url" not in items[3]
    for path in ("/data/posts", "/data/posts/1"):
        soup = Soup((await ds.client.get(path)).text, "html.parser")
        cell = soup.select_one('[data-m2m="post_reviews"] .m2m-items')
        more = cell.select("a.m2m-links-more")
        assert len(more) == 1, path
        assert more[0]["href"] == url
        assert more[0].get_text() == "+ more"
        assert "m2m-total" in more[0]["class"]
        # Right after the last of that item's pills
        previous = more[0].find_previous_sibling()
        assert previous["data-value"] == "2"
        assert more[0]["aria-label"] == "More post_reviews rows linking to Bo"


async def _reviews(ds, count, person_id=2):
    db = ds.get_database("data")
    for i in range(count):
        await db.execute_write(
            "insert into post_reviews (post_id, person_id, stars, body) "
            "values (1, ?, ?, 'ok')",
            [person_id, i],
        )


THROUGH = "/data/posts.json?_m2m.post_reviews=2&_extra=m2m_through"


async def test_m2m_through_caps_junction_rows_per_row():
    ds = await _ds()
    await _reviews(ds, 12)
    data = (await ds.client.get(THROUGH)).json()
    (row,) = data["rows"]
    assert "_m2m.post_reviews.through" not in row
    assert data["m2m_through"]["relationship"] == "post_reviews"
    entry = data["m2m_through"]["rows"][str(row["id"])]
    # The first 10 junction rows, in primary key order
    assert [link["through"]["stars"] for link in entry["links"]] == list(range(10))
    assert entry["links"][0]["path"] == "1"
    assert entry["links"][0]["url"] == "/data/post_reviews/1"
    assert entry["links_truncated"] is True
    assert "m2m_through_error" not in data
    # Fewer than the cap
    ds = await _ds()
    await _reviews(ds, 3)
    data = (await ds.client.get(THROUGH)).json()
    (entry,) = data["m2m_through"]["rows"].values()
    assert len(entry["links"]) == 3
    assert entry["links_truncated"] is False


@pytest.mark.parametrize(
    "exception,message",
    (
        (
            "timeout",
            "Could not read the junction rows for m2m_through: it took too long",
        ),
        ("error", "Could not read the junction rows for m2m_through: no such thing"),
    ),
)
async def test_m2m_through_timeout_or_error(monkeypatch, exception, message):
    import sqlite3

    from datasette.database import QueryInterrupted

    ds = await _ds()
    await _reviews(ds, 2)
    db = ds.get_database("data")
    original = db.execute
    limits = []

    async def execute(sql, *args, **kwargs):
        if "m2m_near" in sql:
            limits.append(kwargs.get("custom_time_limit"))
            if exception == "timeout":
                raise QueryInterrupted(sqlite3.OperationalError("interrupted"), sql, {})
            raise sqlite3.OperationalError("no such thing")
        return await original(sql, *args, **kwargs)

    monkeypatch.setattr(db, "execute", execute)
    response = await ds.client.get(THROUGH)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["m2m_through_error"] == message
    # {}, as the m2m extra is when it fails
    assert data["m2m_through"] == {}
    (row,) = data["rows"]
    assert not any(key.startswith("_m2m.") for key in row)
    assert limits == [ds.setting("relationship_time_limit_ms")]
    # The HTML page is fine too
    response = await ds.client.get("/data/posts?_m2m.post_reviews=2&_extra=m2m_through")
    assert response.status_code == 200


async def test_add_another_link_where_a_pair_can_be_linked_twice():
    # post_reviews can link a post and a person more than once. A link that
    # exists already is one with the same values for the extra columns
    # given, so a second review is added and the same review twice is not.
    ds = await _ds()
    db = ds.get_database("data")
    await db.execute_write(
        "insert into post_reviews (post_id, person_id, stars, body) "
        "values (1, 1, 4, 'good')"
    )
    headers = {
        "Authorization": f"Bearer {_token(ds)}",
        "Content-Type": "application/json",
    }

    async def add(*items):
        response = await ds.client.post(
            "/data/posts/1/-/m2m/post_reviews",
            json={"add": list(items)},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return response.json()["added"]

    async def reviews():
        rows = await db.execute(
            "select person_id, stars, body from post_reviews order by id"
        )
        return [tuple(row) for row in rows.rows]

    # Another link for the same pair, with other values
    assert await add({"value": 1, "through": {"stars": 5, "body": "better"}}) == 1
    # The same values again: nothing is added, however many times
    assert await add({"value": 1, "through": {"stars": 5, "body": "better"}}) == 0
    # Only the columns given are compared, and null matches null
    assert await add({"value": 1, "through": {"stars": 5}}) == 0
    assert await add({"value": 2, "through": {"stars": None}}) == 1
    assert await add({"value": 2, "through": {"stars": None}}) == 0
    # With no values, a pair that is linked at all is left alone
    assert await add(1, 2) == 0
    assert await add(3) == 1
    # Two links to one row in a single request, and a repeat among them
    assert (
        await add(
            {"value": 3, "through": {"stars": 1}},
            {"value": 3, "through": {"stars": 2}},
            {"value": 3, "through": {"stars": 1}},
        )
        == 2
    )
    assert await reviews() == [
        (1, 4, "good"),
        (1, 5, "better"),
        (2, None, None),
        (3, None, None),
        (3, 1, None),
        (3, 2, None),
    ]
    # A junction table that links each pair once is unchanged: a row that
    # is linked already is not linked again
    response = await ds.client.post(
        "/data/posts/1/-/m2m/post_tags", json={"add": ["plain"]}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 0


@pytest.mark.parametrize(
    "body,permission",
    (
        ({"add": [{"value": 3, "through": {"nope": 1}}]}, "insert-row"),
        ({"add": [{"value": 3, "wrong": 1}]}, "insert-row"),
        ({"update": [{"value": 1, "through": {"nope": 1}}]}, "update-row"),
        ({"update": [1]}, "update-row"),
        ({"add": [{"create": {"nope": "x"}}]}, "insert-row"),
    ),
)
async def test_link_write_permission_is_checked_before_the_items(body, permission):
    # An actor who may not make the change is told so, whatever is wrong
    # with the items they sent
    ds = await _ds()
    cookies = {"ds_actor": ds.client.actor_cookie({"id": "reader"})}
    response = await ds.client.post(
        "/data/posts/1/-/m2m/post_notes",
        json=body,
        cookies=cookies,
        headers={"Content-Type": "application/json", "Origin": "http://localhost"},
    )
    assert response.status_code == 403, response.text
    assert response.json()["errors"] == [
        f"Permission denied: need {permission} on post_notes"
    ]
    # The same bodies are a 400 for an actor who has the permission
    response = await ds.client.post(
        "/data/posts/1/-/m2m/post_notes",
        json=body,
        headers={
            "Authorization": f"Bearer {_token(ds)}",
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 400, response.text
