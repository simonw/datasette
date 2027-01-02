import json
import time

import pytest
import sqlite_utils

from datasette.app import Datasette
from datasette.events import RenameTableEvent
from datasette.utils import error_body, escape_sqlite, sqlite3
from datasette.utils.sqlite import (
    sqlite_version,
    supports_generated_columns,
    supports_json,
)

from .utils import last_event


def assert_schema_contains(fragment, schema):
    assert (
        fragment in schema
    ), f"Expected schema to contain {fragment!r}, got {schema!r}"


def assert_schema_not_contains(fragment, schema):
    assert (
        fragment not in schema
    ), f"Expected schema not to contain {fragment!r}, got {schema!r}"


@pytest.fixture
def ds_write(tmp_path_factory):
    db_directory = tmp_path_factory.mktemp("dbs")
    db_path = str(db_directory / "data.db")
    db_path_immutable = str(db_directory / "immutable.db")
    db1 = sqlite3.connect(str(db_path))
    db2 = sqlite3.connect(str(db_path_immutable))
    for db in (db1, db2):
        db.execute("vacuum")
        db.execute(
            "create table docs (id integer primary key, title text, score float, age integer)"
        )
    db1.close()
    db2.close()
    ds = Datasette([db_path], immutables=[db_path_immutable])
    ds.root_enabled = True
    yield ds
    ds.close()


def write_token(ds, actor_id="root", permissions=None):
    to_sign = {"a": actor_id, "token": "dstok", "t": int(time.time())}
    if permissions:
        to_sign["_r"] = {"a": permissions}
    return "dstok_{}".format(ds.sign(to_sign, namespace="token"))


def _headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


@pytest.mark.parametrize("operation", ["read", "read_row", "rename"])
async def test_trailing_lf_table_permissions(tmp_path, operation):
    # SQLite treats "secret" and "secret\n" as different table names. Permission
    # checks and SQL execution must agree on which table a request targets.
    db_path = tmp_path / "data.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        "create table secret (id integer primary key, value text);"
        "insert into secret values (1, 'private');"
    )
    conn.close()
    # Allow builder to create and use tables generally, but explicitly deny
    # access to the existing secret table below. Disable arbitrary SQL access.
    grants = {
        action: {"id": "builder"}
        for action in (
            "view-database",
            "create-table",
            "view-table",
            "insert-row",
            "alter-table",
        )
    }
    ds = Datasette(
        [str(db_path)],
        default_deny=True,
        settings={"default_allow_sql": False},
        config={
            "permissions": {"view-instance": {"id": "builder"}},
            "databases": {
                "data": {
                    "permissions": grants,
                    "tables": {
                        "secret": {
                            "permissions": {
                                "view-table": False,
                                "insert-row": False,
                                "alter-table": False,
                            }
                        }
                    },
                }
            },
        },
    )
    headers = _headers(write_token(ds, actor_id="builder"))
    try:
        # Establish that the protected table is inaccessible before creating
        # a second table whose name differs only by a trailing line feed.
        response = await ds.client.get("/data/secret.json", headers=headers)
        assert response.status_code == 403
        response = await ds.client.get(
            "/data/-/query.json?sql=select+*+from+secret", headers=headers
        )
        assert response.status_code == 403
        # Distinct values let us detect if an operation targets secret
        # instead of the newly created secret\n table.
        response = await ds.client.post(
            "/data/-/create",
            json={"table": "secret\n", "row": {"id": 1, "value": "decoy"}, "pk": "id"},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        # ~0A is Datasette's URL encoding for the line feed in the table name.
        if operation in ("read", "read_row"):
            # Both table and row endpoints must return only the permitted row.
            path = "/1.json" if operation == "read_row" else ".json"
            response = await ds.client.get(
                "/data/secret~0A" + path + "?_shape=array", headers=headers
            )
            assert response.status_code == 200, response.text
            assert response.json() == [{"id": 1, "value": "decoy"}]
        else:
            # Renaming must move the permitted table, preserving its contents
            # and removing its old name from the database.
            response = await ds.client.post(
                "/data/secret~0A/-/alter",
                json={"operations": [{"op": "rename_table", "args": {"to": "moved"}}]},
                headers=headers,
            )
            assert response.status_code == 200, response.text
            db = ds.get_database("data")
            assert (
                await db.execute('select value from "moved"')
            ).single_value() == "decoy"
            assert "secret\n" not in await db.table_names()
        # Verify that the protected table and its data are unchanged, and that
        # the API still denies access to it.
        db = ds.get_database("data")
        assert (
            await db.execute('select value from "secret"')
        ).single_value() == "private"
        response = await ds.client.get("/data/secret.json", headers=headers)
        assert response.status_code == 403
    finally:
        ds.close()


def _insert_and_fetch_created(conn, table, insert_sql):
    cursor = conn.execute(insert_sql)
    return conn.execute(
        f"select created, typeof(created) from {escape_sqlite(table)} where rowid = ?",
        (cursor.lastrowid,),
    ).fetchone()


BASE64_WRITE_API_VALUE = {"$base64": True, "encoded": "AAEC/f7/"}
BASE64_WRITE_API_LITERAL = '{"$base64": true, "encoded": "AAEC/f7/"}'


@pytest.mark.parametrize("use_fallback", (False, True))
@pytest.mark.parametrize(
    "operation", ("insert", "upsert", "update", "delete", "create", "create_uppercase")
)
@pytest.mark.parametrize(
    "module,definition,values,shadow_suffix",
    (
        ("fts5", "body", "'original'", "_content"),
        ("fts4", "body", "'original'", "_content"),
        ("rtree", "id, minx, maxx", "1, 0, 1", "_rowid"),
    ),
)
@pytest.mark.parametrize("shadow", (False, True))
async def test_structured_writes_require_ordinary_tables(
    ds_write,
    monkeypatch,
    use_fallback,
    operation,
    module,
    definition,
    values,
    shadow_suffix,
    shadow,
):
    if use_fallback:
        monkeypatch.setattr("datasette.utils.sqlite.supports_table_list", lambda: False)
    db = ds_write.get_database("data")
    await db.execute_write(f"create virtual table indexed using {module}({definition})")
    await db.execute_write(f"insert into indexed values ({values})")
    table = "indexed" + (shadow_suffix if shadow else "")
    row = (await db.execute(f"select rowid, * from {escape_sqlite(table)}")).dicts()[0]
    pks = await db.primary_keys(table)
    pk_value = row[pks[0] if pks else "rowid"]
    before = await db.execute_fn(lambda conn: list(conn.iterdump()))

    if operation in ("create", "create_uppercase"):
        path = "/data/-/create"
        body = {
            "table": table.upper() if operation == "create_uppercase" else table,
            "rows": [row],
        }
    elif operation in ("update", "delete"):
        path = f"/data/{table}/{pk_value}/-/{operation}"
        body = {"update": row} if operation == "update" else {}
    else:
        path = f"/data/{table}/-/{operation}"
        body = {"rows": [row]}
    response = await ds_write.client.post(
        path, json=body, headers=_headers(write_token(ds_write))
    )
    assert response.status_code == 400, response.text
    assert response.json()["errors"] == ["Structured writes require an ordinary table"]
    assert await db.execute_fn(lambda conn: list(conn.iterdump())) == before


async def test_structured_writes_to_content_table_maintain_fts(ds_write):
    db = ds_write.get_database("data")
    await db.execute_write_fn(
        lambda conn: sqlite_utils.Database(conn)["docs"].enable_fts(
            ["title"], create_triggers=True
        )
    )
    response = await ds_write.client.post(
        "/data/docs/-/insert",
        json={"row": {"id": 1, "title": "ordinary content"}},
        headers=_headers(write_token(ds_write)),
    )
    assert response.status_code == 201, response.text
    matches = await db.execute(
        "select rowid from docs_fts where docs_fts match ?", ["ordinary"]
    )
    assert [row[0] for row in matches.rows] == [1]


async def test_base64_write_api_create_table_infers_blob_and_raw_escapes(ds_write):
    token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "binary_create",
            "row": {
                "id": 1,
                "data": BASE64_WRITE_API_VALUE,
                "literal": {"$raw": BASE64_WRITE_API_VALUE},
                "double_raw": {"$raw": {"$raw": BASE64_WRITE_API_VALUE}},
            },
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201
    assert_schema_contains('"data" BLOB', response.json()["schema"])
    assert_schema_contains('"literal" TEXT', response.json()["schema"])

    rows = (await ds_write.get_database("data").execute("""
            select
              typeof(data) as data_type,
              hex(data) as data_hex,
              typeof(literal) as literal_type,
              literal,
              typeof(double_raw) as double_raw_type,
              double_raw
            from binary_create
            """)).dicts()
    assert rows == [
        {
            "data_type": "blob",
            "data_hex": "000102FDFEFF",
            "literal_type": "text",
            "literal": BASE64_WRITE_API_LITERAL,
            "double_raw_type": "text",
            "double_raw": '{"$raw": {"$base64": true, "encoded": "AAEC/f7/"}}',
        }
    ]


async def test_base64_write_api_insert_upsert_update_decode_blobs(ds_write):
    token = write_token(ds_write)
    db = ds_write.get_database("data")
    await db.execute_write(
        "create table binary_api (id integer primary key, data blob, literal text)"
    )

    insert_response = await ds_write.client.post(
        "/data/binary_api/-/insert",
        json={
            "row": {
                "id": 1,
                "data": BASE64_WRITE_API_VALUE,
                "literal": {"$raw": BASE64_WRITE_API_VALUE},
            }
        },
        headers=_headers(token),
    )
    assert insert_response.status_code == 201
    assert insert_response.json()["rows"][0]["data"] == BASE64_WRITE_API_VALUE

    upsert_response = await ds_write.client.post(
        "/data/binary_api/-/upsert",
        json={
            "rows": [
                {
                    "id": 2,
                    "data": BASE64_WRITE_API_VALUE,
                    "literal": {"$raw": BASE64_WRITE_API_VALUE},
                }
            ]
        },
        headers=_headers(token),
    )
    assert upsert_response.status_code == 200
    assert upsert_response.json() == {"ok": True}

    update_response = await ds_write.client.post(
        "/data/binary_api/1/-/update",
        json={
            "update": {
                "data": {"$base64": True, "encoded": "/wAB"},
                "literal": {"$raw": {"$raw": BASE64_WRITE_API_VALUE}},
            },
            "return": True,
        },
        headers=_headers(token),
    )
    assert update_response.status_code == 200
    assert update_response.json()["rows"][0]["data"] == {
        "$base64": True,
        "encoded": "/wAB",
    }

    rows = (await db.execute("""
            select
              id,
              typeof(data) as data_type,
              hex(data) as data_hex,
              typeof(literal) as literal_type,
              literal
            from binary_api
            order by id
            """)).dicts()
    assert rows == [
        {
            "id": 1,
            "data_type": "blob",
            "data_hex": "FF0001",
            "literal_type": "text",
            "literal": '{"$raw": {"$base64": true, "encoded": "AAEC/f7/"}}',
        },
        {
            "id": 2,
            "data_type": "blob",
            "data_hex": "000102FDFEFF",
            "literal_type": "text",
            "literal": BASE64_WRITE_API_LITERAL,
        },
    ]


def _explorer_endpoints(data):
    "{title: endpoint} for the JSON from /-/api.json"
    return {
        endpoint["title"]: endpoint
        for group in data["groups"]
        for endpoint in group["endpoints"]
    }


async def test_api_explorer_upsert_example_json(ds_write):
    response = await ds_write.client.get(
        "/-/api.json?database=data&table=docs", actor={"id": "root"}
    )
    assert response.status_code == 200
    upsert = _explorer_endpoints(response.json())["Upsert"]
    assert upsert["path"] == "/data/docs/-/upsert"
    assert upsert["json"] == {
        "rows": [
            {
                "id": "<id (primary key)>",
                "title": "<title>",
                "score": "<score>",
                "age": "<age>",
            }
        ]
    }
    # The page links to the explorer with the form filled in
    html = (
        await ds_write.client.get(
            "/-/api?database=data&table=docs", actor={"id": "root"}
        )
    ).text
    assert (
        'href="/-/api?database=data&amp;table=docs#path=%2Fdata%2Fdocs%2F-%2Fupsert&amp;method=POST&amp;json='
        in html
    )


async def test_api_explorer_upsert_example_json_rowid_table(tmp_path_factory):
    db_path = str(tmp_path_factory.mktemp("dbs") / "data.db")
    conn = sqlite3.connect(db_path)
    conn.execute("create table things (title text, score float)")
    conn.close()
    ds = Datasette([db_path])
    data = (await ds.client.get("/-/api.json?database=data&table=things")).json()
    assert _explorer_endpoints(data)["Upsert"]["json"] == {
        "rows": [
            {
                "rowid": "<rowid (primary key)>",
                "title": "<title>",
                "score": "<score>",
            }
        ]
    }


@pytest.fixture
def ds_explorer(tmp_path_factory):
    db_path = str(tmp_path_factory.mktemp("dbs") / "data.db")
    conn = sqlite3.connect(db_path)
    conn.execute("create table docs (id integer primary key, title text, body blob)")
    conn.execute("insert into docs values (5, 'Five', x'00ff'), (2, 'Two', null)")
    conn.execute(
        "create table compound (a text, b text, n integer, primary key (a, b))"
    )
    conn.execute("insert into compound values ('x/y', 'z', 3)")
    conn.execute("create table no_pk (title text)")
    conn.execute("insert into no_pk values ('first')")
    conn.execute("create table empty (id integer primary key, name text)")
    conn.execute("create table secret (id integer primary key)")
    conn.execute("create view titles as select title from docs")
    conn.commit()
    conn.close()
    frozen_path = str(tmp_path_factory.mktemp("dbs") / "frozen.db")
    conn = sqlite3.connect(frozen_path)
    conn.execute("create table t (id integer primary key, name text)")
    conn.close()
    ds = Datasette(
        [db_path],
        immutables=[frozen_path],
        config={
            "databases": {
                "data": {
                    "tables": {"secret": {"allow": {"id": "root"}}},
                    "queries": {
                        "by_title": {"sql": "select * from docs where title = :title"},
                        "add_doc": {
                            "sql": "insert into docs (title) values (:title)",
                            "write": True,
                        },
                        "hidden": {"sql": "select 1", "allow": {"id": "root"}},
                    },
                }
            }
        },
    )
    ds.root_enabled = True
    return ds


async def test_api_explorer_instance(ds_explorer):
    response = await ds_explorer.client.get("/-/api")
    assert response.status_code == 200
    html = response.text
    assert "<h3>This instance</h3>" in html
    # No table is described until one is chosen
    assert "/data/docs" not in html
    # ... but the databases are listed
    assert '<a class="target-link" href="/-/api?database=data">data</a>' in html
    assert '<a class="target-link" href="/-/api?database=frozen">frozen</a>' in html

    data = (await ds_explorer.client.get("/-/api.json")).json()
    assert data["ok"] is True
    assert data["target"] == {
        "kind": "instance",
        "database": None,
        "name": None,
        "label": None,
        "url": "/",
    }
    endpoints = _explorer_endpoints(data)
    assert endpoints["Versions"]["path"] == "/-/versions.json"
    assert endpoints["Actor"]["actions"] == []
    assert endpoints["Versions"]["allowed"] is True
    # Anonymous users cannot see the configuration, but it is still listed
    assert endpoints["Configuration"]["allowed"] is False
    assert "which is not allowed anonymously" in html
    root = (await ds_explorer.client.get("/-/api.json", actor={"id": "root"})).json()
    assert _explorer_endpoints(root)["Configuration"]["allowed"] is True
    # Every example can be requested
    for endpoint in endpoints.values():
        assert endpoint["method"] == "GET"
        response = await ds_explorer.client.get(endpoint["path"], actor={"id": "root"})
        assert response.status_code == 200, endpoint["path"]


async def test_api_explorer_database(ds_explorer):
    client = ds_explorer.client
    data = (await client.get("/-/api.json?database=data")).json()
    assert data["target"]["kind"] == "database"
    assert data["target"]["url"] == "/data"
    assert [group["title"] for group in data["groups"]] == ["Reading", "Writing"]
    endpoints = _explorer_endpoints(data)
    assert [(e["method"], e["path"]) for e in endpoints.values()] == [
        ("GET", "/data.json"),
        ("GET", "/data/-/query.json?sql=select+sqlite_version%28%29"),
        ("GET", "/data/-/schema.json"),
        ("POST", "/data/-/create"),
        ("POST", "/data/-/execute-write"),
        ("GET", "/data/-/foreign-key-targets"),
    ]
    # Listed for anonymous users, who are not allowed to use them
    assert endpoints["Create table"]["allowed"] is False
    assert endpoints["Create table"]["actions"] == ["create-table"]
    assert endpoints["SQL query"]["allowed"] is True
    for endpoint in endpoints.values():
        if endpoint["method"] == "GET":
            response = await client.get(endpoint["path"], actor={"id": "root"})
            assert response.status_code == 200, endpoint["path"]

    # An immutable database has no write APIs
    frozen = (await client.get("/-/api.json?database=frozen")).json()
    assert [group["title"] for group in frozen["groups"]] == ["Reading"]

    html = (await client.get("/-/api?database=data")).text
    assert '<h3>data <span class="kind">database</span></h3>' in html
    assert '<a href="/data">Open this database</a>' in html


async def test_api_explorer_table(ds_explorer):
    client = ds_explorer.client
    data = (
        await client.get("/-/api.json?database=data&table=docs", actor={"id": "root"})
    ).json()
    assert data["target"] == {
        "kind": "table",
        "database": "data",
        "name": "docs",
        "label": "data / docs",
        "url": "/data/docs",
    }
    assert [group["title"] for group in data["groups"]] == [
        "Reading rows",
        "Writing rows",
        "Changing the table",
    ]
    endpoints = _explorer_endpoints(data)
    assert {title: (e["method"], e["path"]) for title, e in endpoints.items()} == {
        "Rows": ("GET", "/data/docs.json"),
        "Rows as an array": ("GET", "/data/docs.json?_size=5&_shape=array"),
        "Extras": ("GET", "/data/docs.json?_size=0&_extra=count&_extra=columns"),
        "One row": ("GET", "/data/docs/2.json"),
        "Count": ("POST", "/data/docs/-/count"),
        "Column values": ("GET", "/data/docs/-/column-values?column=title"),
        "Autocomplete": ("GET", "/data/docs/-/autocomplete?q="),
        "Schema": ("GET", "/data/docs/-/schema.json"),
        "Insert": ("POST", "/data/docs/-/insert"),
        "Upsert": ("POST", "/data/docs/-/upsert"),
        "Update": ("POST", "/data/docs/2/-/update"),
        "Delete": ("POST", "/data/docs/<row-pks>/-/delete"),
        "Alter": ("POST", "/data/docs/-/alter"),
        "Foreign key suggestions": ("GET", "/data/docs/-/foreign-key-suggestions"),
        "Extraction targets": ("GET", "/data/docs/-/extract-columns"),
        "Extract columns": ("POST", "/data/docs/-/extract-columns"),
        "Set column type": ("POST", "/data/docs/-/set-column-type"),
        "Set label column": ("POST", "/data/docs/-/set-label-column"),
        "Drop": ("POST", "/data/docs/-/drop"),
    }
    assert all(endpoint["allowed"] for endpoint in endpoints.values())
    assert endpoints["Insert"]["json"] == {"rows": [{"title": None, "body": None}]}
    assert endpoints["Upsert"]["actions"] == ["insert-row", "update-row"]
    # The values the first row already has
    assert endpoints["Update"]["json"] == {"update": {"title": "Two", "body": None}}
    assert endpoints["Drop"]["json"] == {"confirm": False}
    assert endpoints["Extract columns"]["json"] == {
        "columns": ["title"],
        "table": "new_lookup",
        "expected_table_exists": False,
        "confirm": False,
    }
    assert endpoints["Insert"]["docs"] == "json_api.html#tableinsertview"

    # Every GET example works, and so do the POST examples that change nothing
    for endpoint in endpoints.values():
        if endpoint["method"] == "GET":
            response = await client.get(endpoint["path"], actor={"id": "root"})
            assert response.status_code == 200, endpoint["path"]
    for title in ("Count", "Update", "Extract columns"):
        response = await client.post(
            endpoints[title]["path"],
            json=endpoints[title]["json"],
            actor={"id": "root"},
        )
        assert response.status_code == 200, title
        if title == "Extract columns":
            assert response.json()["can_extract"] is True
            assert not await ds_explorer.get_database("data").table_exists("new_lookup")
    # Drop needs confirm to be true, and Delete needs a real row
    response = await client.post(
        endpoints["Drop"]["path"], json=endpoints["Drop"]["json"], actor={"id": "root"}
    )
    assert response.json()["ok"] is True
    assert await ds_explorer.get_database("data").table_exists("docs")
    response = await client.post(
        endpoints["Delete"]["path"], json={}, actor={"id": "root"}
    )
    assert response.status_code == 404

    # Anonymous users see every endpoint, marked as not allowed
    anonymous = _explorer_endpoints(
        (await client.get("/-/api.json?database=data&table=docs")).json()
    )
    assert list(anonymous) == list(endpoints)
    assert anonymous["Rows"]["allowed"] is True
    assert anonymous["Insert"]["allowed"] is False
    assert anonymous["Extract columns"]["allowed"] is False
    assert anonymous["Extraction targets"]["allowed"] is False
    html = (await client.get("/-/api?database=data&table=docs")).text
    assert "<code>insert-row</code>" in html
    # The note about reading rows links to the table page
    assert 'The <a href="/data/docs">table page</a> builds these addresses' in html
    assert '<span class="denied">, which is not allowed anonymously</span>' in html
    assert '<li data-actions="insert-row update-row">' in html
    html = (await client.get("/-/api?database=data&table=docs", actor={"id": "x"})).text
    assert "which is not allowed as x" in html
    # Marked as allowed, but ready to be marked for whoever requests are sent as
    html = (
        await client.get("/-/api?database=data&table=docs", actor={"id": "root"})
    ).text
    assert '<span class="denied" hidden>, which is not allowed as root</span>' in html
    assert '<span class="denied">' not in html


@pytest.mark.parametrize("insert_table", ["docs", "new_lookup"])
async def test_api_explorer_extract_permissions(ds_explorer, insert_table):
    from datasette.tokens import TokenRestrictions

    restrictions = (
        TokenRestrictions()
        .allow_all("view-instance")
        .allow_database("data", "view-database")
        .allow_resource("data", "docs", "view-table")
        .allow_resource("data", "docs", "alter-table")
        .allow_database("data", "create-table")
        .allow_resource("data", insert_table, "insert-row")
    )
    token = await ds_explorer.create_token(
        "root", restrictions=restrictions, handler="signed"
    )
    response = await ds_explorer.client.get(
        "/-/api.json?database=data&table=docs", headers=_headers(token)
    )
    endpoints = _explorer_endpoints(response.json())
    extract = endpoints["Extract columns"]
    assert extract["actions"] == [
        "view-table",
        "alter-table",
        "create-table",
        "insert-row",
    ]
    assert extract["action_tables"] == {"insert-row": extract["json"]["table"]}
    assert extract["allowed"] is (insert_table == "new_lookup")
    assert endpoints["Insert"]["allowed"] is (insert_table == "docs")
    assert endpoints["Extraction targets"]["allowed"] is True


@pytest.mark.parametrize(
    "table,row_path,update",
    (
        ("compound", "x~2Fy,z", {"n": 3}),
        ("no_pk", "1", {"title": "first"}),
        # No rows, so a placeholder
        ("empty", "<row-pks>", {"name": None}),
    ),
)
async def test_api_explorer_row_examples(ds_explorer, table, row_path, update):
    data = (
        await ds_explorer.client.get(f"/-/api.json?database=data&table={table}")
    ).json()
    endpoints = _explorer_endpoints(data)
    assert endpoints["One row"]["path"] == f"/data/{table}/{row_path}.json"
    assert endpoints["Update"]["path"] == f"/data/{table}/{row_path}/-/update"
    assert endpoints["Update"]["json"] == {"update": update}


async def test_api_explorer_update_example_leaves_out_binary(ds_explorer):
    await ds_explorer.get_database("data").execute_write(
        "delete from docs where id = 2"
    )
    data = (await ds_explorer.client.get("/-/api.json?database=data&table=docs")).json()
    assert _explorer_endpoints(data)["Update"]["json"] == {"update": {"title": "Five"}}


async def test_api_explorer_immutable_table(ds_explorer):
    data = (await ds_explorer.client.get("/-/api.json?database=frozen&table=t")).json()
    # Only the APIs that do not write to the database file
    assert [group["title"] for group in data["groups"]] == [
        "Reading rows",
        "Changing the table",
    ]
    assert [e["title"] for e in data["groups"][1]["endpoints"]] == [
        "Set column type",
        "Set label column",
    ]


async def test_api_explorer_view(ds_explorer):
    data = (
        await ds_explorer.client.get("/-/api.json?database=data&table=titles")
    ).json()
    assert data["target"]["kind"] == "view"
    endpoints = _explorer_endpoints(data)
    assert [(e["method"], e["path"]) for e in endpoints.values()] == [
        ("GET", "/data/titles.json"),
        ("GET", "/data/titles.json?_size=5&_shape=array"),
        ("GET", "/data/titles.json?_size=0&_extra=count&_extra=columns"),
        ("GET", "/data/titles/-/column-values?column=title"),
    ]
    for endpoint in endpoints.values():
        response = await ds_explorer.client.get(endpoint["path"])
        assert response.status_code == 200, endpoint["path"]


async def test_api_explorer_stored_queries(ds_explorer):
    client = ds_explorer.client
    data = (await client.get("/-/api.json?database=data&query=by_title")).json()
    assert data["target"]["kind"] == "query"
    assert data["target"]["url"] == "/data/by_title"
    (run,) = _explorer_endpoints(data).values()
    assert (run["method"], run["path"]) == ("GET", "/data/by_title.json?title=")
    assert (await client.get(run["path"])).status_code == 200

    data = (await client.get("/-/api.json?database=data&query=add_doc")).json()
    (run,) = _explorer_endpoints(data).values()
    assert (run["method"], run["path"]) == ("POST", "/data/add_doc")
    assert run["json"] == {"title": "", "_json": 1}
    html = (await client.get("/-/api?database=data&query=add_doc")).text
    assert '<span class="kind">stored query</span>' in html


@pytest.mark.parametrize(
    "path,error",
    (
        ("database=nope", "Database not found"),
        ("database=nope&table=docs", "Database not found"),
        ("database=data&table=nope", "Table not found"),
        ("database=data&query=nope", "Query not found"),
        # These exist, but anonymous users cannot see them
        ("database=data&table=secret", "Table not found"),
        ("database=data&query=hidden", "Query not found"),
    ),
)
async def test_api_explorer_not_found(ds_explorer, path, error):
    response = await ds_explorer.client.get(f"/-/api.json?{path}")
    assert response.status_code == 404
    assert response.json() == {"ok": False, "error": error}
    response = await ds_explorer.client.get(f"/-/api?{path}")
    assert response.status_code == 404
    assert f'<p class="problem">{error}.' in response.text
    assert 'class="endpoint-request"' not in response.text
    if "nope" not in path:
        response = await ds_explorer.client.get(
            f"/-/api.json?{path}", actor={"id": "root"}
        )
        assert response.status_code == 200


async def test_api_explorer_endpoint_builders(ds_explorer):
    from datasette.api_explorer import ENDPOINT_BUILDERS, Endpoint

    def extra(target):
        return [
            Endpoint(
                "From a plugin",
                "GET",
                f"/{target.database}/{target.name}/-/extra",
                "Extra",
                "An endpoint that was added.",
                ("drop-table",),
            )
        ]

    ENDPOINT_BUILDERS["table"].append(extra)
    try:
        data = (
            await ds_explorer.client.get("/-/api.json?database=data&table=docs")
        ).json()
    finally:
        ENDPOINT_BUILDERS["table"].remove(extra)
    assert data["groups"][-1] == {
        "title": "From a plugin",
        "endpoints": [
            {
                "group": "From a plugin",
                "method": "GET",
                "path": "/data/docs/-/extra",
                "title": "Extra",
                "description": "An endpoint that was added.",
                "actions": ["drop-table"],
                "allowed": False,
                "docs": None,
            }
        ],
    }


async def test_api_explorer_send_as_options(ds_explorer):
    anonymous = (await ds_explorer.client.get("/-/api")).text
    # By default all three are listed, but the first needs someone to be signed in
    assert 'name="send_as" value="you" disabled' in anonymous
    assert "you are not signed in" in anonymous
    assert 'name="send_as" value="nobody" checked' in anonymous
    assert 'name="send_as" value="token"' in anonymous
    signed_in = (await ds_explorer.client.get("/-/api", actor={"id": "root"})).text
    assert 'name="send_as" value="you" checked' in signed_in
    assert 'name="send_as" value="nobody">' in signed_in


@pytest.mark.parametrize("actor", [None, {"id": "user"}])
async def test_api_explorer_signed_tokens_disabled(actor):
    ds = Datasette(memory=True, settings={"allow_signed_tokens": False})
    response = await ds.client.get("/-/api", actor=actor)
    assert response.status_code == 200
    assert 'name="send_as" value="token"' not in response.text
    assert 'id="api-token"' not in response.text
    selected = "you" if actor else "nobody"
    assert f'name="send_as" value="{selected}" checked' in response.text


async def test_api_explorer_actions_for_describing_tokens(ds_explorer):
    html = (await ds_explorer.client.get("/-/api")).text
    actions = json.loads(
        html.split('id="api-explorer-actions">')[1].split("</script>")[0]
    )
    by_name = {action["name"]: action for action in actions}
    assert by_name["view-table"]["abbr"] == "vt"
    assert by_name["insert-row"]["description"]
    assert set(by_name["view-table"]) == {"name", "abbr", "description"}


@pytest.mark.parametrize(
    "content_type",
    (
        "application/json",
        "application/json; charset=utf-8",
    ),
)
async def test_insert_row(ds_write, content_type):
    token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/docs/-/insert",
        json={"row": {"title": "Test", "score": 1.2, "age": 5}},
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": content_type,
        },
    )
    expected_row = {"id": 1, "title": "Test", "score": 1.2, "age": 5}
    assert response.status_code == 201
    assert response.json()["ok"] is True
    assert response.json()["rows"] == [expected_row]
    rows = (await ds_write.get_database("data").execute("select * from docs")).dicts()
    assert rows[0] == expected_row
    # Analytics event
    event = last_event(ds_write)
    assert event.name == "insert-rows"
    assert event.num_rows == 1
    assert event.database == "data"
    assert event.table == "docs"
    assert not event.ignore
    assert not event.replace


