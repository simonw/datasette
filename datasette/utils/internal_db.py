import os
import textwrap

from sqlite_utils import Database as SQLiteUtilsDatabase
from sqlite_utils import Migrations

from datasette.utils import escape_sqlite, table_column_details, table_xinfo_hidden

INTERNAL_DB_SCHEMA_TABLES = {
    "catalog_databases",
    "catalog_tables",
    "catalog_views",
    "catalog_columns",
    "catalog_indexes",
    "catalog_foreign_keys",
    "metadata_instance",
    "metadata_databases",
    "metadata_resources",
    "metadata_columns",
    "column_types",
    "queries",
}

INTERNAL_DB_SCHEMA_INDEXES = {
    "queries_owner_idx",
}

INTERNAL_DB_SCHEMA_SQL = textwrap.dedent("""
    CREATE TABLE IF NOT EXISTS catalog_databases (
        database_name TEXT PRIMARY KEY,
        path TEXT,
        is_memory INTEGER,
        schema_version INTEGER
    );
    CREATE TABLE IF NOT EXISTS catalog_tables (
        database_name TEXT,
        table_name TEXT,
        rootpage INTEGER,
        sql TEXT,
        hidden INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (database_name, table_name),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name)
    );
    CREATE TABLE IF NOT EXISTS catalog_views (
        database_name TEXT,
        view_name TEXT,
        rootpage INTEGER,
        sql TEXT,
        PRIMARY KEY (database_name, view_name),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name)
    );
    CREATE TABLE IF NOT EXISTS catalog_columns (
        database_name TEXT,
        table_name TEXT,
        cid INTEGER,
        name TEXT,
        type TEXT,
        "notnull" INTEGER,
        default_value TEXT, -- renamed from dflt_value
        is_pk INTEGER, -- renamed from pk
        hidden INTEGER,
        PRIMARY KEY (database_name, table_name, name),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name),
        FOREIGN KEY (database_name, table_name) REFERENCES catalog_tables(database_name, table_name)
    );
    CREATE TABLE IF NOT EXISTS catalog_indexes (
        database_name TEXT,
        table_name TEXT,
        seq INTEGER,
        name TEXT,
        "unique" INTEGER,
        origin TEXT,
        partial INTEGER,
        PRIMARY KEY (database_name, table_name, name),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name),
        FOREIGN KEY (database_name, table_name) REFERENCES catalog_tables(database_name, table_name)
    );
    CREATE TABLE IF NOT EXISTS catalog_foreign_keys (
        database_name TEXT,
        table_name TEXT,
        id INTEGER,
        seq INTEGER,
        "table" TEXT,
        "from" TEXT,
        "to" TEXT,
        on_update TEXT,
        on_delete TEXT,
        match TEXT,
        PRIMARY KEY (database_name, table_name, id, seq),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name),
        FOREIGN KEY (database_name, table_name) REFERENCES catalog_tables(database_name, table_name)
    );

    CREATE TABLE IF NOT EXISTS metadata_instance (
        key text,
        value text,
        unique(key)
    );

    CREATE TABLE IF NOT EXISTS metadata_databases (
        database_name text,
        key text,
        value text,
        unique(database_name, key)
    );

    CREATE TABLE IF NOT EXISTS metadata_resources (
        database_name text,
        resource_name text,
        key text,
        value text,
        unique(database_name, resource_name, key)
    );

    CREATE TABLE IF NOT EXISTS metadata_columns (
        database_name text,
        resource_name text,
        column_name text,
        key text,
        value text,
        unique(database_name, resource_name, column_name, key)
    );

    CREATE TABLE IF NOT EXISTS column_types (
        database_name TEXT NOT NULL,
        resource_name TEXT NOT NULL,
        column_name TEXT NOT NULL,
        column_type TEXT NOT NULL,
        config TEXT,
        PRIMARY KEY (database_name, resource_name, column_name)
    );

    CREATE TABLE IF NOT EXISTS queries (
        database_name TEXT NOT NULL,
        name TEXT NOT NULL,
        sql TEXT NOT NULL,
        title TEXT,
        description TEXT,
        description_html TEXT,
        options TEXT NOT NULL DEFAULT '{}',
        parameters TEXT NOT NULL DEFAULT '[]',
        is_write INTEGER NOT NULL DEFAULT 0 CHECK (is_write IN (0, 1)),
        is_private INTEGER NOT NULL DEFAULT 0 CHECK (is_private IN (0, 1)),
        is_trusted INTEGER NOT NULL DEFAULT 0 CHECK (is_trusted IN (0, 1)),
        source TEXT NOT NULL DEFAULT 'user',
        owner_id TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (database_name, name)
    );

    CREATE INDEX IF NOT EXISTS queries_owner_idx
        ON queries(owner_id);
    """).strip()


