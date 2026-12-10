import pytest
from datasette.app import Datasette


async def _make_ds(*, permissions=None, root_enabled=True, db_name="shop"):
    config = {"permissions": permissions} if permissions is not None else {}
    ds = Datasette(config=config)
    ds.root_enabled = root_enabled
    db = ds.add_memory_database(db_name)
    await db.execute_write("DROP TABLE IF EXISTS products")
    await db.execute_write(
        """
        CREATE TABLE products (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT,
            status TEXT NOT NULL,
            price REAL NOT NULL,
            url TEXT
        )
        """
    )
    await db.execute_write(
        """
        INSERT INTO products (id, name, category, status, price, url) VALUES
            (1, '  Mug  ', 'kitchen', 'draft', 10.0, 'http://example.com/mug'),
            (2, 'Apron', 'Kitchen', 'draft', 20.0, 'http://example.com/apron'),
            (3, 'Cap', NULL, 'active', 15.0, NULL),
            (4, 'Tote', '', 'active', 30.0, 'https://example.com/tote')
        """
    )
    return ds, db


@pytest.mark.asyncio
async def test_bulk_update_permissions():
    ds, _ = await _make_ds(root_enabled=True)
    # Anonymous cannot bulk update
    resp = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "filter", "query_string": ""},
            "operations": [{"column": "status", "op": "set", "value": "active"}],
        },
    )
    assert resp.status_code == 403

    # Table HTML hides bulk update buttons for anonymous
    html_anon = await ds.client.get("/shop/products")
    assert html_anon.status_code == 200
    assert 'data-table-action="bulk-update"' not in html_anon.text

    # Table HTML shows bulk update buttons for root
    html_root = await ds.client.get("/shop/products", actor={"id": "root"})
    assert html_root.status_code == 200
    assert 'data-table-action="bulk-update"' in html_root.text
    assert 'data-table-action="toggle-select-rows"' in html_root.text
    assert "edit-tools-bulk-update.js" in html_root.text


@pytest.mark.asyncio
async def test_bulk_update_dry_run_and_execute_with_filter_and_undo():
    ds, db = await _make_ds()
    # Dry run on filtered rows (status=draft)
    dry = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "filter", "query_string": "status=draft"},
            "operations": [
                {"column": "status", "op": "set", "value": "active"},
                {
                    "column": "price",
                    "op": "math",
                    "operator": "percent",
                    "value": 10,
                    "round": 2,
                },
            ],
        },
        actor={"id": "root"},
    )
    assert dry.status_code == 200, dry.text
    data = dry.json()
    assert data["ok"] is True
    assert data["dry_run"] is True
    assert data["is_unfiltered"] is False
    assert data["scope_count"] == 2
    assert data["changed_count"] == 2
    assert data["unchanged_count"] == 0
    assert data["per_column_changes"] == {"status": 2, "price": 2}
    assert len(data["preview_rows"]) == 2
    assert data["preview_rows"][0]["cells"]["status"] == {
        "old": "draft",
        "new": "active",
        "changed": True,
    }
    assert data["preview_rows"][0]["cells"]["price"] == {
        "old": 10.0,
        "new": 11.0,
        "changed": True,
    }

    # Verify dry run did NOT modify the database
    before_rows = (
        await db.execute("SELECT id, status, price FROM products ORDER BY id")
    ).rows
    assert [tuple(r) for r in before_rows] == [
        (1, "draft", 10.0),
        (2, "draft", 20.0),
        (3, "active", 15.0),
        (4, "active", 30.0),
    ]

    # Execute update
    exec_resp = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "filter", "query_string": "status=draft"},
            "operations": [
                {"column": "status", "op": "set", "value": "active"},
                {
                    "column": "price",
                    "op": "math",
                    "operator": "percent",
                    "value": 10,
                    "round": 2,
                },
            ],
        },
        actor={"id": "root"},
    )
    assert exec_resp.status_code == 200, exec_resp.text
    exec_data = exec_resp.json()
    assert exec_data["updated"] == 2
    assert exec_data["undo_available"] is True
    undo_token = exec_data["undo_token"]
    assert undo_token

    after_rows = (
        await db.execute("SELECT id, status, price FROM products ORDER BY id")
    ).rows
    assert [tuple(r) for r in after_rows] == [
        (1, "active", 11.0),
        (2, "active", 22.0),
        (3, "active", 15.0),
        (4, "active", 30.0),
    ]

    # Undo by a different actor is rejected (404)
    wrong_actor_undo = await ds.client.post(
        "/shop/products/-/bulk-update/undo",
        json={"undo_token": undo_token},
        actor={"id": "someone-else"},
    )
    assert wrong_actor_undo.status_code == 403

    # Undo by original actor restores exact values
    undo_resp = await ds.client.post(
        "/shop/products/-/bulk-update/undo",
        json={"undo_token": undo_token},
        actor={"id": "root"},
    )
    assert undo_resp.status_code == 200, undo_resp.text
    assert undo_resp.json()["restored"] == 2

    restored_rows = (
        await db.execute("SELECT id, status, price FROM products ORDER BY id")
    ).rows
    assert [tuple(r) for r in restored_rows] == [
        (1, "draft", 10.0),
        (2, "draft", 20.0),
        (3, "active", 15.0),
        (4, "active", 30.0),
    ]

    # Undo token is single-use
    undo_again = await ds.client.post(
        "/shop/products/-/bulk-update/undo",
        json={"undo_token": undo_token},
        actor={"id": "root"},
    )
    assert undo_again.status_code == 404


