"""
Many-to-many relationships on a build of SQLite without its JSON functions:
relationships are not shown, and nothing fails. The ``?_m2m.`` filters,
``?_facet_m2m=`` and the write APIs do not need the JSON functions, so they
still work.

Most of these tests simulate a build without them by patching
``supports_json()``, so they run in ordinary CI. They make requests, and
Datasette's own permission checks need the JSON functions too, so on a real
build without them they are skipped: the tests at the end, which call the
many-to-many code directly, run there instead. ``scripts/test-old-sqlite.sh``
can run the suite against a real build without them, see AGENTS.md.
"""

import json
import time

import pytest
import pytest_asyncio
from bs4 import BeautifulSoup as Soup

from datasette.app import Datasette
from datasette.m2m import (
    M2M_NEEDS_JSON,
    m2m_data_for_rows,
    m2m_display_available,
    m2m_through_for_rows,
)
from datasette.utils import sqlite as datasette_sqlite

# Checked before any test patches it
HAS_JSON = datasette_sqlite.supports_json()
needs_json_for_permissions = pytest.mark.skipif(
    not HAS_JSON, reason="Datasette's permission checks need SQLite's JSON functions"
)

SCHEMA = """
create table movies (id integer primary key, title text);
create table people (id integer primary key, name text);
create table movie_actors (
    movie_id integer references movies(id),
    person_id integer references people(id),
    role text,
    primary key (movie_id, person_id)
);
insert into movies values (1, 'Alien'), (2, 'Brazil'), (3, 'Casablanca');
insert into people values (1, 'Ann'), (2, 'Bo'), (3, 'Cy');
insert into movie_actors values
    (1, 1, 'Lead'), (1, 2, null), (2, 1, 'Cameo'), (3, 1, null);
"""


@pytest.fixture
def no_json(monkeypatch):
    monkeypatch.setattr(datasette_sqlite, "supports_json", lambda: False)


@pytest_asyncio.fixture
async def ds(no_json):
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_no_json", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


def _cookies(ds):
    return {"ds_actor": ds.client.actor_cookie({"id": "root"})}


def _headers(ds):
    token = "dstok_{}".format(
        ds.sign(
            {"a": "root", "token": "dstok", "t": int(time.time())}, namespace="token"
        )
    )
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


async def _post(ds, path, body):
    return await ds.client.post(path, json=body, headers=_headers(ds))


async def _junction(ds):
    db = ds.get_database("data")
    return [
        tuple(r)
        for r in (
            await db.execute(
                "select movie_id, person_id from movie_actors order by 1, 2"
            )
        ).rows
    ]


@pytest.mark.skipif(HAS_JSON, reason="Needs SQLite without its JSON functions")
def test_this_build_has_no_json_functions():
    # Only runs on a build without them, such as
    # SQLITE_CFLAGS="..." scripts/test-old-sqlite.sh, see AGENTS.md
    import sqlite3

    assert not m2m_display_available()
    with pytest.raises(sqlite3.OperationalError, match="no such function"):
        sqlite3.connect(":memory:").execute("select json_object('a', 1)")


@needs_json_for_permissions
async def test_table_page_has_no_relationships(ds):
    response = await ds.client.get("/data/movies", cookies=_cookies(ds))
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    assert not soup.select("[data-m2m]")
    assert not soup.select("script.datasette-m2m-columns")
    # No "Related tables" group in the filter form
    assert not soup.select('optgroup[label="Related tables"]')
    assert "timed out" not in response.text
    assert M2M_NEEDS_JSON not in response.text


@needs_json_for_permissions
async def test_row_page_has_no_related_rows(ds):
    response = await ds.client.get("/data/movies/1", cookies=_cookies(ds))
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    # No many-to-many relationships: the junction tables are listed as
    # tables that point at the row instead
    assert not soup.select("[data-m2m]")


@pytest.mark.parametrize("path", ("/data/movies.json", "/data/movies/1.json"))
@needs_json_for_permissions
async def test_m2m_extras_are_empty(ds, path):
    response = await ds.client.get(path + "?_extra=m2m")
    assert response.status_code == 200
    data = response.json()
    assert data["m2m"] == {}
    assert data["m2m_error"] == M2M_NEEDS_JSON
    rows = data["rows"] if "rows" in data else [data["row"]]
    assert all("movie_actors" not in row for row in rows)


@needs_json_for_permissions
async def test_m2m_through_reports_its_error(ds):
    response = await ds.client.get(
        "/data/people.json?_m2m.movie_actors=1&_extra=m2m_through"
    )
    assert response.status_code == 200
    data = response.json()
    assert [row["id"] for row in data["rows"]] == [1, 2]
    assert "needs SQLite's JSON functions" in data["m2m_through_error"]
    # {} like the m2m extra, and the rows have only their own columns
    assert data["m2m_through"] == {}
    assert all(set(row) == {"id", "name"} for row in data["rows"])


@needs_json_for_permissions
async def test_m2m_filters_still_work(ds):
    response = await ds.client.get("/data/movies.json?_m2m.movie_actors=2&_shape=array")
    assert response.status_code == 200
    assert [row["id"] for row in response.json()] == [1]
    response = await ds.client.get(
        "/data/movies.json?_m2m.movie_actors__notin=2&_shape=array"
    )
    assert [row["id"] for row in response.json()] == [2, 3]


@needs_json_for_permissions
async def test_filter_form_keeps_m2m_filters_as_hidden_fields(ds):
    response = await ds.client.get(
        "/data/movies?_m2m.movie_actors__not=2", cookies=_cookies(ds)
    )
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    form = soup.select_one("form.filters")
    hidden = {(i["name"], i["value"]) for i in form.select('input[type="hidden"]')}
    assert ("_m2m.movie_actors__not", "2") in hidden
    assert not form.select(".filter-row-m2m")


