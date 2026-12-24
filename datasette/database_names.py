"""
Permanent database names, and a catalog that several processes can share.

A persistent internal database records which file owns each database name, so
that saved queries, metadata and plugin data stored against a name only ever
apply to that file. It also keeps the schema catalog of every file it has seen.
Each process sees just the part describing the databases it has attached.

A process can also have databases that do not own their names, because they are
in memory or were given a name that belongs to a different file. Their catalog
is kept in a temporary database that no other process can see.
"""

from __future__ import annotations

import atexit
import json
import os
import random
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass

from .utils import escape_sqlite, sqlite_timelimit
from .utils.sqlite import sqlite3

BUSY_TIMEOUT = 20

# What the temporary database is attached to internal database connections as
PRIVATE_CATALOG = "datasette_private_catalog"

CATALOG_TABLES = (
    "catalog_databases",
    "catalog_tables",
    "catalog_views",
    "catalog_columns",
    "catalog_indexes",
    "catalog_foreign_keys",
)

# Row counts stop here, and are abandoned if a database takes longer than this
COUNT_LIMIT = 10_000
COUNT_BUDGET_MS = 100
# How far row counts can drift for a file to still look like one that moved
COUNT_TOLERANCE = 0.05


def absolute_path(path) -> str:
    # Symbolic links are kept, so a link can be pointed at a new version of a
    # file without that becoming a different database.
    return os.path.abspath(os.fspath(path))


def _file_key(path) -> str | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return f"{info.st_dev}:{info.st_ino}" if info.st_ino else None


@dataclass(frozen=True)
class DatabaseNameNotice:
    """A file was given a new name, but may be a file that has been moved."""

    path: str
    name: str
    previous_name: str
    previous_path: str
    # Why they may be the same: "file" if this is the same file on disk,
    # "contents" for matching tables and row counts, or None if the previous
    # file is still there or only the filename matches
    reason: str | None = None