@pytest.mark.asyncio
async def test_bulk_update_requires_confirm_all_rows_when_unfiltered():
    ds, _ = await _make_ds()
    resp = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "filter", "query_string": ""},
            "operations": [{"column": "status", "op": "upper"}],
        },
        actor={"id": "root"},
    )
    assert resp.status_code == 400
    assert "confirm_all_rows" in resp.json()["errors"][0]

    resp_ok = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": False,
            "confirm_all_rows": True,
            "scope": {"mode": "filter", "query_string": ""},
            "operations": [{"column": "status", "op": "upper"}],
        },
        actor={"id": "root"},
    )
    assert resp_ok.status_code == 200
    assert resp_ok.json()["updated"] == 4


@pytest.mark.asyncio
async def test_bulk_update_operations_catalog():
    ds, db = await _make_ds()

    # Test fill_empty, find_replace, trim, prefix, template, map_values
    resp = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": False,
            "confirm_all_rows": True,
            "scope": {"mode": "all"},
            "operations": [
                {"column": "name", "op": "trim", "side": "both"},
                {
                    "column": "category",
                    "op": "map_values",
                    "entries": [
                        {"from": "kitchen", "to": "Kitchen"},
                        {"from_is_null": True, "to": "General"},
                        {"from": "", "to": "General"},
                    ],
                },
                {
                    "column": "url",
                    "op": "find_replace",
                    "find": "http://",
                    "replace": "https://",
                },
            ],
        },
        actor={"id": "root"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["updated"] == 4

    rows = (
        await db.execute("SELECT id, name, category, url FROM products ORDER BY id")
    ).rows
    assert [tuple(r) for r in rows] == [
        (1, "Mug", "Kitchen", "https://example.com/mug"),
        (2, "Apron", "Kitchen", "https://example.com/apron"),
        (3, "Cap", "General", None),
        (4, "Tote", "General", "https://example.com/tote"),
    ]

    # Test template combining columns
    tpl_resp = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "pks", "pks": ["1", "2"]},
            "operations": [
                {
                    "column": "name",
                    "op": "template",
                    "template": "{category}: {name} ({{v2}})",
                }
            ],
        },
        actor={"id": "root"},
    )
    assert tpl_resp.status_code == 200, tpl_resp.text
    assert tpl_resp.json()["updated"] == 2
    names = [
        r[0]
        for r in (
            await db.execute("SELECT name FROM products WHERE id IN (1, 2) ORDER BY id")
        ).rows
    ]
    assert names == ["Kitchen: Mug ({v2})", "Kitchen: Apron ({v2})"]


