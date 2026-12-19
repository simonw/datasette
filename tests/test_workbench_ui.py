import sqlite3

import pytest

from datasette.app import Datasette


@pytest.mark.asyncio
async def test_workbench_special_names_and_wide_tables(tmp_path):
    db_path = tmp_path / "edge_cases.db"
    conn = sqlite3.connect(db_path)
    with conn:
        # Reserved keywords, spaces, slashes, dots, unicode
        conn.execute(
            'CREATE TABLE "order" ("select" INTEGER PRIMARY KEY, "my col" TEXT)'
        )
        conn.execute('CREATE TABLE "dogs/cats" (id INTEGER PRIMARY KEY, "v1.2" TEXT)')
        conn.execute('CREATE TABLE "日本語" (id INTEGER PRIMARY KEY, "名前" TEXT)')
        # Wide table with 55 columns
        cols = ", ".join(f"col_{i} TEXT" for i in range(55))
        conn.execute(f"CREATE TABLE wide_table (id INTEGER PRIMARY KEY, {cols})")
        # Many tables (35)
        for i in range(35):
            conn.execute(
                f"CREATE TABLE extra_tbl_{i:02d} (id INTEGER PRIMARY KEY, val TEXT)"
            )
        # View
        conn.execute('CREATE VIEW "my view" AS SELECT * FROM "order"')
        conn.execute('INSERT INTO "order" VALUES (1, "hello")')
    conn.close()

    ds = Datasette([str(db_path)])

    # Database workbench page
    resp = await ds.client.get("/edge_cases")
    assert resp.status_code == 200
    assert "data-sql-workbench" in resp.text
    assert "data-schema-sidebar" in resp.text
    assert "data-schema-table-trigger" in resp.text
    assert "data-theme-toggle" in resp.text

    # Query page against reserved-word table
    resp_q = await ds.client.get(
        '/edge_cases/-/query?sql=select+*+from+"order"+limit+50'
    )
    assert resp_q.status_code == 200
    assert "results-card" in resp_q.text
    assert "hello" in resp_q.text

    # Schema page
    resp_s = await ds.client.get("/edge_cases/-/schema")
    assert resp_s.status_code == 200
    assert "data-schema-page-filter" in resp_s.text
    assert "CREATE TABLE" in resp_s.text

    # Database JSON enrichment endpoint
    resp_json = await ds.client.get("/edge_cases.json")
    assert resp_json.status_code == 200
    data = resp_json.json()
    table_names = {t["name"] for t in data["tables"]}
    assert {"order", "dogs/cats", "日本語", "wide_table", "extra_tbl_34"}.issubset(
        table_names
    )
    assert any(v["name"] == "my view" for v in data["views"])


@pytest.mark.asyncio
async def test_workbench_multiple_databases_and_empty_db(tmp_path):
    db1 = tmp_path / "alpha.db"
    db2 = tmp_path / "beta.db"
    db_empty = tmp_path / "empty.db"
    for path, sql in [
        (db1, "CREATE TABLE t1 (id INTEGER PRIMARY KEY)"),
        (db2, "CREATE VIEW v_only AS SELECT 1 AS one"),
        (db_empty, None),
    ]:
        conn = sqlite3.connect(path)
        if sql:
            with conn:
                conn.execute(sql)
        conn.close()

    ds = Datasette([str(db1), str(db2), str(db_empty)])

    # /-/databases.json returns routes for all 3 databases
    resp = await ds.client.get("/-/databases.json")
    assert resp.status_code == 200
    dbs = resp.json()["databases"]
    routes = {d["name"]: d["route"] for d in dbs}
    assert routes["alpha"] == "alpha"
    assert routes["beta"] == "beta"
    assert routes["empty"] == "empty"

    # Empty database and views-only database both render cleanly
    for name in ("alpha", "beta", "empty"):
        r = await ds.client.get(f"/{name}")
        assert r.status_code == 200
        assert "data-schema-sidebar" in r.text


@pytest.mark.asyncio
async def test_security_headers_and_query_error_panel(tmp_path):
    db_path = tmp_path / "sec.db"
    sqlite3.connect(db_path).close()
    ds = Datasette([str(db_path)])

    resp = await ds.client.get("/sec")
    assert resp.status_code == 200
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "SAMEORIGIN"
    assert resp.headers.get("referrer-policy") == "same-origin"
    assert "geolocation=()" in resp.headers.get("permissions-policy", "")

    err_resp = await ds.client.get("/sec/-/query?sql=select+*+from+does_not_exist")
    assert err_resp.status_code == 200
    assert "results-card-error" in err_resp.text
    assert '<p class="message-error">no such table: does_not_exist</p>' in err_resp.text