async def test_insert_row_alter(ds_write):
    token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/docs/-/insert",
        json={
            "row": {"title": "Test", "score": 1.2, "age": 5, "extra": "extra"},
            "alter": True,
        },
        headers=_headers(token),
    )
    assert response.status_code == 201
    assert response.json()["ok"] is True
    assert response.json()["rows"][0]["extra"] == "extra"
    # Analytics event
    event = last_event(ds_write)
    assert event.name == "alter-table"
    assert "extra" not in event.before_schema
    assert "extra" in event.after_schema


@pytest.mark.parametrize("return_rows", (True, False))
async def test_insert_rows(ds_write, return_rows):
    token = write_token(ds_write)
    data = {"rows": [{"title": f"Test {i}", "score": 1.0, "age": 5} for i in range(20)]}
    if return_rows:
        data["return"] = True
    response = await ds_write.client.post(
        "/data/docs/-/insert",
        json=data,
        headers=_headers(token),
    )
    assert response.status_code == 201

    # Analytics event
    event = last_event(ds_write)
    assert event.name == "insert-rows"
    assert event.num_rows == 20
    assert event.database == "data"
    assert event.table == "docs"
    assert not event.ignore
    assert not event.replace

    actual_rows = (
        await ds_write.get_database("data").execute("select * from docs")
    ).dicts()
    assert len(actual_rows) == 20
    assert actual_rows == [
        {"id": i + 1, "title": f"Test {i}", "score": 1.0, "age": 5} for i in range(20)
    ]
    assert response.json()["ok"] is True
    if return_rows:
        assert response.json()["rows"] == actual_rows
        assert response.json()["row_paths"] == [str(i + 1) for i in range(20)]
    else:
        assert "row_paths" not in response.json()


@pytest.mark.parametrize(
    "create_sql,rows,expected",
    (
        # A compound primary key, tilde-encoded
        (
            "create table t (a text, b text, primary key (a, b))",
            [{"a": "x/y", "b": "z"}, {"a": "", "b": "q"}],
            ["x~2Fy,z", "$empty,q"],
        ),
        # No primary key: the rowid
        ("create table t (name text)", [{"name": "one"}, {"name": "two"}], ["1", "2"]),
        # A key column with no declared type needs its numbers typed, and a
        # binary key is hex
        (
            "create table t (k primary key, name text) without rowid",
            [
                {"k": 5, "name": "int"},
                {"k": {"$base64": True, "encoded": "AP8="}, "name": "blob"},
            ],
            ["i:5", "b:00ff"],
        ),
    ),
)
@pytest.mark.parametrize("upsert", (False, True))
async def test_insert_and_upsert_return_row_paths(
    tmp_path, create_sql, rows, expected, upsert
):
    if upsert and "primary key" not in create_sql:
        pytest.skip("upsert needs a primary key")
    db_path = str(tmp_path / "data.db")
    conn = sqlite3.connect(db_path)
    conn.execute(create_sql)
    conn.close()
    ds = Datasette([db_path])
    ds.root_enabled = True
    try:
        response = await ds.client.post(
            "/data/t/-/{}".format("upsert" if upsert else "insert"),
            json={"rows": rows, "return": True},
            headers=_headers(write_token(ds)),
        )
        assert response.status_code == (200 if upsert else 201), response.text
        data = response.json()
        assert sorted(data["row_paths"]) == sorted(expected)
        assert len(data["row_paths"]) == len(data["rows"])
        # Each one is the path of that row's page, in the order of rows
        for row, row_path in zip(data["rows"], data["row_paths"]):
            fetched = await ds.client.get(
                f"/data/t/{row_path}.json", headers=_headers(write_token(ds))
            )
            assert fetched.status_code == 200, row_path
            assert fetched.json()["row"] == row
    finally:
        ds.close()


async def test_insert_rows_post_body_too_large(tmp_path_factory):
    db_path = str(tmp_path_factory.mktemp("dbs") / "data.db")
    conn = sqlite3.connect(db_path)
    conn.execute("create table docs (id integer primary key, title text)")
    conn.close()
    ds = Datasette([db_path], settings={"max_post_body_bytes": 100})
    ds.root_enabled = True
    token = write_token(ds)
    response = await ds.client.post(
        "/data/docs/-/insert",
        json={"rows": [{"title": "x" * 200}]},
        headers=_headers(token),
    )
    assert response.status_code == 413
    assert response.json() == error_body(
        ["Request body exceeded maximum size of 100 bytes"], 413
    )
    # A small body should still work
    response2 = await ds.client.post(
        "/data/docs/-/insert",
        json={"row": {"title": "hi"}},
        headers=_headers(token),
    )
    assert response2.status_code == 201
    ds.close()