@needs_json_for_permissions
async def test_facet_m2m_still_works_but_is_not_suggested(ds):
    response = await ds.client.get(
        "/data/movies.json?_facet_m2m=movie_actors&_extra=facet_results,suggested_facets"
    )
    assert response.status_code == 200
    data = response.json()
    results = data["facet_results"]["results"]["movie_actors"]["results"]
    assert [(r["value"], r["count"]) for r in results] == [(1, 3), (2, 1)]
    response = await ds.client.get("/data/movies.json?_extra=suggested_facets")
    assert all(f["type"] != "m2m" for f in response.json()["suggested_facets"])


@needs_json_for_permissions
async def test_link_api_still_writes(ds):
    response = await _post(
        ds, "/data/movies/2/-/m2m/movie_actors", {"add": [3], "remove": [1]}
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["ok"], data["added"], data["removed"]) == (True, 1, 1)
    # The links cannot be read back for the response
    assert data["m2m_error"] == M2M_NEEDS_JSON
    assert "items" not in data
    assert (2, 3) in await _junction(ds)
    assert (2, 1) not in await _junction(ds)


@needs_json_for_permissions
async def test_row_update_and_insert_with_m2m_still_write(ds):
    response = await _post(
        ds,
        "/data/movies/3/-/update",
        {"update": {"title": "C"}, "m2m": {"movie_actors": {"add": [2]}}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["m2m"]["movie_actors"]["added"] == 1
    response = await _post(
        ds,
        "/data/movies/-/insert",
        {"row": {"id": 4, "title": "Dune"}, "m2m": {"movie_actors": {"add": [3]}}},
    )
    assert response.status_code == 201, response.text
    assert (4, 3) in await _junction(ds)


@needs_json_for_permissions
async def test_row_delete_with_links_still_works(ds):
    response = await _post(
        ds, "/data/movies/1/-/delete", {"delete_m2m": ["movie_actors"]}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "m2m_deleted": {"movie_actors": 2}}
    assert [r for r in await _junction(ds) if r[0] == 1] == []


@needs_json_for_permissions
async def test_foreign_key_details_still_marks_junction_tables(ds):
    # The delete dialog's lookup: with no m2m extra, foreign_key_details still
    # says which references are junction table rows to delete with delete_m2m
    response = await ds.client.get(
        "/data/movies/1.json?_extra=m2m,foreign_key_tables,foreign_key_details&_m2m_size=0",
        cookies=_cookies(ds),
    )
    data = response.json()
    assert data["m2m"] == {}
    assert data["m2m_error"] == M2M_NEEDS_JSON
    [item] = data["foreign_key_details"]
    [counted] = data["foreign_key_tables"]
    assert (counted["other_table"], counted["count"]) == ("movie_actors", 2)
    assert {
        key: item[key]
        for key in (
            "other_table",
            "junction",
            "m2m",
            "m2m_table",
            "m2m_column",
            "junction_kind",
            "can_remove",
        )
    } == {
        "other_table": "movie_actors",
        "junction": True,
        "m2m": "movie_actors",
        "m2m_table": "people",
        "m2m_column": "person_id",
        "junction_kind": "extra_columns",
        "can_remove": True,
    }


@needs_json_for_permissions
async def test_relationship_list_add_and_drop_still_work(ds):
    response = await ds.client.get("/data/movies/-/m2m", cookies=_cookies(ds))
    assert response.status_code == 200, response.text
    assert [j["junction"] for j in response.json()["junctions"]] == ["movie_actors"]
    response = await _post(
        ds,
        "/data/movies/-/alter",
        {
            "operations": [
                {
                    "op": "add_m2m",
                    "args": {"other_table": "people", "name": "movie_extras"},
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    response = await _post(
        ds,
        "/data/movies/-/alter",
        {"operations": [{"op": "drop_m2m", "args": {"junction": "movie_extras"}}]},
    )
    assert response.status_code == 200, response.text
    assert not await ds.get_database("data").table_exists("movie_extras")


@needs_json_for_permissions
async def test_row_edit_dialog_data_has_no_relationships(ds):
    # The row edit dialog builds its relationship fields from this
    response = await ds.client.get(
        "/data/movies/1.json?_extra=columns,column_types,column_details,m2m"
        "&_m2m_size=20&_m2m_truncate=0",
        cookies=_cookies(ds),
    )
    assert response.status_code == 200
    assert response.json()["m2m"] == {}
    assert json.dumps(response.json()).count("movie_actors") == 0


# These call the many-to-many code directly, without the permission checks
# that a request makes, so they run on a real build without JSON functions


async def test_m2m_data_is_unavailable(ds):
    db = ds.get_database("data")
    m2m = await m2m_data_for_rows(
        ds, None, db, "movies", [{"id": 1, "title": "Alien"}], ["id"], 5
    )
    assert m2m == {}
    assert m2m.error == M2M_NEEDS_JSON


async def test_m2m_through_is_unavailable(ds):
    from datasette.utils.asgi import Request

    request = Request.fake("/data/people?_m2m.movie_actors=1")
    through = await m2m_through_for_rows(
        ds, request, ds.get_database("data"), "people", [{"id": 1}], ["id"]
    )
    assert through == {}
    assert "needs SQLite's JSON functions" in through.error


async def test_m2m_facet_suggestions_are_left_out(ds):
    from datasette.facets import M2MFacet
    from datasette.utils.asgi import Request

    facet = M2MFacet(
        ds,
        Request.fake("/data/movies"),
        database="data",
        sql="select * from movies",
        table="movies",
    )
    assert await facet.suggest() == []