internal_migrations = Migrations("datasette_internal")


def _internal_schema_exists(db):
    table_names = set(db.table_names())
    if not INTERNAL_DB_SCHEMA_TABLES.issubset(table_names):
        return False
    index_names = {
        row[0]
        for row in db.execute("select name from sqlite_master where type = 'index'")
    }
    return INTERNAL_DB_SCHEMA_INDEXES.issubset(index_names)


@internal_migrations(name="0001_initial")
def initial_internal_schema(db):
    if _internal_schema_exists(db):
        return
    db.executescript(INTERNAL_DB_SCHEMA_SQL)


@internal_migrations(name="0002_catalog_tables_hidden")
def catalog_tables_hidden(db):
    if "hidden" not in db["catalog_tables"].columns_dict:
        db["catalog_tables"].add_column("hidden", int, not_null_default=0)


@internal_migrations(name="0003_label_columns")
def label_columns(db):
    # Labels saved with the set label column API, see
    # Datasette.set_label_column(). label_column is a column name or a
    # label template such as "{app_label}: {model}"
    db.executescript(textwrap.dedent("""
        CREATE TABLE IF NOT EXISTS label_columns (
            database_name TEXT NOT NULL,
            resource_name TEXT NOT NULL,
            label_column TEXT NOT NULL,
            PRIMARY KEY (database_name, resource_name)
        );
    """))


@internal_migrations(name="0004_database_names")
def database_names(db):
    # Which file owns each database name, see datasette/database_names.py
    db.executescript(textwrap.dedent("""
        CREATE TABLE IF NOT EXISTS database_names (
            name TEXT PRIMARY KEY,
            path TEXT NOT NULL,
            file_key TEXT,
            preferred INTEGER NOT NULL DEFAULT 1,
            last_opened TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS database_names_path_idx ON database_names(path);
        CREATE TABLE IF NOT EXISTS database_row_counts (
            database_name TEXT NOT NULL,
            table_name TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            PRIMARY KEY (database_name, table_name)
        );
    """))
    # Records saved by earlier versions belong to the files last opened with
    # those names. A relative path could now mean a different file.
    for name, path in db.execute(
        "SELECT database_name, path FROM catalog_databases WHERE path IS NOT NULL"
    ).fetchall():
        if os.path.isabs(path):
            db.execute(
                "INSERT OR IGNORE INTO database_names (name, path) VALUES (?, ?)",
                (name, os.path.abspath(path)),
            )


def apply_internal_migrations(conn):
    internal_migrations.apply(SQLiteUtilsDatabase(conn, execute_plugins=False))


async def init_internal_db(db):
    await db.execute_write_fn(apply_internal_migrations, transaction=False)


