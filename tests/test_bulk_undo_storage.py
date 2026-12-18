"""Undo uses a backup and an audit record, leaving the source schema alone."""

import pytest

from datasette.views.bulk_update import cleanup_expired_undo_tables

ROOT = {"id": "root"}
URL = "/data/items/-/bulk-"
SETUP = """
create table items(id integer primary key, name text, status text);
insert into items values(1, 'Original', 'draft');
"""


@pytest.fixture
async def shop(bare_ds, tmp_path):
    bare_ds.root_enabled = True
    db = bare_ds.add_memory_database(tmp_path.name, name="data")
    await db.execute_write_script(SETUP)
    try:
        yield bare_ds.client, db
    finally:
        bare_ds.close()


async def change(client, action="update"):
    body = {"confirm_all_rows": True}
    if action == "update":
        body["operations"] = [{"op": "set", "column": "status", "value": "active"}]
    r = await client.post(URL + action, actor=ROOT, json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def undo(client, operation):
    return await client.post(
        URL + "update/undo", json={"log_id": operation["log_id"]}, actor=ROOT
    )


@pytest.mark.parametrize("action", ["update", "delete"])
@pytest.mark.parametrize("implicit_rowid", [True, False])
async def test_bulk_edit_adds_no_triggers_or_indexes(shop, action, implicit_rowid):
    client, db = shop
    if implicit_rowid:
        await db.execute_write_script("""
            drop table items;
            create table items(name text, status text);
            insert into items values('Original', 'draft');
        """)

    async def schema():
        return [
            tuple(r)
            for r in (
                await db.execute(
                    "select type, name, sql from sqlite_master "
                    "where tbl_name = 'items' or type in ('index', 'trigger') order by name"
                )
            ).rows
        ]

    before = await schema()
    operation = await change(client, action)
    assert await db.table_exists(operation["undo_table"])
    assert await schema() == before
    assert not {"undo_guard", "identity_state"}.intersection(
        await db.table_columns("_bulk_update_log")
    )
    preview = await client.get(URL + "update/undo-preview", actor=ROOT)
    assert preview.status_code == 200, preview.text
    assert (await undo(client, operation)).status_code == 200
    assert await schema() == before
    assert (await db.execute("select status from items")).single_value() == "draft"


async def test_undo_survives_non_key_edits_and_unrelated_inserts(shop):
    client, db = shop
    op = await change(client)
    await db.execute_write_script("""
        insert into items values(2, 'New', 'active');
        update items set name = 'Revised' where id = 1;
        update items set id = 3 where id = 2;
    """)
    assert (await undo(client, op)).status_code == 200
    assert [
        tuple(r) for r in (await db.execute("select * from items order by id")).rows
    ] == [(1, "Revised", "draft"), (3, "New", "active")]


async def test_undo_delete_can_restore_a_previous_update(shop):
    client, db = shop
    first = await change(client)
    second = await change(client, "delete")
    assert (await undo(client, second)).status_code == 200
    assert (await undo(client, first)).status_code == 200
    assert (await db.execute("select status from items")).single_value() == "draft"


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_expiry_leaves_unrelated_replacement_for_backup_alone(shop, action):
    client, db = shop
    op = await change(client, action)
    backup = '"' + op["undo_table"] + '"'
    await db.execute_write_script(f"""
        drop table {backup};
        create table {backup}(note text);
        insert into {backup} values('unrelated');
    """)
    await db.execute_write_fn(
        lambda conn: cleanup_expired_undo_tables(conn, "2100-01-01T00:00:00Z")
    )
    assert (
        await db.execute(f"select note from {backup}")
    ).single_value() == "unrelated"
    await db.execute_write("insert into items values(2, 'New', 'draft')")


@pytest.mark.parametrize("finish", ["undo", "expire"])
async def test_remove_old_source_triggers_before_dropping_backup(shop, finish):
    client, db = shop
    op = await change(client)
    guard = "__undo_0123456789abcdef01234567"
    backup = op["undo_table"]
    # A previous build installed persistent triggers that queried the backup.
    await db.execute_write_script(f"""
        alter table _bulk_update_log add column undo_guard text;
        update _bulk_update_log set undo_guard = '{guard}';
        create trigger {guard}_new after insert on items begin select 1 from "{backup}"; end;
        create trigger {guard}_move after update of id on items begin select 1 from "{backup}"; end;
        create index {guard}_source on items ((1)) where 0;
        create index keep_me on items(name);
    """)
    if finish == "undo":
        assert (await undo(client, op)).status_code == 200
    else:
        await db.execute_write_fn(
            lambda conn: cleanup_expired_undo_tables(conn, "2100-01-01T00:00:00Z")
        )
    assert not await db.table_exists(backup)
    await db.execute_write("insert into items values(2, 'New', 'draft')")
    await db.execute_write("update items set id=3 where id=2")
    assert (
        await db.execute(
            "select name from sqlite_master where type in ('trigger', 'index')"
        )
    ).single_value() == "keep_me"