@pytest.mark.parametrize(
    "path,input,special_case,expected_status,expected_errors",
    (
        (
            "/data2/docs/-/insert",
            {},
            None,
            404,
            ["Database not found"],
        ),
        (
            "/data/docs2/-/insert",
            {},
            None,
            404,
            ["Table not found"],
        ),
        (
            "/data/docs/-/insert",
            {"rows": [{"title": "Test"} for i in range(10)]},
            "bad_token",
            401,
            ["Invalid token signature"],
        ),
        (
            "/data/docs/-/insert",
            {},
            "invalid_json",
            400,
            [
                "Invalid JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
            ],
        ),
        (
            "/data/docs/-/insert",
            [],
            None,
            400,
            ["JSON must be a dictionary"],
        ),
        (
            "/data/docs/-/insert",
            {"row": "blah"},
            None,
            400,
            ['"row" must be a dictionary'],
        ),
        (
            "/data/docs/-/insert",
            {"blah": "blah"},
            None,
            400,
            ['JSON must have one or other of "row" or "rows"'],
        ),
        (
            "/data/docs/-/insert",
            {"rows": "blah"},
            None,
            400,
            ['"rows" must be a list'],
        ),
        (
            "/data/docs/-/insert",
            {"rows": ["blah"]},
            None,
            400,
            ['"rows" must be a list of dictionaries'],
        ),
        (
            "/data/docs/-/insert",
            {"rows": [{"title": "Test"} for i in range(101)]},
            None,
            400,
            ["Too many rows, maximum allowed is 100"],
        ),
        (
            "/data/docs/-/insert",
            {"rows": [{"id": 1, "title": "Test"}, {"id": 2, "title": "Test"}]},
            "duplicate_id",
            400,
            ["UNIQUE constraint failed: docs.id"],
        ),
        (
            "/data/docs/-/insert",
            {"rows": [{"title": "Test"}], "ignore": True, "replace": True},
            None,
            400,
            ['Cannot use "ignore" and "replace" at the same time'],
        ),
        (
            # Replace is not allowed if you don't have update-row
            "/data/docs/-/insert",
            {"rows": [{"title": "Test"}], "replace": True},
            "insert-but-not-update",
            403,
            ['Permission denied: need update-row to use "replace"'],
        ),
        (
            "/data/docs/-/insert",
            {"rows": [{"title": "Test"}], "invalid_param": True},
            None,
            400,
            ['Invalid parameter: "invalid_param"'],
        ),
        (
            "/data/docs/-/insert",
            {"rows": [{"title": "Test"}], "one": True, "two": True},
            None,
            400,
            ['Invalid parameter: "one", "two"'],
        ),
        (
            "/immutable/docs/-/insert",
            {"rows": [{"title": "Test"}]},
            None,
            403,
            ["Database is immutable"],
        ),
        # Validate columns of each row
        (
            "/data/docs/-/insert",
            {"rows": [{"title": "Test", "bad": 1, "worse": 2} for i in range(2)]},
            None,
            400,
            [
                "Row 0 has invalid columns: bad, worse",
                "Row 1 has invalid columns: bad, worse",
            ],
        ),
        ## UPSERT ERRORS:
        (
            "/immutable/docs/-/upsert",
            {"rows": [{"title": "Test"}]},
            None,
            403,
            ["Database is immutable"],
        ),
        (
            "/data/badtable/-/upsert",
            {"rows": [{"title": "Test"}]},
            None,
            404,
            ["Table not found"],
        ),
        # missing primary key
        (
            "/data/docs/-/upsert",
            {"rows": [{"title": "Missing PK"}]},
            None,
            400,
            ['Row 0 is missing primary key column(s): "id"'],
        ),
        # null primary key
        (
            "/data/docs/-/upsert",
            {"rows": [{"id": None, "title": "Null PK"}]},
            None,
            400,
            ['Row 0 has null primary key column(s): "id"'],
        ),
        # Upsert does not support ignore or replace
        (
            "/data/docs/-/upsert",
            {"rows": [{"id": 1, "title": "Bad"}], "ignore": True},
            None,
            400,
            ["Upsert does not support ignore or replace"],
        ),
        # Upsert permissions
        (
            "/data/docs/-/upsert",
            {"rows": [{"id": 1, "title": "Disallowed"}]},
            "insert-but-not-update",
            403,
            ["Permission denied: need both insert-row and update-row"],
        ),
        (
            "/data/docs/-/upsert",
            {"rows": [{"id": 1, "title": "Disallowed"}]},
            "update-but-not-insert",
            403,
            ["Permission denied: need both insert-row and update-row"],
        ),
        # Alter table forbidden without alter permission
        (
            "/data/docs/-/upsert",
            {"rows": [{"id": 1, "title": "One", "extra": "extra"}], "alter": True},
            "update-and-insert-but-no-alter",
            403,
            ["Permission denied for alter-table"],
        ),
    ),
)
async def test_insert_or_upsert_row_errors(
    ds_write, path, input, special_case, expected_status, expected_errors
):
    token_permissions = []
    if special_case == "insert-but-not-update":
        token_permissions = ["ir", "vi"]
    if special_case == "update-but-not-insert":
        token_permissions = ["ur", "vi"]
    if special_case == "update-and-insert-but-no-alter":
        token_permissions = ["ur", "ir"]
    token = write_token(ds_write, permissions=token_permissions)
    if special_case == "duplicate_id":
        await ds_write.get_database("data").execute_write(
            "insert into docs (id) values (1)"
        )
    if special_case == "bad_token":
        token += "bad"
    kwargs = {
        "json": input,
        "headers": {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    }

    if special_case != "bad_token":
        actor_response = (
            await ds_write.client.get("/-/actor.json", headers=kwargs["headers"])
        ).json()
        assert set((actor_response["actor"] or {}).get("_r", {}).get("a") or []) == set(
            token_permissions
        )

    if special_case == "invalid_json":
        del kwargs["json"]
        kwargs["content"] = "{bad json"
    before_count = (
        await ds_write.get_database("data").execute("select count(*) from docs")
    ).rows[0][0] == 0
    response = await ds_write.client.post(
        path,
        **kwargs,
    )
    assert response.status_code == expected_status
    assert response.json()["ok"] is False
    assert response.json()["errors"] == expected_errors
    # Check that no rows were inserted
    after_count = (
        await ds_write.get_database("data").execute("select count(*) from docs")
    ).rows[0][0] == 0
    assert before_count == after_count


@pytest.mark.parametrize("allowed", (True, False))
async def test_upsert_permissions_per_table(ds_write, allowed):
    # https://github.com/simonw/datasette/issues/2262
    token = "dstok_{}".format(
        ds_write.sign(
            {
                "a": "root",
                "token": "dstok",
                "t": int(time.time()),
                "_r": {
                    "r": {
                        "data": {
                            "docs" if allowed else "other": ["ir", "ur"],
                        }
                    }
                },
            },
            namespace="token",
        )
    )
    response = await ds_write.client.post(
        "/data/docs/-/upsert",
        json={"rows": [{"id": 1, "title": "One"}]},
        headers={
            "Authorization": f"Bearer {token}",
        },
    )
    if allowed:
        assert response.status_code == 200
        assert response.json()["ok"] is True
    else:
        assert response.status_code == 403


@pytest.mark.parametrize(
    "ignore,replace,expected_rows",
    (
        (
            True,
            False,
            [
                {"id": 1, "title": "Exists", "score": None, "age": None},
            ],
        ),
        (
            False,
            True,
            [
                {"id": 1, "title": "One", "score": None, "age": None},
            ],
        ),
    ),
)
@pytest.mark.parametrize("should_return", (True, False))
async def test_insert_ignore_replace(
    ds_write, ignore, replace, expected_rows, should_return
):
    await ds_write.get_database("data").execute_write(
        "insert into docs (id, title) values (1, 'Exists')"
    )
    token = write_token(ds_write)
    data = {"rows": [{"id": 1, "title": "One"}]}
    if ignore:
        data["ignore"] = True
    if replace:
        data["replace"] = True
    if should_return:
        data["return"] = True
    response = await ds_write.client.post(
        "/data/docs/-/insert",
        json=data,
        headers=_headers(token),
    )
    assert response.status_code == 201

    # Analytics event
    event = last_event(ds_write)
    assert event.name == "insert-rows"
    assert event.num_rows == 1
    assert event.database == "data"
    assert event.table == "docs"
    assert event.ignore == ignore
    assert event.replace == replace

    actual_rows = (
        await ds_write.get_database("data").execute("select * from docs")
    ).dicts()

    assert actual_rows == expected_rows
    assert response.json()["ok"] is True
    if should_return:
        assert response.json()["rows"] == expected_rows


PK_EDGE_CASE_TABLES = """
create table text_pk (id text primary key, title text);
create table compound_pk (a text, b integer, title text, primary key (a, b));
create table rowid_only (title text);
create table without_rowid (id text primary key, title text) without rowid;
create table compound_without_rowid (
    a text, b integer, title text, primary key (a, b)
) without rowid;
"""


@pytest.mark.parametrize(
    "table,select,steps,expected_rows_after",
    (
        pytest.param(
            "docs",
            "select id, title from docs",
            (
                # An explicit value can be provided for an integer primary key
                ({"row": {"id": 10, "title": "Ten"}}, 201, [(10, "Ten", None, None)]),
                # ... and automatic values then continue from there
                ({"row": {"title": "Auto"}}, 201, [(11, "Auto", None, None)]),
                (
                    {"row": {"id": 10, "title": "Dupe"}},
                    400,
                    "UNIQUE constraint failed: docs.id",
                ),
            ),
            [(10, "Ten"), (11, "Auto")],
            id="integer_pk",
        ),
        pytest.param(
            "text_pk",
            "select id, title from text_pk",
            (
                ({"row": {"id": "a", "title": "A"}}, 201, [("a", "A")]),
                (
                    {
                        "rows": [{"id": "b", "title": "B"}, {"id": "c", "title": "C"}],
                        "return": True,
                    },
                    201,
                    [("b", "B"), ("c", "C")],
                ),
                (
                    {"row": {"id": "a", "title": "Dupe"}},
                    400,
                    "UNIQUE constraint failed: text_pk.id",
                ),
                ({"row": {"id": "a", "title": "Ignored"}, "ignore": True}, 201, None),
                (
                    {"row": {"id": "a", "title": "Replaced"}, "replace": True},
                    201,
                    [("a", "Replaced")],
                ),
            ),
            [("a", "Replaced"), ("b", "B"), ("c", "C")],
            id="text_pk",
        ),
        pytest.param(
            "compound_pk",
            "select a, b, title from compound_pk",
            (
                ({"row": {"a": "x", "b": 1, "title": "X1"}}, 201, [("x", 1, "X1")]),
                (
                    {
                        "rows": [
                            {"a": "x", "b": 2, "title": "X2"},
                            {"a": "y", "b": 1, "title": "Y1"},
                        ],
                        "return": True,
                    },
                    201,
                    [("x", 2, "X2"), ("y", 1, "Y1")],
                ),
                # Both columns have to match to count as a conflict
                (
                    {"row": {"a": "x", "b": 1, "title": "Dupe"}},
                    400,
                    "UNIQUE constraint failed: compound_pk.a, compound_pk.b",
                ),
                (
                    {"row": {"a": "x", "b": 1, "title": "Ignored"}, "ignore": True},
                    201,
                    None,
                ),
                (
                    {"row": {"a": "x", "b": 1, "title": "Replaced"}, "replace": True},
                    201,
                    [("x", 1, "Replaced")],
                ),
            ),
            [("x", 1, "Replaced"), ("x", 2, "X2"), ("y", 1, "Y1")],
            id="compound_pk",
        ),
        pytest.param(
            "rowid_only",
            "select rowid, title from rowid_only",
            (
                # Returned rows include the rowid that was assigned
                ({"row": {"title": "One"}}, 201, [(1, "One")]),
                (
                    {"rows": [{"title": "Two"}, {"title": "Three"}], "return": True},
                    201,
                    [(2, "Two"), (3, "Three")],
                ),
                # The rowid can be set explicitly
                ({"row": {"rowid": 10, "title": "Ten"}}, 201, [(10, "Ten")]),
                ({"row": {"title": "Eleven"}}, 201, [(11, "Eleven")]),
                (
                    {"row": {"rowid": 10, "title": "Dupe"}},
                    400,
                    "UNIQUE constraint failed: rowid_only.rowid",
                ),
                ({"row": {"rowid": 10, "title": "Ignored"}, "ignore": True}, 201, None),
                (
                    {"row": {"rowid": 10, "title": "Replaced"}, "replace": True},
                    201,
                    [(10, "Replaced")],
                ),
            ),
            [(1, "One"), (2, "Two"), (3, "Three"), (10, "Replaced"), (11, "Eleven")],
            id="rowid_only",
        ),
        pytest.param(
            "without_rowid",
            "select id, title from without_rowid",
            (
                ({"row": {"id": "a", "title": "A"}}, 201, [("a", "A")]),
                (
                    {
                        "rows": [{"id": "b", "title": "B"}, {"id": "c", "title": "C"}],
                        "return": True,
                    },
                    201,
                    [("b", "B"), ("c", "C")],
                ),
                ({"rows": [{"id": "d", "title": "D"}]}, 201, None),
                # WITHOUT ROWID primary keys are always NOT NULL
                (
                    {"row": {"title": "No primary key"}},
                    400,
                    "NOT NULL constraint failed: without_rowid.id",
                ),
                (
                    {"row": {"id": "a", "title": "Dupe"}},
                    400,
                    "UNIQUE constraint failed: without_rowid.id",
                ),
                (
                    {"row": {"id": "a", "title": "Replaced"}, "replace": True},
                    201,
                    [("a", "Replaced")],
                ),
            ),
            [("a", "Replaced"), ("b", "B"), ("c", "C"), ("d", "D")],
            id="without_rowid",
        ),
        pytest.param(
            "compound_without_rowid",
            "select a, b, title from compound_without_rowid",
            (
                ({"row": {"a": "x", "b": 1, "title": "X1"}}, 201, [("x", 1, "X1")]),
                (
                    {
                        "rows": [
                            {"a": "x", "b": 2, "title": "X2"},
                            {"a": "y", "b": 1, "title": "Y1"},
                        ],
                        "return": True,
                    },
                    201,
                    [("x", 2, "X2"), ("y", 1, "Y1")],
                ),
                (
                    {"row": {"a": "x", "title": "Missing b"}},
                    400,
                    "NOT NULL constraint failed: compound_without_rowid.b",
                ),
                (
                    {"row": {"a": "x", "b": 1, "title": "Dupe"}},
                    400,
                    "UNIQUE constraint failed: compound_without_rowid.a, compound_without_rowid.b",
                ),
                (
                    {"row": {"a": "x", "b": 1, "title": "Replaced"}, "replace": True},
                    201,
                    [("x", 1, "Replaced")],
                ),
            ),
            [("x", 1, "Replaced"), ("x", 2, "X2"), ("y", 1, "Y1")],
            id="compound_without_rowid",
        ),
    ),
)
async def test_insert_primary_key_edge_cases(
    ds_write, table, select, steps, expected_rows_after
):
    # https://github.com/simonw/datasette/issues/1873
    # Each step is (request body, expected status, expected) where expected
    # is an error string, a list of returned rows as tuples, or None to
    # skip checking the returned rows
    db = ds_write.get_database("data")
    await db.execute_write_script(PK_EDGE_CASE_TABLES)
    token = write_token(ds_write)
    for body, expected_status, expected in steps:
        response = await ds_write.client.post(
            f"/data/{table}/-/insert",
            json=body,
            headers=_headers(token),
        )
        data = response.json()
        assert response.status_code == expected_status, (body, data)
        if expected_status == 400:
            assert data["ok"] is False
            assert data["errors"] == [expected]
        else:
            assert data["ok"] is True
            if expected is not None:
                assert [tuple(row.values()) for row in data["rows"]] == expected
    rows_after = [
        tuple(row) for row in (await db.execute(select + " order by 1, 2")).rows
    ]
    assert rows_after == expected_rows_after


@pytest.mark.parametrize(
    "initial,input,expected_rows",
    (
        (
            # Simple primary key update
            {"rows": [{"id": 1, "title": "One"}], "pk": "id"},
            {"rows": [{"id": 1, "title": "Two"}]},
            [
                {"id": 1, "title": "Two"},
            ],
        ),
        (
            # Multiple rows update one of them
            {
                "rows": [{"id": 1, "title": "One"}, {"id": 2, "title": "Two"}],
                "pk": "id",
            },
            {"rows": [{"id": 1, "title": "Three"}]},
            [
                {"id": 1, "title": "Three"},
                {"id": 2, "title": "Two"},
            ],
        ),
        (
            # rowid update
            {"rows": [{"title": "One"}]},
            {"rows": [{"rowid": 1, "title": "Two"}]},
            [
                {"rowid": 1, "title": "Two"},
            ],
        ),
        (
            # Compound primary key update
            {"rows": [{"id": 1, "title": "One", "score": 1}], "pks": ["id", "score"]},
            {"rows": [{"id": 1, "title": "Two", "score": 1}]},
            [
                {"id": 1, "title": "Two", "score": 1},
            ],
        ),
        (
            # Upsert with an alter
            {"rows": [{"id": 1, "title": "One"}], "pk": "id"},
            {"rows": [{"id": 1, "title": "Two", "extra": "extra"}], "alter": True},
            [{"id": 1, "title": "Two", "extra": "extra"}],
        ),
    ),
)
@pytest.mark.parametrize("should_return", (False, True))
async def test_upsert(ds_write, initial, input, expected_rows, should_return):
    token = write_token(ds_write)
    # Insert initial data
    initial["table"] = "upsert_test"
    create_response = await ds_write.client.post(
        "/data/-/create",
        json=initial,
        headers=_headers(token),
    )
    assert create_response.status_code == 201
    if should_return:
        input["return"] = True
    response = await ds_write.client.post(
        "/data/upsert_test/-/upsert",
        json=input,
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True

    # Analytics event
    event = last_event(ds_write)
    assert event.database == "data"
    assert event.table == "upsert_test"
    if input.get("alter"):
        assert event.name == "alter-table"
        assert "extra" in event.after_schema
    else:
        assert event.name == "upsert-rows"
        assert event.num_rows == 1

    if should_return:
        # We only expect it to return rows corresponding to those we sent
        expected_returned_rows = expected_rows[: len(input["rows"])]
        assert response.json()["rows"] == expected_returned_rows
    # Check the database too
    actual_rows = (
        await ds_write.client.get("/data/upsert_test.json?_shape=array")
    ).json()
    assert actual_rows == expected_rows
    # Drop the upsert_test table
    await ds_write.get_database("data").execute_write("drop table upsert_test")


async def _insert_row(ds):
    insert_response = await ds.client.post(
        "/data/docs/-/insert",
        json={"row": {"title": "Row one", "score": 1.2, "age": 5}, "return": True},
        headers=_headers(write_token(ds)),
    )
    assert insert_response.status_code == 201
    return insert_response.json()["rows"][0]["id"]


@pytest.mark.parametrize("scenario", ("no_token", "no_perm", "bad_table"))
async def test_delete_row_errors(ds_write, scenario):
    if scenario == "no_token":
        token = "bad_token"
    elif scenario == "no_perm":
        token = write_token(ds_write, actor_id="not-root")
    else:
        token = write_token(ds_write)

    pk = await _insert_row(ds_write)

    path = "/data/{}/{}/-/delete".format(
        "docs" if scenario != "bad_table" else "bad_table", pk
    )
    response = await ds_write.client.post(
        path,
        headers=_headers(token),
    )
    assert response.status_code == 403 if scenario in ("no_token", "bad_token") else 404
    assert response.json()["ok"] is False
    assert (
        response.json()["errors"] == ["Permission denied"]
        if scenario == "no_token"
        else ["Table not found"]
    )
    assert len((await ds_write.client.get("/data/docs.json?_shape=array")).json()) == 1


@pytest.mark.parametrize(
    "table,row_for_create,pks,delete_path,expected_pks",
    (
        ("rowid_table", {"name": "rowid row"}, None, None, None),
        ("pk_table", {"id": 1, "name": "ID table"}, "id", "1", [1]),
        (
            "compound_pk_table",
            {"type": "article", "key": "k"},
            ["type", "key"],
            "article,k",
            ["article", "k"],
        ),
    ),
)
async def test_delete_row(
    ds_write, table, row_for_create, pks, delete_path, expected_pks
):
    # First create the table with that example row
    create_data = {
        "table": table,
        "row": row_for_create,
    }
    if pks:
        if isinstance(pks, str):
            create_data["pk"] = pks
        else:
            create_data["pks"] = pks
    create_response = await ds_write.client.post(
        "/data/-/create",
        json=create_data,
        headers=_headers(write_token(ds_write)),
    )
    assert create_response.status_code == 201, create_response.json()
    # Should be a single row
    assert (
        await ds_write.client.get(
            f"/data/-/query.json?_shape=arrayfirst&sql=select+count(*)+from+{table}"
        )
    ).json() == [1]
    # Now delete the row
    if delete_path is None:
        # Special case for that rowid table
        delete_path = (
            await ds_write.client.get(
                f"/data/-/query.json?_shape=arrayfirst&sql=select+rowid+from+{table}"
            )
        ).json()[0]
        if expected_pks is None:
            expected_pks = [delete_path]

    delete_response = await ds_write.client.post(
        f"/data/{table}/{delete_path}/-/delete",
        headers=_headers(write_token(ds_write)),
    )
    assert delete_response.status_code == 200

    # Analytics event
    event = last_event(ds_write)
    assert event.name == "delete-row"
    assert event.database == "data"
    assert event.table == table
    assert event.pks == expected_pks
    assert [type(v) for v in event.pks] == [type(v) for v in expected_pks]
    assert (
        await ds_write.client.get(
            f"/data/-/query.json?_shape=arrayfirst&sql=select+count(*)+from+{table}"
        )
    ).json() == [0]


@pytest.mark.parametrize(
    "scenario", ("no_token", "no_perm", "bad_table", "cannot_alter")
)
async def test_update_row_check_permission(ds_write, scenario):
    if scenario == "no_token":
        token = "bad_token"
    elif scenario == "no_perm":
        token = write_token(ds_write, actor_id="not-root")
    elif scenario == "cannot_alter":
        # update-row but no alter-table:
        token = write_token(ds_write, permissions=["ur"])
    else:
        token = write_token(ds_write)

    pk = await _insert_row(ds_write)

    path = "/data/{}/{}/-/update".format(
        "docs" if scenario != "bad_table" else "bad_table", pk
    )

    json_body = {"update": {"title": "New title"}}
    if scenario == "cannot_alter":
        json_body["alter"] = True

    response = await ds_write.client.post(
        path,
        json=json_body,
        headers=_headers(token),
    )
    assert response.status_code == 403 if scenario in ("no_token", "bad_token") else 404
    assert response.json()["ok"] is False
    assert (
        response.json()["errors"] == ["Permission denied"]
        if scenario == "no_token"
        else ["Table not found"]
    )


async def test_update_row_invalid_key(ds_write):
    token = write_token(ds_write)

    pk = await _insert_row(ds_write)

    path = f"/data/docs/{pk}/-/update"
    response = await ds_write.client.post(
        path,
        json={"update": {"title": "New title"}, "bad_key": 1},
        headers=_headers(token),
    )
    assert response.status_code == 400
    assert response.json() == {
        "ok": False,
        "error": "Invalid keys: bad_key",
        "errors": ["Invalid keys: bad_key"],
        "status": 400,
    }


async def test_update_row_alter(ds_write):
    token = write_token(ds_write, permissions=["ur", "at"])
    pk = await _insert_row(ds_write)
    path = f"/data/docs/{pk}/-/update"
    response = await ds_write.client.post(
        path,
        json={"update": {"title": "New title", "extra": "extra"}, "alter": True},
        headers=_headers(token),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}


async def test_alter_table_operations(ds_write):
    token = write_token(ds_write, permissions=["at"])
    db = ds_write.get_database("data")
    before_schema = await db.execute_fn(
        lambda conn: conn.execute(
            "select sql from sqlite_master where type = 'table' and name = 'docs'"
        ).fetchone()[0]
    )

    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={
            "operations": [
                {
                    "op": "add_column",
                    "args": {
                        "name": "slug",
                        "type": "text",
                        "not_null": True,
                        "default": "",
                    },
                },
                {
                    "op": "add_column",
                    "args": {
                        "name": "created",
                        "type": "text",
                        "default_expr": "current_timestamp",
                    },
                },
                {
                    "op": "add_column",
                    "args": {
                        "name": "literal_default",
                        "type": "text",
                        "default": "hello)",
                    },
                },
                {"op": "rename_column", "args": {"name": "title", "to": "headline"}},
                {
                    "op": "alter_column",
                    "args": {"name": "age", "type": "text", "default": "0"},
                },
                {"op": "drop_column", "args": {"name": "score"}},
                {
                    "op": "reorder_columns",
                    "args": {
                        "columns": [
                            "id",
                            "headline",
                            "slug",
                            "created",
                            "literal_default",
                            "age",
                        ]
                    },
                },
                {"op": "set_primary_key", "args": {"columns": ["id"]}},
            ]
        },
        headers=_headers(token),
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["database"] == "data"
    assert data["table"] == "docs"
    assert data["altered"] is True
    assert data["operations_applied"] == 8
    assert data["before_schema"] == before_schema
    assert "headline" in data["schema"]
    assert "score" not in data["schema"]
    assert "DEFAULT CURRENT_TIMESTAMP" in data["schema"]
    assert "DEFAULT 'hello)'" in data["schema"]

    columns = (
        await db.execute("select * from pragma_table_info('docs') order by cid")
    ).dicts()
    assert [column["name"] for column in columns] == [
        "id",
        "headline",
        "slug",
        "created",
        "literal_default",
        "age",
    ]
    assert columns[0]["pk"] == 1
    assert columns[2]["notnull"] == 1
    assert columns[2]["dflt_value"] == "''"
    assert columns[3]["dflt_value"] == "CURRENT_TIMESTAMP"
    assert columns[4]["dflt_value"] == "'hello)'"
    assert columns[5]["type"] == "TEXT"
    assert columns[5]["dflt_value"] == "'0'"

    event = last_event(ds_write)
    assert event.name == "alter-table"
    assert event.database == "data"
    assert event.table == "docs"
    assert event.before_schema == before_schema
    assert event.after_schema == data["schema"]


@pytest.mark.parametrize(
    "default_expr,minimum_value,expected_schema",
    (
        (
            "current_unixtime",
            1_600_000_000,
            "strftime('%s', 'now')",
        ),
        (
            "current_unixtime_ms",
            1_600_000_000_000,
            "julianday('now')",
        ),
    ),
)
async def test_alter_table_integer_default_expr(
    ds_write, default_expr, minimum_value, expected_schema
):
    token = write_token(ds_write, permissions=["at"])
    db = ds_write.get_database("data")
    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={
            "operations": [
                {
                    "op": "add_column",
                    "args": {
                        "name": "created",
                        "type": "integer",
                        "default_expr": default_expr,
                    },
                }
            ]
        },
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert expected_schema in data["schema"]

    columns = await db.execute("select * from pragma_table_info('docs')")
    created_column = next(
        column for column in columns.dicts() if column["name"] == "created"
    )
    assert created_column["type"] == "INTEGER"
    assert expected_schema in created_column["dflt_value"]

    row = await db.execute_write_fn(
        lambda conn: _insert_and_fetch_created(
            conn, "docs", "insert into docs (title) values ('with default')"
        )
    )
    assert row[0] > minimum_value
    assert row[1] == "integer"


@pytest.mark.skipif(
    sqlite_version() < (3, 26, 0),
    reason="Before SQLite 3.26.0 a rename only updates foreign keys if PRAGMA foreign_keys is on",
)
@pytest.mark.parametrize("legacy_alter_table", (False, True))
async def test_alter_table_rename_table_updates_foreign_keys(
    ds_write, legacy_alter_table
):
    # https://www.sqlite.org/pragma.html#pragma_legacy_alter_table is on by
    # default in the SQLite that ships with macOS, where a rename used to
    # leave foreign keys in other tables pointing at the old name
    token = write_token(ds_write, permissions=["at"])
    db = ds_write.get_database("data")
    await db.execute_write(
        "create table comments (id integer primary key, doc_id integer references docs(id))"
    )
    await db.execute_write(
        "PRAGMA legacy_alter_table = {}".format("ON" if legacy_alter_table else "OFF")
    )

    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={"operations": [{"op": "rename_table", "args": {"to": "documents"}}]},
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text

    foreign_keys = await db.foreign_keys_for_table("comments")
    assert [(fk["column"], fk["other_table"]) for fk in foreign_keys] == [
        ("doc_id", "documents")
    ]
    # The setting is put back the way it was
    setting = await db.execute_write_fn(
        lambda conn: conn.execute("PRAGMA legacy_alter_table").fetchone()[0]
    )
    assert bool(setting) is legacy_alter_table


async def test_alter_table_rename_table(ds_write):
    token = write_token(ds_write, permissions=["at"])
    db = ds_write.get_database("data")
    before_schema = await db.execute_fn(
        lambda conn: conn.execute(
            "select sql from sqlite_master where type = 'table' and name = 'docs'"
        ).fetchone()[0]
    )

    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={
            "operations": [
                {"op": "rename_table", "args": {"to": "documents"}},
            ]
        },
        headers=_headers(token),
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["database"] == "data"
    assert data["table"] == "documents"
    assert data["table_url"].endswith("/data/documents")
    assert data["table_api_url"].endswith("/data/documents.json")
    assert data["altered"] is True
    assert data["operations_applied"] == 1
    assert data["before_schema"] == before_schema
    assert 'CREATE TABLE "documents"' in data["schema"]

    tables = (
        await db.execute(
            "select name from sqlite_master where type = 'table' order by name"
        )
    ).dicts()
    table_names = [table["name"] for table in tables]
    assert "docs" not in table_names
    assert "documents" in table_names

    rename_events = [
        event
        for event in ds_write._tracked_events
        if isinstance(event, RenameTableEvent)
    ]
    assert len(rename_events) == 1
    assert rename_events[0].database == "data"
    assert rename_events[0].old_table == "docs"
    assert rename_events[0].new_table == "documents"


async def test_alter_table_foreign_key_operations(ds_write):
    token = write_token(ds_write, permissions=["at"])
    db = ds_write.get_database("data")
    await db.execute_write("create table owners (id integer primary key)")
    await db.execute_write("create table categories (id integer primary key)")

    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={
            "operations": [
                {"op": "add_column", "args": {"name": "owner_id", "type": "integer"}},
                {
                    "op": "add_foreign_key",
                    "args": {"column": "owner_id", "fk_table": "owners"},
                },
            ]
        },
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["operations_applied"] == 2
    assert_schema_contains(
        '"owner_id" INTEGER REFERENCES "owners"("id")', data["schema"]
    )

    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={
            "operations": [{"op": "drop_foreign_key", "args": {"column": "owner_id"}}]
        },
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert_schema_not_contains('"owner_id" INTEGER REFERENCES', data["schema"])

    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={
            "operations": [
                {
                    "op": "set_foreign_keys",
                    "args": {
                        "foreign_keys": [
                            {
                                "column": "owner_id",
                                "fk_table": "categories",
                                "fk_column": "id",
                            }
                        ]
                    },
                }
            ]
        },
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert_schema_contains(
        '"owner_id" INTEGER REFERENCES "categories"("id")', data["schema"]
    )

    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={"operations": [{"op": "set_foreign_keys", "args": {"foreign_keys": []}}]},
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert_schema_not_contains('"owner_id" INTEGER REFERENCES', data["schema"])


async def test_alter_table_foreign_key_requires_fk_table_for_fk_column(ds_write):
    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={
            "operations": [
                {
                    "op": "add_foreign_key",
                    "args": {"column": "age", "fk_column": "id"},
                }
            ]
        },
        headers=_headers(write_token(ds_write, permissions=["at"])),
    )
    assert response.status_code == 400
    assert response.json() == error_body(
        ["operations.0.add_foreign_key.args: fk_column requires fk_table"], 400
    )


async def test_alter_table_foreign_key_without_fk_column_requires_single_pk(ds_write):
    token = write_token(ds_write, permissions=["at"])
    db = ds_write.get_database("data")
    await db.execute_write(
        "create table accounts (tenant_id integer, id integer, primary key (tenant_id, id))"
    )

    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={
            "operations": [
                {
                    "op": "add_foreign_key",
                    "args": {"column": "age", "fk_table": "accounts"},
                }
            ]
        },
        headers=_headers(token),
    )
    assert response.status_code == 400
    assert response.json() == error_body(
        ["Could not detect single primary key for table 'accounts'"], 400
    )


