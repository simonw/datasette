"""
Tests for creating and removing many-to-many relationships:
``/<db>/<table>/-/m2m``, ``/-/m2m/-/create``, ``/-/m2m/-/drop`` and the
``m2m`` key of the create table API.
"""

import json
import time

import pytest
import pytest_asyncio

from datasette.app import Datasette
from datasette.utils.sqlite import sqlite_version, supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(),
    reason="Many-to-many relationships, and Datasette's permission checks, need SQLite's JSON functions",
)

SCHEMA = """
create table movies (id integer primary key, title text);
create table tags (id integer primary key, tag text);
create table genres (slug text primary key, name text);
create table people (id integer primary key, name text);
create table pairs (a integer, b integer, primary key (a, b));
create table loose (x text);
create table reviews (
    id integer primary key,
    movie_id integer references movies(id),
    person_id integer references people(id),
    stars integer
);
create index reviews_movie_id on reviews(movie_id);
create table movie_people (
    movie_id integer not null references movies(id),
    person_id integer not null references people(id),
    role text,
    primary key (movie_id, person_id)
);
create view movies_view as select * from movies;
insert into movies values (1, 'Alien'), (2, 'Brazil');
insert into tags values (1, 'space'), (2, 'dystopia');
insert into genres values ('scifi', 'Science fiction');
insert into people values (1, 'Ann');
insert into movie_people values (1, 1, 'Lead'), (2, 1, null);
insert into reviews values (1, 1, 1, 5);
"""

# SQLite before 3.26.0 refuses to rename a table while a view refers to a
# table that does not exist, which is what rebuilding a table to change a
# column does when a view refers to it, as movies_view does here: "error in
# view movies_view: no such table: main.movies". That is a limitation of the
# alter table API on those versions, with or without relationships.
needs_rebuild_with_view = pytest.mark.skipif(
    sqlite_version() < (3, 26, 0),
    reason=(
        "Before SQLite 3.26.0 a table cannot be rebuilt to change its columns "
        "while a view refers to it"
    ),
)
# Before 3.26.0 renaming a table only updates the foreign keys in other
# tables that reference it if PRAGMA foreign_keys is on, see
# test_alter_table_rename_table_updates_foreign_keys
needs_rename_updating_foreign_keys = pytest.mark.skipif(
    sqlite_version() < (3, 26, 0),
    reason="Before SQLite 3.26.0 a rename only updates foreign keys if PRAGMA foreign_keys is on",
)


@pytest_asyncio.fixture
async def ds():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "tables": {
                        # An explicit list hides new relationships
                        "people": {"m2m": ["movie_people"]},
                    }
                }
            }
        },
    )
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_schema", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


def _token(ds, permissions=None, actor_id="root"):
    to_sign = {"a": actor_id, "token": "dstok", "t": int(time.time())}
    if permissions is not None:
        to_sign["_r"] = {"a": permissions}
    return "dstok_{}".format(ds.sign(to_sign, namespace="token"))


async def _post(ds, path, body, token=None):
    token = token or _token(ds)
    return await ds.client.post(
        path,
        json=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )


async def _get(ds, path, token=None):
    token = token or _token(ds)
    return await ds.client.get(path, headers={"Authorization": f"Bearer {token}"})


async def _schema(ds, name):
    return (
        await ds.get_database("data").execute(
            "select sql from sqlite_master where name = ?", [name]
        )
    ).single_value()


async def _names(ds):
    return {
        row[0]
        for row in (
            await ds.get_database("data").execute("select name from sqlite_master")
        ).rows
    }


async def test_create_relationship(ds):
    response = await _post(ds, "/data/movies/-/m2m/-/create", {"other_table": "tags"})
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["junction"] == "movies_tags"
    assert data["created_tables"] == ["movies_tags"]
    assert data["m2m_config"] is None
    assert list(data["m2m"]) == ["movies_tags"]
    info = data["m2m"]["movies_tags"]
    assert info == {
        "name": "movies_tags",
        "label": "tags",
        "junction": "movies_tags",
        "table": "tags",
        "column": "tags_id",
        "other_column": "id",
        "near_column": "movies_id",
        "label_column": "tag",
        "can_add": True,
        "can_remove": True,
        "can_update": True,
        "can_create": True,
        "create_label_column": "tag",
        "extra_columns": [],
        "unique_pair": True,
        "junction_kind": "plain",
        "pill_columns": [],
        "pill_columns_more": 0,
        "pill_columns_error": None,
        "other_column_is_pk": True,
        "autocomplete_url": "/data/tags/-/autocomplete",
        "junction_url": "/data/movies_tags",
        "displayed": True,
    }
    assert await _schema(ds, "movies_tags") == (
        "CREATE TABLE movies_tags (\n"
        "   movies_id INTEGER NOT NULL REFERENCES movies(id),\n"
        "   tags_id INTEGER NOT NULL REFERENCES tags(id),\n"
        "   PRIMARY KEY (movies_id, tags_id)\n"
        ")"
    )
    assert data["schema"] == await _schema(ds, "movies_tags")
    # The index for the reverse lookup
    assert await _schema(ds, "idx_movies_tags_tags_id") == (
        "CREATE INDEX idx_movies_tags_tags_id ON movies_tags (tags_id)"
    )


async def test_new_relationship_shows_up_immediately(ds):
    # Prime the schema caches first
    before = await _get(ds, "/data/movies.json?_extra=m2m")
    assert "movies_tags" not in before.json()["m2m"]
    await _post(ds, "/data/movies/-/m2m/-/create", {"other_table": "tags"})
    after = await _get(ds, "/data/movies.json?_extra=m2m")
    assert "movies_tags" in after.json()["m2m"]
    html = (await _get(ds, "/data/movies")).text
    assert 'data-m2m="movies_tags"' in html
    # And from the other side
    tags = await _get(ds, "/data/tags.json?_extra=m2m")
    assert "movies_tags" in tags.json()["m2m"]
    # Links can be added straight away
    response = await _post(ds, "/data/movies/1/-/m2m/movies_tags", {"add": [1, 2]})
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 2


