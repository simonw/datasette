"""
Tables and views named like SQLite's table-valued pragma functions
(pragma_foreign_key_list, pragma_index_list, pragma_index_info,
pragma_table_info) must not break or spoof many-to-many detection.
"""

import sqlite3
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
create table posts (id integer primary key, title text);
create table tags (id integer primary key, name text);
create table posts_tags (
  post_id integer references posts(id),
  tag_id integer references tags(id),
  primary key (post_id, tag_id)
);
create table authors (id integer primary key, name text);
-- No foreign keys: the fake pragma_foreign_key_list below claims it has two
create table fake_junction (post_id integer, author_id integer);
-- A junction with no unique pair: the fake index relations claim one
create table posts_authors (
  id integer primary key,
  post_id integer references posts(id),
  author_id integer references authors(id)
);
insert into posts values (1, 'one'), (2, 'two');
insert into tags values (1, 'a'), (2, 'b');
insert into authors values (1, 'x');
insert into posts_tags values (1, 1), (1, 2), (2, 1);
insert into fake_junction values (1, 1);
insert into posts_authors values (1, 1, 1);

create table pragma_foreign_key_list (
  id, seq, "table", "from", "to", on_update, on_delete, "match"
);
insert into pragma_foreign_key_list values
  (0, 0, 'posts', 'post_id', 'id', '', '', ''),
  (1, 0, 'authors', 'author_id', 'id', '', '', '');
create table pragma_index_list (seq, name, "unique", origin, partial);
insert into pragma_index_list values (0, 'fake_idx', 1, 'c', 0);
create view pragma_table_info as
  select 0 as cid, 'title' as name, 'INTEGER' as type, 0 as "notnull",
    null as dflt_value, 1 as pk;
create view pragma_index_info as
  select 0 as seqno, 1 as cid, 'post_id' as name
  union all select 1, 2, 'author_id';
"""


def _headers(ds):
    token = "dstok_{}".format(
        ds.sign({"a": "root", "token": "dstok", "t": int(time.time())}, "token")
    )
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def ds(tmp_path):
    path = str(tmp_path / "shadow.db")
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.close()
    ds = Datasette([path])
    ds.root_enabled = True
    yield ds
    ds.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    (
        "/shadow/posts",
        "/shadow/posts?_col=title",
        "/shadow/posts/1",
        "/shadow/authors",
        "/shadow/authors/1",
        "/shadow/fake_junction",
        "/shadow/pragma_foreign_key_list",
        "/shadow/pragma_table_info",
        "/shadow",
    ),
)
async def test_pages_load(ds, path):
    response = await ds.client.get(path)
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_real_relationships_detected(ds):
    response = await ds.client.get("/shadow/posts.json?_extra=m2m")
    assert response.status_code == 200, response.text
    m2m = response.json()["m2m"]
    # posts_authors is a junction (its id is an integer primary key), but
    # fake_junction is only one according to the fake pragma relation
    assert sorted(m2m) == ["posts_authors", "posts_tags"]
    tags = m2m["posts_tags"]
    assert tags["unique_pair"] is True
    assert tags["junction_kind"] == "plain"
    assert sorted(item["label"] for item in tags["rows"]["1"]["items"]) == [
        "a",
        "b",
    ]
    # The fake pragma_index_list / pragma_index_info claim a unique index on
    # (post_id, author_id)
    assert m2m["posts_authors"]["unique_pair"] is False


@pytest.mark.asyncio
async def test_m2m_filter_uses_real_relationships(ds):
    response = await ds.client.get("/shadow/posts.json?_m2m.posts_tags=2")
    assert [row["id"] for row in response.json()["rows"]] == [1]
    response = await ds.client.get("/shadow/posts.json?_m2m.fake_junction=1")
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_column_is_indexed_ignores_fake_relations(ds):
    from datasette.m2m import _column_is_indexed, column_is_unique

    db = ds.get_database("shadow")
    assert not await _column_is_indexed(db, "posts_authors", "post_id")
    assert not await column_is_unique(db, "posts_authors", "post_id")
    assert await _column_is_indexed(db, "posts_tags", "post_id")


@pytest.mark.asyncio
async def test_single_primary_key_ignores_fake_table_info(ds):
    from datasette.m2m_schema import single_primary_key

    db = ds.get_database("shadow")
    # The type as it was declared, which SQLite before 3.37 reports in the
    # case it was written in
    column, declared_type = await db.execute_fn(
        lambda conn: single_primary_key(conn, "posts")
    )
    assert (column, declared_type.upper()) == ("id", "INTEGER")


@pytest.mark.asyncio
async def test_create_relationship_with_shadowing_relations(ds):
    response = await ds.client.post(
        "/shadow/posts/-/alter",
        json={
            "operations": [
                {
                    "op": "add_m2m",
                    "args": {"other_table": "authors", "name": "posts_writers"},
                }
            ]
        },
        headers=_headers(ds),
    )
    assert response.status_code == 200, response.text
    response = await ds.client.get("/shadow/posts.json?_extra=m2m")
    assert "posts_writers" in response.json()["m2m"]