class DatabaseNames:
    def __init__(self, internal_path):
        self.internal_path = absolute_path(internal_path)
        self._prepare(self.internal_path)
        fd, self._private_path = tempfile.mkstemp(
            suffix=".db", prefix="datasette_catalog_"
        )
        os.close(fd)
        atexit.register(self.close)
        self._prepare(self._private_path)

    def close(self):
        """Delete the temporary database. Its connections must be closed first."""
        for suffix in ("", "-wal", "-shm"):
            try:
                os.unlink(self._private_path + suffix)
            except OSError:
                pass
        atexit.unregister(self.close)

    def _connect(self):
        return sqlite3.connect(
            self.internal_path, timeout=BUSY_TIMEOUT, isolation_level=None
        )

    def _prepare(self, path):
        from .utils.internal_db import apply_internal_migrations

        deadline = time.monotonic() + BUSY_TIMEOUT
        while True:
            try:
                with closing(sqlite3.connect(path, timeout=BUSY_TIMEOUT)) as conn:
                    # Readers and writers in different processes would otherwise
                    # block each other. SQLite keeps the existing mode if WAL is
                    # unavailable.
                    conn.execute("PRAGMA journal_mode=WAL").fetchone()
                    apply_internal_migrations(conn)
                return
            except (sqlite3.OperationalError, sqlite3.IntegrityError):
                # Another process may be doing the same thing. SQLite does not
                # wait for its lock when changing the journal mode, or when a
                # migration has already read a version that is now out of date.
                # Migrations that fail are rolled back, so can be repeated.
                if not self._may_be_temporary(path) or time.monotonic() > deadline:
                    raise
                time.sleep(random.uniform(0.01, 0.1))

    @staticmethod
    def _may_be_temporary(path) -> bool:
        # No amount of waiting helps if the file cannot be opened or written
        directory = os.path.dirname(path)
        if os.path.exists(path):
            return os.access(path, os.W_OK)
        return os.path.isdir(directory) and os.access(directory, os.W_OK)

    def is_internal(self, path) -> bool:
        try:
            return os.path.samefile(path, self.internal_path)
        except OSError:
            return False

    @staticmethod
    def catalog_schema(db) -> str:
        """Which database the catalog rows for db belong in"""
        return "main" if db._owns_name else PRIVATE_CATALOG

    def owners(self) -> dict[str, str]:
        with closing(self._connect()) as conn:
            return dict(conn.execute("SELECT name, path FROM database_names"))

    def claim(self, path, suggestion, taken, name=None):
        """
        Find or create the name for the file at path. Returns a tuple of
        (name, status, DatabaseNameNotice or None), where the status is "new" or
        "owned", or "borrowed" if a different file owns the name.

        taken is the names this process is already using. Passing name insists
        on it, which is how configuration and plugins choose a name.
        """
        path = absolute_path(path)
        file_key = _file_key(path)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = self._claim(conn, path, file_key, suggestion, taken, name)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return result

    def _claim(self, conn, path, file_key, suggestion, taken, name):
        rows = conn.execute(
            "SELECT name, path, file_key FROM database_names "
            "ORDER BY preferred DESC, rowid"
        ).fetchall()
        owners = {row[0]: row[1] for row in rows}
        mine = [row[0] for row in rows if row[1] == path]
        if not mine and file_key:
            # The same file, reached using a different path
            mine = [
                row[0]
                for row in rows
                if _file_key(row[1]) == file_key and os.path.samefile(path, row[1])
            ]

        def seen(owned_name):
            conn.execute(
                "UPDATE database_names SET file_key = ?, "
                "last_opened = CURRENT_TIMESTAMP WHERE name = ?",
                (file_key, owned_name),
            )
            return owned_name, "owned", None

        def add(new_name):
            conn.execute(
                "INSERT INTO database_names (name, path, file_key, preferred) "
                "VALUES (?, ?, ?, ?)",
                (new_name, path, file_key, 0 if mine else 1),
            )

        if name is not None:
            if name in mine:
                return seen(name)
            if name in owners:
                return name, "borrowed", None
            add(name)
            return name, "new", None

        for owned_name in mine:
            if owned_name not in taken:
                return seen(owned_name)

        name, i = suggestion, 2
        while name in taken or name in owners:
            name = f"{suggestion}_{i}"
            i += 1
        if mine:
            # Attached twice by this process, so this name is only temporary
            return name, "borrowed", None
        add(name)
        notice = None
        for previous_name, previous_path, _ in rows:
            if previous_name == suggestion:
                notice = DatabaseNameNotice(path, name, previous_name, previous_path)
        return name, "new", notice

    def assign(self, name, path):
        """Give the file at path a name that belonged to a file that is now missing."""
        path = absolute_path(path)
        if not os.path.isfile(path):
            raise ValueError(f"{path} does not exist")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT path FROM database_names WHERE name = ?", (name,)
                ).fetchone()
                if row is None:
                    raise ValueError(f"There is no database called {name}")
                if row[0] != path and os.path.exists(row[0]):
                    raise ValueError(f"{name} belongs to {row[0]}, which still exists")
                # The file keeps any names it had, so nothing else can claim
                # them along with whatever has been saved against them.
                conn.execute(
                    "UPDATE database_names SET preferred = 0 WHERE path = ?", (path,)
                )
                conn.execute(
                    "UPDATE database_names SET path = ?, file_key = ?, preferred = 1 "
                    "WHERE name = ?",
                    (path, _file_key(path), name),
                )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def prepare_connection(self, conn, datasette):
        """
        Limit the catalog tables to databases attached to this process.

        SQLite resolves names to temporary objects first, so these views apply
        to every query for catalog_databases and friends, including those made
        by plugins. The tables for every file that owns a name are available as
        main.catalog_databases.
        """

        def attached_databases(schema):
            return json.dumps(
                [
                    db.name
                    for db in datasette.databases.values()
                    if self.catalog_schema(db) == schema
                ]
            )

        conn.create_function("datasette_attached_databases", 1, attached_databases)
        conn.execute(f"ATTACH DATABASE ? AS {PRIVATE_CATALOG}", [self._private_path])
        for table in CATALOG_TABLES:
            conn.execute(f"""
                CREATE TEMP VIEW IF NOT EXISTS {table} AS
                SELECT * FROM main.{table} WHERE database_name IN (
                    SELECT value FROM json_each(datasette_attached_databases('main'))
                )
                UNION ALL
                SELECT * FROM {PRIVATE_CATALOG}.{table} WHERE database_name IN (
                    SELECT value FROM json_each(
                        datasette_attached_databases('{PRIVATE_CATALOG}')
                    )
                )
                """)