@pytest.mark.asyncio
async def test_bulk_update_not_null_detection_and_pk_rejection():
    ds, _ = await _make_ds()
    # NOT NULL column set_null flagged in dry_run
    dry = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "all"},
            "operations": [{"column": "status", "op": "set_null"}],
        },
        actor={"id": "root"},
    )
    assert dry.status_code == 200
    assert dry.json()["null_violations"] == [{"column": "status", "count": 4}]

    # Primary key column rejected
    pk_err = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "all"},
            "operations": [{"column": "id", "op": "set", "value": 99}],
        },
        actor={"id": "root"},
    )
    assert pk_err.status_code == 400
    assert "Primary key" in pk_err.json()["errors"][0]


@pytest.mark.asyncio
async def test_bulk_update_compound_pk_and_rowid_tables():
    ds = Datasette()
    ds.root_enabled = True
    db = ds.add_memory_database("extra")
    await db.execute_write(
        "CREATE TABLE kv (ns TEXT, k TEXT, v TEXT, PRIMARY KEY (ns, k))"
    )
    await db.execute_write(
        "INSERT INTO kv VALUES ('a', 'x', 'old1'), ('a', 'y', 'old2'), ('b', 'x', 'old3')"
    )
    await db.execute_write("CREATE TABLE logs (msg TEXT)")
    await db.execute_write("INSERT INTO logs VALUES ('hello'), ('world')")

    # Compound PK scope + undo
    r = await ds.client.post(
        "/extra/kv/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "pks", "pks": ["a,x", "b,x"]},
            "operations": [{"column": "v", "op": "prefix", "value": "new:"}],
        },
        actor={"id": "root"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["updated"] == 2
    vals = [
        tuple(row)
        for row in (await db.execute("SELECT ns, k, v FROM kv ORDER BY ns, k")).rows
    ]
    assert vals == [("a", "x", "new:old1"), ("a", "y", "old2"), ("b", "x", "new:old3")]

    undo = await ds.client.post(
        "/extra/kv/-/bulk-update/undo",
        json={"undo_token": r.json()["undo_token"]},
        actor={"id": "root"},
    )
    assert undo.status_code == 200
    assert undo.json()["restored"] == 2

    # rowid table scope
    r_log = await ds.client.post(
        "/extra/logs/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "pks", "pks": ["2"]},
            "operations": [{"column": "msg", "op": "upper"}],
        },
        actor={"id": "root"},
    )
    assert r_log.status_code == 200, r_log.text
    assert [
        row[0] for row in (await db.execute("SELECT msg FROM logs ORDER BY rowid")).rows
    ] == ["hello", "WORLD"]


@pytest.mark.asyncio
async def test_bulk_update_distinct_values_and_sql_expression_security():
    ds, db = await _make_ds(
        permissions={
            "view-table": True,
            "update-row": True,
            "execute-sql": False,
        },
        root_enabled=False,
    )
    await db.execute_write("CREATE TABLE secrets (id INTEGER PRIMARY KEY, secret TEXT)")
    await db.execute_write("INSERT INTO secrets VALUES (1, 'top-secret')")

    # Distinct values includes NULL and empty string
    dist = await ds.client.post(
        "/shop/products/-/bulk-update/distinct",
        json={"column": "category", "scope": {"mode": "filter", "query_string": ""}},
    )
    assert dist.status_code == 200, dist.text
    vals = dist.json()["values"]
    assert any(v["is_null"] and v["count"] == 1 for v in vals)
    assert any(v["value"] == "" and v["count"] == 1 for v in vals)

    # Custom SQL rejected without execute-sql permission
    sql_denied = await ds.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "all"},
            "operations": [
                {"column": "price", "op": "sql", "expression": "price * 2"}
            ],
        },
    )
    assert sql_denied.status_code == 403

    # With execute-sql enabled, valid expression works
    ds2, _ = await _make_ds(root_enabled=True)
    sql_ok = await ds2.client.post(
        "/shop/products/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "all"},
            "operations": [
                {
                    "column": "status",
                    "op": "sql",
                    "expression": "CASE WHEN price >= 20 THEN 'premium' ELSE 'standard' END",
                }
            ],
        },
        actor={"id": "root"},
    )
    assert sql_ok.status_code == 200, sql_ok.text
    assert sql_ok.json()["changed_count"] == 4
