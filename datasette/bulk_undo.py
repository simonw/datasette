"""SQLite objects that live for the lifetime of one bulk undo backup."""

import re
import secrets

from .utils import escape_sqlite

AUDIT_LOG_TABLE = "_bulk_update_log"
UNDO_TABLE_PREFIX = "__undo_"


def protect_backup(conn, log_id, table, backup, pk_cols, backup_pk_cols, *, update):
    """Attach tracking to the original table, including for writes outside Datasette."""
    guard = "__undo_" + secrets.token_hex(12)
    source = escape_sqlite(table)
    snapshot = escape_sqlite(backup)
    conn.execute(
        f"UPDATE {AUDIT_LOG_TABLE} SET undo_guard = ? WHERE id = ?", (guard, log_id)
    )
    for operation in ("insert", "update", "delete"):
        conn.execute(
            f"CREATE TRIGGER {guard}_{operation} BEFORE {operation} ON {snapshot} "
            "BEGIN SELECT RAISE(ABORT, 'Undo backups are read-only'); END"
        )

    # SQLite moves an index with its table on rename and removes it on DROP.
    # An empty partial index also keeps VACUUM from renumbering implicit rowids
    # while a backup depends on them. An update with a declared primary key
    # already has its own table-bound triggers below.
    if not update or pk_cols != backup_pk_cols:
        conn.execute(f"CREATE INDEX {guard}_source ON {source} ((1)) WHERE 0")
    if not update:
        return

    # Comparing the key and post-update values alone cannot distinguish a
    # replacement row, even if the two rows happen to be byte-for-byte equal.
    # Watch for keys entering the table, including INSERT OR REPLACE (SQLite
    # does not always fire DELETE triggers for it) and changes of primary key.
    keys = ", ".join(escape_sqlite(key) for key in backup_pk_cols)
    conn.execute(f"CREATE INDEX {guard}_keys ON {snapshot} ({keys})")
    match = " AND ".join(
        f"b.{escape_sqlite(stored)} IS +NEW.{escape_sqlite(pk)} COLLATE BINARY"
        for pk, stored in zip(pk_cols, backup_pk_cols)
    )
    changed = " OR ".join(
        f"+OLD.{escape_sqlite(pk)} COLLATE BINARY IS NOT +NEW.{escape_sqlite(pk)} "
        f"OR typeof(OLD.{escape_sqlite(pk)}) != typeof(NEW.{escape_sqlite(pk)})"
        for pk in pk_cols
    )
    # UPDATE OF also needs SQLite's aliases for an INTEGER PRIMARY KEY.
    watched = ", ".join(
        escape_sqlite(pk) for pk in [*pk_cols, "rowid", "_rowid_", "oid"]
    )
    for suffix, event, predicate in (
        ("new", "INSERT", ""),
        ("move", f"UPDATE OF {watched}", f"({changed}) AND "),
    ):
        conn.execute(
            f"CREATE TRIGGER {guard}_{suffix} AFTER {event} ON {source} "
            f"WHEN {predicate}EXISTS (SELECT 1 FROM {snapshot} b WHERE {match}) "
            f"BEGIN UPDATE {AUDIT_LOG_TABLE} SET identity_state = 'reused' "
            f"WHERE id = {int(log_id)} AND identity_state IS NULL; END"
        )


def _guard_for_log_entry(conn, log_id):
    # Both expiry and the read-only preview can run before the next bulk
    # write migrates an older audit log. This also works with tuple rows.
    cursor = conn.execute(f"SELECT * FROM {AUDIT_LOG_TABLE} WHERE id = ?", (log_id,))
    entry = dict(zip((c[0] for c in cursor.description), cursor.fetchone() or ()))
    return entry.get("undo_guard"), entry.get("identity_state")


def undo_guard_error(conn, log_id, table, backup, *, update, use_rowid):
    """Use the same identity checks for the preview and the actual restore."""
    guard, state = _guard_for_log_entry(conn, log_id)
    if not guard:
        return "This backup predates identity tracking. Restore it manually."
    if state is not None:
        return "A row's key was reused after the bulk update."
    expected = {f"{guard}_{op}": backup for op in ("insert", "update", "delete")}
    if not update or use_rowid:
        expected[f"{guard}_source"] = table
    if update:
        expected[f"{guard}_new"] = expected[f"{guard}_move"] = table
    params = ", ".join("?" for _ in expected)
    actual = dict(
        conn.execute(
            f"SELECT name, tbl_name FROM main.sqlite_master WHERE name IN ({params})",
            list(expected),
        )
    )
    if actual != expected:
        return "The original table or backup was replaced or lost its undo tracking."
    return None


def drop_undo_backup(conn, log_id, backup):
    """Remove tracking on undo or expiry, even if the backup is already gone."""
    guard, _ = _guard_for_log_entry(conn, log_id)
    if guard:
        if not isinstance(guard, str) or not re.fullmatch("__undo_[0-9a-f]{24}", guard):
            return
        for kind, suffix in (
            ("TRIGGER", "new"),
            ("TRIGGER", "move"),
            ("INDEX", "source"),
        ):
            conn.execute(f"DROP {kind} IF EXISTS {guard}_{suffix}")
        # A different table may have taken the backup's name before expiry.
        # Leave it alone unless the original protection is still attached.
        if not conn.execute(
            "SELECT 1 FROM main.sqlite_master WHERE type='trigger' AND tbl_name=? AND name=?",
            (backup, f"{guard}_insert"),
        ).fetchone():
            return
    conn.execute(f"DROP TABLE IF EXISTS {escape_sqlite(backup)}")
