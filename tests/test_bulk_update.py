import json

import pytest

from datasette.app import Datasette
from datasette.views.bulk_update import AUDIT_LOG_TABLE, cleanup_expired_undo_tables


async def _make_ds(*, permissions=None, root_enabled=True, db_name="shop"):
    config = {"permissions": permissions} if permissions is not None else {}
    ds = Datasette(config=config)
    ds.root_enabled = root_enabled
    db = ds.add_memory_database(db_name)
    await db.execute_write("DROP TABLE IF EXISTS products")
    await db.execute_write(f'DROP TABLE IF EXISTS "{AUDIT_LOG_TABLE}"')
    # Drop any leftover __undo_* tables in shared memory db
    existing = (
        await db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE '__undo_%'"
        )
    ).rows
    for row in existing:
        await db.execute_write(f'DROP TABLE IF EXISTS "{row[0]}"')
    await db.execute_write("""
        CREATE TABLE products (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT,
            status TEXT NOT NULL,
            price REAL NOT NULL,
            url TEXT
        )
        """)
    await db.execute_write("""
        INSERT INTO products (id, name, category, status, price, url) VALUES
            (1, '  Mug  ', 'kitchen', 'draft', 10.0, 'http://example.com/mug'),
            (2, 'Apron', 'Kitchen', 'draft', 20.0, 'http://example.com/apron'),
            (3, 'Cap', NULL, 'active', 15.0, NULL),
            (4, 'Tote', '', 'active', 30.0, 'https://example.com/tote')
        """)
    return ds, db


@pytest.mark.asyncio
async def test_bulk_update_permissions():
    ds, _ = await _make_ds(root_enabled=True, db_name="shop_perms")
    # Anonymous cannot bulk update
    resp = await ds.client.post(
        "/shop_perms/products/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "filter", "query_string": ""},
            "operations": [{"column": "status", "op": "set", "value": "active"}],
        },
    )
    assert resp.status_code == 403

    # Table HTML hides bulk update buttons for anonymous
    html_anon = await ds.client.get("/shop_perms/products")
    assert html_anon.status_code == 200
    assert 'data-table-action="bulk-update"' not in html_anon.text

    # Table HTML shows bulk update and bulk delete buttons for root
    html_root = await ds.client.get("/shop_perms/products", actor={"id": "root"})
    assert html_root.status_code == 200
    assert 'data-table-action="bulk-update"' in html_root.text
    assert 'data-table-action="bulk-delete"' in html_root.text
    assert 'data-table-action="toggle-select-rows"' in html_root.text
    assert "edit-tools-bulk-update.js" in html_root.text