async def test_foreign_key_suggestions(ds_write):
    token = write_token(ds_write, permissions=["alter-table", "view-table"])
    db = ds_write.get_database("data")
    await db.execute_write("create table owners (id integer primary key)")
    await db.execute_write("insert into owners (id) values (1), (2), (3)")
    await db.execute_write("create table categories (slug text primary key)")
    await db.execute_write("insert into categories (slug) values ('one'), ('two')")
    await db.execute_write("create table numbers (id integer primary key)")
    await db.execute_write("insert into numbers (id) values (10), (20)")
    await db.execute_write("create table weights (id real primary key)")
    await db.execute_write("insert into weights (id) values (1.5), (2.5)")
    await db.execute_write(
        "insert into docs (id, title, score, age) values "
        "(1, 'one', 1.5, 1), (2, 'two', 999.5, 2), (3, null, null, null)"
    )

    response = await ds_write.client.get(
        "/data/docs/-/foreign-key-suggestions",
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["database"] == "data"
    assert data["table"] == "docs"
    assert data["row_check"]["attempted"] is True
    assert data["row_check"]["status"] == "completed"
    assert data["row_check"]["row_limit"] == 500
    assert data["row_check"]["sampled_rows"] == 3

    columns = {column["column"]: column for column in data["columns"]}
    assert columns["age"]["options"] == [
        {"fk_table": "numbers", "fk_column": "id", "type": "INTEGER"},
        {"fk_table": "owners", "fk_column": "id", "type": "INTEGER"},
    ]
    assert columns["age"]["suggestions"] == [
        {
            "fk_table": "owners",
            "fk_column": "id",
            "confidence": "sampled",
            "sampled_values": 2,
            "reasons": ["type_match", "sample_values_exist"],
        }
    ]
    assert columns["title"]["options"] == [
        {"fk_table": "categories", "fk_column": "slug", "type": "TEXT"}
    ]
    assert columns["title"]["suggestions"][0]["fk_table"] == "categories"
    assert columns["score"]["options"] == [
        {"fk_table": "weights", "fk_column": "id", "type": "REAL"}
    ]
    assert columns["score"]["suggestions"] == []


async def test_foreign_key_suggestions_permission_denied(ds_write):
    token = write_token(ds_write, permissions=["ir"])
    response = await ds_write.client.get(
        "/data/docs/-/foreign-key-suggestions",
        headers=_headers(token),
    )
    assert response.status_code == 403
    assert response.json() == error_body(["Permission denied: need alter-table"], 403)


async def test_foreign_key_suggestions_fail_open(ds_write, monkeypatch):
    token = write_token(ds_write, permissions=["alter-table", "view-table"])
    db = ds_write.get_database("data")
    await db.execute_write("create table owners (id integer primary key)")

    async def raise_timeout(*args, **kwargs):
        raise table_create_alter.ForeignKeySuggestionTimedOut

    from datasette.views import table_create_alter

    monkeypatch.setattr(
        table_create_alter,
        "_foreign_key_suggestion_samples",
        raise_timeout,
    )

    response = await ds_write.client.get(
        "/data/docs/-/foreign-key-suggestions",
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["row_check"]["status"] == "timed_out"
    columns = {column["column"]: column for column in data["columns"]}
    assert columns["age"]["options"] == [
        {"fk_table": "owners", "fk_column": "id", "type": "INTEGER"}
    ]
    assert columns["age"]["suggestions"] == []


async def test_foreign_key_targets(ds_write):
    token = write_token(ds_write, permissions=["create-table", "view-table"])
    db = ds_write.get_database("data")
    await db.execute_write("create table owners (id integer primary key)")
    await db.execute_write("create table categories (slug varchar(30) primary key)")
    await db.execute_write("create table blob_things (hash blob primary key)")
    await db.execute_write(
        "create table numeric_codes (code decimal(10,5) primary key)"
    )
    await db.execute_write(
        'create table floating_point (value "FLOATING POINT" primary key)'
    )
    await db.execute_write(
        "create table compound (a integer, b integer, primary key (a, b))"
    )
    await db.execute_write("create table no_pk (name text)")
    try:
        await db.execute_write("create virtual table search_docs using fts5(body)")
    except Exception:  # noqa: BLE001, S110
        # FTS5 is not available in every SQLite build
        pass

    response = await ds_write.client.get(
        "/data/-/foreign-key-targets",
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "database": "data",
        "targets": [
            {
                "fk_table": "blob_things",
                "fk_column": "hash",
                "type": "blob",
            },
            {
                "fk_table": "categories",
                "fk_column": "slug",
                "type": "text",
            },
            {
                "fk_table": "docs",
                "fk_column": "id",
                "type": "integer",
            },
            {
                "fk_table": "floating_point",
                "fk_column": "value",
                "type": "integer",
            },
            {
                "fk_table": "numeric_codes",
                "fk_column": "code",
                "type": "numeric",
            },
            {
                "fk_table": "owners",
                "fk_column": "id",
                "type": "integer",
            },
        ],
    }
    assert not any(
        target["fk_table"].startswith("search_docs_")
        for target in response.json()["targets"]
    )


@pytest.mark.skipif(
    not supports_json(),
    reason="The foreign key targets permission check needs SQLite's JSON functions",
)
@pytest.mark.parametrize("kind", ("table", "view"))
async def test_foreign_key_targets_not_shadowed_by_pragma_table_info(tmp_path, kind):
    # A table or view called pragma_table_info shadows the pragma_table_info()
    # table-valued function: it made this endpoint a 500, or could spoof
    # the reported primary keys
    path = str(tmp_path / "data.db")
    conn = sqlite3.connect(path)
    conn.execute("create table owners (id integer primary key, name text)")
    conn.execute("create table no_pk (name text)")
    select = (
        "select 0 as cid, 'name' as name, 'TEXT' as type, 0 as \"notnull\", "
        "null as dflt_value, 1 as pk"
    )
    if kind == "view":
        conn.execute(f"create view pragma_table_info as {select}")
    else:
        conn.execute(
            "create table pragma_table_info "
            '(cid, name, type, "notnull", dflt_value, pk)'
        )
        conn.execute(f"insert into pragma_table_info {select}")
    conn.commit()
    conn.close()
    ds = Datasette([path])
    ds.root_enabled = True
    try:
        response = await ds.client.get(
            "/data/-/foreign-key-targets",
            headers=_headers(
                write_token(ds, permissions=["create-table", "view-table"])
            ),
        )
        assert response.status_code == 200, response.text
        targets = [
            (t["fk_table"], t["fk_column"], t["type"])
            for t in response.json()["targets"]
        ]
        assert targets == [("owners", "id", "integer")]
    finally:
        ds.close()


FOREIGN_KEY_TARGETS_SCHEMA = """
create table owners (id integer primary key, name text);
create table "Text Keys" (code TEXT primary key, name text);
create table compound (a int, b int, primary key (a, b));
create table no_pk (name text);
create table untyped (k primary key);
create table numeric_key (k decimal(10, 2) primary key) without rowid;
create table real_key (k double precision primary key);
create table blob_key (k blob primary key, v);
create table rowid_alias (id INTEGER PRIMARY KEY autoincrement);
create table _underscored (id integer primary key);
create table mixedCase (Id varchar(20) primary key);
create view a_view as select * from owners;
"""


@pytest.mark.parametrize(
    "shadow",
    (
        None,
        "create view pragma_table_info as select 1 as pk",
        "create table PRAGMA_TABLE_INFO (cid, name, type, pk)",
        "create temp view pragma_table_info as select 1 as pk",
        "attach",
    ),
)
def test_foreign_key_targets_query_matches_pragma_per_table(tmp_path, shadow):
    # The single query over pragma_table_info() gives what a PRAGMA
    # table_info statement for each table gives, and that is used instead
    # whenever a relation named pragma_table_info could shadow the function
    from datasette.views import table_create_alter

    conn = sqlite3.connect(str(tmp_path / "data.db"))
    conn.executescript(FOREIGN_KEY_TARGETS_SCHEMA)
    if supports_generated_columns():
        conn.execute(
            "create table generated (id integer primary key, "
            "doubled int generated always as (id * 2) virtual)"
        )
    if shadow == "attach":
        other = sqlite3.connect(str(tmp_path / "other.db"))
        other.execute("create view pragma_table_info as select 1 as pk")
        other.close()
        conn.execute("attach database ? as other", [str(tmp_path / "other.db")])
    elif shadow:
        conn.execute(shadow)
    expected = table_create_alter._foreign_key_targets_one_table_at_a_time(conn)
    assert table_create_alter._pragma_table_info_is_shadowed(conn) == bool(shadow)
    assert table_create_alter._foreign_key_targets(conn) == expected
    targets = {t["fk_table"]: (t["fk_column"], t["type"]) for t in expected}
    assert targets["owners"] == ("id", "integer")
    assert targets["Text Keys"] == ("code", "text")
    assert targets["untyped"] == ("k", "blob")
    assert targets["numeric_key"] == ("k", "numeric")
    assert targets["real_key"] == ("k", "real")
    assert targets["mixedCase"] == ("Id", "text")
    assert "compound" not in targets
    assert "no_pk" not in targets
    assert "a_view" not in targets
    conn.close()


async def test_foreign_key_targets_permission_denied(ds_write):
    token = write_token(ds_write, permissions=["ir"])
    response = await ds_write.client.get(
        "/data/-/foreign-key-targets",
        headers=_headers(token),
    )
    assert response.status_code == 403
    assert response.json() == error_body(["Permission denied: need create-table"], 403)


async def test_foreign_key_targets_allowed_for_alter_table(ds_write):
    token = write_token(ds_write, permissions=["at"])
    response = await ds_write.client.get(
        "/data/-/foreign-key-targets?table=docs",
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True


async def test_alter_table_permission_denied(ds_write):
    token = write_token(ds_write, permissions=["ir"])
    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json={"operations": [{"op": "add_column", "args": {"name": "slug"}}]},
        headers=_headers(token),
    )
    assert response.status_code == 403
    assert response.json() == error_body(["Permission denied: need alter-table"], 403)


@pytest.mark.parametrize(
    "body,expected_error",
    (
        (
            {
                "dry_run": True,
                "operations": [
                    {"op": "add_column", "args": {"name": "slug", "type": "text"}}
                ],
            },
            "dry_run: Extra inputs are not permitted",
        ),
        (
            {"operations": [{"op": "add_column", "args": {"type": "text"}}]},
            "operations.0.add_column.args.name: Field required",
        ),
        (
            {
                "operations": [
                    {"op": "add_column", "args": {"name": "x", "type": "bad"}}
                ]
            },
            "operations.0.add_column.args.type: Input should be 'text', 'integer', 'float' or 'blob'",
        ),
        (
            {
                "operations": [
                    {
                        "op": "add_column",
                        "args": {
                            "name": "x",
                            "default_expr": "datetime('now')",
                        },
                    }
                ]
            },
            "operations.0.add_column.args.default_expr: Input should be 'current_timestamp', 'current_date', 'current_time', 'current_unixtime' or 'current_unixtime_ms'",
        ),
        (
            {
                "operations": [
                    {
                        "op": "add_column",
                        "args": {
                            "name": "x",
                            "default": "x",
                            "default_expr": "current_timestamp",
                        },
                    }
                ]
            },
            "operations.0.add_column.args: Value error, default and default_expr cannot both be provided",
        ),
    ),
)
async def test_alter_table_validation_errors(ds_write, body, expected_error):
    response = await ds_write.client.post(
        "/data/docs/-/alter",
        json=body,
        headers=_headers(write_token(ds_write, permissions=["at"])),
    )
    assert response.status_code == 400
    assert response.json()["ok"] is False
    assert response.json()["errors"] == [expected_error]


async def test_execute_write_form_parameter_called_sql():
    ds = Datasette(memory=True, default_deny=True)
    ds.root_enabled = True
    db = ds.add_memory_database("execute_write_parameter_sql", name="data")
    await db.execute_write("create table docs (id integer primary key, title text)")
    await db.execute_write("insert into docs (id, title) values (1, 'Initial')")
    await ds.invoke_startup()

    form_response = await ds.client.get(
        "/data/-/execute-write",
        actor={"id": "root"},
        params={"sql": "update docs set title = :sql where id = :id"},
    )
    assert form_response.status_code == 200
    assert 'data-parameter-name-prefix="_sql_param_"' in form_response.text
    assert '<label for="qp1">sql</label>' in form_response.text
    assert 'name="_sql_param_sql"' in form_response.text
    assert 'data-parameter-name="sql"' in form_response.text
    assert 'name="_sql_param_id"' in form_response.text

    response = await ds.client.post(
        "/data/-/execute-write",
        actor={"id": "root"},
        data={
            "sql": "update docs set title = :sql where id = :id",
            "_sql_param_sql": "Updated",
            "_sql_param_id": "1",
        },
    )

    assert response.status_code == 200
    assert "Query executed, 1 row affected" in response.text
    assert (await db.execute("select title from docs where id = 1")).first()[
        0
    ] == "Updated"


@pytest.mark.parametrize(
    "input,expected_errors",
    (
        ({"title": "New title"}, None),
        ({"title": None}, None),
        ({"score": 1.6}, None),
        ({"age": 10}, None),
        ({"title": "New title", "score": 1.6}, None),
        ({"title2": "New title"}, ["no such column: title2"]),
    ),
)
@pytest.mark.parametrize("use_return", (True, False))
async def test_update_row(ds_write, input, expected_errors, use_return):
    token = write_token(ds_write)
    pk = await _insert_row(ds_write)

    path = f"/data/docs/{pk}/-/update"

    data = {"update": input}
    if use_return:
        data["return"] = True

    response = await ds_write.client.post(
        path,
        json=data,
        headers=_headers(token),
    )
    if expected_errors:
        assert response.status_code == 400
        assert response.json()["ok"] is False
        assert response.json()["errors"] == expected_errors
        return

    assert response.json()["ok"] is True
    if not use_return:
        assert "rows" not in response.json()
    else:
        returned_row = response.json()["rows"][0]
        assert returned_row["id"] == pk
        for k, v in input.items():
            assert returned_row[k] == v

    # Analytics event
    event = last_event(ds_write)
    assert event.actor == {"id": "root", "token": "dstok"}
    assert event.database == "data"
    assert event.table == "docs"
    assert event.pks == [pk]
    assert type(event.pks[0]) is int

    # And fetch the row to check it's updated
    response = await ds_write.client.get(
        f"/data/docs/{pk}.json?_shape=array",
    )
    assert response.status_code == 200
    row = response.json()[0]
    assert row["id"] == pk
    for k, v in input.items():
        assert row[k] == v


@pytest.mark.parametrize(
    "scenario", ("no_token", "no_perm", "bad_table", "has_perm", "immutable")
)
async def test_drop_table(ds_write, scenario):
    if scenario == "no_token":
        token = "bad_token"
    elif scenario == "no_perm":
        token = write_token(ds_write, actor_id="not-root")
    else:
        token = write_token(ds_write)
    should_work = scenario == "has_perm"
    await ds_write.get_database("data").execute_write(
        "insert into docs (id, title) values (1, 'Row 1')"
    )
    path = "/{database}/{table}/-/drop".format(
        database="immutable" if scenario == "immutable" else "data",
        table="docs" if scenario != "bad_table" else "bad_table",
    )
    response = await ds_write.client.post(
        path,
        headers=_headers(token),
    )
    if not should_work:
        assert (
            response.status_code == 403
            if scenario in ("no_token", "bad_token")
            else 404
        )
        assert response.json()["ok"] is False
        expected_error = "Permission denied"
        if scenario == "bad_table":
            expected_error = "Table not found"
        elif scenario == "immutable":
            expected_error = "Database is immutable"
        assert response.json()["errors"] == [expected_error]
        assert (await ds_write.client.get("/data/docs")).status_code == 200
    else:
        # It should show a confirmation page
        assert response.status_code == 200
        assert response.json() == {
            "ok": True,
            "database": "data",
            "table": "docs",
            "row_count": 1,
            "message": 'Pass "confirm": true to confirm',
        }
        assert (await ds_write.client.get("/data/docs")).status_code == 200
        # Now send confirm: true
        response2 = await ds_write.client.post(
            path,
            json={"confirm": True},
            headers=_headers(token),
        )
        assert response2.json() == {"ok": True}
        # Check event
        event = last_event(ds_write)
        assert event.name == "drop-table"
        assert event.actor == {"id": "root", "token": "dstok"}
        assert event.table == "docs"
        assert event.database == "data"
        # Table should 404
        assert (await ds_write.client.get("/data/docs")).status_code == 404


NOT_BOOLEAN_CONFIRMS = ("false", "true", "yes", 1, 0, None, [])


@pytest.mark.parametrize("confirm", NOT_BOOLEAN_CONFIRMS)
async def test_drop_table_confirm_must_be_boolean(ds_write, confirm):
    response = await ds_write.client.post(
        "/data/docs/-/drop",
        json={"confirm": confirm},
        headers=_headers(write_token(ds_write)),
    )
    assert response.status_code == 400
    assert response.json()["ok"] is False
    assert response.json()["errors"] == ["confirm must be true or false"]
    assert (await ds_write.client.get("/data/docs")).status_code == 200


@pytest.mark.parametrize("body", ({"confirm": False}, {}))
async def test_drop_table_confirm_false_or_missing_previews(ds_write, body):
    response = await ds_write.client.post(
        "/data/docs/-/drop",
        json=body,
        headers=_headers(write_token(ds_write)),
    )
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "database": "data",
        "table": "docs",
        "row_count": 0,
        "message": 'Pass "confirm": true to confirm',
    }
    assert (await ds_write.client.get("/data/docs")).status_code == 200


async def test_drop_table_cleans_up_fts(ds_write):
    db = ds_write.get_database("data")

    def enable_fts(conn):
        sqlite_utils.Database(conn)["docs"].enable_fts(["title"], create_triggers=True)

    await db.execute_write_fn(enable_fts)
    assert {
        row[0]
        for row in await db.execute(
            "select name from sqlite_master where type = 'table' and name like 'docs_fts%'"
        )
    } == {
        "docs_fts",
        "docs_fts_config",
        "docs_fts_data",
        "docs_fts_docsize",
        "docs_fts_idx",
    }

    response = await ds_write.client.post(
        "/data/docs/-/drop",
        json={"confirm": True},
        headers=_headers(write_token(ds_write)),
    )

    assert response.json() == {"ok": True}
    assert [
        row[0]
        for row in await db.execute(
            "select name from sqlite_master where type = 'table' and name like 'docs_fts%'"
        )
    ] == []


@pytest.mark.parametrize(
    "input,expected_status,expected_response,expected_events",
    (
        # Permission error with a bad token
        (
            {"table": "bad", "row": {"id": 1}},
            403,
            {"ok": False, "errors": ["Permission denied"]},
            [],
        ),
        # Successful creation with columns:
        (
            {
                "table": "one",
                "columns": [
                    {
                        "name": "id",
                        "type": "integer",
                    },
                    {
                        "name": "title",
                        "type": "text",
                    },
                    {
                        "name": "score",
                        "type": "integer",
                    },
                    {
                        "name": "weight",
                        "type": "float",
                    },
                    {
                        "name": "thumbnail",
                        "type": "blob",
                    },
                ],
                "pk": "id",
            },
            201,
            {
                "ok": True,
                "database": "data",
                "table": "one",
                "table_url": "http://localhost/data/one",
                "table_api_url": "http://localhost/data/one.json",
                "schema": (
                    'CREATE TABLE "one" (\n'
                    '   "id" INTEGER PRIMARY KEY,\n'
                    '   "title" TEXT,\n'
                    '   "score" INTEGER,\n'
                    '   "weight" REAL,\n'
                    '   "thumbnail" BLOB\n'
                    ")"
                ),
            },
            ["create-table"],
        ),
        # Successful creation with rows:
        (
            {
                "table": "two",
                "rows": [
                    {
                        "id": 1,
                        "title": "Row 1",
                        "score": 1.5,
                    },
                    {
                        "id": 2,
                        "title": "Row 2",
                        "score": 1.5,
                    },
                ],
                "pk": "id",
            },
            201,
            {
                "ok": True,
                "database": "data",
                "table": "two",
                "table_url": "http://localhost/data/two",
                "table_api_url": "http://localhost/data/two.json",
                "schema": (
                    'CREATE TABLE "two" (\n'
                    '   "id" INTEGER PRIMARY KEY,\n'
                    '   "title" TEXT,\n'
                    '   "score" REAL\n'
                    ")"
                ),
                "row_count": 2,
            },
            ["create-table", "insert-rows"],
        ),
        # Successful creation with row:
        (
            {
                "table": "three",
                "row": {
                    "id": 1,
                    "title": "Row 1",
                    "score": 1.5,
                },
                "pk": "id",
            },
            201,
            {
                "ok": True,
                "database": "data",
                "table": "three",
                "table_url": "http://localhost/data/three",
                "table_api_url": "http://localhost/data/three.json",
                "schema": (
                    'CREATE TABLE "three" (\n'
                    '   "id" INTEGER PRIMARY KEY,\n'
                    '   "title" TEXT,\n'
                    '   "score" REAL\n'
                    ")"
                ),
                "row_count": 1,
            },
            ["create-table", "insert-rows"],
        ),
        # Create with row and no primary key
        (
            {
                "table": "four",
                "row": {
                    "name": "Row 1",
                },
            },
            201,
            {
                "ok": True,
                "database": "data",
                "table": "four",
                "table_url": "http://localhost/data/four",
                "table_api_url": "http://localhost/data/four.json",
                "schema": ('CREATE TABLE "four" (\n' '   "name" TEXT\n' ")"),
                "row_count": 1,
            },
            ["create-table", "insert-rows"],
        ),
        # Create table with compound primary key
        (
            {
                "table": "five",
                "row": {"type": "article", "key": 123, "title": "Article 1"},
                "pks": ["type", "key"],
            },
            201,
            {
                "ok": True,
                "database": "data",
                "table": "five",
                "table_url": "http://localhost/data/five",
                "table_api_url": "http://localhost/data/five.json",
                "schema": (
                    'CREATE TABLE "five" (\n   "type" TEXT NOT NULL,\n'
                    '   "key" INTEGER NOT NULL,\n'
                    '   "title" TEXT,\n   PRIMARY KEY ("type", "key")\n)'
                ),
                "row_count": 1,
            },
            ["create-table", "insert-rows"],
        ),
        # Error: Table is required
        (
            {
                "row": {"id": 1},
            },
            400,
            {
                "ok": False,
                "errors": ["Table is required"],
            },
            [],
        ),
        # Error: Invalid table name
        (
            {
                "table": "sqlite_bad_name",
                "row": {"id": 1},
            },
            400,
            {
                "ok": False,
                "errors": ["Invalid table name"],
            },
            [],
        ),
        # Error: JSON must be an object
        (
            [],
            400,
            {
                "ok": False,
                "errors": ["JSON must be an object"],
            },
            [],
        ),
        # Error: Cannot specify columns with rows or row
        (
            {
                "table": "bad",
                "columns": [{"name": "id", "type": "integer"}],
                "rows": [{"id": 1}],
            },
            400,
            {
                "ok": False,
                "errors": ["Cannot specify columns with rows or row"],
            },
            [],
        ),
        # Error: columns, rows or row is required
        (
            {
                "table": "bad",
            },
            400,
            {
                "ok": False,
                "errors": ["columns, rows or row is required"],
            },
            [],
        ),
        # Error: columns must be a list
        (
            {
                "table": "bad",
                "columns": {"name": "id", "type": "integer"},
            },
            400,
            {
                "ok": False,
                "errors": ["columns must be a list"],
            },
            [],
        ),
        # Error: columns must be a list of objects
        (
            {
                "table": "bad",
                "columns": ["id"],
            },
            400,
            {
                "ok": False,
                "errors": ["columns must be a list of objects"],
            },
            [],
        ),
        # Error: Column name is required
        (
            {
                "table": "bad",
                "columns": [{"type": "integer"}],
            },
            400,
            {
                "ok": False,
                "errors": ["Column name is required"],
            },
            [],
        ),
        # Error: Unsupported column type
        (
            {
                "table": "bad",
                "columns": [{"name": "id", "type": "bad"}],
            },
            400,
            {
                "ok": False,
                "errors": ["Unsupported column type: bad"],
            },
            [],
        ),
        # Error: Duplicate column name
        (
            {
                "table": "bad",
                "columns": [
                    {"name": "id", "type": "integer"},
                    {"name": "id", "type": "integer"},
                ],
            },
            400,
            {
                "ok": False,
                "errors": ["Duplicate column name: id"],
            },
            [],
        ),
        # Error: rows must be a list
        (
            {
                "table": "bad",
                "rows": {"id": 1},
            },
            400,
            {
                "ok": False,
                "errors": ["rows must be a list"],
            },
            [],
        ),
        # Error: rows must be a list of objects
        (
            {
                "table": "bad",
                "rows": ["id"],
            },
            400,
            {
                "ok": False,
                "errors": ["rows must be a list of objects"],
            },
            [],
        ),
        # Error: pk must be a string
        (
            {
                "table": "bad",
                "row": {"id": 1},
                "pk": 1,
            },
            400,
            {
                "ok": False,
                "errors": ["pk must be a string"],
            },
            [],
        ),
        # Error: Cannot specify both pk and pks
        (
            {
                "table": "bad",
                "row": {"id": 1, "name": "Row 1"},
                "pk": "id",
                "pks": ["id", "name"],
            },
            400,
            {
                "ok": False,
                "errors": ["Cannot specify both pk and pks"],
            },
            [],
        ),
        # Error: pks must be a list
        (
            {
                "table": "bad",
                "row": {"id": 1, "name": "Row 1"},
                "pks": "id",
            },
            400,
            {
                "ok": False,
                "errors": ["pks must be a list"],
            },
            [],
        ),
        # Error: pks must be a list of strings
        (
            {"table": "bad", "row": {"id": 1, "name": "Row 1"}, "pks": [1, 2]},
            400,
            {"ok": False, "errors": ["pks must be a list of strings"]},
            [],
        ),
        # Error: ignore and replace are mutually exclusive
        (
            {
                "table": "bad",
                "row": {"id": 1, "name": "Row 1"},
                "pk": "id",
                "ignore": True,
                "replace": True,
            },
            400,
            {
                "ok": False,
                "errors": ["ignore and replace are mutually exclusive"],
            },
            [],
        ),
        # ignore and replace require row or rows
        (
            {
                "table": "bad",
                "columns": [{"name": "id", "type": "integer"}],
                "ignore": True,
            },
            400,
            {
                "ok": False,
                "errors": ["ignore and replace require row or rows"],
            },
            [],
        ),
        # ignore and replace require pk or pks
        (
            {
                "table": "bad",
                "row": {"id": 1},
                "ignore": True,
            },
            400,
            {
                "ok": False,
                "errors": ["ignore and replace require pk or pks"],
            },
            [],
        ),
        (
            {
                "table": "bad",
                "row": {"id": 1},
                "replace": True,
            },
            400,
            {
                "ok": False,
                "errors": ["ignore and replace require pk or pks"],
            },
            [],
        ),
    ),
)
async def test_create_table(
    ds_write, input, expected_status, expected_response, expected_events
):
    ds_write._tracked_events = []
    # Special case for expected status of 403
    if expected_status == 403:
        token = "bad_token"
    else:
        token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/-/create",
        json=input,
        headers=_headers(token),
    )
    assert response.status_code == expected_status
    data = response.json()
    if expected_response.get("ok") is False:
        # Error expectations list their messages; derive the canonical envelope
        expected_response = error_body(expected_response["errors"], expected_status)
    if isinstance(expected_response, dict) and "schema" in expected_response:
        assert data.get("schema") == expected_response["schema"]
        expected_response = dict(expected_response, schema=data.get("schema"))
    assert data == expected_response
    # Should have tracked the expected events
    events = ds_write._tracked_events
    assert [e.name for e in events] == expected_events


