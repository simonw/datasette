"""Conflicting changes must leave both the table and its undo backup intact."""

import pytest

from datasette.app import Datasette

from .fixtures import get_unprefixed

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
    responses = []
    if check_preview:
        responses.append(
            await client.get(TABLE + "bulk-update/undo-preview", actor=ROOT)
        )
    responses.append(await undo(shop, operation))
    for response in responses:
        assert response.status_code == 409, response.text
        body = response.json()
        assert body["errors"] == [body["error"]]
        assert body["status"] == 409 and not body["ok"]
        assert body["conflict"]["message"]
        assert body["entry"]["id"] == operation["log_id"]
        assert body["entry"]["seconds_remaining"] > 0
        assert body["entry"]["undo_table_url"] == operation["undo_table_url"]
        assert (
            body["entry"]["expiry_path"]
            == operation["undo_table_url"] + "/-/undo-expiry"
        )
    assert responses[0].json()["conflict"] == responses[-1].json()["conflict"]
    assert await rows(db) == before
    assert await db.table_exists(operation["undo_table"])
    log = (await db.execute("select undo_table, undone_at from _bulk_update_log")).rows
    assert [tuple(r) for r in log] == [(operation["undo_table"], None)]
    return responses[-1].json()["conflict"]


@pytest.mark.parametrize(
    "change, expected_key, expected_url",
    [
        ("delete from items where id = 2", "2", None),
        ("update items set label = 'edited' where id = 2", "2", "/data/items/2"),
        ("update items set label = 'NEW-TWO' where id = 2", "2", "/data/items/2"),
        ("update _bulk_update_log set after_columns_json = null", None, None),
        (
            """alter table items rename to previous;
               create table items (id integer, label text primary key, value);
               insert into items select * from previous""",
            None,
            None,
        ),
    ],
)
async def test_undo_update_conflicts(shop, change, expected_key, expected_url):
    _, db = shop
    operation = await mutate(shop)
    await db.execute_write_script(change)
    conflict = await assert_conflict(shop, operation)
    assert conflict["pk_display"] == expected_key
    assert conflict["row_url"] == expected_url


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
    conflict = await assert_conflict(shop, operation)
    assert conflict["pk_display"] == "2"
    assert conflict["row_url"] == "/data/items/2"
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
    conflict = await assert_conflict(shop, operation, check_preview=False)
    assert conflict["pk_display"] is conflict["row_url"] is None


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


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_undo_rejects_incomplete_backup(shop, action):
    _, db = shop
    operation = await mutate(shop, action)
    await db.execute_write(f'delete from "{operation["undo_table"]}" where id = 2')
    await assert_conflict(shop, operation)


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_undo_rejects_duplicate_backup_keys(shop, action):
    _, db = shop
    operation = await mutate(shop, action)
    await db.execute_write(
        f'update "{operation["undo_table"]}" set id = 1 where id = 2'
    )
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


@pytest.mark.parametrize(
    "setup, expected_key, expected_path",
    [
        (
            "create table items(label text); insert into items(rowid,label) values(7,'one')",
            "7",
            "7",
        ),
        (
            "create table items(id text primary key, label text); insert into items values('', 'one')",
            "(empty)",
            "$empty",
        ),
        (
            """create table items("key 1" text, "key 2", "key 3" blob, label text,
               primary key("key 1", "key 2", "key 3")) without rowid;
               insert into items values('a/b,c', 23, X'00AA', 'one')""",
            "a/b,c, 23, binary 00aa",
            "a~2Fb~2Cc,i:23,b:00aa",
        ),
    ],
)
async def test_undo_conflict_row_link_with_base_url(
    tmp_path, setup, expected_key, expected_path
):
    ds = Datasette([tmp_path / "data.db"], settings={"base_url": "/prefix/"})
    ds.root_enabled = True
    try:
        db = ds.get_database("data")
        await db.execute_write_script(setup)
        operation = await mutate((ds.client, db))
        await db.execute_write("update items set label = 'edited'")
        preview = await ds.client.get(TABLE + "bulk-update/undo-preview", actor=ROOT)
        r = await undo((ds.client, db), operation)
        for response in (preview, r):
            assert response.status_code == 409, response.text
            conflict = response.json()["conflict"]
            assert conflict["pk_display"] == expected_key
            assert conflict["row_url"] == f"/prefix/data/items/{expected_path}"
        row = await get_unprefixed(ds.client, conflict["row_url"] + ".json", actor=ROOT)
        assert row.json()["row"]["label"] == "edited"
        entry = r.json()["entry"]
        assert (
            entry["expiry_path"]
            == f"/prefix/data/{operation['undo_table']}/-/undo-expiry"
        )
        extended = await ds.client.request(
            "POST",
            entry["expiry_path"],
            actor=ROOT,
            json={"action": "extend_24h"},
            avoid_path_rewrites=True,
        )
        assert extended.status_code == 200, extended.text
        assert extended.json()["seconds_remaining"] > 24 * 3600
    finally:
        ds.close()


async def test_conflicting_malformed_text_key_has_no_misleading_link(shop):
    _, db = shop
    await db.execute_write_script("""
        drop table items;
        create table items(id text primary key, label text);
        insert into items values(cast(X'80' as text), 'one'), (char(65533), 'two');
    """)
    operation = await mutate(shop)
    await db.execute_write("update items set label='changed' where hex(id)='80'")
    conflict = await assert_conflict(shop, operation)
    assert conflict["row_url"] is None


@pytest.mark.parametrize("can_view", [True, False])
async def test_undo_conflict_respects_source_and_backup_permissions(shop, can_view):
    client, db = shop
    operation = await mutate(shop)
    await db.execute_write("update items set label = 'later edit' where id = 2")
    actions = ["update-row"]
    if can_view:
        actions.append("view-table")
    actor = dict(ROOT, _r={"r": {"data": {"items": actions}}})
    preview = await client.get(TABLE + "bulk-update/undo-preview", actor=actor)
    response = await client.post(
        TABLE + "bulk-update/undo", json={"log_id": operation["log_id"]}, actor=actor
    )
    assert response.status_code == 409
    if can_view:
        assert preview.status_code == 409
        for data in (preview.json(), response.json()):
            assert data["conflict"]["row_url"] == "/data/items/2"
            assert data["entry"]["undo_table_url"] is None
            assert data["entry"]["expiry_path"] is None
    else:
        assert preview.status_code == 403
        assert "conflict" not in response.json()
        assert "entry" not in response.json()