@pytest.mark.asyncio
async def test_bulk_update_sqlite_undo_table_and_audit_log():
    ds, db = await _make_ds(db_name="shop_undo")
    # Dry run on filtered rows (status=draft)
    dry = await ds.client.post(
        "/shop_undo/products/-/bulk-update",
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

    # Verify dry run created no audit log or undo tables and did NOT modify data
    assert not await db.table_exists(AUDIT_LOG_TABLE)

    # Execute update
    exec_resp = await ds.client.post(
        "/shop_undo/products/-/bulk-update",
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
    log_id = exec_data["log_id"]
    undo_table = exec_data["undo_table"]
    assert undo_table == f"__undo_{log_id}_products"
    assert exec_data["audit_log_table"] == AUDIT_LOG_TABLE

    # Backup table exists in SQLite itself and holds the exact old values!
    assert await db.table_exists(undo_table)
    backup_rows = (
        await db.execute(f'SELECT id, status, price FROM "{undo_table}" ORDER BY id')
    ).rows
    assert [tuple(r) for r in backup_rows] == [
        (1, "draft", 10.0),
        (2, "draft", 20.0),
    ]

    # Audit log table exists and recorded everything
    assert await db.table_exists(AUDIT_LOG_TABLE)
    log_row = (
        await db.execute(f'SELECT * FROM "{AUDIT_LOG_TABLE}" WHERE id = ?', [log_id])
    ).first()
    assert log_row["table_name"] == "products"
    assert log_row["actor_id"] == "root"
    assert log_row["scope_mode"] == "filter"
    assert log_row["row_count"] == 2
    assert log_row["undo_table"] == undo_table
    assert log_row["undone_at"] is None
    assert json.loads(log_row["columns_json"]) == ["status", "price"]
    assert "UPDATE OR ABORT products" in log_row["sql"]

    # Both tables are automatically hidden by Datasette
    hidden = await db.hidden_table_names()
    assert AUDIT_LOG_TABLE in hidden
    assert undo_table in hidden

    # Internal audit & undo tables cannot themselves be bulk-updated
    for internal_table in (AUDIT_LOG_TABLE, undo_table):
        bad = await ds.client.post(
            f"/shop_undo/{internal_table}/-/bulk-update",
            json={
                "dry_run": True,
                "scope": {"mode": "all"},
                "operations": [{"column": "status", "op": "set", "value": "x"}],
            },
            actor={"id": "root"},
        )
        assert bad.status_code == 400

    # Target table has new values
    after_rows = (
        await db.execute("SELECT id, status, price FROM products ORDER BY id")
    ).rows
    assert [tuple(r) for r in after_rows] == [
        (1, "active", 11.0),
        (2, "active", 22.0),
        (3, "active", 15.0),
        (4, "active", 30.0),
    ]

    # History endpoint lists this entry with undo_available=True
    hist = await ds.client.get(
        "/shop_undo/products/-/bulk-update/history", actor={"id": "root"}
    )
    assert hist.status_code == 200, hist.text
    entries = hist.json()["entries"]
    assert len(entries) == 1
    assert entries[0]["id"] == log_id
    assert entries[0]["undo_table"] == undo_table
    assert entries[0]["undo_available"] is True

    # Unauthorized actor cannot undo
    denied_undo = await ds.client.post(
        "/shop_undo/products/-/bulk-update/undo",
        json={"log_id": log_id},
        actor={"id": "someone-else"},
    )
    assert denied_undo.status_code == 403

    # Undo restores exact values, drops __undo_X, clears undo_table, AND logs undo_update row!
    undo_resp = await ds.client.post(
        "/shop_undo/products/-/bulk-update/undo",
        json={"log_id": log_id},
        actor={"id": "root"},
    )
    assert undo_resp.status_code == 200, undo_resp.text
    undo_data = undo_resp.json()
    assert undo_data["restored"] == 2
    undo_log_id = undo_data["undo_log_id"]
    assert undo_log_id > log_id

    # Verify the undo operation itself was recorded in _bulk_update_log
    undo_log_row = (
        await db.execute(
            f'SELECT action, actor_id, table_name, scope_mode, scope_description, row_count, undo_table FROM "{AUDIT_LOG_TABLE}" WHERE id = ?',
            [undo_log_id],
        )
    ).first()
    assert undo_log_row["action"] == "undo_update"
    assert undo_log_row["actor_id"] == "root"
    assert undo_log_row["table_name"] == "products"
    assert undo_log_row["scope_mode"] == "undo"
    assert undo_log_row["scope_description"] == f"undo of #{log_id}"
    assert undo_log_row["row_count"] == 2
    assert undo_log_row["undo_table"] is None

    # Undo log rows themselves cannot be undone
    undo_of_undo = await ds.client.post(
        "/shop_undo/products/-/bulk-update/undo",
        json={"log_id": undo_log_id},
        actor={"id": "root"},
    )
    assert undo_of_undo.status_code == 400

    restored_rows = (
        await db.execute("SELECT id, status, price FROM products ORDER BY id")
    ).rows
    assert [tuple(r) for r in restored_rows] == [
        (1, "draft", 10.0),
        (2, "draft", 20.0),
        (3, "active", 15.0),
        (4, "active", 30.0),
    ]

    # __undo_X table is dropped, audit log row stays with undo_table=NULL and undone_at set
    assert not await db.table_exists(undo_table)
    log_after = (
        await db.execute(
            f'SELECT undo_table, undone_at, undone_by FROM "{AUDIT_LOG_TABLE}" WHERE id = ?',
            [log_id],
        )
    ).first()
    assert log_after["undo_table"] is None
    assert log_after["undone_at"] is not None
    assert log_after["undone_by"] == "root"

    # Second undo attempt returns 409
    undo_again = await ds.client.post(
        "/shop_undo/products/-/bulk-update/undo",
        json={"log_id": log_id},
        actor={"id": "root"},
    )
    assert undo_again.status_code == 409


@pytest.mark.asyncio
async def test_bulk_update_undo_table_expiration_clears_audit_column():
    ds, db = await _make_ds(db_name="shop_expiry")
    resp = await ds.client.post(
        "/shop_expiry/products/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "filter", "query_string": "status=draft"},
            "operations": [{"column": "status", "op": "set", "value": "published"}],
        },
        actor={"id": "root"},
    )
    assert resp.status_code == 200
    log_id = resp.json()["log_id"]
    undo_table = resp.json()["undo_table"]
    assert await db.table_exists(undo_table)

    # Simulate 1 hour passing by setting expires_at into the past
    await db.execute_write(
        f'UPDATE "{AUDIT_LOG_TABLE}" SET expires_at = ? WHERE id = ?',
        ["2020-01-01T00:00:00Z", log_id],
    )

    # Attempting to undo an expired backup drops the table, clears undo_table, and returns 410
    undo_resp = await ds.client.post(
        "/shop_expiry/products/-/bulk-update/undo",
        json={"log_id": log_id},
        actor={"id": "root"},
    )
    assert undo_resp.status_code == 410
    assert "expired" in undo_resp.json()["errors"][0].lower()

    # Backup table was dropped
    assert not await db.table_exists(undo_table)

    # Permanent audit log row still exists, with undo_table cleared to NULL
    log_row = (
        await db.execute(
            f'SELECT id, table_name, sql, row_count, undo_table, undone_at FROM "{AUDIT_LOG_TABLE}" WHERE id = ?',
            [log_id],
        )
    ).first()
    assert log_row is not None
    assert log_row["table_name"] == "products"
    assert log_row["row_count"] == 2
    assert log_row["undo_table"] is None
    assert log_row["undone_at"] is None
    assert "UPDATE OR ABORT products" in log_row["sql"]

    # History endpoint also sweeps expired tables automatically
    resp2 = await ds.client.post(
        "/shop_expiry/products/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "pks", "pks": ["3"]},
            "operations": [{"column": "status", "op": "set", "value": "archived"}],
        },
        actor={"id": "root"},
    )
    assert resp2.status_code == 200
    log_id2 = resp2.json()["log_id"]
    undo_table2 = resp2.json()["undo_table"]
    assert await db.table_exists(undo_table2)

    await db.execute_write(
        f'UPDATE "{AUDIT_LOG_TABLE}" SET expires_at = ? WHERE id = ?',
        ["2020-01-01T00:00:00Z", log_id2],
    )
    hist = await ds.client.get(
        "/shop_expiry/products/-/bulk-update/history", actor={"id": "root"}
    )
    assert hist.status_code == 200
    assert not await db.table_exists(undo_table2)
    entry2 = next(e for e in hist.json()["entries"] if e["id"] == log_id2)
    assert entry2["undo_table"] is None
    assert entry2["undo_available"] is False


