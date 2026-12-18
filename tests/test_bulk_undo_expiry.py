"""Only retained backups participate in the undo stack."""

import datetime

import pytest

from datasette.views import bulk_update

ROOT = {"id": "root"}
TABLE = "/data/items"
BASE = TABLE + "/-/bulk-"


@pytest.fixture
async def shop(bare_ds):
    bare_ds.root_enabled = True
    db = bare_ds.add_memory_database("bulk_undo_expiry", name="data")
    await db.execute_write_script("""
        create table items (id integer primary key, name text);
        insert into items values (1, 'one'), (2, 'two'), (3, 'three');
        """)
    try:
        yield bare_ds.client, db
    finally:
        bare_ds.close()


async def change(client, key, *, delete=False, keep=None):
    body = {"scope": {"mode": "pks", "pks": [str(key)]}}
    if not delete:
        body["operations"] = [{"column": "name", "op": "prefix", "value": "new-"}]
    r = await client.post(
        BASE + ("delete" if delete else "update"), actor=ROOT, json=body
    )
    assert r.status_code == 200, r.text
    operation = r.json()
    if keep:
        r = await client.post(
            operation["undo_table_url"] + "/-/undo-expiry",
            actor=ROOT,
            json={"action": keep},
        )
        assert r.status_code == 200, r.text
    return operation


async def undo(client, operation):
    return await client.post(
        BASE + "update/undo", actor=ROOT, json={"log_id": operation["log_id"]}
    )


def advance_clock(monkeypatch):
    later = bulk_update._utcnow() + datetime.timedelta(hours=2)
    monkeypatch.setattr(bulk_update, "_utcnow", lambda: later)


@pytest.mark.parametrize(
    "delete,keep,missing",
    [
        (False, "never_expire", False),
        (True, "extend_24h", False),
        (False, "never_expire", True),
    ],
)
async def test_retained_backup_outlives_newer_operation(
    shop, monkeypatch, delete, keep, missing
):
    client, db = shop
    first = await change(client, 1, delete=delete, keep=keep)
    second = await change(client, 2, delete=not delete)
    if missing:
        await db.execute_write(f'drop table "{second["undo_table"]}"')
    else:
        advance_clock(monkeypatch)

    # The toolbar and preview must skip unavailable backups even before cleanup.
    page = await client.get(TABLE, actor=ROOT)
    assert ("Undo last bulk delete" if delete else "Undo last bulk update") in page.text
    preview = await client.get(BASE + "update/undo-preview", actor=ROOT)
    assert preview.status_code == 200, preview.text
    assert preview.json()["entry"]["id"] == first["log_id"]
    assert preview.json()["stack_depth"] == 1

    history = await client.get(BASE + "update/history", actor=ROOT)
    newest, retained = history.json()["entries"]
    assert not newest["has_backup"]
    assert not newest["is_top_of_stack"]
    assert newest["blocked_by_id"] is None
    assert retained["undo_available"]
    assert retained["blocked_by_id"] is None

    response = await undo(client, first)
    assert response.status_code == 200, response.text
    assert response.json()["next_undo"] is None
    names = [
        r[0] for r in (await db.execute("select name from items order by id")).rows
    ]
    assert names == (["one", "new-two", "three"] if delete else ["one", "three"])
    assert (await undo(client, second)).status_code == 410


async def test_stack_order_across_expired_backup(shop, monkeypatch):
    client, _ = shop
    first = await change(client, 1, keep="never_expire")
    second = await change(client, 2)
    third = await change(client, 3, delete=True, keep="extend_24h")
    advance_clock(monkeypatch)

    preview = await client.get(BASE + "update/undo-preview", actor=ROOT)
    assert preview.json()["stack_depth"] == 2
    assert preview.json()["entry"]["id"] == third["log_id"]
    assert (await undo(client, second)).status_code == 410
    assert (await undo(client, first)).status_code == 409
    response = await undo(client, third)
    assert response.json()["next_undo"]["id"] == first["log_id"]
    assert (await undo(client, first)).status_code == 200


async def test_expiry_does_not_hide_a_conflicting_edit(shop, monkeypatch):
    client, db = shop
    first = await change(client, 1, keep="never_expire")
    await change(client, 1)
    advance_clock(monkeypatch)

    preview = await client.get(BASE + "update/undo-preview", actor=ROOT)
    assert preview.status_code == 409
    assert (await undo(client, first)).status_code == 409
    assert await db.table_exists(first["undo_table"])
    assert (
        await db.execute("select name from items where id = 1")
    ).single_value() == "new-new-one"