def count_rows(conn) -> dict[str, int]:
    """Row counts up to COUNT_LIMIT, for as many tables as there is time for."""
    counts = {}
    deadline = time.monotonic() + COUNT_BUDGET_MS / 1000
    for name, sql in conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' "
        "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name"
    ).fetchall():
        if (sql or "").upper().startswith("CREATE VIRTUAL"):
            continue
        remaining = int((deadline - time.monotonic()) * 1000)
        if remaining <= 0:
            break
        try:
            with sqlite_timelimit(conn, remaining):
                counts[name] = conn.execute(
                    f"SELECT count(*) FROM (SELECT 1 FROM {escape_sqlite(name)} "
                    f"LIMIT {COUNT_LIMIT + 1})"
                ).fetchone()[0]
        except sqlite3.DatabaseError:
            continue
    return counts


def save_row_counts(conn, name, counts):
    conn.execute("DELETE FROM database_row_counts WHERE database_name = ?", [name])
    conn.executemany(
        "INSERT INTO database_row_counts (database_name, table_name, row_count) "
        "VALUES (?, ?, ?)",
        [(name, table, count) for table, count in counts.items()],
    )


def find_moved_database(conn, name, path) -> DatabaseNameNotice | None:
    """
    Look for a missing file with the same schema as this one and similar row
    counts, using what was recorded when that file was last open.
    """

    def schema(database_name):
        return set(
            map(
                tuple,
                conn.execute(
                    "SELECT table_name, sql FROM main.catalog_tables "
                    "WHERE database_name = :name "
                    "AND table_name NOT LIKE 'sqlite\\_%' ESCAPE '\\' "
                    "UNION ALL SELECT view_name, sql FROM main.catalog_views "
                    "WHERE database_name = :name",
                    {"name": database_name},
                ),
            )
        )

    def row_counts(database_name):
        return dict(
            map(
                tuple,
                conn.execute(
                    "SELECT table_name, row_count FROM database_row_counts "
                    "WHERE database_name = ?",
                    [database_name],
                ),
            )
        )

    current_schema, current_counts = schema(name), row_counts(name)
    # Empty tables would make any two new databases look the same
    if not current_schema or not any(current_counts.values()):
        return None
    file_key = _file_key(path)
    match = None
    for previous_name, previous_path, previous_key in map(
        tuple,
        conn.execute(
            "SELECT name, path, file_key FROM database_names "
            "WHERE name != ? AND path != ? ORDER BY last_opened DESC",
            [name, path],
        ).fetchall(),
    ):
        if os.path.exists(previous_path) or schema(previous_name) != current_schema:
            continue
        # Not enough without a matching schema, since a new file can be given
        # the inode number of one that was deleted
        if file_key and file_key == previous_key:
            return DatabaseNameNotice(path, name, previous_name, previous_path, "file")
        previous_counts = row_counts(previous_name)
        both = current_counts.keys() & previous_counts.keys()
        if (
            match is None
            and both
            and all(
                abs(current_counts[table] - previous_counts[table])
                <= max(
                    1,
                    COUNT_TOLERANCE
                    * max(current_counts[table], previous_counts[table]),
                )
                for table in both
            )
        ):
            match = DatabaseNameNotice(
                path, name, previous_name, previous_path, "contents"
            )
    return match