@pytest.mark.asyncio
async def test_bulk_update_requires_confirm_all_rows_when_unfiltered():
    ds, _ = await _make_ds(db_name="shop_confirm")
    resp = await ds.client.post(
        "/shop_confirm/products/-/bulk-update",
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
        "/shop_confirm/products/-/bulk-update",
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
    ds, db = await _make_ds(db_name="shop_ops")

    resp = await ds.client.post(
        "/shop_ops/products/-/bulk-update",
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

    tpl_resp = await ds.client.post(
        "/shop_ops/products/-/bulk-update",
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
    ds, _ = await _make_ds(db_name="shop_nn")
    dry = await ds.client.post(
        "/shop_nn/products/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "all"},
            "operations": [{"column": "status", "op": "set_null"}],
        },
        actor={"id": "root"},
    )
    assert dry.status_code == 200
    assert dry.json()["null_violations"] == [{"column": "status", "count": 4}]

    pk_err = await ds.client.post(
        "/shop_nn/products/-/bulk-update",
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
async def test_bulk_update_compound_pk_and_rowid_tables_with_sqlite_undo():
    ds = Datasette()
    ds.root_enabled = True
    db = ds.add_memory_database("extra_undo")
    await db.execute_write(
        "CREATE TABLE kv (ns TEXT, k TEXT, v TEXT, PRIMARY KEY (ns, k))"
    )
    await db.execute_write(
        "INSERT INTO kv VALUES ('a', 'x', 'old1'), ('a', 'y', 'old2'), ('b', 'x', 'old3')"
    )
    await db.execute_write("CREATE TABLE logs (msg TEXT)")
    await db.execute_write("INSERT INTO logs VALUES ('hello'), ('world')")

    # Compound PK scope + SQLite __undo_X backup + undo
    r = await ds.client.post(
        "/extra_undo/kv/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "pks", "pks": ["a,x", "b,x"]},
            "operations": [{"column": "v", "op": "prefix", "value": "new:"}],
        },
        actor={"id": "root"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["updated"] == 2
    kv_undo_table = r.json()["undo_table"]
    assert await db.table_exists(kv_undo_table)
    vals = [
        tuple(row)
        for row in (await db.execute("SELECT ns, k, v FROM kv ORDER BY ns, k")).rows
    ]
    assert vals == [("a", "x", "new:old1"), ("a", "y", "old2"), ("b", "x", "new:old3")]

    undo = await ds.client.post(
        "/extra_undo/kv/-/bulk-update/undo",
        json={"log_id": r.json()["log_id"]},
        actor={"id": "root"},
    )
    assert undo.status_code == 200
    assert undo.json()["restored"] == 2
    assert not await db.table_exists(kv_undo_table)
    vals_after = [
        tuple(row)
        for row in (await db.execute("SELECT ns, k, v FROM kv ORDER BY ns, k")).rows
    ]
    assert vals_after == [("a", "x", "old1"), ("a", "y", "old2"), ("b", "x", "old3")]

    # rowid table scope + SQLite __undo_X backup + undo
    r_log = await ds.client.post(
        "/extra_undo/logs/-/bulk-update",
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

    undo_log = await ds.client.post(
        "/extra_undo/logs/-/bulk-update/undo",
        json={"log_id": r_log.json()["log_id"]},
        actor={"id": "root"},
    )
    assert undo_log.status_code == 200, undo_log.text
    assert undo_log.json()["restored"] == 1
    assert [
        row[0] for row in (await db.execute("SELECT msg FROM logs ORDER BY rowid")).rows
    ] == ["hello", "world"]


@pytest.mark.asyncio
async def test_bulk_update_distinct_values_and_sql_expression_security():
    ds, db = await _make_ds(
        permissions={
            "view-table": True,
            "update-row": True,
            "execute-sql": True,
            "execute-write-sql": False,
        },
        root_enabled=False,
        db_name="shop_sec",
    )
    await db.execute_write("CREATE TABLE secrets (id INTEGER PRIMARY KEY, secret TEXT)")
    await db.execute_write("INSERT INTO secrets VALUES (1, 'top-secret')")

    dist = await ds.client.post(
        "/shop_sec/products/-/bulk-update/distinct",
        json={"column": "category", "scope": {"mode": "filter", "query_string": ""}},
    )
    assert dist.status_code == 200, dist.text
    vals = dist.json()["values"]
    assert any(v["is_null"] and v["count"] == 1 for v in vals)
    assert any(v["value"] == "" and v["count"] == 1 for v in vals)

    sql_denied = await ds.client.post(
        "/shop_sec/products/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "all"},
            "operations": [{"column": "price", "op": "sql", "expression": "price * 2"}],
        },
    )
    assert sql_denied.status_code == 403

    ds2, _ = await _make_ds(root_enabled=True, db_name="shop_sec2")
    sql_ok = await ds2.client.post(
        "/shop_sec2/products/-/bulk-update",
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


@pytest.mark.asyncio
async def test_bulk_delete_filtered_selected_undo_and_audit_log():
    ds, db = await _make_ds(db_name="shop_delete")

    # Anonymous cannot bulk delete
    anon = await ds.client.post(
        "/shop_delete/products/-/bulk-delete",
        json={
            "dry_run": True,
            "scope": {"mode": "filter", "query_string": "status=draft"},
        },
    )
    assert anon.status_code == 403

    # Dry run on filtered rows (status=draft)
    dry = await ds.client.post(
        "/shop_delete/products/-/bulk-delete",
        json={
            "dry_run": True,
            "scope": {"mode": "filter", "query_string": "status=draft"},
        },
        actor={"id": "root"},
    )
    assert dry.status_code == 200, dry.text
    dry_data = dry.json()
    assert dry_data["action"] == "delete"
    assert dry_data["scope_count"] == 2
    assert dry_data["is_unfiltered"] is False
    assert len(dry_data["preview_rows"]) == 2
    assert "DELETE FROM products" in dry_data["sql"]
    # Dry run did not delete any rows
    assert (await db.execute("SELECT count(*) FROM products")).single_value() == 4

    # Unfiltered bulk delete requires confirm_all_rows
    unfiltered_err = await ds.client.post(
        "/shop_delete/products/-/bulk-delete",
        json={"dry_run": False, "scope": {"mode": "filter", "query_string": ""}},
        actor={"id": "root"},
    )
    assert unfiltered_err.status_code == 400
    assert "confirm_all_rows" in unfiltered_err.json()["errors"][0]

    # Execute filtered bulk delete
    exec_resp = await ds.client.post(
        "/shop_delete/products/-/bulk-delete",
        json={
            "dry_run": False,
            "scope": {"mode": "filter", "query_string": "status=draft"},
        },
        actor={"id": "root"},
    )
    assert exec_resp.status_code == 200, exec_resp.text
    exec_data = exec_resp.json()
    assert exec_data["deleted"] == 2
    assert exec_data["undo_available"] is True
    log_id = exec_data["log_id"]
    undo_table = exec_data["undo_table"]
    assert undo_table == f"__undo_{log_id}_products"

    # Only 2 active rows remain in target table; 2 deleted rows live in __undo_X
    remaining_ids = [
        r[0] for r in (await db.execute("SELECT id FROM products ORDER BY id")).rows
    ]
    assert remaining_ids == [3, 4]
    assert await db.table_exists(undo_table)
    backup_ids = [
        r[0]
        for r in (await db.execute(f'SELECT id FROM "{undo_table}" ORDER BY id')).rows
    ]
    assert backup_ids == [1, 2]

    # Audit log has action='delete'
    log_row = (
        await db.execute(
            f'SELECT action, row_count, undo_table, sql FROM "{AUDIT_LOG_TABLE}" WHERE id = ?',
            [log_id],
        )
    ).first()
    assert log_row["action"] == "delete"
    assert log_row["row_count"] == 2
    assert log_row["undo_table"] == undo_table
    assert "DELETE FROM products" in log_row["sql"]

    # Undo delete restores both rows, drops __undo_X, and logs action='undo_delete'
    undo_resp = await ds.client.post(
        "/shop_delete/products/-/bulk-delete/undo",
        json={"log_id": log_id},
        actor={"id": "root"},
    )
    assert undo_resp.status_code == 200, undo_resp.text
    undo_data = undo_resp.json()
    assert undo_data["action"] == "delete"
    assert undo_data["restored"] == 2
    undo_log_id = undo_data["undo_log_id"]
    assert not await db.table_exists(undo_table)

    restored = [
        tuple(r)
        for r in (
            await db.execute("SELECT id, name, status, price FROM products ORDER BY id")
        ).rows
    ]
    assert restored == [
        (1, "  Mug  ", "draft", 10.0),
        (2, "Apron", "draft", 20.0),
        (3, "Cap", "active", 15.0),
        (4, "Tote", "active", 30.0),
    ]

    undo_log_row = (
        await db.execute(
            f'SELECT action, scope_description, row_count, undo_table FROM "{AUDIT_LOG_TABLE}" WHERE id = ?',
            [undo_log_id],
        )
    ).first()
    assert undo_log_row["action"] == "undo_delete"
    assert undo_log_row["scope_description"] == f"undo of #{log_id}"
    assert undo_log_row["row_count"] == 2
    assert undo_log_row["undo_table"] is None

    # History endpoint returns both the undo_delete and the delete entries
    hist = await ds.client.get(
        "/shop_delete/products/-/bulk-update/history", actor={"id": "root"}
    )
    assert hist.status_code == 200
    actions = [e["action"] for e in hist.json()["entries"]]
    assert actions == ["undo_delete", "delete"]


@pytest.mark.asyncio
async def test_bulk_delete_selected_pks_and_rowid_undo():
    ds = Datasette()
    ds.root_enabled = True
    db = ds.add_memory_database("del_rowid")
    await db.execute_write("DROP TABLE IF EXISTS logs")
    await db.execute_write(f'DROP TABLE IF EXISTS "{AUDIT_LOG_TABLE}"')
    await db.execute_write("CREATE TABLE logs (msg TEXT)")
    await db.execute_write("INSERT INTO logs VALUES ('alpha'), ('beta'), ('gamma')")

    r = await ds.client.post(
        "/del_rowid/logs/-/bulk-delete",
        json={"dry_run": False, "scope": {"mode": "pks", "pks": ["1", "3"]}},
        actor={"id": "root"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] == 2
    assert [
        tuple(row)
        for row in (await db.execute("SELECT rowid, msg FROM logs ORDER BY rowid")).rows
    ] == [(2, "beta")]

    undo = await ds.client.post(
        "/del_rowid/logs/-/bulk-delete/undo",
        json={"log_id": r.json()["log_id"]},
        actor={"id": "root"},
    )
    assert undo.status_code == 200, undo.text
    assert undo.json()["restored"] == 2
    assert [
        tuple(row)
        for row in (await db.execute("SELECT rowid, msg FROM logs ORDER BY rowid")).rows
    ] == [(1, "alpha"), (2, "beta"), (3, "gamma")]


@pytest.mark.asyncio
async def test_lifo_undo_stack_preview_and_toolbar_button():
    ds, _ = await _make_ds(db_name="shop_lifo")

    # Initially toolbar undo button is hidden on the table page
    html0 = await ds.client.get("/shop_lifo/products", actor={"id": "root"})
    assert html0.status_code == 200
    assert 'data-table-action="bulk-undo" hidden' in html0.text

    # Operation #1: update status of draft rows
    op1 = await ds.client.post(
        "/shop_lifo/products/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "filter", "query_string": "status=draft"},
            "operations": [{"column": "status", "op": "set", "value": "review"}],
        },
        actor={"id": "root"},
    )
    assert op1.status_code == 200
    id1 = op1.json()["log_id"]

    # Operation #2: delete row 4
    op2 = await ds.client.post(
        "/shop_lifo/products/-/bulk-delete",
        json={"dry_run": False, "scope": {"mode": "pks", "pks": ["4"]}},
        actor={"id": "root"},
    )
    assert op2.status_code == 200
    id2 = op2.json()["log_id"]

    # Navigating back to table page shows visible toolbar Undo button for #2 (delete)
    html1 = await ds.client.get("/shop_lifo/products", actor={"id": "root"})
    assert html1.status_code == 200
    assert 'data-table-action="bulk-undo"' in html1.text
    assert 'data-table-action="bulk-undo" hidden' not in html1.text
    assert "Undo last bulk delete" in html1.text
    assert 'title="1 row · id, name, category, status, price, url · ' in html1.text

    # LIFO: attempting to undo #1 out of order returns 409 Conflict
    ooo = await ds.client.post(
        "/shop_lifo/products/-/bulk-update/undo",
        json={"log_id": id1},
        actor={"id": "root"},
    )
    assert ooo.status_code == 409
    assert f"#{id2}" in ooo.json()["errors"][0]

    # Undo preview returns #2 (delete) with stack_depth=2 and live seconds_remaining
    prev2 = await ds.client.get(
        "/shop_lifo/products/-/bulk-update/undo-preview", actor={"id": "root"}
    )
    assert prev2.status_code == 200, prev2.text
    p2 = prev2.json()
    assert p2["entry"]["id"] == id2
    assert p2["entry"]["action"] == "delete"
    assert p2["entry"]["seconds_remaining"] > 3500
    assert p2["stack_depth"] == 2
    assert len(p2["preview_rows"]) == 1

    # History marks #2 as top of stack and #1 as blocked_by_id=id2
    hist = await ds.client.get(
        "/shop_lifo/products/-/bulk-update/history", actor={"id": "root"}
    )
    entries = {e["id"]: e for e in hist.json()["entries"]}
    assert entries[id2]["undo_available"] is True
    assert entries[id1]["undo_available"] is False
    assert entries[id1]["blocked_by_id"] == id2

    # Undo #2 -> returns next_undo pointing to #1!
    u2 = await ds.client.post(
        "/shop_lifo/products/-/bulk-update/undo",
        json={"log_id": id2},
        actor={"id": "root"},
    )
    assert u2.status_code == 200, u2.text
    assert u2.json()["restored"] == 1
    assert u2.json()["next_undo"]["id"] == id1
    assert u2.json()["next_undo"]["action"] == "update"
    html = await ds.client.get("/shop_lifo/products", actor={"id": "root"})
    assert "Undo last bulk update" in html.text
    assert 'title="2 rows · status · ' in html.text

    # Undo preview now previews #1 (update) with current -> restore cells!
    prev1 = await ds.client.get(
        "/shop_lifo/products/-/bulk-update/undo-preview", actor={"id": "root"}
    )
    assert prev1.status_code == 200, prev1.text
    p1 = prev1.json()
    assert p1["entry"]["id"] == id1
    assert p1["stack_depth"] == 1
    assert p1["preview_rows"][0]["cells"]["status"] == {
        "current": "review",
        "restore": "draft",
        "changed": True,
    }

    # Undo #1 -> stack is now empty (next_undo is None)
    u1 = await ds.client.post(
        "/shop_lifo/products/-/bulk-update/undo",
        json={"log_id": id1},
        actor={"id": "root"},
    )
    assert u1.status_code == 200, u1.text
    assert u1.json()["restored"] == 2
    assert u1.json()["next_undo"] is None

    # Table page hides the toolbar Undo button again
    html2 = await ds.client.get("/shop_lifo/products", actor={"id": "root"})
    assert 'data-table-action="bulk-undo" hidden' in html2.text


@pytest.mark.asyncio
async def test_bulk_update_not_duplicated_in_table_actions_menu():
    ds, _ = await _make_ds(db_name="shop_menu")
    html = await ds.client.get("/shop_menu/products", actor={"id": "root"})
    assert html.status_code == 200
    # Visible toolbar buttons exist
    assert 'data-table-action="bulk-update"' in html.text
    assert 'data-table-action="bulk-delete"' in html.text
    # Redundant Table actions menu entries were removed
    assert "Bulk update rows" not in html.text
    assert "Bulk delete rows" not in html.text


@pytest.mark.asyncio
async def test_normalize_date_converter_modes_and_error_handling():
    ds = Datasette()
    ds.root_enabled = True
    db = ds.add_memory_database("dates_db")
    await db.execute_write("DROP TABLE IF EXISTS events")
    await db.execute_write(f'DROP TABLE IF EXISTS "{AUDIT_LOG_TABLE}"')
    await db.execute_write(
        "CREATE TABLE events (id INTEGER PRIMARY KEY, raw_date TEXT)"
    )
    await db.execute_write("""
        INSERT INTO events (id, raw_date) VALUES
            (1, 'March 15, 2024'),
            (2, '2024/03/15 14:30'),
            (3, '2024-03-15 00:00:00'),
            (4, '05/04/2024'),
            (5, 'TBD'),
            (6, NULL)
        """)

    # Dry run in auto mode with on_error='keep'
    dry = await ds.client.post(
        "/dates_db/events/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "all"},
            "changed_only": False,
            "operations": [
                {
                    "column": "raw_date",
                    "op": "convert",
                    "converter": "normalize_date",
                    "options": {"mode": "auto", "dayfirst": False, "fuzzy": False},
                    "on_error": "keep",
                }
            ],
        },
        actor={"id": "root"},
    )
    assert dry.status_code == 200, dry.text
    d = dry.json()
    by_pk = {r["pk_display"]: r["cells"]["raw_date"] for r in d["preview_rows"]}
    assert by_pk["1"]["new"] == "2024-03-15"
    assert by_pk["2"]["new"] == "2024-03-15 14:30:00"
    # Explicit midnight still detected as having a time component
    assert by_pk["3"]["new"] == "2024-03-15 00:00:00"
    assert by_pk["4"]["new"] == "2024-05-04"
    assert by_pk["5"]["new"] == "TBD"
    assert by_pk["5"]["changed"] is False
    assert by_pk["6"]["new"] is None
    assert len(d["conversion_errors"]) == 1
    assert d["conversion_errors"][0]["count"] == 1
    assert d["conversion_errors"][0]["samples"][0]["value"] == "TBD"
    assert "-- Python converter:" in d["sql"]

    # Dayfirst=True parses 05/04/2024 as 2024-04-05
    dry_df = await ds.client.post(
        "/dates_db/events/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "pks", "pks": ["4"]},
            "operations": [
                {
                    "column": "raw_date",
                    "op": "convert",
                    "converter": "normalize_date",
                    "options": {"mode": "date", "dayfirst": True},
                    "on_error": "keep",
                }
            ],
        },
        actor={"id": "root"},
    )
    assert dry_df.status_code == 200, dry_df.text
    assert dry_df.json()["preview_rows"][0]["cells"]["raw_date"]["new"] == "2024-04-05"

    # Datetime mode forces YYYY-MM-DD HH:MM:SS even for date-only input
    dry_dt = await ds.client.post(
        "/dates_db/events/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "pks", "pks": ["1"]},
            "operations": [
                {
                    "column": "raw_date",
                    "op": "convert",
                    "converter": "normalize_date",
                    "options": {"mode": "datetime"},
                    "on_error": "keep",
                }
            ],
        },
        actor={"id": "root"},
    )
    assert dry_dt.status_code == 200, dry_dt.text
    assert (
        dry_dt.json()["preview_rows"][0]["cells"]["raw_date"]["new"]
        == "2024-03-15 00:00:00"
    )

    # on_error='null' converts 'TBD' to NULL
    dry_null = await ds.client.post(
        "/dates_db/events/-/bulk-update",
        json={
            "dry_run": True,
            "scope": {"mode": "pks", "pks": ["5"]},
            "operations": [
                {
                    "column": "raw_date",
                    "op": "convert",
                    "converter": "normalize_date",
                    "options": {"mode": "auto"},
                    "on_error": "null",
                }
            ],
        },
        actor={"id": "root"},
    )
    assert dry_null.status_code == 200, dry_null.text
    assert dry_null.json()["preview_rows"][0]["cells"]["raw_date"]["new"] is None

    # on_error='fail' blocks execution and rolls back cleanly with detailed error
    fail_exec = await ds.client.post(
        "/dates_db/events/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "all"},
            "confirm_all_rows": True,
            "operations": [
                {
                    "column": "raw_date",
                    "op": "convert",
                    "converter": "normalize_date",
                    "options": {"mode": "auto"},
                    "on_error": "fail",
                }
            ],
        },
        actor={"id": "root"},
    )
    assert fail_exec.status_code == 400
    assert "TBD" in fail_exec.json()["errors"][0]
    # Table remains untouched
    assert (
        await db.execute("SELECT raw_date FROM events WHERE id = 1")
    ).single_value() == "March 15, 2024"

    # Execute with on_error='keep', then verify undo restores original values
    ok_exec = await ds.client.post(
        "/dates_db/events/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "all"},
            "confirm_all_rows": True,
            "operations": [
                {
                    "column": "raw_date",
                    "op": "convert",
                    "converter": "normalize_date",
                    "options": {"mode": "auto"},
                    "on_error": "keep",
                }
            ],
        },
        actor={"id": "root"},
    )
    assert ok_exec.status_code == 200, ok_exec.text
    assert ok_exec.json()["updated"] == 3  # ids 1, 2, 4 changed (3 already matched)
    rows_after = dict(
        (await db.execute("SELECT id, raw_date FROM events ORDER BY id")).rows
    )
    assert rows_after == {
        1: "2024-03-15",
        2: "2024-03-15 14:30:00",
        3: "2024-03-15 00:00:00",
        4: "2024-05-04",
        5: "TBD",
        6: None,
    }

    undo = await ds.client.post(
        "/dates_db/events/-/bulk-update/undo",
        json={"log_id": ok_exec.json()["log_id"]},
        actor={"id": "root"},
    )
    assert undo.status_code == 200, undo.text
    assert (
        await db.execute("SELECT raw_date FROM events WHERE id = 1")
    ).single_value() == "March 15, 2024"


