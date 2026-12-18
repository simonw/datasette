"""Conflicting changes must leave both the table and its undo backup intact."""

import pytest

ROOT = {"id": "root"}
TABLE = "/data/items/-/"


@pytest.fixture
async def shop(bare_ds):
    bare_ds.root_enabled = True
    db = bare_ds.add_memory_database("bulk_undo_conflicts", name="data")
    await db.execute_write_script("""
        create table items (
            id integer primary key,
            label text collate nocase unique on conflict replace,
            value
        );
        insert into items values (1, 'one', null), (2, 'two', X'FF00');
        """)
    try:
        yield bare_ds.client, db
    finally:
        bare_ds.close()


async def mutate(shop, action="update", operations=None):
    client, _ = shop
    body = {"scope": {"mode": "all"}, "confirm_all_rows": True}
    if action == "update":
        body["operations"] = operations or [
            {"column": "label", "op": "prefix", "value": "new-"}
        ]
    r = await client.post(TABLE + "bulk-" + action, actor=ROOT, json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def rows(db):
    return [
        tuple(r) for r in (await db.execute("select * from items order by id")).rows
    ]


async def undo(shop, operation):
    client, _ = shop
    return await client.post(
        TABLE + "bulk-update/undo", actor=ROOT, json={"log_id": operation["log_id"]}
    )


async def assert_conflict(shop, operation, *, check_preview=True):
    client, db = shop
    before = await rows(db)
    if check_preview:
        r = await client.get(TABLE + "bulk-update/undo-preview", actor=ROOT)
        assert r.status_code == 409, r.text
        assert r.json()["errors"]
    r = await undo(shop, operation)
    assert r.status_code == 409, r.text
    assert r.json()["errors"]
    assert await rows(db) == before
    assert await db.table_exists(operation["undo_table"])
    log = (await db.execute("select undo_table, undone_at from _bulk_update_log")).rows
    assert [tuple(r) for r in log] == [(operation["undo_table"], None)]


@pytest.mark.parametrize(
    "change",
    [
        "delete from items where id = 2",
        "update items set label = 'edited' where id = 2",
        "update items set label = 'NEW-TWO' where id = 2",
        "update _bulk_update_log set after_columns_json = null",
        (
            "alter table items rename to previous;"
            "create table items (id integer, label text primary key, value);"
            "insert into items select * from previous"
        ),
    ],
)
async def test_undo_update_conflicts(shop, change):
    _, db = shop
    operation = await mutate(shop)
    await db.execute_write_script(change)
    await assert_conflict(shop, operation)


async def test_undo_checks_storage_class(shop):
    _, db = shop
    operation = await mutate(
        shop, operations=[{"column": "value", "op": "set", "value": 1}]
    )
    await db.execute_write("update items set value = 1.0 where id = 2")
    await assert_conflict(shop, operation)


async def test_undo_ignores_edits_to_unrelated_columns(shop):
    _, db = shop
    operation = await mutate(
        shop, operations=[{"column": "value", "op": "set", "value": 1}]
    )
    await db.execute_write("update items set label = 'edited' where id = 2")
    r = await undo(shop, operation)
    assert r.status_code == 200, r.text
    assert await rows(db) == [(1, "one", None), (2, "edited", b"\xff\x00")]


async def test_undo_delete_keeps_backup_on_reused_key_and_can_retry(shop):
    _, db = shop
    operation = await mutate(shop, "delete")
    await db.execute_write("insert into items (id, label) values (2, 'replacement')")
    await assert_conflict(shop, operation)
    await db.execute_write("delete from items where id = 2")
    r = await undo(shop, operation)
    assert r.status_code == 200, r.text
    assert r.json()["restored"] == 2
    assert await rows(db) == [(1, "one", None), (2, "two", b"\xff\x00")]


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_undo_aborts_instead_of_replacing_an_unrelated_row(shop, action):
    _, db = shop
    operation = await mutate(shop, action)
    # The original value of the second row now belongs to another item.
    await db.execute_write("insert into items (id, label) values (3, 'two')")
    await assert_conflict(shop, operation, check_preview=False)


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_undo_aborts_on_ignored_write(shop, action):
    _, db = shop
    operation = await mutate(shop, action)
    verb = "update" if action == "update" else "insert"
    await db.execute_write(
        f"create trigger skip_second before {verb} on items "
        "when new.id = 2 begin select raise(ignore); end"
    )
    await assert_conflict(shop, operation, check_preview=False)


async def corrupt_backup(db, operation, statement):
    # Simulate external damage even though normal SQL writes are now blocked.
    # Reinstall the trigger so these tests still exercise the data checks.
    backup = operation["undo_table"]
    name, sql = (
        await db.execute(
            "select name, sql from sqlite_master where type = 'trigger' and tbl_name = ? and name like ?",
            [backup, "%_" + statement.split()[0]],
        )
    ).first()
    await db.execute_write_script(
        f'drop trigger "{name}"; {statement.format(backup=backup)}; {sql};'
    )


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_undo_rejects_incomplete_backup(shop, action):
    _, db = shop
    operation = await mutate(shop, action)
    await corrupt_backup(db, operation, 'delete from "{backup}" where id = 2')
    await assert_conflict(shop, operation)


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_undo_rejects_duplicate_backup_keys(shop, action):
    _, db = shop
    operation = await mutate(shop, action)
    await corrupt_backup(db, operation, 'update "{backup}" set id = 1 where id = 2')
    await assert_conflict(shop, operation)


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_undo_rolls_back_trigger_side_effects(shop, action):
    _, db = shop
    operation = await mutate(shop, action)
    verb = "update" if action == "update" else "insert"
    await db.execute_write_script(f"""
        create table changes(item);
        create trigger record_change after {verb} on items
        begin
            insert into changes values (new.id);
        end;
        """)
    await assert_conflict(shop, operation, check_preview=False)
    assert (await db.execute("select count(*) from changes")).single_value() == 0


async def test_undo_rolls_back_foreign_key_cascade(shop):
    _, db = shop
    operation = await mutate(shop)
    await db.execute_write_script("""
        pragma foreign_keys = on;
        create table related(label text references items(label) on update cascade);
        insert into related values ('new-two');
        """)
    await assert_conflict(shop, operation, check_preview=False)
    assert (await db.execute("select label from related")).single_value() == "new-two"


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_undo_with_declared_rowid_primary_key(shop, action):
    client, db = shop
    await db.execute_write_script("""
        drop table items;
        create table items (rowid text primary key, label text) without rowid;
        insert into items values ('a', 'one'), ('b', 'two');
        """)
    operation = await mutate(shop, action)
    preview = await client.get(TABLE + "bulk-update/undo-preview", actor=ROOT)
    assert preview.status_code == 200, preview.text
    assert {r["pk_display"] for r in preview.json()["preview_rows"]} == {"a", "b"}
    r = await undo(shop, operation)
    assert r.status_code == 200, r.text
    restored = await db.execute("select * from items order by rowid")
    assert [tuple(r) for r in restored.rows] == [("a", "one"), ("b", "two")]