async def test_create_table_with_foreign_key(ds_write):
    token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "owners",
            "columns": [
                {"name": "id", "type": "integer"},
                {"name": "name", "type": "text"},
            ],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201

    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "projects",
            "columns": [
                {"name": "id", "type": "integer"},
                {
                    "name": "owner_id",
                    "type": "integer",
                    "fk_table": "owners",
                },
                {"name": "title", "type": "text"},
            ],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201
    data = response.json()
    assert_schema_contains(
        '"owner_id" INTEGER REFERENCES "owners"("id")', data["schema"]
    )


async def _index_first_columns(db, table):
    "{index_name: first column} for each index on the table"

    def read(conn):
        # Everything on one connection: reading sqlite_master reloads a
        # schema the write connection changed, which PRAGMA does not do,
        # and another read connection could still have the old schema
        names = [
            row[0]
            for row in conn.execute(
                "select name from sqlite_master "
                "where type = 'index' and tbl_name = ?",
                [table],
            )
        ]
        return {
            name: conn.execute(f"PRAGMA index_info([{name}])").fetchone()[2]
            for name in names
        }

    return await db.execute_fn(read)


async def test_create_table_indexes_foreign_key_columns(ds_write):
    token = write_token(ds_write)
    db = ds_write.get_database("data")
    await db.execute_write("create table owners (id integer primary key)")
    await db.execute_write("create table teams (id integer primary key)")
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "projects",
            "columns": [
                {"name": "id", "type": "integer"},
                {"name": "owner_id", "type": "integer", "fk_table": "owners"},
                {"name": "team_id", "type": "integer", "fk_table": "teams"},
                {"name": "title", "type": "text"},
            ],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    assert await _index_first_columns(db, "projects") == {
        "idx_projects_owner_id": "owner_id",
        "idx_projects_team_id": "team_id",
    }


