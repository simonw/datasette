"""A bulk write must only change rows it can restore."""

import pytest
import pytest_asyncio

from datasette.views.bulk_update import AUDIT_LOG_TABLE

ROOT = {"id": "root"}


@pytest_asyncio.fixture
async def db(bare_ds, tmp_path):
    bare_ds.root_enabled = True
    database = bare_ds.add_memory_database(tmp_path.name, name="data")
    await bare_ds.invoke_startup()
    try:
        yield database
    finally:
        bare_ds.close()


async def bulk(db, action="update", **kwargs):
    if action == "update":
        kwargs.setdefault("operations", [{"column": "v", "op": "upper"}])
    return await db.ds.client.post(f"/data/t/-/bulk-{action}", actor=ROOT, json=kwargs)


async def rows(db, sql="select * from t order by 1"):
    return [tuple(row) for row in (await db.execute(sql)).rows]


@pytest.mark.parametrize("action", ["delete", "update"])
@pytest.mark.parametrize("flag", ["dry_run", "confirm_all_rows"])
@pytest.mark.parametrize("invalid", ["false", "true", 1, 0, None, [], {"yes": True}])
async def test_flags_require_json_booleans(db, action, flag, invalid):
    await db.execute_write_script("""
        create table t (id integer primary key, v text);
        insert into t values (1, 'one'), (2, 'two');
    """)
    body = {"confirm_all_rows": True, "dry_run": False, flag: invalid}
    response = await bulk(db, action, **body)
    assert response.status_code == 400
    assert flag in response.json()["errors"][0]
    assert await rows(db) == [(1, "one"), (2, "two")]
    assert not await db.table_exists(AUDIT_LOG_TABLE)


@pytest.mark.parametrize("action", ["delete", "update"])
@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    "schema, key",
    [
        ("id text primary key", "NULL"),
        ("RoWiD text", "'duplicate'"),
    ],
)
async def test_reject_ambiguous_identity(db, action, dry_run, schema, key):
    await db.execute_write_script(f"""
        create table t ({schema}, v text);
        insert into t values ({key}, 'first'), ({key}, 'second');
    """)
    response = await bulk(
        db, action, scope={"mode": "filter", "query_string": "v=first"}, dry_run=dry_run
    )
    assert response.status_code == 400, response.text
    assert await rows(db, "select v from t order by v") == [("first",), ("second",)]
    assert not await db.table_exists(AUDIT_LOG_TABLE)


async def test_conflict_replace_cannot_delete_unselected_rows(db):
    await db.execute_write_script("""
        create table t (id integer primary key, v text unique on conflict replace);
        insert into t values (1, 'one'), (2, 'two');
    """)
    response = await bulk(
        db,
        scope={"mode": "pks", "pks": ["1"]},
        operations=[{"column": "v", "op": "set", "value": "two"}],
    )
    assert response.status_code == 400
    assert "UNIQUE" in response.text
    assert await rows(db) == [(1, "one"), (2, "two")]
    assert not await db.table_exists(AUDIT_LOG_TABLE)


@pytest.mark.parametrize("action", ["delete", "update"])
async def test_volatile_scope_matches_backup_exactly(db, action):
    await db.execute_write_script("""
        create table t (id integer primary key, v text);
        with recursive ids(i) as (values (1) union all select i+1 from ids where i<256)
        insert into t select i, 'original' from ids;
    """)
    original = await rows(db)
    # A function with different results each pass, to catch duplicate evaluation
    # without making the test depend on random chance.
    calls = []

    def pick(row_id):
        calls.append(row_id)
        return row_id % 2 == (len(calls) > 256)

    await db.execute_write_fn(lambda conn: conn.create_function("pick", 1, pick))
    response = await bulk(
        db, action, scope={"mode": "filter", "query_string": "_where=pick(id)"}
    )
    assert response.status_code == 200, response.text
    assert len(calls) == 256
    data = response.json()
    assert data["scope_count"] == 128
    assert (
        await rows(db, f'select id, v from "{data["undo_table"]}" order by id')
        == original[1::2]
    )
    if action == "delete":
        assert await rows(db) == original[::2]
    else:
        assert (
            await rows(db, "select * from t where v='original' order by id")
            == original[::2]
        )
    undo = await bulk(db, f"{action}/undo", log_id=data["log_id"])
    assert undo.status_code == 200, undo.text
    assert await rows(db) == original


