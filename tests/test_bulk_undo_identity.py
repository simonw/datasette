"""Undo belongs to the original rows of the original SQLite table."""

import pytest

from datasette.app import Datasette
from datasette.utils import sqlite3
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


async def conflict(client, db, operation):
    async def rows():
        return [tuple(r) for r in (await db.execute("select * from items")).rows]

    before = await rows()
    preview = await client.get(URL + "update/undo-preview", actor=ROOT)
    r = await undo(client, operation)
    assert r.status_code == 409, r.text
    assert preview.status_code == 409, preview.text
    assert await rows() == before
    assert await db.table_exists(operation["undo_table"])


@pytest.mark.parametrize(
    "sql",
    [
        "delete from items; insert into items(name, status) values('Replacement', 'active')",
        "insert or replace into items values(1, 'Original', 'active')",
        "delete from items; insert into items values(2, 'Other', 'active'); update items set id=1",
        "delete from items; insert into items values(2, 'Other', 'active'); update items set _rowid_=1",
    ],
)
async def test_update_undo_rejects_reused_keys(shop, sql):
    client, db = shop
    op = await change(client)
    await db.execute_write_script(sql)
    await conflict(client, db, op)


async def test_update_undo_rejects_reused_composite_key(shop):
    client, db = shop
    await db.execute_write_script("""
        drop table items;
        create table items("key 1" text, "key 2" blob, status text,
            primary key("key 1", "key 2")) without rowid;
        insert into items values('a', X'FF', 'draft');
    """)
    op = await change(client)
    await db.execute_write("insert or replace into items values('a', X'FF', 'active')")
    await conflict(client, db, op)


@pytest.mark.parametrize("action", ["update", "delete"])
@pytest.mark.parametrize(
    "replace", ["drop table items", "alter table items rename to previous"]
)
async def test_replacement_table_with_identical_schema(shop, action, replace):
    client, db = shop
    op = await change(client, action)
    await db.execute_write_script(
        replace
        + "; create table items(id integer primary key, name text, status text);"
    )
    if action == "update":
        await db.execute_write("insert into items values(1, 'Other', 'active')")
    await conflict(client, db, op)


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


async def test_rowid_only_vacuum_cannot_redirect_undo(shop):
    client, db = shop
    await db.execute_write_script("""
        drop table items;
        create table items(name, status);
        insert into items(rowid,name,status) values (2,'Original','draft'),(3,'Other','active');
    """)
    op = await change(client)
    await db.execute_write_fn(lambda conn: conn.execute("vacuum"), transaction=False)
    r = await undo(client, op)
    assert r.status_code == 200, r.text
    assert [
        tuple(r) for r in (await db.execute("select * from items order by rowid")).rows
    ] == [("Original", "draft"), ("Other", "active")]


@pytest.mark.parametrize("action", ["update", "delete"])
@pytest.mark.parametrize("finish", ["undo", "expire"])
async def test_undo_cleans_up_tracking(shop, action, finish):
    client, db = shop
    op = await change(client, action)
    if finish == "undo":
        assert (await undo(client, op)).status_code == 200
    else:
        await db.execute_write_fn(
            lambda conn: cleanup_expired_undo_tables(conn, "2100-01-01T00:00:00Z")
        )
    assert not (
        await db.execute(
            "select name from sqlite_master where type in ('trigger', 'index')"
        )
    ).rows
    await db.execute_write("insert into items values(2, 'New', 'draft')")


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_backups_reject_sql_edits(shop, action):
    client, db = shop
    op = await change(client, action)
    backup = '"' + op["undo_table"] + '"'
    for sql in [
        f"update {backup} set status='unintended'",
        f"delete from {backup}",
        f"insert into {backup} (status) values('extra')",
    ]:
        with pytest.raises(sqlite3.IntegrityError, match="read-only"):
            await db.execute_write(sql)
    assert (await undo(client, op)).status_code == 200
    assert (await db.execute("select status from items")).single_value() == "draft"


async def test_reuse_while_datasette_is_closed(tmp_path):
    path = tmp_path / "data.db"
    path.touch()
    ds = Datasette([str(path)])
    ds.root_enabled = True
    try:
        await ds.get_database("data").execute_write_script(SETUP)
        op = await change(ds.client)
    finally:
        ds.close()
    conn = sqlite3.connect(path)
    try:
        with conn:
            conn.execute("delete from items")
            conn.execute("insert into items values(1,'Replaced','active')")
    finally:
        conn.close()
    ds = Datasette([str(path)])
    ds.root_enabled = True
    try:
        await conflict(ds.client, ds.get_database("data"), op)
    finally:
        ds.close()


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


async def test_undo_delete_does_not_clear_prior_reuse(shop):
    client, db = shop
    first = await change(client)
    await db.execute_write("insert or replace into items values(1, 'Other', 'active')")
    second = await change(client, "delete")
    assert (await undo(client, second)).status_code == 200
    await conflict(client, db, first)


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_legacy_backup_without_identity_is_preserved(shop, action):
    client, db = shop
    operation = await change(client, action)
    # Simulate a pre-tracking database, with no source triggers or guard columns.
    for row in (
        await db.execute(
            "select name from sqlite_master where type='trigger' and tbl_name='items'"
        )
    ).rows:
        await db.execute_write(f'drop trigger "{row[0]}"')
    await db.execute_write_script("""
        create table old_log as select id, action, created_at, expires_at, actor_id,
            table_name, scope_description, sql, columns_json, pk_columns_json,
            backup_pk_columns_json, after_columns_json, row_count, undo_table,
            undone_at, undone_by from _bulk_update_log;
        drop table _bulk_update_log;
        alter table old_log rename to _bulk_update_log;
    """)
    await conflict(client, db, operation)