async def test_create_table_does_not_index_foreign_key_primary_key(ds_write):
    # A foreign key column that leads the primary key is already indexed
    token = write_token(ds_write)
    db = ds_write.get_database("data")
    await db.execute_write("create table owners (id integer primary key)")
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "owner_profiles",
            "columns": [
                {"name": "owner_id", "type": "integer", "fk_table": "owners"},
                {"name": "bio", "type": "text"},
            ],
            "pk": "owner_id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    assert await _index_first_columns(db, "owner_profiles") == {}


async def test_alter_table_indexes_new_foreign_key_columns(ds_write):
    token = write_token(ds_write, permissions=["at"])
    db = ds_write.get_database("data")
    await db.execute_write("create table owners (id integer primary key)")
    await db.execute_write("create table teams (id integer primary key)")
    await db.execute_write("create table editors (id integer primary key)")
    await db.execute_write(
        "create table articles (id integer primary key, owner_id integer, "
        "team_id integer, editor_id integer, untouched_id integer "
        # A foreign key made outside Datasette, without a column
        "references owners)"
    )
    # editor_id already has an index that starts with it
    await db.execute_write(
        "create index articles_editor_title on articles (editor_id, id)"
    )
    response = await ds_write.client.post(
        "/data/articles/-/alter",
        json={
            "operations": [
                {
                    "op": "add_foreign_key",
                    "args": {"column": "owner_id", "fk_table": "owners"},
                },
                {
                    "op": "add_foreign_key",
                    "args": {"column": "editor_id", "fk_table": "editors"},
                },
            ]
        },
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    # untouched_id was a foreign key before and is left alone
    assert await _index_first_columns(db, "articles") == {
        "articles_editor_title": "editor_id",
        "idx_articles_owner_id": "owner_id",
    }

    # set_foreign_keys, as the alter table dialog sends it: every foreign
    # key, with a column renamed in the same request. Only squad_id is new
    response = await ds_write.client.post(
        "/data/articles/-/alter",
        json={
            "operations": [
                {"op": "rename_column", "args": {"name": "team_id", "to": "squad_id"}},
                {
                    "op": "set_foreign_keys",
                    "args": {
                        "foreign_keys": [
                            {"column": "owner_id", "fk_table": "owners"},
                            {"column": "editor_id", "fk_table": "editors"},
                            {"column": "untouched_id", "fk_table": "owners"},
                            {"column": "squad_id", "fk_table": "teams"},
                        ]
                    },
                },
            ]
        },
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    assert await _index_first_columns(db, "articles") == {
        "articles_editor_title": "editor_id",
        "idx_articles_owner_id": "owner_id",
        "idx_articles_squad_id": "squad_id",
    }


async def test_create_table_with_column_constraints(ds_write):
    token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "constrained",
            "columns": [
                {"name": "id", "type": "integer"},
                {
                    "name": "title",
                    "type": "text",
                    "not_null": True,
                    "default": "Untitled",
                },
                {
                    "name": "created",
                    "type": "text",
                    "default_expr": "current_timestamp",
                },
                {"name": "score", "type": "integer", "default": 0},
                {"name": "literal_default", "type": "text", "default": "hello)"},
            ],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["ok"] is True
    assert "NOT NULL DEFAULT 'Untitled'" in data["schema"]
    assert "DEFAULT CURRENT_TIMESTAMP" in data["schema"]
    assert "DEFAULT 0" in data["schema"]
    assert "DEFAULT 'hello)'" in data["schema"]

    db = ds_write.get_database("data")
    columns = (
        await db.execute("select * from pragma_table_info('constrained') order by cid")
    ).dicts()
    assert [column["name"] for column in columns] == [
        "id",
        "title",
        "created",
        "score",
        "literal_default",
    ]
    assert columns[0]["pk"] == 1
    assert columns[1]["notnull"] == 1
    assert columns[1]["dflt_value"] == "'Untitled'"
    assert columns[2]["dflt_value"] == "CURRENT_TIMESTAMP"
    assert columns[3]["dflt_value"] == "0"
    assert columns[4]["dflt_value"] == "'hello)'"


async def test_create_table_primary_keys_are_not_null(ds_write):
    # Primary keys created via the JSON API must be NOT NULL - see #2807
    token = write_token(ds_write)
    db = ds_write.get_database("data")

    # Single (non-integer) primary key
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "pk_single",
            "columns": [
                {"name": "code", "type": "text"},
                {"name": "name", "type": "text"},
            ],
            "pk": "code",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    assert "PRIMARY KEY NOT NULL" in response.json()["schema"]
    columns = {
        column["name"]: column
        for column in (
            await db.execute("select * from pragma_table_info('pk_single')")
        ).dicts()
    }
    assert columns["code"]["pk"] == 1
    assert columns["code"]["notnull"] == 1
    assert columns["name"]["notnull"] == 0

    # Composite primary key - every key column is NOT NULL
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "pk_composite",
            "columns": [
                {"name": "a", "type": "text"},
                {"name": "b", "type": "text"},
                {"name": "value", "type": "text"},
            ],
            "pks": ["a", "b"],
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    columns = {
        column["name"]: column
        for column in (
            await db.execute("select * from pragma_table_info('pk_composite')")
        ).dicts()
    }
    assert columns["a"]["notnull"] == 1
    assert columns["b"]["notnull"] == 1
    assert columns["value"]["notnull"] == 0

    # Primary key named with different casing from the column. SQLite resolves
    # identifiers case-insensitively, so this still creates "Code" as the primary
    # key and it must pick up NOT NULL too.
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "pk_mixed_case",
            "columns": [
                {"name": "Code", "type": "text"},
                {"name": "name", "type": "text"},
            ],
            "pk": "code",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    columns = {
        column["name"]: column
        for column in (
            await db.execute("select * from pragma_table_info('pk_mixed_case')")
        ).dicts()
    }
    assert columns["Code"]["pk"] == 1
    assert columns["Code"]["notnull"] == 1
    assert columns["name"]["notnull"] == 0

    # The integer-rowid-alias exemption is matched case-insensitively too, so an
    # integer pk stays a plain rowid alias rather than gaining a constraint.
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "pk_mixed_case_integer",
            "columns": [
                {"name": "Id", "type": "integer"},
                {"name": "name", "type": "text"},
            ],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    columns = {
        column["name"]: column
        for column in (
            await db.execute("select * from pragma_table_info('pk_mixed_case_integer')")
        ).dicts()
    }
    assert columns["Id"]["pk"] == 1
    assert columns["Id"]["notnull"] == 0


@pytest.mark.parametrize(
    "body,expected_schema,expected_not_null",
    (
        pytest.param(
            {"rows": [{"code": "a", "name": "A"}], "pk": "code"},
            'CREATE TABLE "t" (\n   "code" TEXT PRIMARY KEY NOT NULL,\n   "name" TEXT\n)',
            {"code": 1, "name": 0},
            id="text_pk",
        ),
        pytest.param(
            {"row": {"code": "a", "name": "A"}, "pk": "code"},
            'CREATE TABLE "t" (\n   "code" TEXT PRIMARY KEY NOT NULL,\n   "name" TEXT\n)',
            {"code": 1, "name": 0},
            id="text_pk_single_row",
        ),
        pytest.param(
            {"rows": [{"score": 1.5, "name": "A"}], "pk": "score"},
            'CREATE TABLE "t" (\n   "score" REAL PRIMARY KEY NOT NULL,\n   "name" TEXT\n)',
            {"score": 1, "name": 0},
            id="float_pk",
        ),
        pytest.param(
            {"rows": [{"a": "x", "b": 1, "name": "A"}], "pks": ["a", "b"]},
            (
                'CREATE TABLE "t" (\n   "a" TEXT NOT NULL,\n   "b" INTEGER NOT NULL,\n'
                '   "name" TEXT,\n   PRIMARY KEY ("a", "b")\n)'
            ),
            {"a": 1, "b": 1, "name": 0},
            id="compound_pk",
        ),
        pytest.param(
            {"rows": [{"Code": "a", "name": "A"}], "pk": "code"},
            'CREATE TABLE "t" (\n   "Code" TEXT PRIMARY KEY NOT NULL,\n   "name" TEXT\n)',
            {"Code": 1, "name": 0},
            id="pk_in_different_case",
        ),
        pytest.param(
            {"rows": [{"name": "A", "code": "a"}, {"code": "b"}], "pk": "code"},
            'CREATE TABLE "t" (\n   "name" TEXT,\n   "code" TEXT PRIMARY KEY NOT NULL\n)',
            {"code": 1, "name": 0},
            id="text_pk_not_first_column",
        ),
        # A single integer primary key can never be null, so is left alone
        pytest.param(
            {"rows": [{"id": 5, "name": "A"}], "pk": "id"},
            'CREATE TABLE "t" (\n   "id" INTEGER PRIMARY KEY,\n   "name" TEXT\n)',
            {"id": 0, "name": 0},
            id="integer_pk",
        ),
        pytest.param(
            {"rows": [{"id": 5, "name": "A"}], "pks": ["id"]},
            'CREATE TABLE "t" (\n   "id" INTEGER PRIMARY KEY,\n   "name" TEXT\n)',
            {"id": 0, "name": 0},
            id="integer_pk_using_pks",
        ),
        # ... including the one that is added when no row has that key
        pytest.param(
            {"rows": [{"name": "A"}], "pk": "id"},
            'CREATE TABLE "t" (\n   "id" INTEGER PRIMARY KEY,\n   "name" TEXT\n)',
            {"id": 0, "name": 0},
            id="integer_pk_not_in_rows",
        ),
        pytest.param(
            {"rows": [{"name": "A"}]},
            'CREATE TABLE "t" (\n   "name" TEXT\n)',
            {"name": 0},
            id="no_pk",
        ),
    ),
)
async def test_create_table_from_rows_primary_keys_are_not_null(
    ds_write, body, expected_schema, expected_not_null
):
    # https://github.com/simonw/datasette/issues/2807
    db = ds_write.get_database("data")
    try:
        response = await ds_write.client.post(
            "/data/-/create",
            json={"table": "t", **body},
            headers=_headers(write_token(ds_write)),
        )
        assert response.status_code == 201, response.text
        assert response.json()["schema"] == expected_schema
        columns = (await db.execute("select * from pragma_table_info('t')")).dicts()
        assert {
            column["name"]: column["notnull"] for column in columns
        } == expected_not_null
        expected_count = len(body["rows"]) if "rows" in body else 1
        assert (await db.execute("select count(*) from t")).single_value() == (
            expected_count
        )
    finally:
        await db.execute_write("drop table if exists t")


@pytest.mark.parametrize(
    "body,expected_error",
    (
        pytest.param(
            {"rows": [{"code": "a", "name": "A"}, {"name": "B"}], "pk": "code"},
            "NOT NULL constraint failed: t.code",
            id="key_missing_from_row",
        ),
        pytest.param(
            {"rows": [{"name": "A"}, {"code": "b", "name": "B"}], "pk": "code"},
            "NOT NULL constraint failed: t.code",
            id="key_missing_from_first_row",
        ),
        pytest.param(
            {"rows": [{"code": "a"}, {"code": None}], "pk": "code"},
            "NOT NULL constraint failed: t.code",
            id="null_key",
        ),
        pytest.param(
            {"row": {"code": None, "name": "A"}, "pk": "code"},
            "NOT NULL constraint failed: t.code",
            id="null_key_single_row",
        ),
        pytest.param(
            {"rows": [{"a": "x", "b": None}, {"a": "y", "b": 2}], "pks": ["a", "b"]},
            "NOT NULL constraint failed: t.b",
            id="null_in_compound_key",
        ),
    ),
)
async def test_create_table_from_rows_rejects_null_primary_keys(
    ds_write, body, expected_error
):
    # https://github.com/simonw/datasette/issues/2807
    db = ds_write.get_database("data")
    response = await ds_write.client.post(
        "/data/-/create",
        json={"table": "t", **body},
        headers=_headers(write_token(ds_write)),
    )
    assert response.status_code == 400, response.text
    assert response.json()["errors"] == [expected_error]
    # The table should not have been created
    assert not await db.table_exists("t")


async def test_create_rows_for_existing_table_with_nullable_primary_key(ds_write):
    # Only new tables get NOT NULL primary keys - an existing table is unchanged
    db = ds_write.get_database("data")
    await db.execute_write("create table nullable_pk (code text primary key, name)")
    try:
        response = await ds_write.client.post(
            "/data/-/create",
            json={"table": "nullable_pk", "rows": [{"name": "A"}], "pk": "code"},
            headers=_headers(write_token(ds_write)),
        )
        assert response.status_code == 201, response.text
        assert [
            tuple(row) for row in await db.execute("select code, name from nullable_pk")
        ] == [(None, "A")]
    finally:
        await db.execute_write("drop table nullable_pk")


@pytest.mark.parametrize(
    "default_expr,minimum_value,expected_schema",
    (
        (
            "current_unixtime",
            1_600_000_000,
            "strftime('%s', 'now')",
        ),
        (
            "current_unixtime_ms",
            1_600_000_000_000,
            "julianday('now')",
        ),
    ),
)
async def test_create_table_integer_default_expr(
    ds_write, default_expr, minimum_value, expected_schema
):
    token = write_token(ds_write)
    table = f"default_{default_expr}"
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": table,
            "columns": [
                {"name": "id", "type": "integer"},
                {
                    "name": "created",
                    "type": "integer",
                    "default_expr": default_expr,
                },
            ],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert expected_schema in data["schema"]

    db = ds_write.get_database("data")
    columns = (await db.execute("select * from pragma_table_info(?)", [table])).dicts()
    assert columns[1]["type"] == "INTEGER"
    assert expected_schema in columns[1]["dflt_value"]

    row = await db.execute_write_fn(
        lambda conn: _insert_and_fetch_created(
            conn, table, f"insert into {escape_sqlite(table)} default values"
        )
    )
    assert row[0] > minimum_value
    assert row[1] == "integer"


@pytest.mark.parametrize(
    "column,expected_error",
    (
        (
            {"name": "owner_id", "type": "integer", "fk_table": "owners"},
            None,
        ),
        (
            {"name": "owner_id", "type": "integer", "fk_column": "id"},
            "columns.0: fk_column requires fk_table",
        ),
        (
            {
                "name": "created",
                "type": "text",
                "default_expr": "datetime('now')",
            },
            "columns.0.default_expr: Input should be 'current_timestamp', 'current_date', 'current_time', 'current_unixtime' or 'current_unixtime_ms'",
        ),
        (
            {
                "name": "created",
                "type": "text",
                "default": "x",
                "default_expr": "current_timestamp",
            },
            "columns.0: Value error, default and default_expr cannot both be provided",
        ),
    ),
)
async def test_create_table_column_validation(ds_write, column, expected_error):
    token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "projects",
            "columns": [column],
        },
        headers=_headers(token),
    )
    if expected_error:
        assert response.status_code == 400
        assert response.json() == error_body([expected_error], 400)
    else:
        assert response.status_code == 400
        assert response.json() == error_body(
            ["Could not detect single primary key for table 'owners'"], 400
        )


