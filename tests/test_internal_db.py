import asyncio
import sqlite3

import pytest

from datasette.app import Datasette
from datasette.utils import escape_sqlite
from datasette.utils.internal_db import INTERNAL_DB_SCHEMA_SQL


# ensure refresh_schemas() gets called before interacting with internal_db
async def ensure_internal(ds_client):
    await ds_client.get("/fixtures.json?sql=select+1")
    return ds_client.ds.get_internal_database()


async def test_internal_databases(ds_client):
    internal_db = await ensure_internal(ds_client)
    databases = await internal_db.execute("select * from catalog_databases")
    assert len(databases) == 1
    assert databases.rows[0]["database_name"] == "fixtures"


async def test_internal_migrations_recorded(ds_client):
    internal_db = await ensure_internal(ds_client)
    migrations = await internal_db.execute("""
        select migration_set, name
        from _sqlite_migrations
        order by id
        """)
    assert [tuple(row) for row in migrations.rows] == [
        ("datasette_internal", "0001_initial"),
        ("datasette_internal", "0002_catalog_tables_hidden"),
        ("datasette_internal", "0003_label_columns"),
    ]


async def test_internal_migrations_adopt_existing_internal_db(tmp_path):
    from datasette.app import Datasette

    internal_db_path = str(tmp_path / "internal.db")
    conn = sqlite3.connect(internal_db_path)
    conn.executescript(INTERNAL_DB_SCHEMA_SQL)
    conn.execute(
        "insert into metadata_instance (key, value) values (?, ?)",
        ("legacy", "preserved"),
    )
    conn.commit()
    conn.close()

    ds = Datasette(internal=internal_db_path)
    await ds.invoke_startup()
    internal_db = ds.get_internal_database()

    metadata = await internal_db.execute(
        "select key, value from metadata_instance where key = 'legacy'"
    )
    assert [tuple(row) for row in metadata.rows] == [("legacy", "preserved")]
    migrations = await internal_db.execute("""
        select migration_set, name
        from _sqlite_migrations
        order by id
        """)
    assert [tuple(row) for row in migrations.rows] == [
        ("datasette_internal", "0001_initial"),
        ("datasette_internal", "0002_catalog_tables_hidden"),
        ("datasette_internal", "0003_label_columns"),
    ]

    ds.close()


async def test_internal_tables(ds_client):
    internal_db = await ensure_internal(ds_client)
    tables = await internal_db.execute("select * from catalog_tables")
    assert len(tables) > 5
    table = tables.rows[0]
    assert set(table.keys()) == {
        "rootpage",
        "table_name",
        "database_name",
        "sql",
        "hidden",
    }


async def test_internal_tables_hidden(tmp_path):
    from datasette.app import Datasette

    db_path = str(tmp_path / "data.db")
    conn = sqlite3.connect(db_path)
    conn.execute("create table visible (id integer primary key)")
    conn.execute("create table hidden_by_config (id integer primary key)")
    conn.commit()
    conn.close()
    ds = Datasette(
        [db_path],
        config={
            "databases": {"data": {"tables": {"hidden_by_config": {"hidden": True}}}}
        },
    )
    await ds.invoke_startup()
    await ds.refresh_schemas(force=True)

    async def hidden_values():
        rows = await ds.get_internal_database().execute(
            "select table_name, hidden from catalog_tables "
            "where database_name = 'data' order by table_name"
        )
        return dict(tuple(row) for row in rows.rows)

    assert await hidden_values() == {"hidden_by_config": 1, "visible": 0}

    # Tables created at runtime are updated on the next schema refresh
    await ds.get_database("data").execute_write(
        "create virtual table docs_fts using fts5(body)"
    )
    await ds.refresh_schemas(force=True)
    values = await hidden_values()
    assert values["docs_fts"] == 0
    assert values["docs_fts_data"] == 1
    assert values["docs_fts_config"] == 1
    assert values["visible"] == 0
    ds.close()