async def test_create_relationship_with_name(ds):
    response = await _post(
        ds,
        "/data/movies/-/m2m/-/create",
        {"other_table": "tags", "name": "movie_tag_links"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["junction"] == "movie_tag_links"
    assert "idx_movie_tag_links_tags_id" in await _names(ds)


async def test_create_relationship_name_collision(ds):
    first = await _post(ds, "/data/movies/-/m2m/-/create", {"other_table": "tags"})
    assert first.json()["junction"] == "movies_tags"
    # The default picks a free variant
    second = await _post(ds, "/data/movies/-/m2m/-/create", {"other_table": "tags"})
    assert second.status_code == 201
    assert second.json()["junction"] == "movies_tags_2"
    # A name that is taken is an error, whatever its case
    for name in ("movies_tags", "MOVIES_TAGS", "movies_view", "reviews_movie_id"):
        response = await _post(
            ds,
            "/data/movies/-/m2m/-/create",
            {"other_table": "tags", "name": name},
        )
        assert response.status_code == 400
        error = response.json()["errors"][0]
        assert error.startswith(f"Cannot create junction table {name}: a ")
        assert error.endswith("already exists")
    response = await _post(
        ds,
        "/data/movies/-/m2m/-/create",
        {"other_table": "tags", "name": "movies_view"},
    )
    assert response.json()["errors"] == [
        (
            "Cannot create junction table movies_view: a view named movies_view "
            "already exists"
        )
    ]


async def test_create_relationship_text_primary_key(ds):
    response = await _post(ds, "/data/movies/-/m2m/-/create", {"other_table": "genres"})
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["junction"] == "genres_movies"
    assert "genres_id TEXT NOT NULL REFERENCES genres(slug)" in data["schema"]
    assert data["m2m"]["genres_movies"]["other_column"] == "slug"
    response = await _post(ds, "/data/movies/1/-/m2m/genres_movies", {"add": ["scifi"]})
    assert response.status_code == 200, response.text
    assert [item["value"] for item in response.json()["items"]] == ["scifi"]


async def test_create_relationship_self_referential(ds):
    response = await _post(ds, "/data/movies/-/m2m/-/create", {"other_table": "movies"})
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["junction"] == "movies_movies"
    assert await _schema(ds, "movies_movies") == (
        "CREATE TABLE movies_movies (\n"
        "   movies_id INTEGER NOT NULL REFERENCES movies(id),\n"
        "   related_movies_id INTEGER NOT NULL REFERENCES movies(id),\n"
        "   PRIMARY KEY (movies_id, related_movies_id)\n"
        ")"
    )
    assert list(data["m2m"]) == [
        "movies_movies.related_movies_id",
        "movies_movies.movies_id",
    ]
    assert data["m2m"]["movies_movies.related_movies_id"]["label"] == (
        "movies (related_movies_id)"
    )


async def test_create_relationship_new_table(ds):
    response = await _post(
        ds,
        "/data/movies/-/m2m/-/create",
        {"new_table": {"table": "awards", "label_column": "award"}},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["created_tables"] == ["awards", "awards_movies"]
    assert await _schema(ds, "awards") == (
        "CREATE TABLE awards (\n   [id] INTEGER PRIMARY KEY,\n   award TEXT\n)"
    )
    assert data["m2m"]["awards_movies"]["label_column"] == "award"
    # The label column defaults to name
    response = await _post(
        ds, "/data/movies/-/m2m/-/create", {"new_table": {"table": "studios"}}
    )
    assert response.status_code == 201, response.text
    assert response.json()["m2m"]["movies_studios"]["label_column"] == "name"


@pytest.mark.parametrize(
    "body,status,error",
    (
        (
            {"new_table": {"table": "tags"}},
            400,
            (
                "Cannot create table tags: a table named tags already exists. Use "
                "other_table to link to an existing table"
            ),
        ),
        (
            {"new_table": {"table": "awards", "label_column": "id"}},
            400,
            (
                "new_table.label_column cannot be id, which is the new table's "
                "primary key"
            ),
        ),
        (
            {"new_table": {"table": "awards", "nope": 1}},
            400,
            "Invalid keys in new_table: nope",
        ),
        (
            {"new_table": {"table": "awards"}, "name": "awards"},
            400,
            (
                "Cannot create junction table awards: a table named awards already "
                "exists"
            ),
        ),
        (
            {"other_table": "tags", "new_table": {"table": "x"}},
            400,
            "Provide exactly one of other_table or new_table",
        ),
        ({}, 400, "Provide exactly one of other_table or new_table"),
        ({"other_table": "tags", "extra": 1}, 400, "Invalid keys: extra"),
        ({"other_table": "nope"}, 404, "Table not found: nope"),
        (
            {"other_table": "pairs"},
            400,
            (
                "Cannot create a many-to-many relationship with pairs: it has a "
                "compound primary key (a, b). Junction tables need a table with a "
                "single-column primary key"
            ),
        ),
        (
            {"other_table": "loose"},
            400,
            (
                "Cannot create a many-to-many relationship with loose: it has no "
                "primary key. Junction tables need a table with a single-column "
                "primary key"
            ),
        ),
        (
            {"other_table": "movies_view"},
            400,
            (
                "Cannot create a many-to-many relationship with movies_view: it is a "
                "view"
            ),
        ),
        # The shape of the body
        ([], 400, "JSON must be an object"),
        ("tags", 400, "JSON must be an object"),
        ({"other_table": "tags", "name": 5}, 400, "name must be a valid table name"),
        (
            {"other_table": "tags", "name": "sqlite_links"},
            400,
            "name must be a valid table name",
        ),
        (
            {"other_table": "tags", "name": "a\nb"},
            400,
            "name must be a valid table name",
        ),
        ({"other_table": 5}, 400, "other_table must be a table name"),
        ({"other_table": ""}, 400, "other_table must be a table name"),
        (
            {"new_table": "awards"},
            400,
            'new_table must be an object like {"table": "tags", "label_column": "name"}',
        ),
        (
            {"new_table": ["awards"]},
            400,
            'new_table must be an object like {"table": "tags", "label_column": "name"}',
        ),
        ({"new_table": {}}, 400, "new_table.table must be a valid table name"),
        (
            {"new_table": {"table": 5}},
            400,
            "new_table.table must be a valid table name",
        ),
        (
            {"new_table": {"table": "sqlite_awards"}},
            400,
            "new_table.table must be a valid table name",
        ),
        (
            {"new_table": {"table": "awards", "label_column": 5}},
            400,
            "new_table.label_column must be a column name",
        ),
        (
            {"new_table": {"table": "awards", "label_column": "  "}},
            400,
            "new_table.label_column must be a column name",
        ),
        (
            {"new_table": {"table": "awards", "label_column": "a\nb"}},
            400,
            "new_table.label_column must be a column name",
        ),
    ),
)
async def test_create_relationship_errors(ds, body, status, error):
    before = await _names(ds)
    response = await _post(ds, "/data/movies/-/m2m/-/create", body)
    assert response.status_code == status, response.text
    assert response.json()["errors"] == [error]
    assert await _names(ds) == before


@pytest.mark.parametrize(
    "path,status,error",
    (
        (
            "/data/pairs/-/m2m/-/create",
            400,
            (
                "Cannot create a many-to-many relationship with pairs: it has a "
                "compound primary key (a, b). Junction tables need a table with a "
                "single-column primary key"
            ),
        ),
        (
            "/data/loose/-/m2m/-/create",
            400,
            (
                "Cannot create a many-to-many relationship with loose: it has no "
                "primary key. Junction tables need a table with a single-column "
                "primary key"
            ),
        ),
        (
            "/data/movies_view/-/m2m/-/create",
            400,
            "Views cannot have many-to-many relationships",
        ),
        ("/data/nope/-/m2m/-/create", 404, "Table not found"),
    ),
)
async def test_create_relationship_table_errors(ds, path, status, error):
    response = await _post(ds, path, {"other_table": "tags"})
    assert response.status_code == status, response.text
    assert response.json()["errors"] == [error]


async def test_create_relationship_permissions(ds):
    path = "/data/movies/-/m2m/-/create"
    # Anonymous
    response = await ds.client.post(
        path,
        json={"other_table": "tags"},
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 403
    # Can view tables but not create them
    response = await _post(
        ds, path, {"other_table": "tags"}, token=_token(ds, permissions=["vt"])
    )
    assert response.status_code == 403
    assert response.json()["errors"] == ["Permission denied: need create-table"]
    # The new table variant needs the same
    response = await _post(
        ds,
        path,
        {"new_table": {"table": "awards"}},
        token=_token(ds, permissions=["vt"]),
    )
    assert response.status_code == 403
    assert "awards" not in await _names(ds)
    # create-table is enough
    response = await _post(
        ds, path, {"other_table": "tags"}, token=_token(ds, permissions=["vt", "ct"])
    )
    assert response.status_code == 201, response.text


async def test_create_relationship_other_table_not_visible():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "permissions": {"create-table": {"id": ["alice", "root"]}},
                    "tables": {"tags": {"allow": {"id": "root"}}},
                }
            }
        },
    )
    db = ds.add_memory_database("test_m2m_schema_hidden", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    cookies = {"ds_actor": ds.client.actor_cookie({"id": "alice"})}
    response = await ds.client.post(
        "/data/movies/-/m2m/-/create",
        json={"other_table": "tags"},
        cookies=cookies,
    )
    # A table the actor cannot see looks like one that does not exist
    assert response.status_code == 404
    assert response.json()["errors"] == ["Table not found: tags"]
    response = await ds.client.post(
        "/data/movies/-/m2m/-/create",
        json={"other_table": "genres"},
        cookies=cookies,
    )
    assert response.status_code == 201, response.text


async def test_create_relationship_events(ds):
    events = []

    async def track_event(event):
        events.append(event)

    ds.track_event = track_event
    await _post(ds, "/data/movies/-/m2m/-/create", {"new_table": {"table": "awards"}})
    assert [(e.name, e.table) for e in events] == [
        ("create-table", "awards"),
        ("create-table", "awards_movies"),
    ]
    assert events[1].schema == await _schema(ds, "awards_movies")


async def test_create_relationship_explicit_m2m_config(ds):
    response = await _post(ds, "/data/people/-/m2m/-/create", {"other_table": "tags"})
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["m2m_config"] == "list"
    assert data["m2m"]["people_tags"]["displayed"] is False
    # Not shown on the people pages, but listed
    m2m = (await _get(ds, "/data/people.json?_extra=m2m")).json()["m2m"]
    assert list(m2m) == ["movie_people"]
    listing = (await _get(ds, "/data/people/-/m2m")).json()
    assert listing["m2m_config"] == "list"
    assert [(j["junction"], j["displayed"]) for j in listing["junctions"]] == [
        ("movie_people", True),
        ("people_tags", False),
    ]
    # tags has no configuration, so it is shown there
    m2m = (await _get(ds, "/data/tags.json?_extra=m2m")).json()["m2m"]
    assert list(m2m) == ["people_tags"]


async def test_list_relationships(ds):
    response = await _get(ds, "/data/movies/-/m2m")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["can_create"] is True
    assert data["create_path"] == "/data/movies/-/m2m/-/create"
    assert data["drop_path"] == "/data/movies/-/m2m/-/drop"
    assert "movies" in data["names_in_use"]
    junctions = {j["junction"]: j for j in data["junctions"]}
    assert list(junctions) == ["movie_people", "reviews"]
    movie_people = junctions["movie_people"]
    assert movie_people["links"] == 2
    assert movie_people["other_table"] == "people"
    assert movie_people["extra_columns"] == ["role"]
    assert movie_people["junction_kind"] == "extra_columns"
    assert movie_people["can_remove"] is True
    assert [r["name"] for r in movie_people["relationships"]] == ["movie_people"]
    reviews = junctions["reviews"]
    assert reviews["junction_kind"] == "repeatable"
    assert reviews["can_remove"] is False
    # Without create-table
    data = (await _get(ds, "/data/movies/-/m2m", _token(ds, ["vt", "dt"]))).json()
    assert data["can_create"] is False
    assert "names_in_use" not in data
    assert {j["junction"]: j["can_remove"] for j in data["junctions"]} == {
        "movie_people": True,
        "reviews": False,
    }
    data = (await _get(ds, "/data/movies/-/m2m", _token(ds, ["vt"]))).json()
    assert {j["junction"]: j["can_remove"] for j in data["junctions"]} == {
        "movie_people": False,
        "reviews": False,
    }


async def test_remove_relationship(ds):
    path = "/data/movies/-/m2m/-/drop"
    # Without confirm: what would be deleted
    response = await _post(ds, path, {"junction": "movie_people"})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "database": "data",
        "table": "movies",
        "junction": "movie_people",
        "row_count": 2,
        "extra_columns": ["role"],
        "relationships": ["movie_people"],
        "message": 'Pass "confirm": true to confirm',
    }
    assert "movie_people" in await _names(ds)
    events = []

    async def track_event(event):
        events.append(event)

    ds.track_event = track_event
    response = await _post(ds, path, {"junction": "movie_people", "confirm": True})
    assert response.status_code == 200, response.text
    assert response.json()["row_count"] == 2
    assert "movie_people" not in await _names(ds)
    assert [(e.name, e.table) for e in events] == [("drop-table", "movie_people")]
    m2m = (await _get(ds, "/data/movies.json?_extra=m2m")).json()["m2m"]
    assert "movie_people" not in m2m


