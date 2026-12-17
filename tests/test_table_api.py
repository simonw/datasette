import json
import sqlite3
import urllib

import pytest

from datasette.app import Datasette
from datasette.fixtures import generate_compound_rows, generate_sortable_rows
from datasette.utils import detect_json1, tilde_encode
from datasette.utils.sqlite import sqlite_version

from .fixtures import make_ds


async def test_table_json(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key.json?_extra=query")
    assert response.status_code == 200
    data = response.json()
    assert (
        data["query"]["sql"]
        == "select id, content from simple_primary_key order by id limit 51"
    )
    assert data["query"]["params"] == {}
    assert data["rows"] == [
        {"id": 1, "content": "hello"},
        {"id": 2, "content": "world"},
        {"id": 3, "content": ""},
        {"id": 4, "content": "RENDER_CELL_DEMO"},
        {"id": 5, "content": "RENDER_CELL_ASYNC"},
    ]


async def test_table_not_exists_json(ds_client):
    assert (await ds_client.get("/fixtures/blah.json")).json() == {
        "ok": False,
        "error": "Table not found",
        "errors": ["Table not found"],
        "status": 404,
    }


async def test_table_shape_arrays(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key.json?_shape=arrays")
    assert response.json()["rows"] == [
        [1, "hello"],
        [2, "world"],
        [3, ""],
        [4, "RENDER_CELL_DEMO"],
        [5, "RENDER_CELL_ASYNC"],
    ]


async def test_table_shape_arrayfirst(ds_client):
    response = await ds_client.get(
        "/fixtures/-/query.json?"
        + urllib.parse.urlencode(
            {
                "sql": "select content from simple_primary_key order by id",
                "_shape": "arrayfirst",
            }
        )
    )
    assert response.json() == [
        "hello",
        "world",
        "",
        "RENDER_CELL_DEMO",
        "RENDER_CELL_ASYNC",
    ]


async def test_query_extras_for_arbitrary_sql(ds_client):
    response = await ds_client.get(
        "/fixtures/-/query.json?"
        + urllib.parse.urlencode(
            {
                "sql": "select 1 as one",
                "_extra": "columns,database,query,request,debug",
            }
        )
    )
    assert response.status_code == 200
    data = response.json()
    assert data["rows"] == [{"one": 1}]
    assert data["columns"] == ["one"]
    assert data["database"] == "fixtures"
    assert data["query"]["sql"] == "select 1 as one"
    assert data["request"]["path"] == "/fixtures/-/query.json"
    assert data["debug"]["url_vars"] == {
        "database": "fixtures",
        "format": "json",
    }


async def test_query_extras_for_stored_query(ds_client):
    response = await ds_client.get(
        "/fixtures/neighborhood_search.json?"
        + urllib.parse.urlencode(
            {
                "text": "town",
                "_extra": "columns,database,query,request,debug",
            }
        )
    )
    assert response.status_code == 200
    data = response.json()
    assert data["columns"] == ["_neighborhood", "name", "state"]
    assert data["database"] == "fixtures"
    assert data["query"]["sql"].strip().startswith("select _neighborhood")
    assert data["query"]["params"]["text"] == "town"
    assert data["request"]["path"] == "/fixtures/neighborhood_search.json"
    assert data["debug"]["url_vars"] == {
        "database": "fixtures",
        "table": "neighborhood_search",
        "format": "json",
    }


@pytest.mark.parametrize("extra", ["filters", "actions", "display_rows"])
async def test_html_only_extras_are_not_available_via_json(ds_client, extra):
    # These extras exist for the HTML view; their values are not JSON
    # serializable so they are internal, not part of the JSON API
    response = await ds_client.get(f"/fixtures/facetable.json?_extra={extra}")
    assert response.status_code == 400
    assert response.json()["errors"] == [f"Unknown _extra: {extra}"]


async def test_html_only_extras_are_not_advertised(ds_client):
    response = await ds_client.get("/fixtures/facetable.json?_extra=extras")
    assert response.status_code == 200
    names = {e["name"] for e in response.json()["extras"]}
    assert {"filters", "actions", "display_rows"}.isdisjoint(names)


async def test_query_extra_private_for_arbitrary_sql():
    ds = await make_ds(config={"allow_sql": {"id": "root"}})
    cookies = {"ds_actor": ds.client.actor_cookie({"id": "root"})}
    response = await ds.client.get(
        "/fixtures/-/query.json?sql=select+1+as+one&_extra=private",
        cookies=cookies,
    )
    assert response.status_code == 200
    assert response.json()["private"] is True
    # Anonymous users cannot execute SQL at all here
    anon = await ds.client.get("/fixtures/-/query.json?sql=select+1+as+one")
    assert anon.status_code == 403


async def test_query_extra_query_reports_bound_params():
    config = {
        "databases": {
            "fixtures": {
                "queries": {
                    "declared_params": {
                        "sql": "select 1 as one",
                        "params": ["foo"],
                    },
                    "magic_host": {
                        "sql": "select :_header_host as h",
                    },
                }
            }
        }
    }
    ds = await make_ds(config=config)
    # Declared parameters are reported even when the regex cannot find them
    response = await ds.client.get(
        "/fixtures/declared_params.json?foo=bar&_extra=query"
    )
    assert response.status_code == 200
    assert response.json()["query"]["params"] == {"foo": "bar"}
    # Magic parameters are bound internally and should not be reported,
    # especially not as a value taken from the querystring
    response = await ds.client.get(
        "/fixtures/magic_host.json?_extra=query&_header_host=spoofed"
    )
    assert response.status_code == 200
    assert response.json()["rows"] == [{"h": "localhost"}]
    assert response.json()["query"]["params"] == {}


async def test_query_extra_query_does_not_echo_querystring():
    ds = await make_ds()
    response = await ds.client.get(
        "/fixtures/-/query.json?sql=select+1&_extra=query&foo=bar"
    )
    assert response.status_code == 200
    assert response.json()["query"]["params"] == {}


async def test_query_extra_private_false_when_sql_is_public():
    ds = await make_ds()
    response = await ds.client.get(
        "/fixtures/-/query.json?sql=select+1+as+one&_extra=private"
    )
    assert response.status_code == 200
    assert response.json()["private"] is False


async def test_table_shape_objects(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key.json?_shape=objects")
    assert response.json()["rows"] == [
        {"id": 1, "content": "hello"},
        {"id": 2, "content": "world"},
        {"id": 3, "content": ""},
        {"id": 4, "content": "RENDER_CELL_DEMO"},
        {"id": 5, "content": "RENDER_CELL_ASYNC"},
    ]


@pytest.mark.parametrize(
    "path,expected",
    (
        pytest.param(
            "/fixtures/simple_primary_key.json?_shape=array",
            [
                {"id": 1, "content": "hello"},
                {"id": 2, "content": "world"},
                {"id": 3, "content": ""},
                {"id": 4, "content": "RENDER_CELL_DEMO"},
                {"id": 5, "content": "RENDER_CELL_ASYNC"},
            ],
            id="array",
        ),
        pytest.param(
            "/fixtures/simple_primary_key.json?_shape=object",
            {
                "1": {"id": 1, "content": "hello"},
                "2": {"id": 2, "content": "world"},
                "3": {"id": 3, "content": ""},
                "4": {"id": 4, "content": "RENDER_CELL_DEMO"},
                "5": {"id": 5, "content": "RENDER_CELL_ASYNC"},
            },
            id="object",
        ),
        pytest.param(
            "/fixtures/compound_primary_key.json?_shape=object",
            {
                "a,b": {"pk1": "a", "pk2": "b", "content": "c"},
                "a~2Fb,~2Ec-d": {"pk1": "a/b", "pk2": ".c-d", "content": "c"},
                "d,e": {"pk1": "d", "pk2": "e", "content": "RENDER_CELL_DEMO"},
            },
            id="object_compound_primary_key",
        ),
    ),
)
async def test_table_shape_array_and_object(ds_client, path, expected):
    response = await ds_client.get(path)
    assert response.json() == expected


@pytest.mark.parametrize(
    "nl,enabled",
    (
        ("on", True),
        ("true", True),
        ("1", True),
        ("off", False),
        ("false", False),
        ("0", False),
    ),
)
async def test_table_shape_array_nl(ds_client, nl, enabled):
    response = await ds_client.get(
        f"/fixtures/simple_primary_key.json?_shape=array&_nl={nl}"
    )
    if enabled:
        assert response.headers["content-type"].startswith("text/plain")
        results = [json.loads(line) for line in response.text.split("\n")]
    else:
        assert response.headers["content-type"].startswith("application/json")
        results = response.json()
    assert results == [
        {"id": 1, "content": "hello"},
        {"id": 2, "content": "world"},
        {"id": 3, "content": ""},
        {"id": 4, "content": "RENDER_CELL_DEMO"},
        {"id": 5, "content": "RENDER_CELL_ASYNC"},
    ]


@pytest.mark.parametrize(
    "path",
    (
        "/fixtures/simple_primary_key.json",
        "/fixtures/simple_primary_key.json?_shape=array",
        "/fixtures/simple_primary_key/1.json",
        "/fixtures/-/query.json?sql=select+1+as+n",
    ),
)
@pytest.mark.parametrize("pretty", ("1", "on", "true"))
async def test_json_pretty(ds_client, path, pretty):
    sep = "&" if "?" in path else "?"
    compact = await ds_client.get(path)
    response = await ds_client.get(f"{path}{sep}_pretty={pretty}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    data = response.json()
    assert response.text == json.dumps(data, indent=2)
    # query_ms differs between the two requests
    expected = compact.json()
    for d in (data, expected):
        if isinstance(d, dict):
            d.pop("query_ms", None)
    assert data == expected
    assert "\n  " in response.text
    assert "\n" not in compact.text


@pytest.mark.parametrize("pretty", ("0", "off", "", "invalid"))
async def test_json_pretty_off(ds_client, pretty):
    response = await ds_client.get(
        f"/fixtures/simple_primary_key.json?_pretty={pretty}"
    )
    assert response.status_code == 200
    assert "\n" not in response.text


async def test_table_shape_invalid(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key.json?_shape=invalid")
    assert response.json() == {
        "ok": False,
        "error": "Invalid _shape: invalid",
        "errors": ["Invalid _shape: invalid"],
        "status": 400,
    }


async def test_table_with_slashes_in_name(ds_client):
    response = await ds_client.get(
        "/fixtures/table~2Fwith~2Fslashes~2Ecsv.json?_shape=objects"
    )
    assert response.status_code == 200
    data = response.json()
    assert data["rows"] == [{"pk": "3", "content": "hey"}]


async def test_table_with_reserved_word_name(ds_client):
    response = await ds_client.get("/fixtures/select.json?_shape=objects")
    assert response.status_code == 200
    data = response.json()
    assert data["rows"] == [
        {
            "rowid": 1,
            "group": "group",
            "having": "having",
            "and": "and",
            "json": '{"href": "http://example.com/", "label":"Example"}',
        }
    ]


@pytest.mark.parametrize(
    "path,expected_rows,expected_pages",
    [
        ("/fixtures/no_primary_key.json", 202, 5),
        ("/fixtures/paginated_view.json", 202, 9),
        ("/fixtures/no_primary_key.json?_size=25", 202, 9),
        ("/fixtures/paginated_view.json?_size=50", 202, 5),
        ("/fixtures/paginated_view.json?_size=max", 202, 3),
        ("/fixtures/123_starts_with_digits.json", 0, 1),
        # Ensure faceting doesn't break pagination:
        ("/fixtures/compound_three_primary_keys.json?_facet=pk1", 1001, 21),
        # Paginating while sorted by an expanded foreign key should work
        (
            "/fixtures/roadside_attraction_characteristics.json?_size=2&_sort=attraction_id&_labels=on",
            5,
            3,
        ),
    ],
)
async def test_paginate_tables_and_views(
    ds_client, path, expected_rows, expected_pages
):
    fetched = []
    count = 0
    while path:
        response = await ds_client.get(path)
        assert response.status_code == 200
        count += 1
        fetched.extend(response.json()["rows"])
        path = response.json()["next_url"]
        if path:
            assert urllib.parse.urlencode({"_next": response.json()["next"]}) in path
            path = path.replace("http://localhost", "")
        assert count < 30, "Possible infinite loop detected"

    assert len(fetched) == expected_rows
    assert count == expected_pages


@pytest.mark.parametrize(
    "path,expected_error",
    [
        ("/fixtures/no_primary_key.json?_size=-4", "_size must be a positive integer"),
        ("/fixtures/no_primary_key.json?_size=dog", "_size must be a positive integer"),
        ("/fixtures/no_primary_key.json?_size=1001", "_size must be <= 100"),
    ],
)
async def test_validate_page_size(ds_client, path, expected_error):
    response = await ds_client.get(path)
    assert response.json()["error"] == expected_error
    assert response.status_code == 400


async def test_page_size_zero(ds_client):
    """For _size=0 we return the counts, empty rows and no continuation token"""
    response = await ds_client.get("/fixtures/no_primary_key.json?_size=0&_extra=count")
    assert response.status_code == 200
    assert response.json()["rows"] == []
    assert response.json()["count"] == 202
    assert None is response.json()["next"]
    assert None is response.json()["next_url"]


async def test_paginate_table_with_empty_string_primary_key():
    # path_from_row_pks() returns "" for a row whose only primary key
    # value is the empty string, and "" is a legitimate _next= cursor.
    # The "next" key and the _next= handling both used a truthiness
    # check, so the token was dropped and pagination never advanced.
    ds = Datasette(memory=True)
    db = ds.add_memory_database("empty_pk")
    await db.execute_write("CREATE TABLE t (id TEXT PRIMARY KEY)")
    await db.execute_write_many(
        "INSERT INTO t (id) VALUES (?)",
        [("a",), ("",), ("c",), ("d",), ("e",)],
    )
    await ds.invoke_startup()

    fetched = []
    path = "/empty_pk/t.json?_size=1"
    page = 0
    while path:
        page += 1
        response = await ds.client.get(path)
        assert response.status_code == 200
        data = response.json()
        fetched.extend(row["id"] for row in data["rows"])
        if data["next_url"]:
            # next_url and next agree, per docs/json_api.rst
            assert urllib.parse.urlencode({"_next": data["next"]}) in data["next_url"]
        path = data["next_url"]
        if path:
            path = path.replace("http://localhost", "")
        assert page < 30, "Possible infinite loop detected"

    # Every row exactly once
    assert 5 == len(fetched)
    assert ["", "a", "c", "d", "e"] == sorted(fetched)
    assert 5 == page
    # And the final page has both keys null, as documented
    last = (await ds.client.get("/empty_pk/t.json?_size=100")).json()
    assert None is last["next"]
    assert None is last["next_url"]


async def test_view_ignores_an_empty_next_cursor():
    # Views paginate by integer offset, not by a keyset cursor, so the
    # first page arrives as ?_next= (empty). Feeding that to int() raises
    # ValueError and returns 500; an empty cursor must mean "first page".
    ds = Datasette(memory=True)
    db = ds.add_memory_database("view_db")
    await db.execute_write("CREATE TABLE items (id TEXT PRIMARY KEY)")
    await db.execute_write_many(
        "INSERT INTO items (id) VALUES (?)",
        [("a",), ("b",), ("c",)],
    )
    await db.execute_write("CREATE VIEW v AS SELECT id FROM items")
    await ds.invoke_startup()

    response = await ds.client.get("/view_db/v.json?_size=1&_sort=id&_next=")
    assert response.status_code == 200
    assert [row["id"] for row in response.json()["rows"]] == ["a"]

    response = await ds.client.get("/view_db/v.json?_size=1&_sort=id&_next=1")
    assert response.status_code == 200
    assert [row["id"] for row in response.json()["rows"]] == ["b"]


@pytest.mark.asyncio
async def test_paginate_compound_keys(ds_client):
    fetched = []
    path = "/fixtures/compound_three_primary_keys.json?_shape=objects"
    page = 0
    while path:
        page += 1
        response = await ds_client.get(path)
        fetched.extend(response.json()["rows"])
        path = response.json()["next_url"]
        if path:
            path = path.replace("http://localhost", "")
        assert page < 100
    assert len(fetched) == 1001
    assert page == 21
    # Should be correctly ordered
    contents = [f["content"] for f in fetched]
    expected = [r[3] for r in generate_compound_rows(1001)]
    assert contents == expected


async def test_paginate_compound_keys_with_extra_filters(ds_client):
    fetched = []
    path = (
        "/fixtures/compound_three_primary_keys.json?content__contains=d&_shape=objects"
    )
    page = 0
    while path:
        page += 1
        assert page < 100
        response = await ds_client.get(path)
        fetched.extend(response.json()["rows"])
        path = response.json()["next_url"]
        if path:
            path = path.replace("http://localhost", "")
    assert page == 2
    expected = [r[3] for r in generate_compound_rows(1001) if "d" in r[3]]
    assert [f["content"] for f in fetched] == expected


@pytest.mark.parametrize(
    "query_string,sort_key,human_description_en",
    [
        ("_sort=sortable", lambda row: row["sortable"], "sorted by sortable"),
        (
            "_sort_desc=sortable",
            lambda row: -row["sortable"],
            "sorted by sortable descending",
        ),
        (
            "_sort=sortable_with_nulls",
            lambda row: (
                1 if row["sortable_with_nulls"] is not None else 0,
                row["sortable_with_nulls"],
            ),
            "sorted by sortable_with_nulls",
        ),
        (
            "_sort_desc=sortable_with_nulls",
            lambda row: (
                1 if row["sortable_with_nulls"] is None else 0,
                (
                    -row["sortable_with_nulls"]
                    if row["sortable_with_nulls"] is not None
                    else 0
                ),
                row["content"],
            ),
            "sorted by sortable_with_nulls descending",
        ),
        # text column contains '$null' - ensure it doesn't confuse pagination:
        ("_sort=text", lambda row: row["text"], "sorted by text"),
        # Still works if sort column removed using _col=
        ("_sort=text&_col=content", lambda row: row["text"], "sorted by text"),
    ],
)
async def test_sortable(ds_client, query_string, sort_key, human_description_en):
    path = f"/fixtures/sortable.json?_shape=objects&_extra=human_description_en&{query_string}"
    fetched = []
    page = 0
    while path:
        page += 1
        assert page < 100
        response = await ds_client.get(path)
        assert human_description_en == response.json()["human_description_en"]
        fetched.extend(response.json()["rows"])
        path = response.json()["next_url"]
        if path:
            path = path.replace("http://localhost", "")
    assert page == 5
    expected = list(generate_sortable_rows(201))
    expected.sort(key=sort_key)
    assert [r["content"] for r in expected] == [r["content"] for r in fetched]


async def test_sortable_and_filtered(ds_client):
    path = (
        "/fixtures/sortable.json"
        "?content__contains=d&_sort_desc=sortable&_shape=objects"
        "&_extra=human_description_en,count"
    )
    response = await ds_client.get(path)
    fetched = response.json()["rows"]
    assert (
        response.json()["human_description_en"]
        == 'where content contains "d" sorted by sortable descending'
    )
    expected = [row for row in generate_sortable_rows(201) if "d" in row["content"]]
    assert len(expected) == response.json()["count"]
    expected.sort(key=lambda row: -row["sortable"])
    assert [r["content"] for r in expected] == [r["content"] for r in fetched]


async def test_sortable_argument_errors(ds_client):
    response = await ds_client.get("/fixtures/sortable.json?_sort=badcolumn")
    assert response.json()["error"] == "Cannot sort table by badcolumn"
    response = await ds_client.get("/fixtures/sortable.json?_sort_desc=badcolumn2")
    assert response.json()["error"] == "Cannot sort table by badcolumn2"
    response = await ds_client.get(
        "/fixtures/sortable.json?_sort=sortable_with_nulls&_sort_desc=sortable"
    )
    assert (
        response.json()["error"] == "Cannot use _sort and _sort_desc at the same time"
    )


async def test_sortable_columns_metadata(ds_client):
    response = await ds_client.get("/fixtures/sortable.json?_sort=content")
    assert response.json()["error"] == "Cannot sort table by content"
    # no_primary_key has ALL sort options disabled
    for column in ("content", "a", "b", "c"):
        response = await ds_client.get(f"/fixtures/sortable.json?_sort={column}")
        assert f"Cannot sort table by {column}" == response.json()["error"]


@pytest.mark.xfail
@pytest.mark.parametrize(
    "path,expected_rows",
    [
        (
            "/fixtures/searchable.json?_shape=arrays&_search=dog",
            [
                [1, "barry cat", "terry dog", "panther"],
                [2, "terry dog", "sara weasel", "puma"],
            ],
        ),
        (
            # Special keyword shouldn't break FTS query
            "/fixtures/searchable.json?_shape=arrays&_search=AND",
            [],
        ),
        (
            # Without _searchmode=raw this should return no results
            "/fixtures/searchable.json?_shape=arrays&_search=te*+AND+do*",
            [],
        ),
        (
            # _searchmode=raw
            "/fixtures/searchable.json?_shape=arrays&_search=te*+AND+do*&_searchmode=raw",
            [
                [1, "barry cat", "terry dog", "panther"],
                [2, "terry dog", "sara weasel", "puma"],
            ],
        ),
        (
            # _searchmode=raw combined with _search_COLUMN
            "/fixtures/searchable.json?_shape=arrays&_search_text2=te*&_searchmode=raw",
            [
                [1, "barry cat", "terry dog", "panther"],
            ],
        ),
        (
            "/fixtures/searchable.json?_shape=arrays&_search=weasel",
            [[2, "terry dog", "sara weasel", "puma"]],
        ),
        (
            "/fixtures/searchable.json?_shape=arrays&_search_text2=dog",
            [[1, "barry cat", "terry dog", "panther"]],
        ),
        (
            "/fixtures/searchable.json?_shape=arrays&_search_name%20with%20.%20and%20spaces=panther",
            [[1, "barry cat", "terry dog", "panther"]],
        ),
    ],
)
async def test_searchable(ds_client, path, expected_rows):
    response = await ds_client.get(path)
    assert response.json()["rows"] == expected_rows


_SEARCHMODE_RAW_RESULTS = [
    [1, "barry cat", "terry dog", "panther"],
    [2, "terry dog", "sara weasel", "puma"],
]


@pytest.mark.parametrize(
    "table_metadata,querystring,expected_rows",
    [
        (
            {},
            "_search=te*+AND+do*",
            [],
        ),
        (
            {"searchmode": "raw"},
            "_search=te*+AND+do*",
            _SEARCHMODE_RAW_RESULTS,
        ),
        (
            {},
            "_search=te*+AND+do*&_searchmode=raw",
            _SEARCHMODE_RAW_RESULTS,
        ),
        # Can be over-ridden with _searchmode=escaped
        (
            {"searchmode": "raw"},
            "_search=te*+AND+do*&_searchmode=escaped",
            [],
        ),
    ],
)
async def test_searchmode(table_metadata, querystring, expected_rows):
    ds = await make_ds(
        metadata={"databases": {"fixtures": {"tables": {"searchable": table_metadata}}}}
    )
    response = await ds.client.get(
        "/fixtures/searchable.json?_shape=arrays&" + querystring
    )
    assert response.json()["rows"] == expected_rows


@pytest.mark.parametrize(
    "path,expected_rows",
    [
        (
            "/fixtures/searchable_view_configured_by_metadata.json?_shape=arrays&_search=weasel",
            [[2, "terry dog", "sara weasel", "puma"]],
        ),
        # This should return all results because search is not configured:
        (
            "/fixtures/searchable_view.json?_shape=arrays&_search=weasel",
            [
                [1, "barry cat", "terry dog", "panther"],
                [2, "terry dog", "sara weasel", "puma"],
            ],
        ),
        (
            (
                "/fixtures/searchable_view_configured_by_metadata.json"
                "?_shape=arrays&_search=weasel&_fts_table=searchable_fts&_fts_pk=pk"
            ),
            [[2, "terry dog", "sara weasel", "puma"]],
        ),
    ],
)
async def test_searchable_views(ds_client, path, expected_rows):
    response = await ds_client.get(path)
    assert response.json()["rows"] == expected_rows


async def test_searchable_invalid_column(ds_client):
    response = await ds_client.get("/fixtures/searchable.json?_search_invalid=x")
    assert response.status_code == 400
    assert response.json() == {
        "ok": False,
        "error": "Cannot search by that column",
        "errors": ["Cannot search by that column"],
        "status": 400,
    }


@pytest.mark.parametrize(
    "path,expected_rows",
    [
        (
            "/fixtures/simple_primary_key.json?_shape=arrays&content=hello",
            [[1, "hello"]],
        ),
        (
            "/fixtures/simple_primary_key.json?_shape=arrays&content__contains=o",
            [
                [1, "hello"],
                [2, "world"],
                [4, "RENDER_CELL_DEMO"],
            ],
        ),
        (
            "/fixtures/simple_primary_key.json?_shape=arrays&content__exact=",
            [[3, ""]],
        ),
        (
            "/fixtures/simple_primary_key.json?_shape=arrays&content__not=world",
            [
                [1, "hello"],
                [3, ""],
                [4, "RENDER_CELL_DEMO"],
                [5, "RENDER_CELL_ASYNC"],
            ],
        ),
    ],
)
async def test_table_filter_queries(ds_client, path, expected_rows):
    response = await ds_client.get(path)
    assert response.json()["rows"] == expected_rows


async def test_table_filter_queries_multiple_of_same_type(ds_client):
    response = await ds_client.get(
        "/fixtures/simple_primary_key.json?_shape=arrays&content__not=world&content__not=hello"
    )
    assert response.json()["rows"] == [
        [3, ""],
        [4, "RENDER_CELL_DEMO"],
        [5, "RENDER_CELL_ASYNC"],
    ]


@pytest.mark.skipif(not detect_json1(), reason="Requires the SQLite json1 module")
async def test_table_filters_quote_identifiers():
    ds = await make_ds(
        extra_databases={"demo": """
                create table "items]bracket" (
                    id integer primary key,
                    "name""quote" text,
                    "tags]bracket" text
                );
                insert into "items]bracket" values (1, 'Alice', '["red"]');
            """},
    )
    table_path = tilde_encode("items]bracket")
    exact_query = urllib.parse.urlencode(
        {'name"quote__exact': "Alice", "_shape": "arrays"}
    )
    exact_response = await ds.client.get(f"/demo/{table_path}.json?{exact_query}")
    assert exact_response.status_code == 200
    assert exact_response.json()["rows"] == [[1, "Alice", '["red"]']]

    array_query = urllib.parse.urlencode(
        {"tags]bracket__arraycontains": "red", "_shape": "arrays"}
    )
    array_response = await ds.client.get(f"/demo/{table_path}.json?{array_query}")
    assert array_response.status_code == 200
    assert array_response.json()["rows"] == [[1, "Alice", '["red"]']]


@pytest.mark.skipif(not detect_json1(), reason="Requires the SQLite json1 module")
async def test_table_filter_json_arraycontains(ds_client):
    response = await ds_client.get(
        "/fixtures/facetable.json?_shape=arrays&tags__arraycontains=tag1"
    )
    assert response.json()["rows"] == [
        [
            1,
            "2019-01-14 08:00:00",
            1,
            1,
            "CA",
            1,
            "Mission",
            '["tag1", "tag2"]',
            '[{"foo": "bar"}]',
            "one",
            "n1",
        ],
        [
            2,
            "2019-01-14 08:00:00",
            1,
            1,
            "CA",
            1,
            "Dogpatch",
            '["tag1", "tag3"]',
            "[]",
            "two",
            "n2",
        ],
    ]


@pytest.mark.skipif(not detect_json1(), reason="Requires the SQLite json1 module")
async def test_table_filter_json_arraynotcontains(ds_client):
    response = await ds_client.get(
        "/fixtures/facetable.json?_shape=arrays&tags__arraynotcontains=tag3&tags__not=[]"
    )
    assert response.json()["rows"] == [
        [
            1,
            "2019-01-14 08:00:00",
            1,
            1,
            "CA",
            1,
            "Mission",
            '["tag1", "tag2"]',
            '[{"foo": "bar"}]',
            "one",
            "n1",
        ]
    ]


async def test_table_filter_extra_where(ds_client):
    response = await ds_client.get(
        "/fixtures/facetable.json?_shape=arrays&_where=_neighborhood='Dogpatch'"
    )
    assert response.json()["rows"] == [
        [
            2,
            "2019-01-14 08:00:00",
            1,
            1,
            "CA",
            1,
            "Dogpatch",
            '["tag1", "tag3"]',
            "[]",
            "two",
            "n2",
        ]
    ]


async def test_table_filter_extra_where_invalid(ds_client):
    response = await ds_client.get(
        "/fixtures/facetable.json?_where=_neighborhood=Dogpatch'"
    )
    assert response.status_code == 400
    assert "unrecognized token" in response.json()["error"]


async def test_table_filter_extra_where_disabled_if_no_sql_allowed():
    ds = await make_ds(config={"allow_sql": {}})
    response = await ds.client.get(
        "/fixtures/facetable.json?_where=_neighborhood='Dogpatch'"
    )
    assert response.status_code == 403
    assert response.json()["error"] == "_where= is not allowed"


async def test_max_returned_rows(ds_client):
    response = await ds_client.get(
        "/fixtures/-/query.json?sql=select+content+from+no_primary_key"
    )
    data = response.json()
    assert data["truncated"]
    assert len(data["rows"]) == 100


async def test_view(ds_client):
    response = await ds_client.get("/fixtures/simple_view.json?_shape=objects")
    assert response.status_code == 200
    data = response.json()
    assert data["rows"] == [
        {"upper_content": "HELLO", "content": "hello"},
        {"upper_content": "WORLD", "content": "world"},
        {"upper_content": "", "content": ""},
        {"upper_content": "RENDER_CELL_DEMO", "content": "RENDER_CELL_DEMO"},
        {"upper_content": "RENDER_CELL_ASYNC", "content": "RENDER_CELL_ASYNC"},
    ]


async def test_page_size_matching_max_returned_rows():
    ds = await make_ds(settings={"max_returned_rows": 50})
    fetched = []
    path = "/fixtures/no_primary_key.json"
    while path:
        response = await ds.client.get(path)
        fetched.extend(response.json()["rows"])
        assert len(response.json()["rows"]) in (2, 50)
        path = response.json()["next_url"]
        if path:
            path = path.replace("http://localhost", "")
    assert len(fetched) == 202


@pytest.mark.parametrize(
    "path,expected_facet_results",
    [
        (
            "/fixtures/facetable.json?_facet=state&_facet=_city_id",
            {
                "state": {
                    "name": "state",
                    "hideable": True,
                    "type": "column",
                    "toggle_url": "/fixtures/facetable.json?_facet=_city_id",
                    "results": [
                        {
                            "value": "CA",
                            "label": "CA",
                            "count": 10,
                            "toggle_url": "_facet=state&_facet=_city_id&state=CA",
                            "selected": False,
                        },
                        {
                            "value": "MI",
                            "label": "MI",
                            "count": 4,
                            "toggle_url": "_facet=state&_facet=_city_id&state=MI",
                            "selected": False,
                        },
                        {
                            "value": "MC",
                            "label": "MC",
                            "count": 1,
                            "toggle_url": "_facet=state&_facet=_city_id&state=MC",
                            "selected": False,
                        },
                    ],
                    "truncated": False,
                },
                "_city_id": {
                    "name": "_city_id",
                    "hideable": True,
                    "type": "column",
                    "toggle_url": "/fixtures/facetable.json?_facet=state",
                    "results": [
                        {
                            "value": 1,
                            "label": "San Francisco",
                            "count": 6,
                            "toggle_url": "_facet=state&_facet=_city_id&_city_id__exact=1",
                            "selected": False,
                        },
                        {
                            "value": 2,
                            "label": "Los Angeles",
                            "count": 4,
                            "toggle_url": "_facet=state&_facet=_city_id&_city_id__exact=2",
                            "selected": False,
                        },
                        {
                            "value": 3,
                            "label": "Detroit",
                            "count": 4,
                            "toggle_url": "_facet=state&_facet=_city_id&_city_id__exact=3",
                            "selected": False,
                        },
                        {
                            "value": 4,
                            "label": "Memnonia",
                            "count": 1,
                            "toggle_url": "_facet=state&_facet=_city_id&_city_id__exact=4",
                            "selected": False,
                        },
                    ],
                    "truncated": False,
                },
            },
        ),
        (
            "/fixtures/facetable.json?_facet=state&_facet=_city_id&state=MI",
            {
                "state": {
                    "name": "state",
                    "hideable": True,
                    "type": "column",
                    "toggle_url": "/fixtures/facetable.json?_facet=_city_id&state=MI",
                    "results": [
                        {
                            "value": "MI",
                            "label": "MI",
                            "count": 4,
                            "selected": True,
                            "toggle_url": "_facet=state&_facet=_city_id",
                        }
                    ],
                    "truncated": False,
                },
                "_city_id": {
                    "name": "_city_id",
                    "hideable": True,
                    "type": "column",
                    "toggle_url": "/fixtures/facetable.json?_facet=state&state=MI",
                    "results": [
                        {
                            "value": 3,
                            "label": "Detroit",
                            "count": 4,
                            "selected": False,
                            "toggle_url": "_facet=state&_facet=_city_id&state=MI&_city_id__exact=3",
                        }
                    ],
                    "truncated": False,
                },
            },
        ),
        (
            "/fixtures/facetable.json?_facet=planet_int",
            {
                "planet_int": {
                    "name": "planet_int",
                    "hideable": True,
                    "type": "column",
                    "toggle_url": "/fixtures/facetable.json",
                    "results": [
                        {
                            "value": 1,
                            "label": 1,
                            "count": 14,
                            "selected": False,
                            "toggle_url": "_facet=planet_int&planet_int=1",
                        },
                        {
                            "value": 2,
                            "label": 2,
                            "count": 1,
                            "selected": False,
                            "toggle_url": "_facet=planet_int&planet_int=2",
                        },
                    ],
                    "truncated": False,
                }
            },
        ),
        (
            # planet_int is an integer field:
            "/fixtures/facetable.json?_facet=planet_int&planet_int=1",
            {
                "planet_int": {
                    "name": "planet_int",
                    "hideable": True,
                    "type": "column",
                    "toggle_url": "/fixtures/facetable.json?planet_int=1",
                    "results": [
                        {
                            "value": 1,
                            "label": 1,
                            "count": 14,
                            "selected": True,
                            "toggle_url": "_facet=planet_int",
                        }
                    ],
                    "truncated": False,
                }
            },
        ),
    ],
)
async def test_facets(ds_client, path, expected_facet_results):
    response = await ds_client.get(path)
    facet_results = response.json()["facet_results"]
    # We only compare the querystring portion of the taggle_url
    for facet_name, facet_info in facet_results["results"].items():
        assert facet_name == facet_info["name"]
        assert False is facet_info["truncated"]
        for facet_value in facet_info["results"]:
            facet_value["toggle_url"] = facet_value["toggle_url"].split("?")[1]
    assert facet_results["results"] == expected_facet_results


@pytest.mark.skipif(not detect_json1(), reason="requires JSON1 extension")
async def test_facets_array(ds_client):
    response = await ds_client.get("/fixtures/facetable.json?_facet_array=tags")
    facet_results = response.json()["facet_results"]
    assert facet_results["results"]["tags"]["results"] == [
        {
            "value": "tag1",
            "label": "tag1",
            "count": 2,
            "toggle_url": "http://localhost/fixtures/facetable.json?_facet_array=tags&tags__arraycontains=tag1",
            "selected": False,
        },
        {
            "value": "tag2",
            "label": "tag2",
            "count": 1,
            "toggle_url": "http://localhost/fixtures/facetable.json?_facet_array=tags&tags__arraycontains=tag2",
            "selected": False,
        },
        {
            "value": "tag3",
            "label": "tag3",
            "count": 1,
            "toggle_url": "http://localhost/fixtures/facetable.json?_facet_array=tags&tags__arraycontains=tag3",
            "selected": False,
        },
    ]


async def test_suggested_facets(ds_client):
    suggestions = [
        {
            "name": suggestion["name"],
            "querystring": suggestion["toggle_url"].split("?")[-1],
        }
        for suggestion in (
            await ds_client.get("/fixtures/facetable.json?_extra=suggested_facets")
        ).json()["suggested_facets"]
    ]
    expected = [
        {"name": "created", "querystring": "_extra=suggested_facets&_facet=created"},
        {
            "name": "planet_int",
            "querystring": "_extra=suggested_facets&_facet=planet_int",
        },
        {"name": "on_earth", "querystring": "_extra=suggested_facets&_facet=on_earth"},
        {"name": "state", "querystring": "_extra=suggested_facets&_facet=state"},
        {"name": "_city_id", "querystring": "_extra=suggested_facets&_facet=_city_id"},
        {
            "name": "_neighborhood",
            "querystring": "_extra=suggested_facets&_facet=_neighborhood",
        },
        {"name": "tags", "querystring": "_extra=suggested_facets&_facet=tags"},
        {
            "name": "complex_array",
            "querystring": "_extra=suggested_facets&_facet=complex_array",
        },
        {
            "name": "created",
            "querystring": "_extra=suggested_facets&_facet_date=created",
        },
    ]
    if detect_json1():
        expected.append(
            {"name": "tags", "querystring": "_extra=suggested_facets&_facet_array=tags"}
        )
    assert suggestions == expected


async def test_allow_facet_off():
    ds = await make_ds(settings={"default_allow_facet": False})
    assert (
        await ds.client.get(
            "/fixtures/facetable.json?_facet=planet_int&_extra=suggested_facets"
        )
    ).status_code == 400
    data = (
        await ds.client.get("/fixtures/facetable.json?_extra=suggested_facets")
    ).json()
    # Should not suggest any facets either:
    assert data["suggested_facets"] == []


async def test_suggest_facets_off():
    ds = await make_ds(settings={"suggest_facets": False})
    # Now suggested_facets should be []
    assert (
        await ds.client.get("/fixtures/facetable.json?_extra=suggested_facets")
    ).json()["suggested_facets"] == []


@pytest.mark.parametrize("nofacet", (True, False))
async def test_nofacet(ds_client, nofacet):
    path = "/fixtures/facetable.json?_facet=state&_extra=suggested_facets"
    if nofacet:
        path += "&_nofacet=1"
    response = await ds_client.get(path)
    if nofacet:
        assert response.json()["suggested_facets"] == []
        assert response.json()["facet_results"]["results"] == {}
    else:
        assert response.json()["suggested_facets"] != []
        assert response.json()["facet_results"]["results"] != {}


@pytest.mark.parametrize("nosuggest", (True, False))
async def test_nosuggest(ds_client, nosuggest):
    path = "/fixtures/facetable.json?_facet=state&_extra=suggested_facets"
    if nosuggest:
        path += "&_nosuggest=1"
    response = await ds_client.get(path)
    if nosuggest:
        assert response.json()["suggested_facets"] == []
        # But facets should still be returned:
        assert response.json()["facet_results"] != {}
    else:
        assert response.json()["suggested_facets"] != []
        assert response.json()["facet_results"] != {}


@pytest.mark.parametrize("nocount,expected_count", ((True, None), (False, 15)))
async def test_nocount(ds_client, nocount, expected_count):
    path = "/fixtures/facetable.json?_extra=count"
    if nocount:
        path += "&_nocount=1"
    response = await ds_client.get(path)
    assert response.json()["count"] == expected_count


async def test_nocount_nofacet_if_shape_is_object(ds_client_with_trace):
    response = await ds_client_with_trace.get(
        "/fixtures/facetable.json?_trace=1&_shape=object"
    )
    assert "count(*)" not in response.text


async def test_expand_labels(ds_client):
    response = await ds_client.get(
        "/fixtures/facetable.json?_shape=object&_labels=1&_size=2"
        "&_neighborhood__contains=c"
    )
    assert response.json() == {
        "2": {
            "pk": 2,
            "created": "2019-01-14 08:00:00",
            "planet_int": 1,
            "on_earth": 1,
            "state": "CA",
            "_city_id": {"value": 1, "label": "San Francisco"},
            "_neighborhood": "Dogpatch",
            "tags": '["tag1", "tag3"]',
            "complex_array": "[]",
            "distinct_some_null": "two",
            "n": "n2",
        },
        "13": {
            "pk": 13,
            "created": "2019-01-17 08:00:00",
            "planet_int": 1,
            "on_earth": 1,
            "state": "MI",
            "_city_id": {"value": 3, "label": "Detroit"},
            "_neighborhood": "Corktown",
            "tags": "[]",
            "complex_array": "[]",
            "distinct_some_null": None,
            "n": None,
        },
    }


async def test_expand_label(ds_client):
    response = await ds_client.get(
        "/fixtures/foreign_key_references.json?_shape=object"
        "&_label=foreign_key_with_label&_size=1"
    )
    assert response.json() == {
        "1": {
            "pk": "1",
            "foreign_key_with_label": {"value": 1, "label": "hello"},
            "foreign_key_with_blank_label": 3,
            "foreign_key_with_no_label": "1",
            "foreign_key_compound_pk1": "a",
            "foreign_key_compound_pk2": "b",
        }
    }


@pytest.mark.parametrize(
    "path,expected_cache_control",
    [
        ("/fixtures/facetable.json", "max-age=5"),
        ("/fixtures/facetable.json?_ttl=invalid", "max-age=5"),
        ("/fixtures/facetable.json?_ttl=10", "max-age=10"),
        ("/fixtures/facetable.json?_ttl=0", "no-cache"),
    ],
)
async def test_ttl_parameter(ds_client, path, expected_cache_control):
    response = await ds_client.get(path)
    assert response.headers["Cache-Control"] == expected_cache_control


@pytest.mark.parametrize(
    "path",
    (
        "/fixtures/facetable",
        "/fixtures/facetable.json",
        "/fixtures/simple_primary_key/1",
        "/fixtures/simple_primary_key/1.json",
    ),
)
async def test_referrer_policy_same_origin(ds_client, path):
    response = await ds_client.get(path)
    assert response.status_code == 200
    assert response.headers["Referrer-Policy"] == "same-origin"


@pytest.mark.parametrize(
    "querystring,expected_values",
    (
        pytest.param("", [None, None, 1.5], id="returned_as_null"),
        pytest.param(
            "&_json_infinity=1",
            [float("inf"), float("-inf"), 1.5],
            id="returned_as_invalid_json_if_requested",
        ),
    ),
)
async def test_infinity(ds_client, querystring, expected_values):
    response = await ds_client.get("/fixtures/infinity.json?_shape=array" + querystring)
    assert response.json() == [
        {"rowid": rowid, "value": value}
        for rowid, value in enumerate(expected_values, 1)
    ]


@pytest.mark.parametrize("value", ["", "maybe"])
async def test_invalid_json_infinity_returns_bad_request(ds_client, value):
    response = await ds_client.get(f"/fixtures/infinity.json?_json_infinity={value}")

    assert response.status_code == 400
    content = response.json()
    assert content["ok"] is False
    assert "_json_infinity" in content["error"]


@pytest.mark.parametrize(
    "path,shape,expected",
    (
        (
            "/fixtures/-/query.json?sql=select+value+from+infinity+order+by+rowid",
            "arrays",
            [[None], [None], [1.5]],
        ),
        (
            "/fixtures/-/query.json?sql=select+value+from+infinity+order+by+rowid",
            "arrayfirst",
            [None, None, 1.5],
        ),
        (
            "/fixtures/infinity.json?_sort=rowid",
            "arrays",
            [[1, None], [2, None], [3, 1.5]],
        ),
        ("/fixtures/infinity.json?_sort=rowid", "arrayfirst", [1, 2, 3]),
        ("/fixtures/infinity/1.json?", "arrays", [[1, None]]),
        ("/fixtures/infinity/1.json?", "arrayfirst", [1]),
    ),
)
async def test_infinity_with_array_shapes(ds_client, path, shape, expected):
    # remove_infinites() returns a plain list for a row containing infinity,
    # so one response can mix those lists with Row objects
    response = await ds_client.get(f"{path}&_shape={shape}")
    assert response.status_code == 200
    data = response.json()
    assert (data["rows"] if shape == "arrays" else data) == expected


async def test_custom_query_with_unicode_characters(ds_client):
    # /fixtures/𝐜𝐢𝐭𝐢𝐞𝐬.json
    response = await ds_client.get(
        "/fixtures/~F0~9D~90~9C~F0~9D~90~A2~F0~9D~90~AD~F0~9D~90~A2~F0~9D~90~9E~F0~9D~90~AC.json?_shape=array"
    )
    assert response.json() == [{"id": 1, "name": "San Francisco"}]


async def test_null_and_compound_foreign_keys_are_not_expanded(ds_client):
    response = await ds_client.get(
        "/fixtures/foreign_key_references.json?_shape=array&_labels=on"
    )
    assert response.json() == [
        {
            "pk": "1",
            "foreign_key_with_label": {"value": 1, "label": "hello"},
            "foreign_key_with_blank_label": {"value": 3, "label": ""},
            "foreign_key_with_no_label": {"value": "1", "label": "1"},
            "foreign_key_compound_pk1": "a",
            "foreign_key_compound_pk2": "b",
        },
        {
            "pk": "2",
            "foreign_key_with_label": None,
            "foreign_key_with_blank_label": None,
            "foreign_key_with_no_label": None,
            "foreign_key_compound_pk1": None,
            "foreign_key_compound_pk2": None,
        },
    ]


@pytest.mark.parametrize(
    "path,expected_json,expected_text",
    [
        (
            "/fixtures/binary_data.json?_shape=array",
            [
                {"rowid": 1, "data": {"$base64": True, "encoded": "FRwCx60F/g=="}},
                {"rowid": 2, "data": {"$base64": True, "encoded": "FRwDx60F/g=="}},
                {"rowid": 3, "data": None},
            ],
            None,
        ),
        (
            "/fixtures/binary_data.json?_shape=array&_nl=on",
            None,
            (
                '{"rowid": 1, "data": {"$base64": true, "encoded": "FRwCx60F/g=="}}\n'
                '{"rowid": 2, "data": {"$base64": true, "encoded": "FRwDx60F/g=="}}\n'
                '{"rowid": 3, "data": null}'
            ),
        ),
    ],
)
async def test_binary_data_in_json(ds_client, path, expected_json, expected_text):
    response = await ds_client.get(path)
    if expected_json:
        assert response.json() == expected_json
    else:
        assert response.text == expected_text


async def test_column_details_extra_table(ds_client):
    response = await ds_client.get(
        "/fixtures/binary_data.json?_size=0&_extra=column_details"
    )
    assert response.status_code == 200
    data_detail = response.json()["column_details"]["data"]
    assert data_detail["type"].lower() == "blob"
    assert data_detail == {
        "type": data_detail["type"],
        "sqlite_type": "BLOB",
        "notnull": False,
        "default": None,
        "is_pk": False,
        "pk_position": 0,
        "hidden": 0,
    }

    response = await ds_client.get(
        "/fixtures/simple_primary_key.json?_size=0&_extra=column_details"
    )
    assert response.status_code == 200
    column_details = response.json()["column_details"]
    id_detail = column_details["id"]
    assert id_detail["type"].lower() == "integer"
    assert id_detail == {
        "type": id_detail["type"],
        "sqlite_type": "INTEGER",
        "notnull": False,
        "default": None,
        "is_pk": True,
        "pk_position": 1,
        "hidden": 0,
    }
    content_detail = column_details["content"]
    assert content_detail["type"].lower() == "text"
    assert content_detail == {
        "type": content_detail["type"],
        "sqlite_type": "TEXT",
        "notnull": False,
        "default": None,
        "is_pk": False,
        "pk_position": 0,
        "hidden": 0,
    }

    response = await ds_client.get(
        "/fixtures/compound_three_primary_keys.json?_size=0&_extra=column_details"
    )
    assert response.status_code == 200
    column_details = response.json()["column_details"]
    assert column_details["pk1"]["is_pk"] is True
    assert column_details["pk1"]["pk_position"] == 1
    assert column_details["pk2"]["is_pk"] is True
    assert column_details["pk2"]["pk_position"] == 2
    assert column_details["pk3"]["is_pk"] is True
    assert column_details["pk3"]["pk_position"] == 3
    assert column_details["content"]["is_pk"] is False
    assert column_details["content"]["pk_position"] == 0


async def test_column_details_extra_defaults_and_notnull():
    ds = await make_ds(extra_databases={"defaults": """
                CREATE TABLE defaults (
                    i INTEGER NOT NULL DEFAULT 42,
                    s TEXT DEFAULT 'hello',
                    dt TEXT DEFAULT (datetime('now'))
                );
            """})
    response = await ds.client.get(
        "/defaults/defaults.json?_size=0&_extra=column_details"
    )
    assert response.status_code == 200
    column_details = response.json()["column_details"]
    assert column_details["i"]["notnull"] is True
    assert column_details["i"]["default"] == "42"
    assert column_details["s"]["notnull"] is False
    assert column_details["s"]["default"] == "'hello'"
    assert column_details["dt"]["default"] == "datetime('now')"


@pytest.mark.skipif(
    sqlite_version() < (3, 31, 0),
    reason="generated columns were added in SQLite 3.31.0",
)
async def test_column_details_extra_generated_columns():
    ds = await make_ds(extra_databases={"generated": """
                CREATE TABLE generated_columns (
                    body TEXT,
                    body_length_virtual INTEGER
                        GENERATED ALWAYS AS (length(body)) VIRTUAL,
                    body_length_stored INTEGER
                        GENERATED ALWAYS AS (length(body)) STORED
                );
            """})
    response = await ds.client.get(
        "/generated/generated_columns.json?_size=0&_extra=column_details"
    )
    assert response.status_code == 200
    column_details = response.json()["column_details"]
    assert column_details["body"]["hidden"] == 0
    assert column_details["body_length_virtual"]["hidden"] == 2
    assert column_details["body_length_stored"]["hidden"] == 3


@pytest.mark.parametrize(
    "qs",
    [
        "",
        "?_shape=arrays",
        "?_shape=arrayfirst",
        "?_shape=object",
        "?_shape=objects",
        "?_shape=array",
        "?_shape=array&_nl=on",
    ],
)
async def test_paginate_using_link_header(ds_client, qs):
    path = f"/fixtures/compound_three_primary_keys.json{qs}"
    num_pages = 0
    while path:
        response = await ds_client.get(path)
        assert response.status_code == 200
        num_pages += 1
        # The equivalent HTML page should not have a rel="next" link header
        html_response = await ds_client.get(path.replace(".json", "", 1))
        assert html_response.status_code == 200
        assert 'rel="next"' not in html_response.headers.get("link", "")
        link = response.headers.get("link")
        if link:
            assert link.startswith("<")
            assert link.endswith('>; rel="next"')
            path = link[1:].split(">")[0]
            path = path.replace("http://localhost", "")
        else:
            path = None
    assert num_pages == 21


@pytest.mark.skipif(
    sqlite_version() < (3, 31, 0),
    reason="generated columns were added in SQLite 3.31.0",
)
async def test_generated_columns_are_visible_in_datasette():
    ds = await make_ds(extra_databases={"generated": """
                CREATE TABLE generated_columns (
                    body TEXT,
                    id INT GENERATED ALWAYS AS (json_extract(body, '$.number')) STORED,
                    consideration INT GENERATED ALWAYS AS (json_extract(body, '$.string')) STORED
                );
                INSERT INTO generated_columns (body) VALUES (
                    '{"number": 1, "string": "This is a string"}'
                );"""})
    response = await ds.client.get("/generated/generated_columns.json?_shape=array")
    assert response.json() == [
        {
            "rowid": 1,
            "body": '{"number": 1, "string": "This is a string"}',
            "id": 1,
            "consideration": "This is a string",
        }
    ]


@pytest.mark.parametrize(
    "path,expected_columns",
    (
        ("/fixtures/facetable.json?_col=created", ["pk", "created"]),
        (
            "/fixtures/facetable.json?_nocol=created",
            [
                "pk",
                "planet_int",
                "on_earth",
                "state",
                "_city_id",
                "_neighborhood",
                "tags",
                "complex_array",
                "distinct_some_null",
                "n",
            ],
        ),
        (
            "/fixtures/facetable.json?_col=state&_col=created",
            ["pk", "state", "created"],
        ),
        (
            "/fixtures/facetable.json?_col=state&_col=state",
            ["pk", "state"],
        ),
        (
            # https://github.com/simonw/datasette/issues/1975
            "/fixtures/facetable.json?_col=pk&_col=state",
            ["pk", "state"],
        ),
        (
            # https://github.com/simonw/datasette/issues/1975
            "/fixtures/facetable.json?_col=pk",
            ["pk"],
        ),
        (
            "/fixtures/facetable.json?_col=state&_col=created&_nocol=created",
            ["pk", "state"],
        ),
        (
            # Ensure faceting doesn't break, https://github.com/simonw/datasette/issues/1345
            "/fixtures/facetable.json?_nocol=state&_facet=state",
            [
                "pk",
                "created",
                "planet_int",
                "on_earth",
                "_city_id",
                "_neighborhood",
                "tags",
                "complex_array",
                "distinct_some_null",
                "n",
            ],
        ),
        (
            "/fixtures/simple_view.json?_nocol=content",
            ["upper_content"],
        ),
        ("/fixtures/simple_view.json?_col=content", ["content"]),
    ),
)
async def test_col_nocol(ds_client, path, expected_columns):
    response = await ds_client.get(path + "&_extra=columns")
    assert response.status_code == 200
    columns = response.json()["columns"]
    assert columns == expected_columns


@pytest.mark.parametrize(
    "path,expected_error",
    (
        ("/fixtures/facetable.json?_col=bad", "_col=bad - invalid columns"),
        ("/fixtures/facetable.json?_nocol=bad", "_nocol=bad - invalid columns"),
        ("/fixtures/facetable.json?_nocol=pk", "_nocol=pk - invalid columns"),
        ("/fixtures/simple_view.json?_col=bad", "_col=bad - invalid columns"),
    ),
)
async def test_col_nocol_errors(ds_client, path, expected_error):
    response = await ds_client.get(path)
    assert response.status_code == 400
    assert response.json()["error"] == expected_error


@pytest.mark.parametrize(
    "query_string,expected_order",
    (
        ("_sort=b&_nocol=b", list(range(1, 26))),
        ("_sort=b&_col=c", list(range(1, 26))),
        ("_sort_desc=b&_nocol=b", list(range(25, 0, -1))),
    ),
)
async def test_sort_excluded_column_rowid_table(query_string, expected_order):
    # Tables with no explicit primary key paginate on rowid, so the
    # "look the sort value up by primary key" fallback - which exists so that
    # sorting works when the sort column is not in the SELECT, added for #1773 -
    # has to fall back to rowid too.
    # https://github.com/simonw/datasette/issues/2974
    ds = Datasette(settings={"default_page_size": 10, "max_returned_rows": 1000})
    db = ds.add_memory_database("rowid_pagination")
    # c mirrors b and is never excluded, so it can be used to check the
    # order the rows were paginated in. Values are zero-padded so that
    # string order matches numeric order.
    await db.execute_write("create table items (a text, b text, c text)")
    for i in range(1, 26):
        await db.execute_write(
            "insert into items (a, b, c) values (?, ?, ?)",
            (f"a{i:02d}", f"b{i:02d}", f"c{i:02d}"),
        )
    await ds.invoke_startup()

    fetched = []
    path = f"/rowid_pagination/items.json?_shape=objects&{query_string}"
    for _ in range(100):
        response = await ds.client.get(path)
        assert response.status_code == 200, response.text
        data = response.json()
        fetched.extend(data["rows"])
        path = data["next_url"]
        if not path:
            break
        path = path.replace("http://localhost", "")
    else:
        assert False, "pagination did not terminate"

    # Every row visited exactly once, in the requested order, with no rows
    # skipped or repeated at a page boundary
    assert [row["c"] for row in fetched] == [f"c{i:02d}" for i in expected_order]


@pytest.mark.parametrize(
    "create_table",
    (
        "create table items (id text primary key, status text)",
        "create table items (id text, status text, primary key (id, status))",
    ),
)
@pytest.mark.parametrize("sort_arg", ("_sort", "_sort_desc"))
async def test_sort_ties_paginate_without_skips_or_repeats(create_table, sort_arg):
    # Rows are inserted out of primary key order, so SQLite returns ties on the
    # sort column in a different order unless the query breaks them by primary key
    rows = [("z", "a"), ("m", "a"), ("c", "a"), ("q", "b"), ("a", "b"), ("y", "b")]
    ds = Datasette(settings={"default_page_size": 2, "max_returned_rows": 1000})
    db = ds.add_memory_database("sort_ties")
    await db.execute_write(create_table)
    await db.execute_write_many("insert into items (id, status) values (?, ?)", rows)
    await ds.invoke_startup()

    fetched = []
    path = f"/sort_ties/items.json?_shape=objects&{sort_arg}=status"
    for _ in range(100):
        response = await ds.client.get(path)
        assert response.status_code == 200, response.text
        data = response.json()
        fetched.extend(row["id"] for row in data["rows"])
        path = data["next_url"]
        if not path:
            break
        path = path.replace("http://localhost", "")
    else:
        assert False, "pagination did not terminate"

    assert sorted(fetched) == sorted(row[0] for row in rows)


@pytest.mark.parametrize(
    "path",
    (
        "/fixtures/roadside_attraction_characteristics?_size=2&_sort=attraction_id&_nocol=attraction_id",
        "/fixtures/roadside_attraction_characteristics?_size=2&_sort_desc=attraction_id&_nocol=attraction_id",
        "/fixtures/roadside_attraction_characteristics.json?_size=2&_sort=attraction_id&_nocol=attraction_id&_labels=on",
    ),
)
async def test_sort_excluded_column_with_expanded_labels(ds_client, path):
    # Rows raise KeyError for a missing sort column, with or without labels
    # https://github.com/simonw/datasette/issues/2974
    response = await ds_client.get(path)
    assert response.status_code == 200
    if ".json" in path:
        assert response.json()["next"] == "i:2,2"


@pytest.mark.parametrize(
    "extra,expected_json",
    (
        (
            "columns",
            {
                "ok": True,
                "next": None,
                "next_url": None,
                "columns": ["id", "content", "content2"],
                "rows": [{"id": "1", "content": "hey", "content2": "world"}],
                "truncated": False,
            },
        ),
        (
            "count",
            {
                "ok": True,
                "next": None,
                "next_url": None,
                "rows": [{"id": "1", "content": "hey", "content2": "world"}],
                "truncated": False,
                "count": 1,
                "count_truncated": False,
            },
        ),
    ),
)
async def test_table_extras(ds_client, extra, expected_json):
    response = await ds_client.get(
        "/fixtures/primary_key_multiple_columns.json?_extra=" + extra
    )
    assert response.status_code == 200
    assert response.json() == expected_json


async def test_table_extra_columns_can_be_comma_separated(ds_client):
    response = await ds_client.get(
        "/fixtures/primary_key_multiple_columns.json?_extra=columns,count"
    )
    assert response.status_code == 200
    data = response.json()
    assert data["columns"] == ["id", "content", "content2"]
    assert data["count"] == 1


async def test_extra_render_cell():
    """Test that _extra=render_cell returns rendered HTML from render_cell plugin hook"""
    from datasette import hookimpl
    from datasette.app import Datasette

    class TestRenderCellPlugin:
        __name__ = "TestRenderCellPlugin"

        @hookimpl
        def render_cell(self, value, column, table, database):
            # Only modify cells in our test table
            if table == "test_render" and column == "name":
                return f"<strong>{value}</strong>"
            return None

    ds = Datasette(memory=True)
    await ds.invoke_startup()
    db = ds.add_memory_database("test_table_render")
    await db.execute_write(
        "create table test_render (id integer primary key, name text)"
    )
    await db.execute_write("insert into test_render values (1, 'Alice')")
    await db.execute_write("insert into test_render values (2, 'Bob')")

    # Register our test plugin
    ds.pm.register(TestRenderCellPlugin(), name="TestRenderCellPlugin")

    try:
        # Request with _extra=render_cell
        response = await ds.client.get(
            "/test_table_render/test_render.json?_extra=render_cell"
        )
        assert response.status_code == 200
        data = response.json()

        # Verify the response structure
        assert "render_cell" in data
        assert "rows" in data

        # render_cell should be a list of rows, each row being a dict of column -> rendered HTML
        # Only columns modified by plugins are included (sparse output)
        render_cell = data["render_cell"]
        assert len(render_cell) == 2

        # First row: id=1, name='Alice'
        # The 'name' column should be rendered by our plugin as <strong>Alice</strong>
        assert render_cell[0]["name"] == "<strong>Alice</strong>"
        # The 'id' column is not included since no plugin modified it
        assert "id" not in render_cell[0]

        # Second row: id=2, name='Bob'
        assert render_cell[1]["name"] == "<strong>Bob</strong>"
        assert "id" not in render_cell[1]

        # The regular rows should still contain raw values
        assert data["rows"] == [
            {"id": 1, "name": "Alice"},
            {"id": 2, "name": "Bob"},
        ]

    finally:
        ds.pm.unregister(name="TestRenderCellPlugin")


async def test_count_truncated_included_with_count_extra(tmp_path_factory):
    from datasette.app import Datasette
    from datasette.utils import sqlite3

    db_directory = tmp_path_factory.mktemp("dbs")
    db_path = str(db_directory / "counts.db")
    conn = sqlite3.connect(db_path)
    conn.execute("vacuum")
    conn.execute("create table big (id integer primary key)")
    conn.execute("create table small (id integer primary key)")
    conn.executemany("insert into big (id) values (?)", [(i,) for i in range(10)])
    conn.executemany("insert into small (id) values (?)", [(i,) for i in range(3)])
    conn.commit()
    conn.close()
    ds = Datasette([db_path])
    ds.get_database("counts").count_limit = 5
    try:
        response = await ds.client.get("/counts/big.json?_extra=count")
        data = response.json()
        # Count is capped at count_limit + 1 and flagged as truncated
        assert data["count"] == 6
        assert data["count_truncated"] is True

        response = await ds.client.get("/counts/small.json?_extra=count")
        data = response.json()
        assert data["count"] == 3
        assert data["count_truncated"] is False

        # count_truncated can also be requested on its own
        response = await ds.client.get("/counts/big.json?_extra=count_truncated")
        assert response.json()["count_truncated"] is True
    finally:
        ds.close()


async def test_next_url_included_by_default(ds_client):
    response = await ds_client.get("/fixtures/compound_three_primary_keys.json")
    data = response.json()
    assert data["next"] is not None
    assert data["next_url"].endswith(
        "/fixtures/compound_three_primary_keys.json?_next="
        + urllib.parse.quote(data["next"], safe="")
    )
    # Follow to the last page - next and next_url are both null there
    while data["next"]:
        response = await ds_client.get(
            "/fixtures/compound_three_primary_keys.json?_next=" + data["next"]
        )
        data = response.json()
    assert data["next"] is None
    assert data["next_url"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,expected",
    (
        # A single primary key, tilde-encoded
        (
            "/fixtures/simple_primary_key.json?_extra=row_paths&_shape=objects",
            ["1", "2", "3", "4", "5"],
        ),
        # A compound primary key
        (
            "/fixtures/compound_primary_key.json?_extra=row_paths",
            ["a,b", "a~2Fb,~2Ec-d", "d,e"],
        ),
        # No primary key: the rowid
        (
            "/fixtures/no_primary_key.json?_extra=row_paths&_size=2",
            ["1", "2"],
        ),
        # Still there when ?_col= leaves the primary key out
        (
            "/fixtures/compound_primary_key.json?_extra=row_paths&_col=content",
            ["a,b", "a~2Fb,~2Ec-d", "d,e"],
        ),
        # Views have no row pages
        ("/fixtures/simple_view.json?_extra=row_paths&_size=1", None),
    ),
)
async def test_row_paths_extra(ds_client, path, expected):
    response = await ds_client.get(path)
    assert response.status_code == 200
    data = response.json()
    assert data["row_paths"] == expected
    if expected is not None:
        assert len(data["rows"]) == len(expected)
        # Each one is the path of that row's page
        table = path.split(".json")[0]
        for row_path in expected:
            assert (await ds_client.get(f"{table}/{row_path}.json")).status_code == 200


@pytest.mark.asyncio
async def test_row_paths_extra_null_primary_key(tmp_path):
    # SQLite allows a null primary key in a rowid table with a text key.
    # Such a row has no row page, so no path, as in the insert API
    db_path = str(tmp_path / "data.db")
    conn = sqlite3.connect(db_path)
    conn.execute("create table t (k text primary key, name text)")
    conn.execute("insert into t values ('a', 'one'), (null, 'two')")
    conn.commit()
    conn.close()
    ds = Datasette([db_path])
    try:
        data = (await ds.client.get("/data/t.json?_extra=row_paths&_sort=name")).json()
        assert [row["k"] for row in data["rows"]] == ["a", None]
        assert data["row_paths"] == ["a", None]
    finally:
        ds.close()