async def test_internal_tables_hidden_added_to_existing_internal_db(tmp_path):
    from datasette.app import Datasette

    db_path = str(tmp_path / "data.db")
    conn = sqlite3.connect(db_path)
    conn.execute("create table _private (id integer primary key)")
    conn.commit()
    conn.close()

    # Internal database created before catalog_tables.hidden existed
    internal_db_path = str(tmp_path / "internal.db")
    conn = sqlite3.connect(internal_db_path)
    conn.executescript(
        INTERNAL_DB_SCHEMA_SQL.replace("hidden INTEGER NOT NULL DEFAULT 0,", "")
    )
    schema_version = (
        sqlite3.connect(db_path).execute("PRAGMA schema_version").fetchone()[0]
    )
    conn.execute(
        "insert into catalog_databases (database_name, path, is_memory, schema_version) "
        "values ('data', ?, 0, ?)",
        [db_path, schema_version],
    )
    conn.execute(
        "insert into catalog_tables (database_name, table_name, rootpage, sql) "
        "values ('data', '_private', 2, 'create table _private (id integer primary key)')"
    )
    conn.commit()
    conn.close()

    ds = Datasette([db_path], internal=internal_db_path)
    await ds.invoke_startup()
    await ds.refresh_schemas(force=True)
    rows = await ds.get_internal_database().execute(
        "select table_name, hidden from catalog_tables where database_name = 'data'"
    )
    # The catalog is repopulated on startup even though the schema version matches
    assert [tuple(row) for row in rows.rows] == [("_private", 1)]
    ds.close()


async def test_internal_views(ds_client):
    internal_db = await ensure_internal(ds_client)
    views = await internal_db.execute("select * from catalog_views")
    assert len(views) >= 4
    view = views.rows[0]
    assert set(view.keys()) == {"rootpage", "view_name", "database_name", "sql"}


async def test_internal_indexes(ds_client):
    internal_db = await ensure_internal(ds_client)
    indexes = await internal_db.execute("select * from catalog_indexes")
    assert len(indexes) > 5
    index = indexes.rows[0]
    assert set(index.keys()) == {
        "partial",
        "name",
        "table_name",
        "unique",
        "seq",
        "database_name",
        "origin",
    }


async def test_internal_foreign_keys(ds_client):
    internal_db = await ensure_internal(ds_client)
    foreign_keys = await internal_db.execute("select * from catalog_foreign_keys")
    assert len(foreign_keys) > 5
    foreign_key = foreign_keys.rows[0]
    assert set(foreign_key.keys()) == {
        "table",
        "seq",
        "on_update",
        "on_delete",
        "to",
        "id",
        "match",
        "database_name",
        "table_name",
        "from",
    }


async def test_internal_foreign_key_references(ds_client):
    internal_db = await ensure_internal(ds_client)

    def inner(conn):
        table_names = [
            row[0]
            for row in conn.execute(
                "select name from sqlite_master where type = 'table'"
            ).fetchall()
        ]

        def columns_for_table(table_name):
            return {
                row[1]
                for row in conn.execute(
                    f"PRAGMA table_info({escape_sqlite(table_name)})"
                ).fetchall()
            }

        def primary_keys_for_table(table_name):
            return [
                name
                for _, name in sorted(
                    (row[5], row[1])
                    for row in conn.execute(
                        f"PRAGMA table_info({escape_sqlite(table_name)})"
                    ).fetchall()
                    if row[5]
                )
            ]

        columns_by_table = {
            table_name: columns_for_table(table_name) for table_name in table_names
        }

        for table_name in table_names:
            foreign_key_rows = conn.execute(
                f"PRAGMA foreign_key_list({escape_sqlite(table_name)})"
            ).fetchall()
            foreign_keys_by_id = {}
            for foreign_key in foreign_key_rows:
                foreign_keys_by_id.setdefault(foreign_key[0], []).append(foreign_key)

            for foreign_key_rows in foreign_keys_by_id.values():
                foreign_key_rows.sort(key=lambda row: row[1])
                other_table = foreign_key_rows[0][2]
                other_columns = [row[4] for row in foreign_key_rows]
                message = f'Column "{table_name}.{foreign_key_rows[0][3]}" references other table "{other_table}" which does not exist'
                assert other_table in table_names, message + " (bad table)"
                if all(other_column is None for other_column in other_columns):
                    other_columns = primary_keys_for_table(other_table)
                length_message = f'Foreign key from "{table_name}" to "{other_table}" has {len(foreign_key_rows)} columns but references {len(other_columns)} columns'
                assert len(other_columns) == len(foreign_key_rows), length_message

                for foreign_key, other_column in zip(foreign_key_rows, other_columns):
                    column = foreign_key[3]
                    message = f'Column "{table_name}.{column}" references other column "{other_table}.{other_column}" which does not exist'
                    assert other_column in columns_by_table[other_table], (
                        message + " (bad column)"
                    )

    await internal_db.execute_fn(inner)