async def test_create_table_foreign_key_without_fk_column_requires_single_pk(ds_write):
    token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "accounts",
            "columns": [
                {"name": "tenant_id", "type": "integer"},
                {"name": "id", "type": "integer"},
                {"name": "name", "type": "text"},
            ],
            "pks": ["tenant_id", "id"],
        },
        headers=_headers(token),
    )
    assert response.status_code == 201

    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "projects",
            "columns": [
                {"name": "id", "type": "integer"},
                {
                    "name": "account_id",
                    "type": "integer",
                    "fk_table": "accounts",
                },
            ],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 400
    assert response.json() == error_body(
        ["Could not detect single primary key for table 'accounts'"], 400
    )


@pytest.mark.parametrize(
    "permissions,body,expected_status,expected_errors",
    (
        (["create-table"], {"table": "t", "columns": [{"name": "c"}]}, 201, None),
        # Need insert-row too if you use "rows":
        (
            ["create-table"],
            {"table": "t", "rows": [{"name": "c"}]},
            403,
            ["Permission denied: need insert-row"],
        ),
        # This should work:
        (
            ["create-table", "insert-row"],
            {"table": "t", "rows": [{"name": "c"}]},
            201,
            None,
        ),
        # If you use replace: true you need update-row too:
        (
            ["create-table", "insert-row"],
            {"table": "t", "rows": [{"id": 1}], "pk": "id", "replace": True},
            403,
            ["Permission denied: need update-row"],
        ),
    ),
)
async def test_create_table_permissions(
    ds_write, permissions, body, expected_status, expected_errors
):
    from datasette.tokens import TokenRestrictions

    restrictions = TokenRestrictions()
    for action in ["view-instance"] + permissions:
        restrictions.allow_all(action)
    token = await ds_write.create_token(
        "root", handler="signed", restrictions=restrictions
    )
    response = await ds_write.client.post(
        "/data/-/create",
        json=body,
        headers=_headers(token),
    )
    assert response.status_code == expected_status
    if expected_errors:
        data = response.json()
        assert data["ok"] is False
        assert data["errors"] == expected_errors


@pytest.mark.parametrize(
    "input,expected_rows_after",
    (
        (
            {
                "table": "test_insert_replace",
                "rows": [
                    {"id": 1, "name": "Row 1 new"},
                    {"id": 3, "name": "Row 3 new"},
                ],
                "pk": "id",
                "ignore": True,
            },
            [
                {"id": 1, "name": "Row 1"},
                {"id": 2, "name": "Row 2"},
                {"id": 3, "name": "Row 3 new"},
            ],
        ),
        (
            {
                "table": "test_insert_replace",
                "rows": [
                    {"id": 1, "name": "Row 1 new"},
                    {"id": 3, "name": "Row 3 new"},
                ],
                "pk": "id",
                "replace": True,
            },
            [
                {"id": 1, "name": "Row 1 new"},
                {"id": 2, "name": "Row 2"},
                {"id": 3, "name": "Row 3 new"},
            ],
        ),
    ),
)
async def test_create_table_ignore_replace(ds_write, input, expected_rows_after):
    # Create table with two rows
    token = write_token(ds_write)
    first_response = await ds_write.client.post(
        "/data/-/create",
        json={
            "rows": [{"id": 1, "name": "Row 1"}, {"id": 2, "name": "Row 2"}],
            "table": "test_insert_replace",
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert first_response.status_code == 201

    ds_write._tracked_events = []

    # Try a second time
    second_response = await ds_write.client.post(
        "/data/-/create",
        json=input,
        headers=_headers(token),
    )
    assert second_response.status_code == 201
    # Check that the rows are as expected
    rows = await ds_write.client.get("/data/test_insert_replace.json?_shape=array")
    assert rows.json() == expected_rows_after

    # Check it fired the right events
    event_names = [e.name for e in ds_write._tracked_events]
    assert event_names == ["insert-rows"]


async def test_create_table_is_listed_straight_away(ds_write):
    # Schema refreshes are throttled to one a second, so the database page
    # could leave out a table that had just been created
    token = write_token(ds_write)
    await ds_write.client.get("/data.json")
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "listed_at_once",
            "columns": [{"name": "id", "type": "integer"}],
        },
        headers=_headers(token),
    )
    assert response.status_code == 201
    tables = (await ds_write.client.get("/data.json")).json()["tables"]
    assert "listed_at_once" in [table["name"] for table in tables]


async def test_create_table_max_insert_rows(ds_write):
    token = write_token(ds_write)
    too_many = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "too_many_rows",
            "rows": [{"id": i} for i in range(101)],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert too_many.status_code == 400
    assert too_many.json()["errors"] == ["Too many rows, maximum allowed is 100"]
    # The table must not have been created
    assert not await ds_write.get_database("data").table_exists("too_many_rows")
    at_limit = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "too_many_rows",
            "rows": [{"id": i} for i in range(100)],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert at_limit.status_code == 201
    assert at_limit.json()["row_count"] == 100


async def test_create_table_error_if_pk_changed(ds_write):
    token = write_token(ds_write)
    first_response = await ds_write.client.post(
        "/data/-/create",
        json={
            "rows": [{"id": 1, "name": "Row 1"}, {"id": 2, "name": "Row 2"}],
            "table": "test_insert_replace",
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert first_response.status_code == 201
    # Try a second time with a different pk
    second_response = await ds_write.client.post(
        "/data/-/create",
        json={
            "rows": [{"id": 1, "name": "Row 1"}, {"id": 2, "name": "Row 2"}],
            "table": "test_insert_replace",
            "pk": "name",
            "replace": True,
        },
        headers=_headers(token),
    )
    assert second_response.status_code == 400
    assert second_response.json() == error_body(
        ["pk cannot be changed for existing table"], 400
    )


async def test_create_table_error_rows_twice_with_duplicates(ds_write):
    # Error if you don't send ignore: True or replace: True
    token = write_token(ds_write)
    input = {
        "rows": [{"id": 1, "name": "Row 1"}, {"id": 2, "name": "Row 2"}],
        "table": "test_create_twice",
        "pk": "id",
    }
    first_response = await ds_write.client.post(
        "/data/-/create",
        json=input,
        headers=_headers(token),
    )
    assert first_response.status_code == 201
    second_response = await ds_write.client.post(
        "/data/-/create",
        json=input,
        headers=_headers(token),
    )
    assert second_response.status_code == 400
    assert second_response.json() == error_body(
        ["UNIQUE constraint failed: test_create_twice.id"], 400
    )


@pytest.mark.parametrize(
    "path",
    (
        "/data/-/create",
        "/data/docs/-/drop",
        "/data/docs/-/insert",
    ),
)
async def test_method_not_allowed(ds_write, path):
    response = await ds_write.client.get(
        path,
        headers={
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 405
    assert response.json() == {
        "ok": False,
        "error": "Method not allowed",
        "errors": ["Method not allowed"],
        "status": 405,
    }


async def test_create_uses_alter_by_default_for_new_table(ds_write, monkeypatch):
    # The extra column is in the second batch of 100 rows that are inserted,
    # which needs more rows than max_insert_rows allows by default
    monkeypatch.setitem(ds_write._settings, "max_insert_rows", 101)
    ds_write._tracked_events = []
    token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "new_table",
            "rows": [
                {
                    "name": "Row 1",
                }
            ]
            * 100
            + [
                {"name": "Row 2", "extra": "Extra"},
            ],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201
    event_names = [e.name for e in ds_write._tracked_events]
    assert event_names == ["create-table", "insert-rows"]


@pytest.mark.parametrize("has_alter_permission", (True, False))
async def test_create_using_alter_against_existing_table(
    ds_write, has_alter_permission
):
    token = write_token(
        ds_write, permissions=["ir", "ct"] + (["at"] if has_alter_permission else [])
    )
    # First create the table
    response = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "new_table",
            "rows": [
                {
                    "name": "Row 1",
                }
            ],
            "pk": "id",
        },
        headers=_headers(token),
    )
    assert response.status_code == 201

    ds_write._tracked_events = []
    # Now try to insert more rows using /-/create with alter=True
    response2 = await ds_write.client.post(
        "/data/-/create",
        json={
            "table": "new_table",
            "rows": [{"name": "Row 2", "extra": "extra"}],
            "pk": "id",
            "alter": True,
        },
        headers=_headers(token),
    )
    if not has_alter_permission:
        assert response2.status_code == 403
        assert response2.json() == error_body(
            ["Permission denied: need alter-table"], 403
        )
    else:
        assert response2.status_code == 201

        event_names = [e.name for e in ds_write._tracked_events]
        assert event_names == ["alter-table", "insert-rows"]

        # It should have altered the table
        alter_event = ds_write._tracked_events[0]
        assert alter_event.name == "alter-table"
        assert "extra" not in alter_event.before_schema
        assert "extra" in alter_event.after_schema

        insert_rows_event = ds_write._tracked_events[1]
        assert insert_rows_event.name == "insert-rows"
        assert insert_rows_event.num_rows == 1


@pytest.mark.parametrize(
    ("denied_action", "request_body"),
    (
        (
            "insert-row",
            {
                "table": "salaries",
                "rows": [{"id": 9, "note": "INJ-VIA-CREATE"}],
            },
        ),
        (
            "update-row",
            {
                "table": "salaries",
                "rows": [{"id": 1, "note": "REPLACED"}],
                "pk": "id",
                "replace": True,
            },
        ),
        (
            "alter-table",
            {
                "table": "salaries",
                "rows": [{"id": 9, "note": "INSERTED", "extra": "NEW"}],
                "alter": True,
            },
        ),
    ),
)
async def test_create_table_existing_table_respects_table_level_denial(
    denied_action, request_body
):
    # GHSA-53fc-rhfg-h7qp issue 2: POST /db/-/create against an existing table
    # inserts rows into it, so insert-row (and update-row / alter-table) must be
    # checked against the TableResource, not just the DatabaseResource.
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                # id=editor user has each permission at the database level, but
                # the selected action is explicitly denied on the salaries table
                "data": {
                    "permissions": {
                        "create-table": {"id": "editor"},
                        "insert-row": {"id": "editor"},
                        "update-row": {"id": "editor"},
                        "alter-table": {"id": "editor"},
                    },
                    "tables": {
                        "salaries": {"permissions": {denied_action: False}},
                    },
                }
            }
        },
    )
    db = ds.add_memory_database(
        f"create_table_existing_table_denied_{denied_action}", name="data"
    )
    await db.execute_write("create table salaries (id integer primary key, note text)")
    await db.execute_write("insert into salaries values (1, 'TOPSECRET-A')")
    await ds.invoke_startup()

    if denied_action == "insert-row":
        # Sanity: direct insert into salaries is denied for this actor
        direct = await ds.client.post(
            "/data/salaries/-/insert",
            actor={"id": "editor"},
            json={"row": {"id": 9, "note": "INJ-DIRECT"}},
        )
        assert direct.status_code == 403

    response = await ds.client.post(
        "/data/-/create",
        actor={"id": "editor"},
        json=request_body,
    )
    assert response.status_code == 403, response.json()
    assert response.json()["errors"] == [f"Permission denied: need {denied_action}"]
    rows = (await db.execute("select id, note from salaries order by id")).rows
    assert [tuple(r) for r in rows] == [(1, "TOPSECRET-A")]
    assert await db.table_columns("salaries") == ["id", "note"]


async def test_create_table_respects_predeclared_table_level_denial():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "permissions": {
                        "create-table": {"id": "editor"},
                        "insert-row": {"id": "editor"},
                    },
                    "tables": {
                        "planned_table": {"permissions": {"insert-row": False}},
                    },
                }
            }
        },
    )
    db = ds.add_memory_database("create_table_predeclared_denial", name="data")
    await ds.invoke_startup()

    response = await ds.client.post(
        "/data/-/create",
        actor={"id": "editor"},
        json={"table": "planned_table", "rows": [{"id": 1}]},
    )

    assert response.status_code == 403, response.json()
    assert response.json()["errors"] == ["Permission denied: need insert-row"]
    assert not await db.table_exists("planned_table")


@pytest.mark.parametrize(
    "content_type,body,status",
    (
        # Bodies that are not JSON are ignored, as they were before the
        # delete API took options
        (None, b"x=1", 200),
        (None, b"", 200),
        ("text/plain", b"not json", 200),
        ("application/x-www-form-urlencoded", b"x=1", 200),
        ("multipart/form-data; boundary=x", b"--x--", 200),
        # Without a content type, a JSON object is still read
        (None, b'{"nope": 1}', 400),
        # A body that says it is JSON must be
        ("application/json", b"x=1", 400),
        ("application/json; charset=utf-8", b"{", 400),
        ("application/vnd.api+json", b"{", 400),
        ("application/json", b"", 200),
    ),
)
async def test_delete_row_body_that_is_not_json(ds_write, content_type, body, status):
    db = ds_write.get_database("data")
    await db.execute_write(
        "create table if not exists delete_bodies (id integer primary key)"
    )
    await db.execute_write("insert or replace into delete_bodies (id) values (1)")
    headers = _headers(write_token(ds_write))
    headers.pop("Content-Type", None)
    if content_type:
        headers["Content-Type"] = content_type
    response = await ds_write.client.post(
        "/data/delete_bodies/1/-/delete", content=body, headers=headers
    )
    assert response.status_code == status, response.text
    remaining = (await db.execute("select count(*) from delete_bodies")).first()[0]
    assert remaining == (0 if status == 200 else 1)


@pytest.mark.parametrize(
    "args,rebuilds",
    (
        ({"name": "a"}, False),
        ({"name": "a", "type": "integer"}, False),
        ({"name": "a", "not_null": True, "default": 5}, False),
        # SQLite's ALTER TABLE ADD COLUMN cannot be used for these
        ({"name": "a", "default": 5}, True),
        ({"name": "a", "default_expr": "current_timestamp"}, True),
    ),
)
async def test_alter_add_column_rebuilds_only_for_defaults(tmp_path, args, rebuilds):
    # As described in docs/json_api.rst: add_column alters the table in
    # place unless it needs a rebuild to set a default
    from datasette.utils.sqlite import sqlite_version

    path = str(tmp_path / "data.db")
    conn = sqlite3.connect(path)
    conn.execute("create table t (id integer primary key, x text)")
    conn.execute("insert into t values (1, 'one')")
    conn.execute("create view v as select * from t")
    conn.commit()
    conn.close()
    ds = Datasette([path])
    ds.root_enabled = True
    db = ds.get_database("data")
    statements = []
    await db.execute_write_fn(lambda conn: conn.set_trace_callback(statements.append))
    response = await ds.client.post(
        "/data/t/-/alter",
        json={"operations": [{"op": "add_column", "args": args}]},
        headers=_headers(write_token(ds)),
    )
    rebuilt = any(
        statement.lower().startswith("create table") for statement in statements
    )
    if rebuilds and sqlite_version() < (3, 26, 0):
        # A table that a view refers to cannot be rebuilt
        assert response.status_code == 400, response.text
        assert "error in view v" in response.json()["errors"][0]
    else:
        assert response.status_code == 200, response.text
        assert rebuilt is rebuilds
    ds.close()


# The next four tests are for behaviour that needs sqlite-utils 4.2 or
# 4.2.2, which is why Datasette depends on sqlite-utils>=4.2.2


def _scratch_ds(tmp_path, *statements):
    db_path = str(tmp_path / "data.db")
    conn = sqlite3.connect(db_path)
    for statement in statements:
        conn.execute(statement)
    conn.commit()
    conn.close()
    ds = Datasette([db_path])
    ds.root_enabled = True
    return ds


async def _notnull_by_column(ds, table):
    return await ds.get_database("data").execute_fn(
        lambda conn: {
            row[1]: bool(row[3])
            for row in conn.execute(f'PRAGMA table_info("{table}")')
        }
    )


async def test_alter_column_not_null_false_leaves_a_nullable_column_nullable(tmp_path):
    ds = _scratch_ds(
        tmp_path, "create table t (id integer primary key, a text, b text not null)"
    )
    try:
        response = await ds.client.post(
            "/data/t/-/alter",
            json={
                "operations": [
                    # Already nullable: it stays that way
                    {"op": "alter_column", "args": {"name": "a", "not_null": False}},
                    # NOT NULL: this removes it
                    {"op": "alter_column", "args": {"name": "b", "not_null": False}},
                ]
            },
            headers=_headers(write_token(ds)),
        )
        assert response.status_code == 200, response.text
        assert await _notnull_by_column(ds, "t") == {
            "id": False,
            "a": False,
            "b": False,
        }
    finally:
        ds.close()


async def test_alter_table_keeps_unique_constraints_collations_and_checks(tmp_path):
    # A UNIQUE constraint on its two foreign keys is what makes a junction
    # table one whose links can be edited, so an alter must not lose it
    ds = _scratch_ds(
        tmp_path,
        "create table movies (id integer primary key, title text)",
        "create table people (id integer primary key, name text collate nocase)",
        """
        create table movie_actors (
            id integer primary key,
            movie_id integer references movies(id),
            person_id integer references people(id),
            role text check (role != ''),
            unique (movie_id, person_id)
        )
        """,
    )
    try:
        for table, operation in (
            ("movie_actors", {"op": "add_column", "args": {"name": "billing"}}),
            (
                "movie_actors",
                {"op": "rename_column", "args": {"name": "role", "to": "part"}},
            ),
            (
                "people",
                {"op": "alter_column", "args": {"name": "name", "not_null": True}},
            ),
        ):
            response = await ds.client.post(
                f"/data/{table}/-/alter",
                json={"operations": [operation]},
                headers=_headers(write_token(ds)),
            )
            assert response.status_code == 200, response.text
        db = ds.get_database("data")

        def checks(conn):
            results = {}
            results["unique"] = [
                [r[2] for r in conn.execute(f'PRAGMA index_info("{index[1]}")')]
                for index in conn.execute('PRAGMA index_list("movie_actors")')
                if index[2]
            ]
            conn.execute("insert into movies (id, title) values (1, 'Alien')")
            conn.execute("insert into people (id, name) values (1, 'Ripley')")
            results["nocase"] = conn.execute(
                "select count(*) from people where name = 'RIPLEY'"
            ).fetchone()[0]
            try:
                conn.execute(
                    "insert into movie_actors (movie_id, person_id, part) "
                    "values (1, 1, '')"
                )
                results["check"] = "not enforced"
            except sqlite3.IntegrityError:
                results["check"] = "enforced"
            return results

        results = await db.execute_write_fn(checks)
        assert results == {
            "unique": [["movie_id", "person_id"]],
            "nocase": 1,
            "check": "enforced",
        }
        # So the junction table is still one with extra columns
        junctions = (
            await ds.client.get("/data/movies/-/m2m", headers=_headers(write_token(ds)))
        ).json()["junctions"]
        assert [(j["junction"], j["junction_kind"]) for j in junctions] == [
            ("movie_actors", "extra_columns")
        ]
    finally:
        ds.close()