@pytest.mark.parametrize("confirm", ("false", "true", "yes", 1, 0, None, []))
async def test_remove_relationship_confirm_must_be_boolean(ds, confirm):
    response = await _post(
        ds,
        "/data/movies/-/m2m/-/drop",
        {"junction": "movie_people", "confirm": confirm},
    )
    assert response.status_code == 400, response.text
    assert response.json()["errors"] == ["confirm must be true or false"]
    assert "movie_people" in await _names(ds)


@pytest.mark.parametrize(
    "body",
    ({"junction": "movie_people", "confirm": False}, {"junction": "movie_people"}),
)
async def test_remove_relationship_confirm_false_or_missing_previews(ds, body):
    response = await _post(ds, "/data/movies/-/m2m/-/drop", body)
    assert response.status_code == 200, response.text
    assert response.json()["message"] == 'Pass "confirm": true to confirm'
    assert response.json()["row_count"] == 2
    assert "movie_people" in await _names(ds)


async def test_remove_new_relationship_and_its_index(ds):
    await _post(ds, "/data/movies/-/m2m/-/create", {"other_table": "movies"})
    response = await _post(
        ds,
        "/data/movies/-/m2m/-/drop",
        {"junction": "movies_movies", "confirm": True},
    )
    assert response.status_code == 200, response.text
    assert response.json()["relationships"] == [
        "movies_movies.movies_id",
        "movies_movies.related_movies_id",
    ]
    names = await _names(ds)
    assert "movies_movies" not in names
    assert "idx_movies_movies_related_movies_id" not in names