async def test_stale_catalog_entry_database_fix(tmp_path):
    """
    Test for https://github.com/simonw/datasette/issues/2605

    When the internal database persists across restarts and has entries in
    catalog_databases for databases that no longer exist, accessing the
    index page should not cause a 500 error (KeyError).
    """
    from datasette.app import Datasette

    internal_db_path = str(tmp_path / "internal.db")
    data_db_path = str(tmp_path / "data.db")

    # Create a data database file
    import sqlite3

    conn = sqlite3.connect(data_db_path)
    conn.execute("CREATE TABLE test_table (id INTEGER PRIMARY KEY)")
    conn.close()

    # First Datasette instance: with the data database and persistent internal db
    ds1 = Datasette(files=[data_db_path], internal=internal_db_path)
    await ds1.invoke_startup()

    # Access the index page to populate the internal catalog
    response = await ds1.client.get("/")
    assert "data" in ds1.databases
    assert response.status_code == 200

    # Second Datasette instance: reusing internal.db but WITHOUT the data database
    # This simulates restarting Datasette after removing a database
    ds2 = Datasette(internal=internal_db_path)
    await ds2.invoke_startup()

    # The database is not in ds2.databases
    assert "data" not in ds2.databases

    # Accessing the index page should NOT cause a 500 error
    # This is the bug: it currently raises KeyError when trying to
    # access ds.databases["data"] for the stale catalog entry
    response = await ds2.client.get("/")
    assert response.status_code == 200, (
        f"Index page should return 200, not {response.status_code}. "
        "This fails due to stale catalog entries causing KeyError."
    )


async def test_stale_catalog_child_entries_removed_for_missing_database(tmp_path):
    import sqlite3

    from datasette.app import Datasette

    internal_db_path = str(tmp_path / "internal.db")
    alpha_db_path = str(tmp_path / "alpha.db")
    bravo_db_path = str(tmp_path / "bravo.db")

    for db_path, table_name in (
        (alpha_db_path, "alpha_table"),
        (bravo_db_path, "bravo_table"),
        (bravo_db_path, "bravo_table_2"),
    ):
        conn = sqlite3.connect(db_path)
        conn.execute(f"CREATE TABLE {table_name} (id INTEGER PRIMARY KEY)")
        conn.close()

    ds1 = Datasette(files=[alpha_db_path, bravo_db_path], internal=internal_db_path)
    await ds1.invoke_startup()

    catalog_tables = await ds1.get_internal_database().execute("""
        SELECT database_name, table_name
        FROM catalog_tables
        ORDER BY database_name, table_name
        """)
    assert [tuple(row) for row in catalog_tables.rows] == [
        ("alpha", "alpha_table"),
        ("bravo", "bravo_table"),
        ("bravo", "bravo_table_2"),
    ]

    ds1.close()

    ds2 = Datasette(files=[alpha_db_path], internal=internal_db_path)
    await ds2.invoke_startup()

    catalog_tables = await ds2.get_internal_database().execute("""
        SELECT database_name, table_name
        FROM catalog_tables
        ORDER BY database_name, table_name
        """)
    assert [tuple(row) for row in catalog_tables.rows] == [("alpha", "alpha_table")]

    ds2.close()


async def test_orphan_stale_catalog_child_entries_removed(tmp_path):
    import sqlite3

    from datasette.app import Datasette

    internal_db_path = str(tmp_path / "internal.db")
    alpha_db_path = str(tmp_path / "alpha.db")

    conn = sqlite3.connect(alpha_db_path)
    conn.execute("CREATE TABLE alpha_table (id INTEGER PRIMARY KEY)")
    conn.close()

    ds1 = Datasette(files=[alpha_db_path], internal=internal_db_path)
    await ds1.invoke_startup()
    ds1.close()

    # Simulate the state left behind by old cleanup code: the parent database
    # row was deleted, but child catalog rows survived because foreign key
    # enforcement is not enabled for these internal catalog writes.
    conn = sqlite3.connect(internal_db_path)
    conn.execute("DELETE FROM catalog_databases WHERE database_name = 'fixtures'")
    conn.execute("""
        INSERT INTO catalog_tables (database_name, table_name, rootpage, sql)
        VALUES ('fixtures', 'stale_table', 1, 'CREATE TABLE stale_table (id INTEGER)')
    """)
    conn.commit()
    conn.close()

    ds2 = Datasette(files=[alpha_db_path], internal=internal_db_path)
    await ds2.invoke_startup()

    catalog_tables = await ds2.get_internal_database().execute("""
        SELECT database_name, table_name
        FROM catalog_tables
        ORDER BY database_name, table_name
        """)
    assert [tuple(row) for row in catalog_tables.rows] == [("alpha", "alpha_table")]

    response = await ds2.client.get("/-/jump.json")
    assert response.status_code == 200

    ds2.close()


