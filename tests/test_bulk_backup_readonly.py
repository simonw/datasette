"""Bulk-edit backups and history can be inspected without editing their contents."""

import pytest

from datasette.views.bulk_update import AUDIT_LOG_TABLE

ROOT = {"id": "root"}


@pytest.fixture
async def backup(bare_ds, tmp_path):
    bare_ds.root_enabled = True
    db = bare_ds.add_memory_database(tmp_path.name, name="data")
    try:
        await db.execute_write_script("""
            create table items (id integer primary key, title text);
            insert into items values (1, 'original');
        """)
        response = await bare_ds.client.post(
            "/data/items/-/bulk-update",
            actor=ROOT,
            json={
                "confirm_all_rows": True,
                "operations": [{"column": "title", "op": "set", "value": "edited"}],
            },
        )
        assert response.status_code == 200, response.text
        yield db, response.json()
    finally:
        bare_ds.close()


@pytest.mark.parametrize("history", [False, True])
async def test_backup_and_history_hide_edit_controls(backup, history):
    db, edit = backup
    table = AUDIT_LOG_TABLE if history else edit["undo_table"]
    client = db.ds.client
    for suffix in ("", "/1"):
        response = await client.get(f"/data/{table}{suffix}", actor=ROOT)
        assert response.status_code == 200, response.text
        assert 'data-row-action="' not in response.text
        assert 'data-table-action="insert-row"' not in response.text
        assert 'data-table-action="alter-table"' not in response.text
        assert 'data-table-action="bulk-' not in response.text
        assert "edit-tools-loader.js" not in response.text
        if not (history or suffix):
            assert 'data-undo-expiry-action="extend_24h"' in response.text

    explorer = await client.get(f"/-/api.json?database=data&table={table}", actor=ROOT)
    assert explorer.status_code == 200
    endpoints = {e["title"] for g in explorer.json()["groups"] for e in g["endpoints"]}
    assert "One row" in endpoints
    assert not endpoints.intersection(
        {"Insert", "Update", "Upsert", "Delete", "Alter", "Drop"}
    )


@pytest.mark.parametrize("history", [False, True])
@pytest.mark.parametrize(
    "action",
    ["update", "delete", "insert", "upsert", "create", "alter", "drop", "drop-preview"],
)
async def test_backup_and_history_reject_structured_edits(backup, history, action):
    db, edit = backup
    table = AUDIT_LOG_TABLE if history else edit["undo_table"]
    values = {"scope_description" if history else "title": "changed"}
    path = f"/data/{table}/-/{action}"
    if action in ("update", "delete"):
        path = f"/data/{table}/1/-/{action}"
        body = {"update": values} if action == "update" else {}
    elif action == "create":
        path = "/data/-/create"
        body = {"table": table.upper(), "rows": [values]}
    elif action == "alter":
        body = {"operations": [{"op": "rename_table", "args": {"to": "renamed"}}]}
    elif action in ("drop", "drop-preview"):
        path = f"/data/{table}/-/drop"
        body = {"confirm": action == "drop"}
    else:
        (key,) = await db.primary_keys(table)
        body = {"rows": [{key: 1, **values}]}

    result = await db.ds.client.post(path, actor=ROOT, json=body)
    assert result.status_code == 400, result.text
    assert "read-only" in result.json()["errors"][0]
    restored = await db.ds.client.post(
        "/data/items/-/bulk-update/undo", actor=ROOT, json={"log_id": edit["log_id"]}
    )
    assert restored.status_code == 200, restored.text
    assert (await db.execute("select title from items")).single_value() == "original"


async def test_backup_prefix_does_not_protect_unrelated_table(backup):
    db, _ = backup
    await db.execute_write_script("""
        create table __undo_12_notes (title text);
        insert into __undo_12_notes values ('old');
    """)
    response = await db.ds.client.get("/data/__undo_12_notes", actor=ROOT)
    assert response.status_code == 200
    assert 'data-row-action="edit"' in response.text
    response = await db.ds.client.post(
        "/data/__undo_12_notes/1/-/update",
        json={"update": {"title": "new"}},
        actor=ROOT,
    )
    assert response.status_code == 200, response.text
    assert (
        await db.execute("select title from __undo_12_notes")
    ).single_value() == "new"