@pytest.mark.parametrize("path", ("/data/t/-/insert", "/data/-/create"))
@pytest.mark.parametrize("option", (None, "ignore", "replace"))
async def test_insert_rows_with_different_keys_use_default_values(
    tmp_path, path, option
):
    ds = _scratch_ds(
        tmp_path,
        "create table t (id integer primary key, a text, "
        "status text default 'draft', score integer not null default 5)",
    )
    try:
        body = {
            "rows": [
                {"a": "one", "status": "live", "score": 1},
                {"a": "two"},
                {"a": "three", "status": None},
                {"score": 4, "a": "four"},
            ]
        }
        if path == "/data/-/create":
            body.update({"table": "t", "pk": "id"})
        if option:
            body[option] = True
        response = await ds.client.post(
            path, json=body, headers=_headers(write_token(ds))
        )
        assert response.status_code == 201, response.text
        rows = await ds.get_database("data").execute("select * from t order by id")
        assert [tuple(row) for row in rows.rows] == [
            (1, "one", "live", 1),
            (2, "two", "draft", 5),
            # An explicit null is not replaced with the default
            (3, "three", None, 5),
            (4, "four", "draft", 4),
        ]
    finally:
        ds.close()


@pytest.mark.parametrize("path", ("/data/t/-/insert", "/data/-/create"))
async def test_insert_rows_with_different_keys_alter(tmp_path, path):
    ds = _scratch_ds(
        tmp_path, "create table t (title text, status text default 'draft')"
    )
    try:
        body = {
            "rows": [
                {"rowid": 5, "title": "one", "size": 1},
                {"title": "two", "size": "large", "status": "live"},
                {"title": "three"},
            ],
            "alter": True,
        }
        if path == "/data/-/create":
            body["table"] = "t"
        response = await ds.client.post(
            path, json=body, headers=_headers(write_token(ds))
        )
        assert response.status_code == 201, response.text
        db = ds.get_database("data")
        # No rowid column, and the type of size is based on all of the rows
        columns = await db.table_column_details("t")
        assert [column.name for column in columns] == ["title", "status", "size"]
        assert columns[-1].type == "TEXT"
        rows = await db.execute("select rowid, * from t order by rowid")
        assert [tuple(row) for row in rows.rows] == [
            (5, "one", "draft", "1"),
            (6, "two", "live", "large"),
            (7, "three", "draft", None),
        ]
    finally:
        ds.close()


async def test_insert_rows_with_different_keys_is_one_transaction(tmp_path):
    ds = _scratch_ds(
        tmp_path,
        "create table t (id integer primary key, a text)",
        "insert into t values (1, 'existing')",
    )
    try:
        response = await ds.client.post(
            "/data/t/-/insert",
            json={
                "rows": [{"id": 2}, {"id": 3, "b": "new"}, {"id": 1, "a": "dupe"}],
                "alter": True,
            },
            headers=_headers(write_token(ds)),
        )
        assert response.status_code == 400
        assert response.json()["errors"] == ["UNIQUE constraint failed: t.id"]
        rows = await ds.get_database("data").execute("select * from t")
        assert rows.dicts() == [{"id": 1, "a": "existing"}]
    finally:
        ds.close()


async def test_upsert_rows_with_different_keys_keep_existing_values(tmp_path):
    ds = _scratch_ds(
        tmp_path,
        "create table t (id integer primary key, a text, b text)",
        "insert into t values (1, 'a1', 'b1'), (2, 'a2', 'b2')",
    )
    try:
        response = await ds.client.post(
            "/data/t/-/upsert",
            json={"rows": [{"id": 1, "a": "A1"}, {"id": 2, "b": "B2"}], "return": True},
            headers=_headers(write_token(ds)),
        )
        assert response.status_code == 200, response.text
        # Each row only changes the columns it gives
        assert response.json()["rows"] == [
            {"id": 1, "a": "A1", "b": "b1"},
            {"id": 2, "a": "a2", "b": "B2"},
        ]
    finally:
        ds.close()


async def test_upsert_can_update_a_row_without_its_not_null_columns(tmp_path):
    ds = _scratch_ds(
        tmp_path,
        "create table t (id integer primary key, name text not null, note text)",
        "insert into t values (1, 'one', null)",
    )
    try:
        headers = _headers(write_token(ds))
        response = await ds.client.post(
            "/data/t/-/upsert",
            json={"rows": [{"id": 1, "note": "updated"}], "return": True},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["rows"] == [{"id": 1, "name": "one", "note": "updated"}]
        # A new row still needs the column. Before SQLite 3.35 sqlite-utils
        # inserts with INSERT OR IGNORE, which skips the row without an error
        response = await ds.client.post(
            "/data/t/-/upsert",
            json={"rows": [{"id": 2, "note": "no name"}]},
            headers=headers,
        )
        if response.status_code != 200:
            assert response.status_code == 400
            assert "NOT NULL" in response.json()["errors"][0]
        rows = await ds.get_database("data").execute("select id from t order by id")
        assert [tuple(row) for row in rows.rows] == [(1,)]
    finally:
        ds.close()


async def test_row_update_and_delete_event_native_pk_types(tmp_path):
    ds = _scratch_ds(
        tmp_path,
        "create table typed (id integer primary key, title text)",
        "create table untyped (k primary key, title text)",
        "create table textkey (slug text primary key, title text)",
        "create table realkey (score real primary key, title text)",
        "create table compound (a integer not null, b text not null, title text, primary key (a, b))",
        "create table norowid (title text)",
        "create table blobkey (id blob primary key, title text)",
        "create table children (cid integer primary key, parent_id integer references typed(id))",
        "insert into typed values (1, 'One')",
        "insert into untyped values (5, 'FiveInt'), ('5', 'FiveText'), (1.5, 'UntypedFloat')",
        "insert into textkey values ('7', 'Seven')",
        "insert into realkey values (1.5, 'OnePointFive')",
        "insert into compound values (2, 'x', 'TwoX')",
        "insert into norowid (rowid, title) values (1, 'Row1')",
        "insert into blobkey values (x'0102', 'Blob')",
        "insert into children values (40, 1)",
    )
    events = []

    async def track(event):
        events.append(event)

    ds.track_event = track
    try:
        headers = _headers(write_token(ds))
        cases = [
            ("/data/typed/1/-/update", {"update": {"title": "One2"}}, [1], [int]),
            (
                "/data/untyped/i:5/-/update",
                {"update": {"title": "FiveInt2"}},
                [5],
                [int],
            ),
            (
                "/data/untyped/5/-/update",
                {"update": {"title": "FiveText2"}},
                ["5"],
                [str],
            ),
            (
                "/data/untyped/f:0x1~2E8000000000000p0/-/update",
                {"update": {"title": "UntypedFloat2"}},
                [1.5],
                [float],
            ),
            ("/data/textkey/7/-/update", {"update": {"title": "Seven2"}}, ["7"], [str]),
            (
                "/data/realkey/1.5/-/update",
                {"update": {"title": "OnePointFive2"}},
                [1.5],
                [float],
            ),
            (
                "/data/compound/2,x/-/update",
                {"update": {"title": "TwoX2"}},
                [2, "x"],
                [int, str],
            ),
            ("/data/norowid/1/-/update", {"update": {"title": "Row12"}}, [1], [int]),
            (
                "/data/blobkey/b:0102/-/update",
                {"update": {"title": "Blob2"}},
                [b"\x01\x02"],
                [bytes],
            ),
        ]
        for path, body, expected_pks, expected_types in cases:
            events.clear()
            response = await ds.client.post(path, json=body, headers=headers)
            assert response.status_code == 200, (path, response.text)
            assert len(events) == 1
            assert events[0].name == "update-row"
            assert events[0].pks == expected_pks
            assert [type(v) for v in events[0].pks] == expected_types

        events.clear()
        delete_response = await ds.client.post(
            "/data/typed/1/-/delete",
            json={"clear_references": ["children.parent_id"]},
            headers=headers,
        )
        assert delete_response.status_code == 200, delete_response.text
        assert [(e.name, e.table, e.pks, [type(v) for v in e.pks]) for e in events] == [
            ("update-row", "children", [40], [int]),
            ("delete-row", "typed", [1], [int]),
        ]

        for path, expected_pks, expected_types in [
            ("/data/untyped/i:5/-/delete", [5], [int]),
            ("/data/untyped/5/-/delete", ["5"], [str]),
            ("/data/untyped/f:0x1~2E8000000000000p0/-/delete", [1.5], [float]),
            ("/data/textkey/7/-/delete", ["7"], [str]),
            ("/data/realkey/1.5/-/delete", [1.5], [float]),
            ("/data/compound/2,x/-/delete", [2, "x"], [int, str]),
            ("/data/norowid/1/-/delete", [1], [int]),
            ("/data/blobkey/b:0102/-/delete", [b"\x01\x02"], [bytes]),
        ]:
            events.clear()
            response = await ds.client.post(path, headers=headers)
            assert response.status_code == 200, (path, response.text)
            assert len(events) == 1
            assert events[0].name == "delete-row"
            assert events[0].pks == expected_pks
            assert [type(v) for v in events[0].pks] == expected_types
    finally:
        ds.close()


async def test_insert_compact_form(ds_write):
    token = write_token(ds_write)
    # More rows than max_insert_rows, which does not apply to this form
    response = await ds_write.client.post(
        "/data/docs/-/insert",
        json={
            "columns": ["id", "title", "age"],
            "rows": [[i, f"Title {i}", "7"] for i in range(1, 251)],
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True}
    db = ds_write.get_database("data")
    assert (await db.execute("select count(*) from docs")).single_value() == 250
    # The text "7" is stored as an integer by the column's affinity
    assert [
        tuple(row)
        for row in await db.execute(
            "select id, title, age, typeof(age), score from docs where id = 250"
        )
    ] == [(250, "Title 250", 7, "integer", None)]

    # ignore, and return
    response = await ds_write.client.post(
        "/data/docs/-/insert",
        json={
            "columns": ["id", "title"],
            "rows": [[250, "Ignored"], [251, "New"]],
            "ignore": True,
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    assert [
        tuple(row)
        for row in await db.execute("select id, title from docs where id >= 250")
    ] == [(250, "Title 250"), (251, "New")]
    response = await ds_write.client.post(
        "/data/docs/-/insert",
        json={"columns": ["title"], "rows": [["Returned"]], "return": True},
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    assert response.json()["rows"] == [
        {"id": 252, "title": "Returned", "score": None, "age": None}
    ]


async def test_upsert_compact_form(ds_write):
    token = write_token(ds_write)
    db = ds_write.get_database("data")
    await db.execute_write("insert into docs (id, title, age) values (1, 'One', 5)")
    response = await ds_write.client.post(
        "/data/docs/-/upsert",
        json={
            "columns": ["id", "title"],
            "rows": [[1, "One updated"]] + [[i, f"Title {i}"] for i in range(2, 152)],
        },
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    assert (await db.execute("select count(*) from docs")).single_value() == 151
    assert [
        tuple(row)
        for row in await db.execute("select title, age from docs where id = 1")
    ] == [("One updated", 5)]
    # The primary key is still required
    response = await ds_write.client.post(
        "/data/docs/-/upsert",
        json={"columns": ["title"], "rows": [["No pk"]]},
        headers=_headers(token),
    )
    assert response.status_code == 400
    assert response.json()["errors"] == ['Row 0 is missing primary key column(s): "id"']


@pytest.mark.parametrize(
    "body,expected_errors",
    (
        (
            {"columns": ["title"], "row": {"title": "One"}},
            ['Cannot use "row" and "columns" at the same time'],
        ),
        (
            {"columns": "title", "rows": [["One"]]},
            ['"columns" must be a list of column names'],
        ),
        ({"columns": [], "rows": [[]]}, ['"columns" must be a list of column names']),
        (
            {"columns": ["title", 1], "rows": [["One", 1]]},
            ['"columns" must be a list of column names'],
        ),
        (
            {"columns": ["title", "title"], "rows": [["One", "Two"]]},
            ['"columns" must not repeat a column name'],
        ),
        ({"columns": ["title"]}, ['"rows" must be a list']),
        (
            {"columns": ["title"], "rows": [{"title": "One"}]},
            ['"rows" must be a list of lists when "columns" is used'],
        ),
        (
            {"columns": ["title", "age"], "rows": [["One", 1], ["Two"]]},
            ["Row 1 has 1 value, expected 2"],
        ),
        (
            {"columns": ["title"], "rows": [["One", 1, 2]]},
            ["Row 0 has 3 values, expected 1"],
        ),
        (
            {"columns": ["title", "nope"], "rows": [["One", 1]]},
            ["Row 0 has invalid columns: nope"],
        ),
    ),
)
async def test_insert_compact_form_errors(ds_write, body, expected_errors):
    token = write_token(ds_write)
    response = await ds_write.client.post(
        "/data/docs/-/insert", json=body, headers=_headers(token)
    )
    assert response.status_code == 400
    assert response.json()["errors"] == expected_errors
    db = ds_write.get_database("data")
    assert (await db.execute("select count(*) from docs")).single_value() == 0


@pytest.mark.parametrize("with_trigger", (False, True))
@pytest.mark.parametrize("compact", (False, True))
async def test_insert_ignore_counts_inserted_and_ignored(
    ds_write, with_trigger, compact
):
    token = write_token(ds_write)
    db = ds_write.get_database("data")
    await db.execute_write("insert into docs (id, title) values (1, 'One')")
    if with_trigger:
        # A trigger's changes must not be counted as inserted rows
        await db.execute_write_script("""
            create table log (id integer primary key, doc_id integer);
            create trigger docs_log after insert on docs begin
                insert into log (doc_id) values (new.id);
                insert into log (doc_id) values (new.id);
            end;
            """)
    if compact:
        body = {"columns": ["id", "title"], "rows": [[1, "Dupe"], [2, "Two"], [3, "3"]]}
    else:
        body = {
            "rows": [
                {"id": 1, "title": "Dupe"},
                {"id": 2, "title": "Two"},
                {"id": 3, "title": "3"},
            ]
        }
    response = await ds_write.client.post(
        "/data/docs/-/insert", json={**body, "ignore": True}, headers=_headers(token)
    )
    assert response.status_code == 201
    assert response.json() == {"ok": True, "inserted": 2, "ignored": 1}
    # Again: this time they all exist
    response = await ds_write.client.post(
        "/data/docs/-/insert", json={**body, "ignore": True}, headers=_headers(token)
    )
    assert response.json() == {"ok": True, "inserted": 0, "ignored": 3}
    # Without ignore there are no counts
    response = await ds_write.client.post(
        "/data/docs/-/insert",
        json={"rows": [{"id": 4, "title": "Four"}]},
        headers=_headers(token),
    )
    assert response.json() == {"ok": True}
    assert [
        tuple(row) for row in await db.execute("select id, title from docs order by id")
    ] == [(1, "One"), (2, "Two"), (3, "3"), (4, "Four")]


async def test_api_explorer_allowed_actions(ds_explorer):
    client = ds_explorer.client
    path = (
        "/-/api.json?database=data&table=docs&action=view-table&action=insert-row"
        "&action=view-instance&action=create-table&action=view-query&action=nope"
    )
    assert (await client.get(path)).json() == {
        "ok": True,
        "allowed": {
            "view-table": True,
            "insert-row": False,
            "view-instance": True,
            "create-table": False,
            # No query was named, and there is no action called nope
            "view-query": False,
            "nope": False,
        },
    }
    root = (await client.get(path, actor={"id": "root"})).json()["allowed"]
    assert root["insert-row"] is True and root["create-table"] is True
    assert (
        await client.get("/-/api.json?database=data&query=hidden&action=view-query")
    ).json()["allowed"] == {"view-query": False}


async def test_api_explorer_allowed_actions_for_restricted_token(ds_explorer):
    # A token that cannot view the instance cannot load /-/api, but the page
    # can still ask what that token is allowed to do
    from datasette.tokens import TokenRestrictions

    token = await ds_explorer.create_token(
        "root",
        restrictions=TokenRestrictions().allow_resource("data", "docs", "insert-row"),
        handler="signed",
    )
    headers = {"Authorization": f"Bearer {token}"}
    assert (await ds_explorer.client.get("/-/api", headers=headers)).status_code == 403
    assert (
        await ds_explorer.client.get(
            "/-/api.json?database=data&table=docs", headers=headers
        )
    ).status_code == 403
    response = await ds_explorer.client.get(
        "/-/api.json?database=data&table=docs&action=insert-row&action=update-row"
        "&action=view-instance",
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["allowed"] == {
        "insert-row": True,
        "update-row": False,
        "view-instance": False,
    }
    other = await ds_explorer.client.get(
        "/-/api.json?database=data&table=compound&action=insert-row", headers=headers
    )
    assert other.json()["allowed"] == {"insert-row": False}


async def test_api_explorer_only_sends_to_this_instance(ds_explorer):
    # The path is resolved and checked before anything is sent, so an API
    # token cannot be sent to another site
    html = (await ds_explorer.client.get("/-/api")).text
    assert "url.origin !== window.location.origin" in html
    assert "fetch(target, options)" in html
    assert "fetch(path" not in html


async def test_row_writes_on_immutable_database():
    # Row update and delete should refuse an immutable database the same way
    # insert-row and drop-table do, instead of hitting the write connection
    from .fixtures import make_ds_on_disk

    with make_ds_on_disk(is_immutable=True) as ds:
        ds.root_enabled = True
        actor = {"id": "root"}
        update = await ds.client.post(
            "/fixtures/facetable/1/-/update",
            json={"update": {"state": "XX"}},
            actor=actor,
        )
        assert update.status_code == 403, update.text
        assert update.json()["error"] == "Database is immutable"
        delete = await ds.client.post("/fixtures/facetable/1/-/delete", actor=actor)
        assert delete.status_code == 403, delete.text
        assert delete.json()["error"] == "Database is immutable"
        create = await ds.client.post(
            "/fixtures/-/create",
            json={"table": "t2", "columns": [{"name": "a", "type": "text"}], "pk": "a"},
            actor=actor,
        )
        assert create.status_code == 403, create.text
        assert create.json()["error"] == "Database is immutable"