async def test_forced_refresh_waits_for_refresh_in_progress():
    # A refresh that is running may have read the schema before a table was
    # created, so the forced refresh that follows a create must not be
    # skipped: two tables created at once would leave one out of the catalog
    ds = Datasette(memory=True)
    db = ds.add_memory_database("forced_refresh")
    await ds.invoke_startup()
    await ds.refresh_schemas(force=True)
    internal_db = ds.get_internal_database()

    async def catalog_tables():
        return [
            row["table_name"]
            for row in await internal_db.execute(
                "select table_name from catalog_tables "
                "where database_name = 'forced_refresh'"
            )
        ]

    assert await catalog_tables() == []
    async with ds._refresh_schemas_lock:
        # As if another refresh were part of the way through
        await db.execute_write("create table created_meanwhile (id integer)")
        refresh = asyncio.ensure_future(ds.refresh_schemas(force=True))
        await asyncio.sleep(0.01)
        assert not refresh.done()
    await refresh
    assert await catalog_tables() == ["created_meanwhile"]


def test_schema_version_fallback_on_readonly_pragma():
    from datasette.database import _schema_version

    class ReadonlyPragmaConn:
        def __init__(self, conn, error_message="attempt to write a readonly database"):
            self._conn = conn
            self._error_message = error_message

        def execute(self, sql, *args, **kwargs):
            if sql.strip().lower() == "pragma schema_version":
                raise sqlite3.OperationalError(self._error_message)
            return self._conn.execute(sql, *args, **kwargs)

    conn = sqlite3.connect(":memory:")
    conn.execute("create table items (id integer primary key, name text)")
    wrapped = ReadonlyPragmaConn(conn)

    first = _schema_version(wrapped)
    assert isinstance(first, str)
    assert first.startswith("md5:")
    assert _schema_version(wrapped) == first

    conn.execute("create table other (id integer primary key)")
    second = _schema_version(wrapped)
    assert second.startswith("md5:")
    assert second != first

    # Non-readonly OperationalErrors must still propagate
    locked = ReadonlyPragmaConn(conn, error_message="database is locked")
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        _schema_version(locked)
    conn.close()


async def test_refresh_schemas_and_request_when_pragma_schema_version_readonly(
    tmp_path, monkeypatch
):
    db_path = str(tmp_path / "data.db")
    conn = sqlite3.connect(db_path)
    conn.execute("create table items (id integer primary key, name text)")
    conn.execute("insert into items (id, name) values (1, 'one')")
    conn.commit()
    conn.close()

    ds = Datasette([db_path])
    db = ds.get_database("data")
    orig_execute_fn = db.execute_fn

    class ReadonlyPragmaConn:
        def __init__(self, real_conn):
            self._conn = real_conn

        def execute(self, sql, *args, **kwargs):
            if sql.strip().lower() == "pragma schema_version":
                raise sqlite3.OperationalError("attempt to write a readonly database")
            return self._conn.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    async def patched_execute_fn(fn, *args, **kwargs):
        return await orig_execute_fn(
            lambda real_conn: fn(ReadonlyPragmaConn(real_conn)), *args, **kwargs
        )

    monkeypatch.setattr(db, "execute_fn", patched_execute_fn)

    await ds.invoke_startup()
    await ds.refresh_schemas(force=True)

    internal_db = ds.get_internal_database()
    stored_version = (
        await internal_db.execute(
            "select schema_version from catalog_databases where database_name = 'data'"
        )
    ).first()[0]
    assert isinstance(stored_version, str)
    assert stored_version.startswith("md5:")

    response = await ds.client.get("/data/items.json")
    assert response.status_code == 200
    assert response.json()["rows"] == [{"id": 1, "name": "one"}]

    # Adding a table changes the fallback hash so refresh_schemas() picks it up
    conn = sqlite3.connect(db_path)
    conn.execute("create table extra (id integer primary key)")
    conn.commit()
    conn.close()

    await ds.refresh_schemas(force=True)
    updated_version = (
        await internal_db.execute(
            "select schema_version from catalog_databases where database_name = 'data'"
        )
    ).first()[0]
    assert updated_version != stored_version
    tables = [
        row["table_name"]
        for row in await internal_db.execute(
            "select table_name from catalog_tables "
            "where database_name = 'data' order by table_name"
        )
    ]
    assert tables == ["extra", "items"]
    ds.close()