async def populate_schema_tables(internal_db, db, schema_version, schema="main"):
    # The schema has to be specified because DatabaseNames.prepare_connection()
    # can create temporary views with the same names as these tables
    database_name = db.name

    tables = (await db.execute("select * from sqlite_master WHERE type = 'table'")).rows
    hidden_table_names = set(await db.hidden_table_names())
    views = (await db.execute("select * from sqlite_master WHERE type = 'view'")).rows

    def collect_info(conn):
        tables_to_insert = []
        views_to_insert = []
        columns_to_insert = []
        foreign_keys_to_insert = []
        indexes_to_insert = []

        for view in views:
            view_name = view["name"]
            views_to_insert.append(
                (database_name, view_name, view["rootpage"], view["sql"])
            )

        for table in tables:
            table_name = table["name"]
            tables_to_insert.append(
                (
                    database_name,
                    table_name,
                    table["rootpage"],
                    table["sql"],
                    int(table_name in hidden_table_names),
                )
            )
            columns = table_column_details(conn, table_name)
            columns_to_insert.extend(
                {
                    "database_name": database_name,
                    "table_name": table_name,
                    "cid": cid,
                    "name": column.name,
                    "type": column.type or "",
                    "notnull": column.notnull,
                    "default_value": column.default_value,
                    "is_pk": column.pk_position,
                    "hidden": table_xinfo_hidden(column),
                }
                for cid, column in enumerate(columns)
            )
            foreign_keys = conn.execute(
                f"PRAGMA foreign_key_list({escape_sqlite(table_name)})"
            ).fetchall()
            foreign_keys_to_insert.extend(
                {
                    "database_name": database_name,
                    "table_name": table_name,
                    **dict(foreign_key),
                }
                for foreign_key in foreign_keys
            )
            indexes = conn.execute(
                f"PRAGMA index_list({escape_sqlite(table_name)})"
            ).fetchall()
            indexes_to_insert.extend(
                {
                    "database_name": database_name,
                    "table_name": table_name,
                    **dict(index),
                }
                for index in indexes
            )
        return (
            tables_to_insert,
            views_to_insert,
            columns_to_insert,
            foreign_keys_to_insert,
            indexes_to_insert,
        )

    (
        tables_to_insert,
        views_to_insert,
        columns_to_insert,
        foreign_keys_to_insert,
        indexes_to_insert,
    ) = await db.execute_fn(collect_info)

    def replace_catalog(conn):
        # Delete child rows before their catalog_tables parents so this also
        # works if a prepare_connection plugin enables foreign key enforcement.
        for table in (
            "catalog_columns",
            "catalog_foreign_keys",
            "catalog_indexes",
            "catalog_views",
            "catalog_tables",
        ):
            conn.execute(
                f"DELETE FROM {schema}.{table} WHERE database_name = ?",
                [database_name],
            )
        conn.execute(
            f"""
            INSERT OR REPLACE INTO {schema}.catalog_databases (
                database_name, path, is_memory, schema_version
            ) VALUES (?, ?, ?, ?)
            """,
            [
                database_name,
                str(db.path) if db.path is not None else None,
                db.is_memory,
                schema_version,
            ],
        )
        conn.executemany(
            f"""
            INSERT INTO {schema}.catalog_tables (
                database_name, table_name, rootpage, sql, hidden
            ) values (?, ?, ?, ?, ?)
            """,
            tables_to_insert,
        )
        conn.executemany(
            f"""
            INSERT INTO {schema}.catalog_views (database_name, view_name, rootpage, sql)
            values (?, ?, ?, ?)
            """,
            views_to_insert,
        )
        conn.executemany(
            f"""
            INSERT INTO {schema}.catalog_columns (
                database_name, table_name, cid, name, type, "notnull", default_value, is_pk, hidden
            ) VALUES (
                :database_name, :table_name, :cid, :name, :type, :notnull, :default_value, :is_pk, :hidden
            )
            """,
            columns_to_insert,
        )
        conn.executemany(
            f"""
            INSERT INTO {schema}.catalog_foreign_keys (
                database_name, table_name, "id", seq, "table", "from", "to", on_update, on_delete, match
            ) VALUES (
                :database_name, :table_name, :id, :seq, :table, :from, :to, :on_update, :on_delete, :match
            )
            """,
            foreign_keys_to_insert,
        )
        conn.executemany(
            f"""
            INSERT INTO {schema}.catalog_indexes (
                database_name, table_name, seq, name, "unique", origin, partial
            ) VALUES (
                :database_name, :table_name, :seq, :name, :unique, :origin, :partial
            )
            """,
            indexes_to_insert,
        )

    await internal_db.execute_write_fn(replace_catalog)