@pytest.mark.asyncio
async def test_builtin_value_converters():
    ds = Datasette()
    ds.root_enabled = True
    db = ds.add_memory_database("conv_db")
    await db.execute_write("DROP TABLE IF EXISTS items")
    await db.execute_write("""
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            ts TEXT,
            title TEXT,
            html_col TEXT,
            empty_col TEXT,
            price_text TEXT,
            flag TEXT,
            tags TEXT,
            payload TEXT,
            link TEXT
        )
        """)
    await db.execute_write("""
        INSERT INTO items VALUES (
            1,
            '1700000000',
            '  hello   café\tWORLD  ',
            '<p>Hello &amp; <b>world</b></p>',
            '   ',
            '$1,234.50',
            'Yes',
            'python, sqlite, , datasette',
            '{"b": 1, "a": 2}',
            'https://www.Example.com/post?id=42&utm_source=x&fbclid=abc#frag'
        )
        """)

    async def preview(col, converter, options=None):
        resp = await ds.client.post(
            "/conv_db/items/-/bulk-update",
            json={
                "dry_run": True,
                "scope": {"mode": "pks", "pks": ["1"]},
                "changed_only": False,
                "operations": [
                    {
                        "column": col,
                        "op": "convert",
                        "converter": converter,
                        "options": options or {},
                    }
                ],
            },
            actor={"id": "root"},
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["preview_rows"][0]["cells"][col]["new"]

    assert (
        await preview("ts", "unix_timestamp", {"mode": "datetime"})
        == "2023-11-14 22:13:20"
    )
    assert await preview("ts", "unix_timestamp", {"mode": "date"}) == "2023-11-14"
    assert await preview("title", "trim", {"side": "both"}) == "hello   café\tWORLD"
    assert await preview("title", "collapse_whitespace") == "hello café WORLD"
    assert await preview("title", "title_case") == "  Hello   Café\tWorld  "
    assert await preview("title", "slugify") == "hello-cafe-world"
    assert (
        await preview(
            "title",
            "regex_replace",
            {"pattern": r"\s+", "replacement": "_", "ignore_case": False},
        )
        == "_hello_café_WORLD_"
    )
    assert await preview("html_col", "strip_html") == "Hello & world"
    assert await preview("empty_col", "empty_to_null") is None
    # Both columns have TEXT affinity, so SQLite stores the numbers as text.
    assert await preview("price_text", "parse_number") == "1234.5"
    assert await preview("flag", "parse_boolean") == "1"
    assert (
        await preview("tags", "split_to_json_array", {"delimiter": ","})
        == '["python", "sqlite", "datasette"]'
    )
    assert (
        await preview("payload", "format_json", {"style": "compact"}) == '{"b":1,"a":2}'
    )
    assert await preview("link", "extract_domain", {"strip_www": True}) == "example.com"
    assert (
        await preview("link", "clean_url", {"strip_tracking": True})
        == "https://www.example.com/post?id=42#frag"
    )


@pytest.mark.asyncio
async def test_custom_plugin_register_value_converters_hook():
    from datasette import hookimpl
    from datasette.plugins import pm
    from datasette.value_converters import ConverterOption, ValueConverter

    class ReverseTextConverter(ValueConverter):
        name = "test_reverse_text"
        label = "Reverse text"
        description = "Reverse characters in a string."
        category = "Custom plugin"
        options = (
            ConverterOption(
                name="suffix",
                label="Append suffix",
                type="text",
                default="",
            ),
        )

        def convert(self, value, options):
            return str(value)[::-1] + options["suffix"]

    class CustomConverterPlugin:
        __name__ = "custom_converter_test_plugin"

        @hookimpl
        def register_value_converters(self, datasette):
            return [ReverseTextConverter()]

    plugin = CustomConverterPlugin()
    pm.register(plugin, name="custom_converter_test_plugin")
    try:
        ds, db = await _make_ds(db_name="shop_plugin_conv")
        assert "test_reverse_text" in ds.get_value_converters()

        # Exposed in table page UI metadata
        html = await ds.client.get("/shop_plugin_conv/products", actor={"id": "root"})
        assert html.status_code == 200
        assert "test_reverse_text" in html.text
        assert "Custom plugin" in html.text

        # Executes cleanly in bulk update + undo
        resp = await ds.client.post(
            "/shop_plugin_conv/products/-/bulk-update",
            json={
                "dry_run": False,
                "scope": {"mode": "pks", "pks": ["2"]},
                "operations": [
                    {
                        "column": "name",
                        "op": "convert",
                        "converter": "test_reverse_text",
                        "options": {"suffix": "!"},
                    }
                ],
            },
            actor={"id": "root"},
        )
        assert resp.status_code == 200, resp.text
        assert (
            await db.execute("SELECT name FROM products WHERE id = 2")
        ).single_value() == "norpA!"

        undo = await ds.client.post(
            "/shop_plugin_conv/products/-/bulk-update/undo",
            json={"log_id": resp.json()["log_id"]},
            actor={"id": "root"},
        )
        assert undo.status_code == 200
        assert (
            await db.execute("SELECT name FROM products WHERE id = 2")
        ).single_value() == "Apron"
    finally:
        pm.unregister(plugin)


@pytest.mark.asyncio
async def test_undo_delete_sets_flash_message_when_requested():
    ds, _ = await _make_ds(db_name="shop_flash")
    del_resp = await ds.client.post(
        "/shop_flash/products/-/bulk-delete",
        json={"dry_run": False, "scope": {"mode": "pks", "pks": ["1"]}},
        actor={"id": "root"},
    )
    assert del_resp.status_code == 200
    log_id = del_resp.json()["log_id"]

    undo_resp = await ds.client.post(
        "/shop_flash/products/-/bulk-delete/undo",
        json={"log_id": log_id, "flash": True},
        actor={"id": "root"},
    )
    assert undo_resp.status_code == 200, undo_resp.text
    assert "ds_messages" in undo_resp.cookies


@pytest.mark.asyncio
async def test_bulk_fragment_url_helpers():
    import urllib.parse

    from datasette.views.bulk_update import bulk_delete_url, bulk_update_url

    ds, _ = await _make_ds(db_name="shop_urls")

    ops = [
        {
            "column": "name",
            "op": "convert",
            "converter": "trim",
            "options": {"side": "both"},
        }
    ]
    url = bulk_update_url(
        ds,
        "shop_urls",
        "products",
        operations=ops,
        filters={"status": "draft"},
        note="Clean whitespace in draft product names",
    )
    assert url.startswith("/shop_urls/products?status=draft#bulk-update=")
    fragment = url.split("#bulk-update=", 1)[1]
    decoded = json.loads(urllib.parse.unquote(fragment))
    assert decoded["operations"] == ops
    assert decoded["note"] == "Clean whitespace in draft product names"

    del_url = bulk_delete_url(
        ds,
        "shop_urls",
        "products",
        filters={"status": "draft"},
        pks=["1", "2"],
        note="Remove draft items",
    )
    assert del_url.startswith("/shop_urls/products?status=draft#bulk-delete=")
    del_decoded = json.loads(urllib.parse.unquote(del_url.split("#bulk-delete=", 1)[1]))
    assert del_decoded == {"pks": ["1", "2"], "note": "Remove draft items"}

    # Bare fragments when no payload options are passed
    assert (
        bulk_update_url(ds, "shop_urls", "products")
        == "/shop_urls/products#bulk-update"
    )
    assert (
        bulk_delete_url(ds, "shop_urls", "products")
        == "/shop_urls/products#bulk-delete"
    )


@pytest.mark.asyncio
async def test_expiring_undo_table_banner_extend_24h_and_never_expire():
    ds, db = await _make_ds(
        permissions={"view-table": True, "view-database": True},
        root_enabled=True,
        db_name="shop_exp_ui",
    )

    # Execute a bulk update to create an expiring __undo_* backup table
    exec_resp = await ds.client.post(
        "/shop_exp_ui/products/-/bulk-update",
        json={
            "dry_run": False,
            "scope": {"mode": "filter", "query_string": "status=draft"},
            "operations": [{"column": "status", "op": "set", "value": "review"}],
        },
        actor={"id": "root"},
    )
    assert exec_resp.status_code == 200, exec_resp.text
    log_id = exec_resp.json()["log_id"]
    undo_table = exec_resp.json()["undo_table"]

    # Ordinary table has no expiry banner
    normal_html = await ds.client.get("/shop_exp_ui/products", actor={"id": "root"})
    assert "undo-expiry-banner" not in normal_html.text
    assert 'data-table-action="extract-columns"' in normal_html.text

    # Viewing the __undo_* table as root shows countdown + both buttons
    root_html = await ds.client.get(f"/shop_exp_ui/{undo_table}", actor={"id": "root"})
    assert root_html.status_code == 200
    assert "undo-expiry-banner" in root_html.text
    assert 'data-table-action="alter-table"' not in root_html.text
    assert 'data-table-action="extract-columns"' not in root_html.text
    assert "Expires in " in root_html.text
    assert "Extend 24 hours" in root_html.text
    assert "Never expire" in root_html.text
    assert 'href="/shop_exp_ui/products"' in root_html.text

    # View-only user sees the expiry note but NOT the action buttons, and cannot POST
    anon_html = await ds.client.get(f"/shop_exp_ui/{undo_table}")
    assert anon_html.status_code == 200
    assert "undo-expiry-banner" in anon_html.text
    assert 'data-undo-expiry-action="extend_24h"' not in anon_html.text
    assert 'data-undo-expiry-action="never_expire"' not in anon_html.text

    denied = await ds.client.post(
        f"/shop_exp_ui/{undo_table}/-/undo-expiry",
        json={"action": "extend_24h"},
    )
    assert denied.status_code == 403

    # Ordinary table rejects /-/undo-expiry
    bad_tbl = await ds.client.post(
        "/shop_exp_ui/products/-/undo-expiry",
        json={"action": "extend_24h"},
        actor={"id": "root"},
    )
    assert bad_tbl.status_code == 400

    # Extend by 24 hours -> ~25 hours remaining; second click -> ~49 hours remaining
    ext1 = await ds.client.post(
        f"/shop_exp_ui/{undo_table}/-/undo-expiry",
        json={"action": "extend_24h"},
        actor={"id": "root"},
    )
    assert ext1.status_code == 200, ext1.text
    e1 = ext1.json()
    assert e1["never_expires"] is False
    assert 24 * 3600 < e1["seconds_remaining"] <= 25 * 3600 + 60
    assert e1["remaining_text"].startswith("1d ")

    ext2 = await ds.client.post(
        f"/shop_exp_ui/{undo_table}/-/undo-expiry",
        json={"action": "extend_24h"},
        actor={"id": "root"},
    )
    assert ext2.status_code == 200, ext2.text
    assert ext2.json()["seconds_remaining"] > 48 * 3600

    # Mark as never expire -> expires_at becomes NULL
    perm = await ds.client.post(
        f"/shop_exp_ui/{undo_table}/-/undo-expiry",
        json={"action": "never_expire"},
        actor={"id": "root"},
    )
    assert perm.status_code == 200, perm.text
    pdata = perm.json()
    assert pdata["never_expires"] is True
    assert pdata["expires_at"] is None
    assert pdata["seconds_remaining"] is None
    assert pdata["remaining_text"] == "Never expires"

    # Cleanup even far in the future does NOT drop the permanent backup table
    swept = await db.execute_write_fn(
        lambda conn: cleanup_expired_undo_tables(conn, "2099-01-01T00:00:00Z")
    )
    assert swept == []
    assert await db.table_exists(undo_table)

    # Viewing the table now shows "Never expires" without the action buttons
    perm_html = await ds.client.get(f"/shop_exp_ui/{undo_table}", actor={"id": "root"})
    assert "Never expires" in perm_html.text
    assert "is-permanent" in perm_html.text
    assert "Extend 24 hours" not in perm_html.text

    # Undo preview still sees it as active and non-expiring
    prev = await ds.client.get(
        "/shop_exp_ui/products/-/bulk-update/undo-preview", actor={"id": "root"}
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["entry"]["never_expires"] is True
    assert prev.json()["entry"]["expires_at"] is None
    assert prev.json()["stack_depth"] == 1

    # Undo still restores rows cleanly
    undo = await ds.client.post(
        "/shop_exp_ui/products/-/bulk-update/undo",
        json={"log_id": log_id},
        actor={"id": "root"},
    )
    assert undo.status_code == 200, undo.text
    assert undo.json()["restored"] == 2
    assert not await db.table_exists(undo_table)