async def test_volatile_values_are_computed_once_and_restored(db, monkeypatch):
    await db.execute_write_script("""
        create table t (id integer primary key, v integer);
        insert into t values (1, 0), (2, 0), (3, 0), (4, 0);
    """)
    calls = []

    def next_value():
        calls.append(1)
        return len(calls) % 2

    # SQL analysis prepares the expression on a separate connection.
    connect = db.connect

    def with_function(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.create_function("next_value", 0, next_value)
        return conn

    monkeypatch.setattr(db, "connect", with_function)
    await db.execute_write_fn(
        lambda conn: conn.create_function("next_value", 0, next_value)
    )
    response = await bulk(
        db,
        confirm_all_rows=True,
        operations=[{"column": "v", "op": "sql", "expression": "next_value()"}],
    )
    assert response.status_code == 200, response.text
    assert len(calls) == 4
    assert response.json()["updated"] == 2
    assert await rows(db) == [(1, 1), (2, 0), (3, 1), (4, 0)]
    undo = await bulk(db, "update/undo", log_id=response.json()["log_id"])
    assert undo.status_code == 200, undo.text
    assert await rows(db) == [(1, 0), (2, 0), (3, 0), (4, 0)]


@pytest.mark.parametrize("invalid", [False, True])
async def test_validate_values_past_first_500(db, invalid):
    await db.execute_write_script("""
        create table t (id integer primary key, src text, v text);
        with recursive ids(i) as (values (1) union all select i+1 from ids where i<1001)
        insert into t select i, 'user' || i || '@example.org', null from ids;
    """)
    if invalid:
        await db.execute_write("update t set src='invalid' where id=1001")
    await db.ds.set_column_type("data", "t", "v", "email")
    response = await bulk(
        db,
        confirm_all_rows=True,
        operations=[{"column": "v", "op": "copy_column", "source_column": "src"}],
    )
    if invalid:
        assert response.status_code == 400
        assert "Invalid email" in response.text
        assert await rows(db, "select count(v) from t") == [(0,)]
        assert not await db.table_exists(AUDIT_LOG_TABLE)
    else:
        assert response.status_code == 200, response.text
        assert response.json()["updated"] == 1001
        assert await rows(db, "select count(*) from t where v = src") == [(1001,)]
    assert not await db.execute_write_fn(
        lambda conn: conn.execute(
            "select name from sqlite_temp_master where name like 'bulk_%'"
        ).fetchall()
    )


async def test_edit_during_validation_aborts_write(db, monkeypatch):
    from datasette.default_column_types import EmailColumnType

    await db.execute_write_script("""
        create table t (id integer primary key, v text);
        insert into t values (1, 'a@example.org');
    """)
    await db.ds.set_column_type("data", "t", "v", "email")

    async def validate(self, value, datasette):
        await db.execute_write("update t set v='other@example.org'")

    monkeypatch.setattr(EmailColumnType, "validate", validate)
    response = await bulk(db, confirm_all_rows=True)
    assert response.status_code == 409, response.text
    assert await rows(db) == [(1, "other@example.org")]
    assert not await db.table_exists(AUDIT_LOG_TABLE)


async def test_nocase_text_can_change_case(db):
    await db.execute_write_script("""
        create table t (id integer primary key, v text collate nocase);
        insert into t values (1, 'MiXeD');
    """)
    preview = await bulk(db, dry_run=True)
    assert preview.json()["changed_count"] == 1
    assert preview.json()["per_column_changes"] == {"v": 1}
    assert preview.json()["preview_rows"][0]["cells"]["v"]["changed"]
    response = await bulk(db, confirm_all_rows=True)
    assert response.json()["updated"] == 1
    assert await rows(db) == [(1, "MIXED")]
    undo = await bulk(db, "update/undo", log_id=response.json()["log_id"])
    assert undo.status_code == 200, undo.text
    assert await rows(db) == [(1, "MiXeD")]


@pytest.mark.parametrize("action", ["delete", "update"])
async def test_trigger_changes_outside_backup_abort(db, action):
    await db.execute_write_script(f"""
        create table t (id integer primary key, v text);
        insert into t values (1, 'one'), (2, 'two');
        create trigger remove_other after {action} on t when old.id = 1
        begin delete from t where id=2; end;
    """)
    response = await bulk(db, action, scope={"mode": "pks", "pks": ["1"]})
    assert response.status_code == 400
    assert await rows(db) == [(1, "one"), (2, "two")]
    assert not await db.table_exists(AUDIT_LOG_TABLE)


@pytest.mark.parametrize(
    "target_type, old_sql, new_sql, expected",
    [
        ("text", "'01'", "1", "1"),
        ("", "1", "1.0", 1.0),
        ("integer", "0", "'0012'", 12),
    ],
)
async def test_preview_matches_sqlite_storage(
    db, target_type, old_sql, new_sql, expected
):
    await db.execute_write_script(f"""
        create table t (id integer primary key, v {target_type}, src integer);
        insert into t values (1, {old_sql}, 1);
    """)
    operation = (
        {"column": "v", "op": "copy_column", "source_column": "src"}
        if target_type == "text"
        else {"column": "v", "op": "sql", "expression": new_sql}
    )
    preview = await bulk(db, dry_run=True, operations=[operation])
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["changed_count"] == data["per_column_changes"]["v"] == 1
    cell = data["preview_rows"][0]["cells"]["v"]
    assert cell["changed"] and cell["new"] == expected
    assert type(cell["new"]) is type(expected)
    assert not await db.table_exists(AUDIT_LOG_TABLE)
    applied = await bulk(db, confirm_all_rows=True, operations=[operation])
    assert applied.status_code == 200, applied.text
    assert applied.json()["updated"] == 1
    stored = (await db.execute("select v from t")).single_value()
    assert stored == expected and type(stored) is type(expected)


async def test_raw_text_keys_and_values_stay_in_sqlite(db):
    # The first key is invalid UTF-8. Datasette displays it as the replacement
    # character, which is the second key. Rebinding it would edit the wrong row.
    await db.execute_write_script("""
        create table t (id text primary key, flag integer, v text);
        insert into t values (cast(X'80' as text), 1, cast(X'81' as text)), (char(65533), 0, 'safe');
    """)
    sql = "select hex(id), flag, hex(v) from t order by hex(id)"
    original = await rows(db, sql)
    response = await bulk(
        db,
        scope={"mode": "filter", "query_string": "flag=1"},
        operations=[
            {"column": "flag", "op": "set", "value": 3},
            {"column": "v", "op": "fill_empty", "value": "other"},
        ],
    )
    assert response.status_code == 200, response.text
    assert await rows(db, sql) == [("80", 3, "81"), original[1]]
    undo = await bulk(db, "update/undo", log_id=response.json()["log_id"])
    assert undo.status_code == 200, undo.text
    assert await rows(db, sql) == original


async def test_backup_columns_can_shadow_all_rowid_aliases(db):
    await db.execute_write_script("""
        create table t (rowid text primary key, _rowid_ text, oid text, __after_0 text);
        insert into t values ('one', 'a', 'b', 'c');
    """)
    original = await rows(db)
    response = await bulk(
        db,
        confirm_all_rows=True,
        operations=[
            {"column": name, "op": "upper"} for name in ("_rowid_", "oid", "__after_0")
        ],
    )
    assert response.status_code == 200, response.text
    assert await rows(db) == [("one", "A", "B", "C")]
    undo = await bulk(db, "update/undo", log_id=response.json()["log_id"])
    assert undo.status_code == 200, undo.text
    assert await rows(db) == original