@pytest.mark.parametrize(
    "body,status,error",
    (
        (
            {"junction": "reviews", "confirm": True},
            400,
            (
                "Cannot remove reviews: it is a repeatable junction table. "
                "Drop the reviews table instead"
            ),
        ),
        (
            {"junction": "tags", "confirm": True},
            400,
            "tags is not a many-to-many junction table for movies",
        ),
        (
            {"junction": "nope", "confirm": True},
            400,
            "nope is not a many-to-many junction table for movies",
        ),
        ({}, 400, "junction is required"),
        ({"junction": "movie_people", "x": 1}, 400, "Invalid keys: x"),
    ),
)
async def test_remove_relationship_errors(ds, body, status, error):
    before = await _names(ds)
    response = await _post(ds, "/data/movies/-/m2m/-/drop", body)
    assert response.status_code == status, response.text
    assert response.json()["errors"] == [error]
    assert await _names(ds) == before


async def test_remove_relationship_permissions(ds):
    path = "/data/movies/-/m2m/-/drop"
    body = {"junction": "movie_people", "confirm": True}
    response = await ds.client.post(
        path, json=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 403
    response = await _post(ds, path, body, token=_token(ds, ["vt", "ct", "dr"]))
    assert response.status_code == 403
    assert response.json()["errors"] == [
        "Permission denied: need drop-table on movie_people"
    ]
    assert "movie_people" in await _names(ds)
    response = await _post(ds, path, body, token=_token(ds, ["vt", "dt"]))
    assert response.status_code == 200, response.text
    assert "movie_people" not in await _names(ds)


async def test_immutable_database():
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_schema_immutable", name="data")
    await db.execute_write_script(SCHEMA)
    db.is_mutable = False
    await ds.invoke_startup()
    response = await _post(ds, "/data/movies/-/m2m/-/create", {"other_table": "tags"})
    assert response.status_code == 403
    assert response.json()["errors"] == ["Database is immutable"]
    response = await _post(
        ds, "/data/movies/-/m2m/-/drop", {"junction": "movie_people", "confirm": True}
    )
    assert response.status_code == 403
    data = (await _get(ds, "/data/movies/-/m2m")).json()
    assert data["can_create"] is False
    assert data["junctions"][0]["can_remove"] is False


async def test_list_relationships_count_capped_and_timed_out(ds, monkeypatch):
    import datasette.database
    import datasette.views.m2m_schema
    from datasette.database import QueryInterrupted

    def links(data):
        return {
            j["junction"]: (j["links"], j["links_capped"], j["links_timed_out"])
            for j in data["junctions"]
        }

    # movie_people has 2 rows, reviews has 1
    monkeypatch.setattr(datasette.views.m2m_schema, "M2M_COUNT_CAP", 1)
    data = (await _get(ds, "/data/movies/-/m2m")).json()
    assert links(data) == {
        "movie_people": (1, True, False),
        "reviews": (1, False, False),
    }

    original_execute = datasette.database.Database.execute

    async def interrupted(self, sql, *args, **kwargs):
        if sql.startswith("select count(*) from (select 1 from movie_people "):
            raise QueryInterrupted(None, sql, {})
        return await original_execute(self, sql, *args, **kwargs)

    monkeypatch.setattr(datasette.database.Database, "execute", interrupted)
    response = await _get(ds, "/data/movies/-/m2m")
    assert response.status_code == 200, response.text
    assert links(response.json()) == {
        "movie_people": (None, False, True),
        "reviews": (1, False, False),
    }


def _invalid_json_error(body):
    try:
        json.loads(body)
    except json.JSONDecodeError as e:
        return f"Invalid JSON: {e}"
    raise AssertionError("expected invalid JSON")


@pytest.mark.parametrize(
    "path",
    (
        # The link API
        "/data/movies/1/-/m2m/movie_people",
        # Creating and removing relationships
        "/data/movies/-/m2m/-/create",
        "/data/movies/-/m2m/-/drop",
        # The row update API, which takes an m2m key
        "/data/movies/1/-/update",
        # The alter table API, which takes add_m2m and drop_m2m operations
        "/data/movies/-/alter",
    ),
)
async def test_invalid_json_body(ds, path):
    body = "{not json"
    before = await _names(ds)
    response = await ds.client.post(
        path,
        content=body.encode("utf-8"),
        headers={
            "Authorization": f"Bearer {_token(ds)}",
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 400, response.text
    assert response.json()["errors"] == [_invalid_json_error(body)]
    assert await _names(ds) == before


async def test_create_table_with_m2m(ds):
    response = await _post(
        ds,
        "/data/-/create",
        {
            "table": "books",
            "columns": [
                {"name": "id", "type": "integer"},
                {"name": "title", "type": "text"},
            ],
            "pk": "id",
            "m2m": [
                {"other_table": "tags"},
                {"other_table": "genres", "name": "book_genres"},
                {"new_table": {"table": "authors"}},
                {"other_table": "books"},
            ],
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["created_tables"] == [
        "books",
        "books_tags",
        "book_genres",
        "authors",
        "authors_books",
        "books_books",
    ]
    assert list(data["m2m"]) == [
        "books_tags",
        "book_genres",
        "authors_books",
        "books_books.related_books_id",
        "books_books.books_id",
    ]
    assert data["m2m"]["book_genres"]["column"] == "genres_id"
    m2m = (await _get(ds, "/data/books.json?_extra=m2m")).json()["m2m"]
    assert sorted(m2m) == sorted(data["m2m"])


async def test_create_table_with_m2m_text_primary_key(ds):
    response = await _post(
        ds,
        "/data/-/create",
        {
            "table": "codes",
            "columns": [{"name": "code", "type": "text"}],
            "pk": "code",
            "m2m": [{"other_table": "tags"}],
        },
    )
    assert response.status_code == 201, response.text
    assert "codes_id TEXT NOT NULL REFERENCES codes(code)" in await _schema(
        ds, "codes_tags"
    )


@pytest.mark.parametrize(
    "body,status,error",
    (
        (
            {"m2m": [{"other_table": "tags"}, {"other_table": "nope"}]},
            404,
            "m2m.1: Table not found: nope",
        ),
        (
            {"m2m": [{"other_table": "tags"}, {"other_table": "pairs"}]},
            400,
            (
                "m2m.1: Cannot create a many-to-many relationship with pairs: it has "
                "a compound primary key (a, b). Junction tables need a table with a "
                "single-column primary key"
            ),
        ),
        (
            {"m2m": [{"other_table": "tags", "name": "tags"}]},
            400,
            (
                "m2m.0: Cannot create junction table tags: a table named tags "
                "already exists"
            ),
        ),
        ({"m2m": {"other_table": "tags"}}, 400, "m2m must be a list"),
        (
            {"m2m": [{"other_table": "tags"}] * 21},
            400,
            "m2m can create at most 20 relationships",
        ),
        (
            {"pk": None, "m2m": [{"other_table": "tags"}]},
            400,
            (
                "m2m.0: Cannot create a many-to-many relationship with books: it has "
                "no primary key. Junction tables need a table with a single-column "
                "primary key"
            ),
        ),
    ),
)
async def test_create_table_with_m2m_errors(ds, body, status, error):
    before = await _names(ds)
    payload = {
        "table": "books",
        "columns": [{"name": "id", "type": "integer"}, {"name": "title"}],
        "pk": "id",
    }
    payload.update(body)
    if payload["pk"] is None:
        del payload["pk"]
    response = await _post(ds, "/data/-/create", payload)
    assert response.status_code == status, response.text
    assert response.json()["errors"] == [error]
    # Nothing was created, not even the table
    assert await _names(ds) == before


async def test_create_table_with_m2m_existing_table(ds):
    response = await _post(
        ds,
        "/data/-/create",
        {"table": "tags", "rows": [{"id": 3}], "m2m": [{"other_table": "movies"}]},
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "m2m can only be used when creating a new table"
    ]


async def test_create_table_with_m2m_permissions(ds):
    response = await _post(
        ds,
        "/data/-/create",
        {
            "table": "books",
            "columns": [{"name": "id", "type": "integer"}],
            "pk": "id",
            "m2m": [{"other_table": "tags"}],
        },
        token=_token(ds, ["ct"]),
    )
    # Can create tables, but cannot see tags
    assert response.status_code == 404
    assert response.json()["errors"] == ["m2m.0: Table not found: tags"]
    assert "books" not in await _names(ds)


# The alter table API's add_m2m and drop_m2m operations


async def _alter(ds, table, operations, token=None):
    return await _post(ds, f"/data/{table}/-/alter", {"operations": operations}, token)


async def test_alter_add_m2m(ds):
    response = await _alter(
        ds, "movies", [{"op": "add_m2m", "args": {"other_table": "tags"}}]
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["altered"] is False
    assert data["created_tables"] == ["movies_tags"]
    assert data["dropped_tables"] == []
    assert data["m2m_config"] is None
    assert data["m2m"]["movies_tags"]["displayed"] is True
    assert data["m2m_dropped"] == []
    assert (
        "movies_tags" in (await _get(ds, "/data/movies.json?_extra=m2m")).json()["m2m"]
    )
    assert "idx_movies_tags_tags_id" in await _names(ds)


async def test_alter_drop_m2m(ds):
    events = []

    async def track_event(event):
        events.append(event)

    ds.track_event = track_event
    response = await _alter(
        ds, "movies", [{"op": "drop_m2m", "args": {"junction": "movie_people"}}]
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["dropped_tables"] == ["movie_people"]
    assert data["m2m_dropped"] == [
        {"junction": "movie_people", "row_count": 2, "relationships": ["movie_people"]}
    ]
    assert "movie_people" not in await _names(ds)
    assert [(e.name, e.table) for e in events] == [("drop-table", "movie_people")]


@needs_rebuild_with_view
async def test_alter_add_m2m_with_column_change(ds):
    events = []

    async def track_event(event):
        events.append(event)

    ds.track_event = track_event
    response = await _alter(
        ds,
        "movies",
        [
            {"op": "add_column", "args": {"name": "year", "type": "integer"}},
            {"op": "alter_column", "args": {"name": "title", "default": "Untitled"}},
            {"op": "add_m2m", "args": {"other_table": "genres"}},
            {"op": "drop_m2m", "args": {"junction": "movie_people"}},
        ],
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["altered"] is True
    assert '"year" INTEGER' in data["schema"]
    assert data["created_tables"] == ["genres_movies"]
    assert data["dropped_tables"] == ["movie_people"]
    schema = await _schema(ds, "genres_movies")
    assert "movies_id INTEGER NOT NULL REFERENCES movies(id)" in schema
    assert "genres_id TEXT NOT NULL REFERENCES genres(slug)" in schema
    assert [(e.name, e.table) for e in events] == [
        ("drop-table", "movie_people"),
        ("alter-table", "movies"),
        ("create-table", "genres_movies"),
    ]


async def test_alter_add_m2m_new_table(ds):
    response = await _alter(
        ds,
        "movies",
        [
            {
                "op": "add_m2m",
                "args": {
                    "new_table": {"table": "awards", "label_column": "award"},
                    "name": "movie_awards",
                },
            }
        ],
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["created_tables"] == ["awards", "movie_awards"]
    assert list(data["m2m"]) == ["movie_awards"]
    assert "award TEXT" in await _schema(ds, "awards")


@needs_rebuild_with_view
async def test_alter_add_m2m_failure_rolls_back_everything(ds):
    before = await _schema(ds, "movies")
    names_before = await _names(ds)
    response = await _alter(
        ds,
        "movies",
        [
            {"op": "add_column", "args": {"name": "year", "type": "integer"}},
            {"op": "set_primary_key", "args": {"columns": ["id"]}},
            {"op": "drop_m2m", "args": {"junction": "movie_people"}},
            {"op": "add_m2m", "args": {"new_table": {"table": "awards"}}},
            # Taken by the junction table created just before it
            {"op": "add_m2m", "args": {"other_table": "tags", "name": "awards_movies"}},
        ],
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        (
            "operations.4: Cannot create junction table awards_movies: a "
            "table named awards_movies already exists"
        )
    ]
    assert await _schema(ds, "movies") == before
    assert await _names(ds) == names_before


async def test_alter_add_m2m_errors_before_writing(ds):
    before = await _schema(ds, "movies")
    response = await _alter(
        ds,
        "movies",
        [
            {"op": "add_column", "args": {"name": "year", "type": "integer"}},
            {"op": "add_m2m", "args": {"other_table": "nope"}},
        ],
    )
    assert response.status_code == 404
    assert response.json()["errors"] == ["operations.1: Table not found: nope"]
    response = await _alter(
        ds, "movies", [{"op": "add_m2m", "args": {"other_table": "pairs"}}]
    )
    assert response.status_code == 400
    assert "compound primary key" in response.json()["errors"][0]
    response = await _alter(ds, "movies", [{"op": "add_m2m", "args": {"bad": 1}}])
    assert response.status_code == 400
    assert response.json()["errors"] == ["operations.0: Invalid keys: bad"]
    # Only junction tables of this table whose links can be edited can be
    # dropped
    for junction, error in (
        ("reviews", "Cannot remove reviews: it is a repeatable junction table"),
        ("tags", "tags is not a many-to-many junction table for movies"),
    ):
        response = await _alter(
            ds, "movies", [{"op": "drop_m2m", "args": {"junction": junction}}]
        )
        assert response.status_code == 400
        assert response.json()["errors"][0].startswith("operations.0: " + error)
    response = await _alter(
        ds,
        "movies",
        [
            {"op": "drop_m2m", "args": {"junction": "movie_people"}},
            {"op": "drop_m2m", "args": {"junction": "movie_people"}},
        ],
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "operations.1: movie_people is dropped more than once"
    ]
    assert await _schema(ds, "movies") == before
    assert "movie_people" in await _names(ds)


@pytest.mark.parametrize(
    "table,operations,error",
    (
        (
            "movies_view",
            [{"op": "add_m2m", "args": {"other_table": "tags"}}],
            "Views cannot have many-to-many relationships",
        ),
        (
            "movies_view",
            [{"op": "drop_m2m", "args": {"junction": "movie_people"}}],
            "Views cannot have many-to-many relationships",
        ),
        (
            "movies",
            [{"op": "add_m2m", "args": {"other_table": "tags"}}] * 21,
            "add_m2m can create at most 20 relationships in one request",
        ),
    ),
)
async def test_alter_m2m_operation_errors(ds, table, operations, error):
    before = await _names(ds)
    response = await _alter(ds, table, operations)
    assert response.status_code == 400, response.text
    assert response.json()["errors"] == [error]
    assert await _names(ds) == before


async def test_alter_rename_and_add_m2m(ds):
    response = await _alter(
        ds,
        "movies",
        [
            {"op": "add_m2m", "args": {"other_table": "tags"}},
            # The table itself, by its old name or its new one
            {"op": "add_m2m", "args": {"other_table": "movies"}},
            {"op": "add_m2m", "args": {"other_table": "films", "name": "sequels"}},
            {"op": "rename_table", "args": {"to": "films"}},
        ],
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["table"] == "films"
    assert data["created_tables"] == ["films_tags", "films_films", "sequels"]
    assert "REFERENCES films(id)" in await _schema(ds, "films_tags")
    assert "related_films_id" in await _schema(ds, "films_films")
    m2m = (await _get(ds, "/data/films.json?_extra=m2m")).json()["m2m"]
    assert "films_tags" in m2m


@needs_rename_updating_foreign_keys
async def test_alter_rename_and_add_m2m_keeps_existing_junction(ds):
    response = await _alter(
        ds,
        "movies",
        [
            {"op": "add_m2m", "args": {"other_table": "tags"}},
            {"op": "rename_table", "args": {"to": "films"}},
        ],
    )
    assert response.status_code == 200, response.text
    # The existing junction table follows the rename
    assert 'references "films"(id)' in await _schema(ds, "movie_people")
    m2m = (await _get(ds, "/data/films.json?_extra=m2m")).json()["m2m"]
    assert "films_tags" in m2m
    assert "movie_people" in m2m


async def test_alter_m2m_permissions(ds):
    add = [{"op": "add_m2m", "args": {"other_table": "tags"}}]
    drop = [{"op": "drop_m2m", "args": {"junction": "movie_people"}}]
    column = [{"op": "add_column", "args": {"name": "year", "type": "integer"}}]
    # Anonymous
    response = await ds.client.post(
        "/data/movies/-/alter",
        json={"operations": add},
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 403
    # Only relationship operations: alter-table is not needed, but the
    # standalone endpoints' permissions are
    response = await _alter(ds, "movies", add, token=_token(ds, ["vt"]))
    assert response.status_code == 403
    assert response.json()["errors"] == [
        "operations.0: Permission denied: need create-table"
    ]
    response = await _alter(ds, "movies", add, token=_token(ds, ["ct"]))
    assert response.status_code == 403
    assert response.json()["errors"] == ["Permission denied: need view-table"]
    response = await _alter(ds, "movies", drop, token=_token(ds, ["vt", "ct", "at"]))
    assert response.status_code == 403
    assert response.json()["errors"] == [
        "operations.0: Permission denied: need drop-table on movie_people"
    ]
    response = await _alter(ds, "movies", add, token=_token(ds, ["vt", "ct"]))
    assert response.status_code == 200, response.text
    response = await _alter(ds, "movies", drop, token=_token(ds, ["vt", "dt"]))
    assert response.status_code == 200, response.text
    # With column operations, alter-table is needed as well
    response = await _alter(
        ds,
        "movies",
        column + [{"op": "add_m2m", "args": {"other_table": "genres"}}],
        token=_token(ds, ["vt", "ct"]),
    )
    assert response.status_code == 403
    assert response.json()["errors"] == ["Permission denied: need alter-table"]
    response = await _alter(
        ds,
        "movies",
        column + [{"op": "add_m2m", "args": {"other_table": "genres"}}],
        token=_token(ds, ["at"]),
    )
    assert response.status_code == 403
    assert response.json()["errors"] == ["Permission denied: need view-table"]
    response = await _alter(
        ds,
        "movies",
        column + [{"op": "add_m2m", "args": {"other_table": "genres"}}],
        token=_token(ds, ["vt", "ct", "at"]),
    )
    assert response.status_code == 200, response.text
    assert "genres_movies" in await _names(ds)


async def test_alter_m2m_explicit_config(ds):
    response = await _alter(
        ds, "people", [{"op": "add_m2m", "args": {"other_table": "tags"}}]
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["m2m_config"] == "list"
    assert data["m2m"]["people_tags"]["displayed"] is False


async def test_alter_drop_m2m_flash_message(ds):
    response = await _alter(
        ds, "movies", [{"op": "drop_m2m", "args": {"junction": "movie_people"}}]
    )
    assert response.status_code == 200
    assert "ds_messages" in response.cookies


HIDDEN_SCHEMA = """
create table movies (id integer primary key, title text);
create table tags (id integer primary key, tag text);
create index tags_tag on tags(tag);
-- Tables alice cannot view, with an index and a trigger
create table salaries (id integer primary key, ssn text, amount integer);
create index idx_salaries_ssn on salaries(ssn);
create trigger salaries_audit after update on salaries begin select 1; end;
-- Takes the name a movies-tags junction table would get
create table movies_tags (id integer primary key);
"""


@pytest_asyncio.fixture
async def hidden_ds():
    hidden = {"allow": {"id": "root"}}
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "permissions": {"create-table": {"id": ["alice", "root"]}},
                    # With execute-sql the SQL editor's autocomplete lists
                    # every table, as anyone who can run SQL can read
                    # sqlite_master
                    "allow_sql": {"id": "root"},
                    "tables": {"salaries": hidden, "movies_tags": hidden},
                }
            }
        },
    )
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_schema_hidden", name="data")
    await db.execute_write_script(HIDDEN_SCHEMA)
    await ds.invoke_startup()
    return ds


HIDDEN_NAMES = ("salaries", "idx_salaries_ssn", "salaries_audit", "movies_tags")


async def test_names_in_use_only_lists_visible_names(hidden_ds):
    alice = _token(hidden_ds, actor_id="alice")
    data = (await _get(hidden_ds, "/data/movies/-/m2m", alice)).json()
    assert data["can_create"] is True
    assert data["names_in_use"] == ["movies", "tags", "tags_tag"]
    # The database page's create table data
    cookies = {"ds_actor": hidden_ds.client.actor_cookie({"id": "alice"})}
    html = (await hidden_ds.client.get("/data", cookies=cookies)).text
    assert '"namesInUse": ["movies", "tags", "tags_tag"]' in html
    for name in HIDDEN_NAMES:
        assert name not in html
    # root sees everything
    data = (await _get(hidden_ds, "/data/movies/-/m2m")).json()
    assert set(HIDDEN_NAMES) <= set(data["names_in_use"])


async def test_create_relationship_with_hidden_name(hidden_ds):
    alice = _token(hidden_ds, actor_id="alice")
    path = "/data/movies/-/m2m/-/create"
    # A name taken by a table alice cannot see is not available, without
    # saying what has it
    for name in ("movies_tags", "SALARIES", "idx_salaries_ssn", "salaries_audit"):
        response = await _post(
            hidden_ds, path, {"other_table": "tags", "name": name}, alice
        )
        assert response.status_code == 400
        assert response.json()["errors"] == [
            f"Cannot create junction table {name}: that name is not available"
        ]
    response = await _post(hidden_ds, path, {"new_table": {"table": "salaries"}}, alice)
    assert response.json()["errors"] == [
        "Cannot create table salaries: that name is not available"
    ]
    # A name alice can see says what has it
    response = await _post(
        hidden_ds, path, {"other_table": "tags", "name": "tags"}, alice
    )
    assert response.json()["errors"] == [
        "Cannot create junction table tags: a table named tags already exists"
    ]
    # Without a name the server picks one from the names alice can see. It
    # is taken by a table she cannot see, so it is not available: picking
    # movies_tags_2 would reveal that movies_tags exists
    response = await _post(hidden_ds, path, {"other_table": "tags"}, alice)
    assert response.status_code == 400, response.text
    assert response.json()["errors"] == [
        "Cannot create junction table movies_tags: that name is not available"
    ]
    # root can see it, so gets the next free name
    response = await _post(hidden_ds, path, {"other_table": "tags"})
    assert response.status_code == 201, response.text
    assert response.json()["junction"] == "movies_tags_2"


async def test_server_chosen_names_only_skip_visible_names(hidden_ds):
    alice = _token(hidden_ds, actor_id="alice")
    db = hidden_ds.get_database("data")
    tables = hidden_ds.config["databases"]["data"]["tables"]
    # alice can see movies_tags and movies_tags_2, but not movies_tags_3
    del tables["movies_tags"]
    await db.execute_write("create table movies_tags_2 (id integer primary key)")
    await db.execute_write("create table movies_tags_3 (id integer primary key)")
    tables["movies_tags_3"] = {"allow": {"id": "root"}}
    response = await _post(
        hidden_ds, "/data/movies/-/m2m/-/create", {"other_table": "tags"}, alice
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "Cannot create junction table movies_tags_3: that name is not available"
    ]
    assert "movies_tags_4" not in await db.table_names()
    # Once that is free, it is the name chosen
    await db.execute_write("drop table movies_tags_3")
    response = await _post(
        hidden_ds, "/data/movies/-/m2m/-/create", {"other_table": "tags"}, alice
    )
    assert response.status_code == 201, response.text
    assert response.json()["junction"] == "movies_tags_3"


async def test_create_table_and_alter_with_hidden_name(hidden_ds):
    alice = _token(hidden_ds, actor_id="alice")
    response = await _post(
        hidden_ds,
        "/data/-/create",
        {
            "table": "films",
            "columns": [{"name": "id", "type": "integer"}],
            "pk": "id",
            "m2m": [{"other_table": "tags", "name": "salaries"}],
        },
        alice,
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "m2m.0: Cannot create junction table salaries: that name is not available"
    ]
    # A table name alice cannot see
    response = await _post(
        hidden_ds,
        "/data/-/create",
        {
            "table": "salaries",
            "columns": [{"name": "id", "type": "integer"}],
            "pk": "id",
            "m2m": [{"other_table": "tags"}],
        },
        alice,
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "Cannot create table salaries: that name is not available"
    ]
    # The new table itself can be named
    response = await _post(
        hidden_ds,
        "/data/-/create",
        {
            "table": "films",
            "columns": [{"name": "id", "type": "integer"}],
            "pk": "id",
            "m2m": [{"other_table": "tags", "name": "films"}],
        },
        alice,
    )
    assert response.json()["errors"] == [
        "m2m.0: Cannot create junction table films: a table named films already exists"
    ]
    response = await _alter(
        hidden_ds,
        "movies",
        [{"op": "add_m2m", "args": {"other_table": "tags", "name": "salaries"}}],
        alice,
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "operations.0: Cannot create junction table salaries: that name is not available"
    ]
    # Without a name, the server's choice is taken by a hidden table
    response = await _alter(
        hidden_ds,
        "movies",
        [{"op": "add_m2m", "args": {"other_table": "tags"}}],
        alice,
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        (
            "operations.0: Cannot create junction table movies_tags: that name "
            "is not available"
        )
    ]
    await hidden_ds.get_database("data").execute_write(
        "create table films_tags (id integer primary key)"
    )
    hidden_ds.config["databases"]["data"]["tables"]["films_tags"] = {
        "allow": {"id": "root"}
    }
    response = await _post(
        hidden_ds,
        "/data/-/create",
        {
            "table": "films",
            "columns": [{"name": "id", "type": "integer"}],
            "pk": "id",
            "m2m": [{"other_table": "tags"}],
        },
        alice,
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "m2m.0: Cannot create junction table films_tags: that name is not available"
    ]
    assert "films" not in await hidden_ds.get_database("data").table_names()


def _restricted_token(ds, tables):
    # create-table on the database, view-table only on the listed tables
    to_sign = {
        "a": "root",
        "token": "dstok",
        "t": int(time.time()),
        "_r": {
            "d": {"data": ["ct"]},
            "r": {"data": {table: ["vt"] for table in tables}},
        },
    }
    return "dstok_{}".format(ds.sign(to_sign, namespace="token"))


async def test_create_relationship_actor_cannot_view_new_junction(ds):
    # The create table API lets an actor who can create tables but not view
    # them create one, and returns its name and schema. Creating a
    # relationship does the same: the junction table is created and the
    # response leaves out only what needs view-table on it.
    token = _restricted_token(ds, ["movies", "tags", "books"])
    response = await _post(
        ds,
        "/data/movies/-/m2m/-/create",
        {"other_table": "tags", "name": "movie_tag_links"},
        token,
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["junction"] == "movie_tag_links"
    assert data["created_tables"] == ["movie_tag_links"]
    assert data["m2m"] == {}
    assert "movie_tag_links" in await _names(ds)
    # They cannot view it
    response = await _get(ds, "/data/movie_tag_links.json", token)
    assert response.status_code == 403

    # The create table API with m2m
    response = await _post(
        ds,
        "/data/-/create",
        {
            "table": "books",
            "columns": [{"name": "id", "type": "integer"}],
            "pk": "id",
            "m2m": [{"other_table": "tags", "name": "book_tag_links"}],
        },
        token,
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["created_tables"] == ["books", "book_tag_links"]
    assert data["m2m"] == {}
    assert {"books", "book_tag_links"} <= await _names(ds)

    # The alter table API with add_m2m
    response = await _alter(
        ds,
        "movies",
        [{"op": "add_m2m", "args": {"other_table": "tags", "name": "mt_more"}}],
        token,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["created_tables"] == ["mt_more"]
    assert data["m2m"] == {}
    assert "mt_more" in await _names(ds)

    # Root, who can view them, gets the full response
    response = await _post(
        ds,
        "/data/movies/-/m2m/-/create",
        {"other_table": "genres", "name": "movie_genre_links"},
    )
    assert response.status_code == 201
    assert list(response.json()["m2m"]) == ["movie_genre_links"]


async def test_visible_schema_names_uses_one_bulk_permission_check(
    hidden_ds, monkeypatch
):
    from datasette.resources import TableResource
    from datasette.views.m2m_schema import visible_schema_names

    db = hidden_ds.get_database("data")
    for i in range(30):
        await db.execute_write(f"create table extra_{i} (id integer primary key)")
        await db.execute_write(f"create index extra_{i}_id on extra_{i}(id)")
    hidden_ds.config["databases"]["data"]["tables"]["extra_3"] = {
        "allow": {"id": "root"}
    }
    await hidden_ds.refresh_schemas()
    actor = {"id": "alice"}
    rows = await db.execute(
        "select type, name, tbl_name from sqlite_master order by name"
    )
    expected = []
    for type_, name, tbl_name in rows.rows:
        table = name if type_ in ("table", "view") else tbl_name
        if await hidden_ds.allowed(
            action="view-table",
            resource=TableResource(database="data", table=table),
            actor=actor,
        ):
            expected.append(name)
    calls = []
    original = hidden_ds.allowed

    async def allowed(*args, **kwargs):
        calls.append(kwargs.get("resource"))
        return await original(*args, **kwargs)

    monkeypatch.setattr(hidden_ds, "allowed", allowed)
    names = await visible_schema_names(hidden_ds, actor, db)
    assert names == expected
    assert "extra_3" not in names and "extra_3_id" not in names
    assert "extra_4_id" in names
    assert calls == []
    # A table the internal catalog does not know about yet is still listed,
    # with a check of its own
    await db.execute_write("create table brand_new (id integer primary key)")
    names = await visible_schema_names(hidden_ds, actor, db)
    assert "brand_new" in names
    assert [r.child for r in calls] == ["brand_new"]


@pytest.mark.parametrize(
    "declared,expected",
    (
        ('"int, evil text"', None),
        ('"int) check (0"', None),
        ("VARCHAR(255)", "VARCHAR(255)"),
        ("DECIMAL(10, 2)", "DECIMAL(10, 2)"),
        ("unsigned big int", "unsigned big int"),
        ("text", "TEXT"),
        ("", None),
    ),
)
async def test_junction_column_types_from_odd_declared_types(ds, declared, expected):
    db = ds.get_database("data")
    await db.execute_write(f"create table weird (id {declared} primary key, name text)")
    response = await _post(ds, "/data/weird/-/m2m/-/create", {"other_table": "tags"})
    assert response.status_code == 201, response.text
    data = response.json()
    junction = data["junction"]
    columns = await db.execute_fn(
        lambda conn: [
            (row[1], row[2]) for row in conn.execute(f'PRAGMA table_info("{junction}")')
        ]
    )
    near = [c for c in columns if c[0] == "weird_id"]
    # Exactly the two foreign key columns, the near one with the type
    # declared, or none
    assert len(columns) == 2, data["schema"]
    assert near == [("weird_id", expected or "")]
    fks = await db.execute_fn(
        lambda conn: [
            (row[3], row[2])
            for row in conn.execute(f'PRAGMA foreign_key_list("{junction}")')
        ]
    )
    assert ("weird_id", "weird") in fks


async def test_drop_flash_message_counts_rows(ds):
    from datasette.views.m2m_schema import m2m_dropped_events

    messages = []
    ds.add_message = lambda request, message, type: messages.append(message)

    class Request:
        actor = None

    await m2m_dropped_events(
        ds, Request(), ds.get_database("data"), [("a_b", 1), ("c_d", 21466)]
    )
    assert messages == [
        "Removed the relationship through a_b: dropped the table and its 1 row",
        "Removed the relationship through c_d: dropped the table and its 21,466 rows",
    ]
