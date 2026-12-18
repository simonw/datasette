from __future__ import annotations

import asyncio
import contextlib
import datetime
import json
import logging
import math
import re
import secrets
import urllib.parse
from dataclasses import dataclass

from datasette.column_types import SQLiteType
from datasette.database import QueryInterrupted
from datasette.events import DeleteRowsEvent, InsertRowsEvent, UpdateRowsEvent
from datasette.resources import DatabaseResource, TableResource
from datasette.utils import (
    CustomJSONEncoder,
    InvalidSql,
    WriteJsonValueError,
    decode_key_path,
    decode_write_json_row,
    error_body,
    escape_sqlite,
    key_value_display,
    path_from_row_pks,
    sqlite3,
    sqlite_timelimit,
    table_column_details,
    untyped_columns,
)
from datasette.utils.asgi import (
    PayloadTooLarge,
    Request,
    Response,
)
from datasette.utils.sqlite import check_structured_write_table
from datasette.write_sql import (
    IgnoreWriteSqlOperation,
    RejectWriteSqlOperation,
    RequireWriteSqlPermissions,
    UnsupportedWriteSqlOperation,
    decision_for_write_sql_operation,
)

from .base import BaseView
from .table import _table_filters, _validate_column_types, row_label_from_table_label

logger = logging.getLogger(__name__)

AUDIT_LOG_TABLE = "_bulk_update_log"
UNDO_TABLE_PREFIX = "__undo_"
UNDO_EXPIRY_SECONDS = 60 * 60  # 1 hour
UNDO_SWEEP_INTERVAL_SECONDS = 5 * 60  # 5 minutes

PREVIEW_DEFAULT_LIMIT = 25
PREVIEW_MAX_LIMIT = 100
HISTORY_DEFAULT_LIMIT = 25
HISTORY_MAX_LIMIT = 100
MAX_SELECTED_PK_PARAMS = 450
DISTINCT_DEFAULT_LIMIT = 50
DISTINCT_MAX_LIMIT = 200
PREVIEW_TIME_LIMIT_MS = 3000

NON_FILTER_QUERY_KEYS = frozenset(
    {
        "_next",
        "_size",
        "_sort",
        "_sort_desc",
        "_col",
        "_nocol",
        "_facet",
        "_facet_array",
        "_facet_date",
        "_facet_size",
        "_nosuggest",
        "_nocount",
        "_nofacet",
        "_labels",
        "_label",
        "_shape",
        "_nl",
        "_pretty",
        "_stream",
        "_dl",
        "_timelimit",
        "_ttl",
        "_extra",
        "_row",
    }
)

_TEMPLATE_TOKEN_RE = re.compile(r"(\{\{|\}\}|\{([^{}]+)\})")


class BulkUpdateError(Exception):
    def __init__(self, message: str, status: int = 400):
        self.message = message
        self.status = status
        super().__init__(message)


def is_internal_bulk_update_table(table_name: str) -> bool:
    return table_name == AUDIT_LOG_TABLE or table_name.startswith(UNDO_TABLE_PREFIX)


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _iso_utc(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_utc(iso_str: str | None) -> datetime.datetime | None:
    if not iso_str:
        return None
    try:
        return datetime.datetime.strptime(iso_str, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.UTC
        )
    except ValueError:
        try:
            dt = datetime.datetime.fromisoformat(iso_str)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=datetime.UTC)
        except ValueError:
            return None


def _seconds_until(
    iso_str: str | None, now: datetime.datetime | None = None
) -> int | None:
    if iso_str is None:
        return None
    dt = _parse_iso_utc(iso_str)
    if dt is None:
        return 0
    now = now or _utcnow()
    return max(0, int((dt - now).total_seconds()))


def _format_duration_seconds(seconds: int | None) -> str:
    if seconds is None:
        return "Never expires"
    if seconds <= 0:
        return "Expired"
    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    mins = (seconds % 3600) // 60
    secs = seconds % 60
    if days > 0:
        if hours > 0:
            return f"{days}d {hours}h {mins}m"
        if mins > 0:
            return f"{days}d {mins}m"
        return f"{days}d"
    if hours > 0:
        return f"{hours}h {mins}m {secs:02d}s"
    if mins > 0:
        return f"{mins}m {secs:02d}s"
    return f"{secs}s"


def _format_undo_entry_dict(
    datasette, db_name: str, table_name: str, row_dict: dict, *, can_view_backup: bool
) -> dict:
    table_url = datasette.urls.table(db_name, table_name)
    undo_table = row_dict["undo_table"]
    backup_url = datasette.urls.table(db_name, undo_table) if can_view_backup else None
    action = row_dict.get("action") or "update"
    expires_at = row_dict["expires_at"]
    return {
        "id": int(row_dict["id"]),
        "action": action,
        "created_at": row_dict["created_at"],
        "expires_at": expires_at,
        "never_expires": expires_at is None,
        "seconds_remaining": _seconds_until(expires_at),
        "actor_id": row_dict["actor_id"],
        "scope_description": row_dict["scope_description"],
        "columns": json.loads(row_dict["columns_json"]),
        "row_count": int(row_dict["row_count"]),
        "sql": row_dict.get("sql"),
        "undo_table": undo_table,
        "undo_table_url": backup_url,
        "expiry_path": f"{backup_url}/-/undo-expiry" if backup_url else None,
        "audit_log_url": f"{datasette.urls.table(db_name, AUDIT_LOG_TABLE)}?table_name={urllib.parse.quote(table_name)}",
        "undo_path": f"{table_url}/-/bulk-update/undo",
        "preview_path": f"{table_url}/-/bulk-update/undo-preview",
    }


def _active_undo_filter(*, has_action=True):
    """The stack contains only operations whose backups still exist.

    Read-only lookups may run before the expiry sweep or audit log migration.
    Check for conflicts and permissions only after identifying the top entry.
    """
    action_filter = "AND action IN ('update', 'delete')" if has_action else ""
    return f"""
        undone_at IS NULL
        AND (expires_at IS NULL OR expires_at > :now)
        AND undo_table IN (
            SELECT name FROM main.sqlite_master
            WHERE type = 'table' AND name GLOB '{UNDO_TABLE_PREFIX}*'
        )
        {action_filter}
    """


async def latest_undoable_for_table(
    datasette,
    db,
    table_name: str,
    actor=None,
    now_iso: str | None = None,
    *,
    permissions=None,
) -> dict | None:
    """Look up the latest retained bulk operation if the actor may undo it."""
    if not db.is_mutable or is_internal_bulk_update_table(table_name):
        return None
    if not await db.table_exists(AUDIT_LOG_TABLE):
        return None

    now_iso = now_iso or _iso_utc(_utcnow())
    log_cols = set(await db.table_columns(AUDIT_LOG_TABLE))
    has_action = "action" in log_cols
    action_select = "action" if has_action else "'update' AS action"

    log_sql = escape_sqlite(AUDIT_LOG_TABLE)
    res = await db.execute(
        f"""
        SELECT id, {action_select}, created_at, expires_at, actor_id,
               scope_description, columns_json, row_count, sql, undo_table
        FROM {log_sql}
        WHERE table_name = :table_name
          AND {_active_undo_filter(has_action=has_action)}
        ORDER BY id DESC
        LIMIT 1
        """,
        {"table_name": table_name, "now": now_iso},
    )
    row = res.first()
    if row is None:
        return None

    action = row["action"] or "update"
    required_perm = "delete-row" if action == "delete" else "update-row"
    if permissions is not None:
        if not permissions.get(required_perm):
            return None
    elif not await datasette.allowed(
        action=required_perm,
        resource=TableResource(database=db.name, table=table_name),
        actor=actor,
    ):
        return None

    can_view_backup = await datasette.allowed_check(
        action="view-table",
        resource=TableResource(database=db.name, table=row["undo_table"]),
        actor=actor,
    )
    return _format_undo_entry_dict(
        datasette, db.name, table_name, dict(row), can_view_backup=bool(can_view_backup)
    )


async def undo_backup_info_for_table(
    datasette, db, table_name: str, actor=None
) -> dict | None:
    """Return expiry metadata for an active ``__undo_*`` backup table when
    viewing it on its own table page, or None for ordinary tables."""
    if not db.is_mutable or not table_name.startswith(UNDO_TABLE_PREFIX):
        return None
    if not await db.table_exists(AUDIT_LOG_TABLE):
        return None

    log_cols = set(await db.table_columns(AUDIT_LOG_TABLE))
    action_select = "action" if "action" in log_cols else "'update' AS action"
    log_sql = escape_sqlite(AUDIT_LOG_TABLE)
    res = await db.execute(
        f"""
        SELECT id, {action_select}, table_name, created_at, expires_at,
               row_count, undo_table, undone_at
        FROM {log_sql}
        WHERE undo_table = :undo_table
        ORDER BY id DESC
        LIMIT 1
        """,
        {"undo_table": table_name},
    )
    row = res.first()
    if row is None:
        return None

    source_table = row["table_name"]
    action = row["action"] or "update"
    expires_at = row["expires_at"]
    never_expires = expires_at is None
    seconds_remaining = _seconds_until(expires_at)
    expired = not never_expires and (
        seconds_remaining is not None and seconds_remaining <= 0
    )

    required_perm = "delete-row" if action == "delete" else "update-row"
    can_manage = await datasette.allowed_check(
        action=required_perm,
        resource=TableResource(database=db.name, table=source_table),
        actor=actor,
    )
    return {
        "log_id": int(row["id"]),
        "action": action,
        "source_table": source_table,
        "source_table_url": str(datasette.urls.table(db.name, source_table)),
        "created_at": row["created_at"],
        "expires_at": expires_at,
        "never_expires": never_expires,
        "seconds_remaining": seconds_remaining,
        "remaining_text": _format_duration_seconds(seconds_remaining),
        "expired": expired,
        "can_manage": bool(can_manage),
        "expiry_path": f"{datasette.urls.table(db.name, table_name)}/-/undo-expiry",
    }


def _audit_log_exists(conn) -> bool:
    row = conn.execute(
        "SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND name = ?",
        (AUDIT_LOG_TABLE,),
    ).fetchone()
    return row is not None


def _ensure_audit_log_table(conn) -> None:
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS {escape_sqlite(AUDIT_LOG_TABLE)} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL DEFAULT 'update',
            created_at TEXT NOT NULL,
            expires_at TEXT,
            actor_id TEXT,
            actor_json TEXT,
            table_name TEXT NOT NULL,
            scope_mode TEXT NOT NULL,
            scope_description TEXT,
            operations_json TEXT NOT NULL,
            sql TEXT NOT NULL,
            sql_params_json TEXT NOT NULL,
            columns_json TEXT NOT NULL,
            pk_columns_json TEXT NOT NULL,
            backup_pk_columns_json TEXT NOT NULL,
            after_columns_json TEXT,
            row_count INTEGER NOT NULL,
            undo_table TEXT,
            undone_at TEXT,
            undone_by TEXT
        )
        """)
    existing_cols = {
        row[1]
        for row in conn.execute(
            f"PRAGMA table_info({escape_sqlite(AUDIT_LOG_TABLE)})"
        ).fetchall()
    }
    if "after_columns_json" not in existing_cols:
        conn.execute(
            f"ALTER TABLE {escape_sqlite(AUDIT_LOG_TABLE)} ADD COLUMN after_columns_json TEXT"
        )
    if "action" not in existing_cols:
        conn.execute(
            f"ALTER TABLE {escape_sqlite(AUDIT_LOG_TABLE)} "
            "ADD COLUMN action TEXT NOT NULL DEFAULT 'update'"
        )


def _remove_legacy_undo_guards(conn):
    # An earlier development build left triggers on source tables that read
    # from the backups. Dropping a backup first would break ordinary inserts.
    if "undo_guard" not in table_column_details(conn, AUDIT_LOG_TABLE).names:
        return
    guards = conn.execute(
        "SELECT undo_guard FROM _bulk_update_log WHERE undo_guard IS NOT NULL"
    ).fetchall()
    for (guard,) in guards:
        if isinstance(guard, str) and re.fullmatch("__undo_[0-9a-f]{24}", guard):
            conn.execute(f"DROP TRIGGER IF EXISTS main.{guard}_new")
            conn.execute(f"DROP TRIGGER IF EXISTS main.{guard}_move")
            conn.execute(f"DROP INDEX IF EXISTS main.{guard}_source")
    if guards:
        conn.execute(
            "UPDATE _bulk_update_log SET undo_guard = NULL WHERE undo_guard IS NOT NULL"
        )


def cleanup_expired_undo_tables(
    conn, now_iso: str | None = None
) -> list[tuple[int, str]]:
    """Drop any expired ``__undo_*`` backup tables and clear ``undo_table`` in
    ``_bulk_update_log`` while keeping the audit log rows permanently."""
    if not _audit_log_exists(conn):
        return []
    _remove_legacy_undo_guards(conn)
    now_iso = now_iso or _iso_utc(_utcnow())
    log_sql = escape_sqlite(AUDIT_LOG_TABLE)
    expired_rows = conn.execute(
        f"SELECT id, undo_table, columns_json, backup_pk_columns_json FROM {log_sql} "
        f"WHERE undo_table IS NOT NULL AND expires_at IS NOT NULL AND expires_at <= :now",
        {"now": now_iso},
    ).fetchall()
    swept: list[tuple[int, str]] = []
    for log_id, undo_table, columns, keys in expired_rows:
        if isinstance(undo_table, str) and undo_table.startswith(UNDO_TABLE_PREFIX):
            # Skip a table with a different layout that now uses the backup name.
            required = set(json.loads(columns) + json.loads(keys))
            if required.issubset(table_column_details(conn, undo_table).names):
                conn.execute(f"DROP TABLE IF EXISTS {escape_sqlite(undo_table)}")
        conn.execute(
            f"UPDATE {log_sql} SET undo_table = NULL WHERE id = :id",
            {"id": log_id},
        )
        swept.append((int(log_id), str(undo_table)))
    return swept


def _safe_undo_table_suffix(table_name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", table_name).strip("-")
    if not cleaned:
        cleaned = "table"
    return cleaned[:48].rstrip("-") or "table"


def _choose_undo_table_name(conn, log_id: int, table_name: str) -> str:
    suffix = _safe_undo_table_suffix(table_name)
    base = f"{UNDO_TABLE_PREFIX}{log_id}_{suffix}"
    candidate = base
    exists = conn.execute(
        "SELECT 1 FROM main.sqlite_master WHERE name = ? COLLATE NOCASE",
        (candidate,),
    ).fetchone()
    if exists is None:
        return candidate
    while True:
        candidate = f"{base}_{secrets.token_hex(3)}"
        exists = conn.execute(
            "SELECT 1 FROM main.sqlite_master WHERE name = ? COLLATE NOCASE",
            (candidate,),
        ).fetchone()
        if exists is None:
            return candidate


def _backup_pk_columns(
    pk_cols: list[str], use_rowid: bool, target_cols: list[str]
) -> list[str]:
    if not use_rowid:
        return list(pk_cols)
    taken = {col.lower() for col in target_cols}
    alias = "__undo_rowid"
    idx = 2
    while alias in taken:
        alias = f"__undo_rowid_{idx}"
        idx += 1
    return [alias]


def _ensure_undo_sweeper(datasette) -> None:
    """Start a lightweight supervised background task that periodically sweeps
    expired ``__undo_*`` tables across mutable databases, stopping cleanly once
    no active backup tables remain."""
    if getattr(datasette, "_bulk_update_sweeper_active", False):
        return
    datasette._bulk_update_sweeper_active = True

    async def sweep_loop(ds):
        try:
            while True:
                await asyncio.sleep(UNDO_SWEEP_INTERVAL_SECONDS)
                any_active = False
                any_dropped = False
                now_iso = _iso_utc(_utcnow())
                for db in list(ds.databases.values()):
                    if not db.is_mutable:
                        continue
                    try:
                        has_log = (
                            await db.execute(
                                "SELECT 1 FROM main.sqlite_master "
                                "WHERE type = 'table' AND name = ?",
                                [AUDIT_LOG_TABLE],
                            )
                        ).first()
                        if not has_log:
                            continue

                        def _sweep(conn, now_iso=now_iso):
                            swept = cleanup_expired_undo_tables(conn, now_iso)
                            remaining = conn.execute(
                                f"SELECT count(*) FROM {escape_sqlite(AUDIT_LOG_TABLE)} "
                                "WHERE undo_table IS NOT NULL"
                            ).fetchone()[0]
                            return swept, int(remaining or 0)

                        swept, remaining = await db.execute_write_fn(_sweep)
                        if swept:
                            any_dropped = True
                        if remaining > 0:
                            any_active = True
                    except Exception:
                        logger.exception(
                            "Could not clean up bulk backups in %s", db.name
                        )
                        any_active = True
                if any_dropped:
                    try:
                        await ds.refresh_schemas()
                    except Exception:
                        logger.exception(
                            "Could not refresh schemas after bulk backup cleanup"
                        )
                if not any_active:
                    break
        finally:
            ds._bulk_update_sweeper_active = False

    datasette.add_background_task(sweep_loop, name="bulk-update-undo-expiry")


def _param_name(index: int) -> str:
    return f"_bu_{index}"


def _coerce_value_for_column(value, col_detail):
    """Coerce clean numeric strings for INTEGER/REAL columns so dry-run IS NOT
    comparisons match SQLite's storage affinity."""
    if value is None or isinstance(value, (bool, int, float, bytes)):
        return value
    if not isinstance(value, str):
        return value
    sqlite_type = SQLiteType.from_declared_type(col_detail.type)
    stripped = value.strip()
    if not stripped:
        return value
    if sqlite_type == SQLiteType.INTEGER:
        try:
            if re.fullmatch(r"[+-]?\d+", stripped):
                return int(stripped)
        except ValueError:
            pass
    elif sqlite_type == SQLiteType.REAL:
        try:
            num = float(stripped)
            if math.isfinite(num):
                return num
        except ValueError:
            pass
    return value


def _parse_number(raw, label: str):
    if isinstance(raw, bool):
        raise BulkUpdateError(f"{label} must be a number")
    if isinstance(raw, (int, float)):
        num = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            num = (
                int(raw.strip())
                if re.fullmatch(r"[+-]?\d+", raw.strip())
                else float(raw.strip())
            )
        except ValueError:
            raise BulkUpdateError(f"{label} must be a valid number")
    else:
        raise BulkUpdateError(f"{label} must be a number")
    if isinstance(num, float) and not math.isfinite(num):
        raise BulkUpdateError(f"{label} must be a finite number")
    return num


def _compile_template(
    template: str, all_columns: set[str], params: dict, next_idx: list[int]
) -> str:
    if not isinstance(template, str):
        raise BulkUpdateError("Template must be a string")
    if template == "":
        p = _param_name(next_idx[0])
        next_idx[0] += 1
        params[p] = ""
        return f":{p}"

    parts = []
    pos = 0
    for match in _TEMPLATE_TOKEN_RE.finditer(template):
        if match.start() > pos:
            literal = template[pos : match.start()]
            p = _param_name(next_idx[0])
            next_idx[0] += 1
            params[p] = literal
            parts.append(f":{p}")
        token = match.group(1)
        if token == "{{":
            p = _param_name(next_idx[0])
            next_idx[0] += 1
            params[p] = "{"
            parts.append(f":{p}")
        elif token == "}}":
            p = _param_name(next_idx[0])
            next_idx[0] += 1
            params[p] = "}"
            parts.append(f":{p}")
        else:
            ref_col = match.group(2).strip()
            if ref_col not in all_columns:
                raise BulkUpdateError(f"Template references unknown column: {ref_col}")
            parts.append(f"coalesce(CAST({escape_sqlite(ref_col)} AS TEXT), '')")
        pos = match.end()

    if pos < len(template):
        literal = template[pos:]
        p = _param_name(next_idx[0])
        next_idx[0] += 1
        params[p] = literal
        parts.append(f":{p}")

    stripped_literals = _TEMPLATE_TOKEN_RE.sub("", template)
    if "{" in stripped_literals or "}" in stripped_literals:
        raise BulkUpdateError(
            "Template has an unclosed brace; use {{ or }} for literal braces"
        )

    return " || ".join(parts) if parts else "''"


@dataclass
class _PythonConverterBinding:
    fn_name: str
    column: str
    converter_name: str
    converter_label: str
    options: dict
    on_error: str
    raw_fn: object
    handle_null: bool
    comment: str


@contextlib.contextmanager
def _with_python_converters(
    conn,
    bindings: list[_PythonConverterBinding],
    *,
    dry_run: bool,
):
    """Temporarily register Python converter SQLite UDFs on ``conn`` and
    return per-binding error tracking dicts, always unregistering on exit."""
    error_trackers: dict[str, dict] = {}
    registered_names: list[str] = []
    fatal_error: list[str | None] = [None]

    def _make_udf(binding: _PythonConverterBinding, tracker: dict):
        raw_fn = binding.raw_fn
        handle_null = binding.handle_null
        on_error = binding.on_error

        def _udf(value):
            if value is None and not handle_null:
                return None
            try:
                return raw_fn(value)
            except Exception as e:  # noqa: BLE001
                if dry_run:
                    tracker["count"] += 1
                    if len(tracker["samples"]) < 5:
                        tracker["samples"].append({"value": value, "error": str(e)})
                elif on_error == "fail":
                    msg = (
                        f"{binding.column} ({binding.converter_label}): "
                        f"could not convert {value!r}: {e}"
                    )
                    if fatal_error[0] is None:
                        fatal_error[0] = msg
                    return value
                if on_error == "null":
                    return None
                return value

        return _udf

    try:
        for binding in bindings:
            tracker = {
                "column": binding.column,
                "converter": binding.converter_name,
                "label": binding.converter_label,
                "on_error": binding.on_error,
                "count": 0,
                "samples": [],
            }
            error_trackers[binding.fn_name] = tracker
            udf_fn = _make_udf(binding, tracker)
            conn.create_function(binding.fn_name, 1, udf_fn)
            registered_names.append(binding.fn_name)
        yield error_trackers
        if not dry_run and fatal_error[0] is not None:
            raise BulkUpdateError(fatal_error[0], status=400)
    finally:
        for name in registered_names:
            conn.create_function(name, 1, None)


@dataclass
class _CompiledOp:
    column: str
    op: str
    expr_sql: str
    uses_custom_sql: bool = False
    python_binding: _PythonConverterBinding | None = None


def _compile_operations(
    raw_ops,
    column_details_map: dict,
    all_columns: set[str],
    pk_set: set[str],
    converters: dict | None = None,
) -> tuple[list[_CompiledOp], dict]:
    if not isinstance(raw_ops, list) or not raw_ops:
        raise BulkUpdateError("At least one update operation is required")
    if len(raw_ops) > 50:
        raise BulkUpdateError("Too many operations in a single bulk update")

    converters = converters or {}
    compiled: list[_CompiledOp] = []
    seen_columns: set[str] = set()
    params: dict = {}
    next_idx = [0]
    next_conv_idx = [0]

    def alloc_param(val):
        p = _param_name(next_idx[0])
        next_idx[0] += 1
        params[p] = val
        return f":{p}"

    def compile_converter(
        column: str, col_sql: str, conv_name: str, raw_options, on_error: str
    ):
        converter = converters.get(conv_name)
        if converter is None:
            raise BulkUpdateError(f"Unknown converter: {conv_name!r}")
        if on_error not in {"keep", "null", "fail"}:
            raise BulkUpdateError(f"Invalid on_error policy: {on_error!r}")
        try:
            validated_opts = converter.validate_options(raw_options)
        except ValueError as e:
            raise BulkUpdateError(str(e))
        sql_expr = converter.sql_expression(col_sql, validated_opts, alloc_param)
        if sql_expr is not None:
            return sql_expr, None
        c_idx = next_conv_idx[0]
        next_conv_idx[0] += 1
        fn_name = f"_bu_conv_{c_idx}"
        try:
            raw_fn = converter.make_converter(validated_opts)
        except Exception as e:  # noqa: BLE001
            raise BulkUpdateError(f"Invalid converter configuration: {e}")
        opts_summary = ", ".join(
            f"{k}={json.dumps(v)}" for k, v in validated_opts.items()
        )
        comment_args = (
            f"{opts_summary}, on_error={json.dumps(on_error)}"
            if opts_summary
            else f"on_error={json.dumps(on_error)}"
        )
        binding = _PythonConverterBinding(
            fn_name=fn_name,
            column=column,
            converter_name=converter.name,
            converter_label=converter.label,
            options=validated_opts,
            on_error=on_error,
            raw_fn=raw_fn,
            handle_null=bool(converter.handle_null),
            comment=f"-- Python converter: {fn_name} = {converter.name}({comment_args})",
        )
        return f"{fn_name}({col_sql})", binding

    for item in raw_ops:
        if not isinstance(item, dict):
            raise BulkUpdateError("Each operation must be an object")
        column = item.get("column")
        if not isinstance(column, str) or column not in column_details_map:
            raise BulkUpdateError(f"Unknown column: {column!r}")
        col_detail = column_details_map[column]
        if col_detail.hidden or col_detail.generated:
            raise BulkUpdateError(
                f"Column {column!r} is generated or hidden and cannot be updated"
            )
        if column in pk_set:
            raise BulkUpdateError(
                f"Primary key column {column!r} cannot be bulk-updated"
            )
        if column in seen_columns:
            raise BulkUpdateError(
                f"Column {column!r} appears more than once in operations"
            )
        seen_columns.add(column)

        op = item.get("op")
        if not isinstance(op, str):
            raise BulkUpdateError(f"Missing operation type for column {column!r}")
        col_sql = escape_sqlite(column)
        uses_custom_sql = False
        python_binding = None

        if op == "set":
            if "value" not in item:
                raise BulkUpdateError(f"Missing value for column {column!r}")
            try:
                decoded = decode_write_json_row({column: item["value"]})[column]
            except WriteJsonValueError as e:
                raise BulkUpdateError(str(e))
            val = _coerce_value_for_column(decoded, col_detail)
            expr_sql = "NULL" if val is None else alloc_param(val)

        elif op == "set_null":
            expr_sql = "NULL"

        elif op == "fill_empty":
            if "value" not in item:
                raise BulkUpdateError(f"Missing value for fill_empty on {column!r}")
            try:
                decoded = decode_write_json_row({column: item["value"]})[column]
            except WriteJsonValueError as e:
                raise BulkUpdateError(str(e))
            val = _coerce_value_for_column(decoded, col_detail)
            val_sql = "NULL" if val is None else alloc_param(val)
            expr_sql = (
                f"CASE WHEN {col_sql} IS NULL OR {col_sql} = '' "
                f"THEN {val_sql} ELSE {col_sql} END"
            )

        elif op == "find_replace":
            find_text = item.get("find")
            if not isinstance(find_text, str) or find_text == "":
                raise BulkUpdateError(
                    f"Find text cannot be empty for column {column!r}"
                )
            replace_text = item.get("replace", "")
            if not isinstance(replace_text, str):
                raise BulkUpdateError(
                    f"Replace text must be a string for column {column!r}"
                )
            p_find = alloc_param(find_text)
            p_repl = alloc_param(replace_text)
            expr_sql = (
                f"CASE WHEN {col_sql} IS NULL THEN NULL "
                f"ELSE replace({col_sql}, {p_find}, {p_repl}) END"
            )

        elif op == "convert":
            conv_name = item.get("converter")
            if not isinstance(conv_name, str) or not conv_name:
                raise BulkUpdateError(f"Missing converter name for column {column!r}")
            on_error = item.get("on_error", "keep")
            expr_sql, python_binding = compile_converter(
                column, col_sql, conv_name, item.get("options"), on_error
            )

        elif op == "trim":
            expr_sql, python_binding = compile_converter(
                column, col_sql, "trim", {"side": item.get("side", "both")}, "keep"
            )

        elif op == "lower":
            expr_sql, python_binding = compile_converter(
                column, col_sql, "lower", {}, "keep"
            )

        elif op == "upper":
            expr_sql, python_binding = compile_converter(
                column, col_sql, "upper", {}, "keep"
            )

        elif op == "prefix":
            prefix = item.get("value")
            if not isinstance(prefix, str):
                raise BulkUpdateError(f"Prefix must be a string for column {column!r}")
            apply_to_null = bool(item.get("apply_to_null"))
            p_val = alloc_param(prefix)
            if apply_to_null:
                expr_sql = f"{p_val} || coalesce({col_sql}, '')"
            else:
                expr_sql = (
                    f"CASE WHEN {col_sql} IS NULL THEN NULL "
                    f"ELSE {p_val} || {col_sql} END"
                )

        elif op == "suffix":
            suffix = item.get("value")
            if not isinstance(suffix, str):
                raise BulkUpdateError(f"Suffix must be a string for column {column!r}")
            apply_to_null = bool(item.get("apply_to_null"))
            p_val = alloc_param(suffix)
            if apply_to_null:
                expr_sql = f"coalesce({col_sql}, '') || {p_val}"
            else:
                expr_sql = (
                    f"CASE WHEN {col_sql} IS NULL THEN NULL "
                    f"ELSE {col_sql} || {p_val} END"
                )

        elif op == "math":
            operator = item.get("operator")
            if operator not in {
                "add",
                "subtract",
                "multiply",
                "divide",
                "percent",
                "round",
            }:
                raise BulkUpdateError(f"Invalid math operator: {operator!r}")
            round_digits = item.get("round")
            if round_digits is not None and round_digits != "":
                digits = _parse_number(round_digits, "Rounding digits")
                if not isinstance(digits, int) or digits < 0 or digits > 10:
                    raise BulkUpdateError(
                        "Rounding digits must be an integer between 0 and 10"
                    )
            else:
                digits = None

            if operator == "round":
                r_digits = 0 if digits is None else digits
                p_digits = alloc_param(r_digits)
                inner = f"round({col_sql}, {p_digits})"
            else:
                num = _parse_number(item.get("value"), f"Math value for {column!r}")
                if operator == "divide" and num == 0:
                    raise BulkUpdateError("Cannot divide by zero")
                p_num = alloc_param(num)
                if operator == "add":
                    inner = f"({col_sql} + {p_num})"
                elif operator == "subtract":
                    inner = f"({col_sql} - {p_num})"
                elif operator == "multiply":
                    inner = f"({col_sql} * {p_num})"
                elif operator == "divide":
                    inner = f"(CAST({col_sql} AS REAL) / {p_num})"
                elif operator == "percent":
                    inner = f"({col_sql} * (1.0 + ({p_num} / 100.0)))"
                if digits is not None:
                    p_digits = alloc_param(digits)
                    inner = f"round({inner}, {p_digits})"
            expr_sql = f"CASE WHEN {col_sql} IS NULL THEN NULL ELSE {inner} END"

        elif op == "copy_column":
            src = item.get("source_column")
            if not isinstance(src, str) or src not in all_columns:
                raise BulkUpdateError(f"Unknown source column: {src!r}")
            expr_sql = escape_sqlite(src)

        elif op == "template":
            expr_sql = _compile_template(
                item.get("template", ""), all_columns, params, next_idx
            )

        elif op == "map_values":
            entries = item.get("entries")
            if not isinstance(entries, list):
                raise BulkUpdateError(
                    f"map_values entries must be a list for column {column!r}"
                )
            when_clauses = []
            for entry in entries:
                if not isinstance(entry, dict):
                    raise BulkUpdateError("Each map_values entry must be an object")
                from_is_null = bool(entry.get("from_is_null")) or (
                    "from" in entry and entry["from"] is None
                )
                to_is_null = bool(entry.get("to_is_null")) or (
                    "to" in entry and entry["to"] is None
                )
                if to_is_null:
                    to_sql = "NULL"
                else:
                    to_val = _coerce_value_for_column(entry.get("to"), col_detail)
                    to_sql = "NULL" if to_val is None else alloc_param(to_val)
                if from_is_null:
                    when_clauses.append(f"WHEN {col_sql} IS NULL THEN {to_sql}")
                else:
                    from_val = _coerce_value_for_column(entry.get("from"), col_detail)
                    p_from = alloc_param(from_val)
                    when_clauses.append(f"WHEN {col_sql} = {p_from} THEN {to_sql}")

            else_mode = item.get("else_mode", "keep")
            if else_mode == "keep":
                else_sql = col_sql
            elif else_mode == "null":
                else_sql = "NULL"
            elif else_mode == "value":
                else_val = _coerce_value_for_column(item.get("else_value"), col_detail)
                else_sql = "NULL" if else_val is None else alloc_param(else_val)
            else:
                raise BulkUpdateError(f"Invalid else_mode: {else_mode!r}")

            if when_clauses:
                expr_sql = "CASE " + " ".join(when_clauses) + f" ELSE {else_sql} END"
            else:
                expr_sql = else_sql

        elif op == "sql":
            expression = item.get("expression")
            if not isinstance(expression, str) or not expression.strip():
                raise BulkUpdateError(
                    f"SQL expression cannot be empty for column {column!r}"
                )
            if ";" in expression:
                raise BulkUpdateError("SQL expression cannot contain semicolons")
            expr_sql = f"({expression.strip()})"
            uses_custom_sql = True

        else:
            raise BulkUpdateError(f"Unsupported operation: {op!r}")

        compiled.append(
            _CompiledOp(
                column=column,
                op=op,
                expr_sql=expr_sql,
                uses_custom_sql=uses_custom_sql,
                python_binding=python_binding,
            )
        )

    return compiled, params


async def _validate_custom_sql(
    datasette, db, table_name: str, update_sql: str, params: dict, actor
):
    if not await datasette.allowed(
        action="execute-write-sql",
        resource=DatabaseResource(database=db.name),
        actor=actor,
    ):
        raise BulkUpdateError(
            "Permission denied: custom SQL expressions require execute-write-sql permission",
            status=403,
        )
    try:
        analysis = await db.analyze_sql(update_sql, params)
    except sqlite3.DatabaseError as e:
        raise BulkUpdateError(f"Invalid SQL expression: {e}", status=400)

    for operation in analysis.operations:
        decision = decision_for_write_sql_operation(operation)
        if isinstance(decision, IgnoreWriteSqlOperation):
            continue
        if isinstance(
            decision, (RejectWriteSqlOperation, UnsupportedWriteSqlOperation)
        ):
            raise BulkUpdateError(decision.message, status=400)
        if isinstance(decision, RequireWriteSqlPermissions):
            if operation.operation in {"insert", "update", "delete"}:
                if (
                    operation.operation != "update"
                    or operation.database != db.name
                    or operation.table != table_name
                ):
                    raise BulkUpdateError(
                        "Custom SQL expression may only update the target table",
                        status=400,
                    )
                continue
            if operation.operation == "read" and operation.target_type == "table":
                for req in decision.permissions:
                    if not await datasette.allowed(
                        action=req.action,
                        resource=req.resource,
                        actor=actor,
                    ):
                        raise BulkUpdateError(
                            f"Permission denied: cannot read table {operation.table}",
                            status=403,
                        )
                continue
            raise BulkUpdateError(
                f"Operation {operation.operation} is not permitted in a bulk update expression",
                status=400,
            )


async def _build_scope_where(
    datasette, request, db, table_name: str, scope: dict, pk_cols: list[str]
):
    """Build (where_sql, params, is_unfiltered, scope_mode, scope_description)."""
    if not isinstance(scope, dict):
        raise BulkUpdateError("scope must be an object")
    mode = scope.get("mode", "filter")
    if mode not in {"filter", "pks", "all"}:
        raise BulkUpdateError(f"Invalid scope mode: {mode!r}")

    if mode == "all":
        return "", {}, True, "all", "all rows in table"

    if mode == "pks":
        raw_pks = scope.get("pks")
        if not isinstance(raw_pks, list) or not raw_pks:
            raise BulkUpdateError("Select at least one row to update")
        if len(raw_pks) * len(pk_cols) > MAX_SELECTED_PK_PARAMS:
            raise BulkUpdateError(
                f"Too many individually selected rows (maximum {MAX_SELECTED_PK_PARAMS // max(1, len(pk_cols))} per batch); use filters to update larger sets"
            )
        decoded_rows = []
        for item in raw_pks:
            if not isinstance(item, str):
                raise BulkUpdateError("Each selected row identifier must be a string")
            try:
                pk_vals = decode_key_path(item)
            except ValueError:
                raise BulkUpdateError(f"Invalid row identifier: {item!r}")
            if len(pk_vals) != len(pk_cols):
                raise BulkUpdateError("Row identifier does not match table primary key")
            decoded_rows.append(pk_vals)

        params = {}
        if len(pk_cols) == 1:
            pk_sql = escape_sqlite(pk_cols[0])
            placeholders = []
            has_null = False
            for i, pk_vals in enumerate(decoded_rows):
                if pk_vals[0] is None:
                    has_null = True
                else:
                    p = f"_bu_pk_{i}"
                    params[p] = pk_vals[0]
                    placeholders.append(f":{p}")
            clauses = []
            if placeholders:
                clauses.append(f"{pk_sql} IN ({', '.join(placeholders)})")
            if has_null:
                clauses.append(f"{pk_sql} IS NULL")
            where_sql = " OR ".join(clauses) if len(clauses) > 1 else clauses[0]
        else:
            row_clauses = []
            for i, pk_vals in enumerate(decoded_rows):
                parts = []
                for j, (pk_col, val) in enumerate(zip(pk_cols, pk_vals)):
                    pk_sql = escape_sqlite(pk_col)
                    if val is None:
                        parts.append(f"{pk_sql} IS NULL")
                    else:
                        p = f"_bu_pk_{i}_{j}"
                        params[p] = val
                        parts.append(f"{pk_sql} = :{p}")
                row_clauses.append("(" + " AND ".join(parts) + ")")
            where_sql = " OR ".join(row_clauses)

        n = len(decoded_rows)
        return (
            where_sql,
            params,
            False,
            "pks",
            f"{n:,} selected row{'' if n == 1 else 's'}",
        )

    # mode == "filter"
    raw_qs = scope.get("query_string") or ""
    if not isinstance(raw_qs, str):
        raise BulkUpdateError("scope.query_string must be a string")
    raw_qs = raw_qs.lstrip("?")
    pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(raw_qs, keep_blank_values=True)
        if k not in NON_FILTER_QUERY_KEYS
    ]
    if not pairs:
        return "", {}, True, "all", "all rows in table"

    filter_request = Request(
        {
            **request.scope,
            "query_string": urllib.parse.urlencode(pairs).encode("latin-1"),
        },
        request.receive,
    )
    (
        filters,
        where_clauses,
        filter_params,
        extra_human_descriptions,
        extra_context,
    ) = await _table_filters(datasette, filter_request, db.name, table_name)

    if not where_clauses:
        return "", {}, True, "all", "all rows in table"

    where_sql = " AND ".join(f"({clause})" for clause in where_clauses)
    description = filters.human_description_en(
        extra=extra_human_descriptions
        + [ew["text"] for ew in extra_context.get("extra_wheres_for_ui", [])]
    )
    return (
        where_sql,
        dict(filter_params),
        False,
        "filter",
        description or "filtered rows",
    )


def _format_update_sql(
    table_name: str,
    compiled_ops: list[_CompiledOp],
    where_sql: str,
    *,
    include_comments: bool = False,
) -> str:
    set_lines = [f"  {escape_sqlite(op.column)} = {op.expr_sql}" for op in compiled_ops]
    sql = f"UPDATE OR ABORT {escape_sqlite(table_name)}\nSET\n" + ",\n".join(set_lines)
    if where_sql:
        sql += f"\nWHERE {where_sql}"
    if include_comments:
        comments = [
            op.python_binding.comment
            for op in compiled_ops
            if op.python_binding is not None
        ]
        if comments:
            sql = "\n".join(comments) + "\n" + sql
    return sql


async def _resolve_and_authorize(
    datasette,
    request,
    *,
    require_view: bool,
    required_action: str = "update-row",
    any_of_actions: tuple[str, ...] | None = None,
):
    from datasette.app import DatabaseNotFound, TableNotFound

    try:
        resolved = await datasette.resolve_table(request)
    except DatabaseNotFound as e:
        return None, Response.error([f"Database not found: {e.database_name}"], 404)
    except TableNotFound as e:
        return None, Response.error([f"Table not found: {e.table}"], 404)

    db = resolved.db
    table_name = resolved.table
    resource = TableResource(database=db.name, table=table_name)

    if any_of_actions:
        allowed_map = await datasette.allowed_many(
            actions=list(any_of_actions), resource=resource, actor=request.actor
        )
        if not any(allowed_map.values()):
            return None, Response.error(["Permission denied"], 403)
    elif required_action and not await datasette.allowed(
        action=required_action, resource=resource, actor=request.actor
    ):
        return None, Response.error(["Permission denied"], 403)

    if require_view and not await datasette.allowed(
        action="view-table", resource=resource, actor=request.actor
    ):
        return None, Response.error(["Permission denied"], 403)

    if not db.is_mutable:
        return None, Response.error(["Database is immutable"], 403)

    if resolved.is_view:
        return None, Response.error(["Cannot bulk modify a view"], 400)

    if is_internal_bulk_update_table(table_name):
        return None, Response.error(
            ["Cannot bulk modify internal audit or undo tables"], 400
        )

    return resolved, None


async def _read_json_dict(request):
    try:
        data = await request.json()
    except json.JSONDecodeError as e:
        raise BulkUpdateError(f"Invalid JSON: {e}", status=400)
    except PayloadTooLarge as e:
        raise BulkUpdateError(str(e), status=413)
    if not isinstance(data, dict):
        raise BulkUpdateError("JSON body must be an object", status=400)
    for flag in ("confirm_all_rows", "dry_run", "changed_only", "flash"):
        if flag in data and not isinstance(data[flag], bool):
            raise BulkUpdateError(f"{flag} must be a JSON boolean")
    return data


def _json_response(payload: dict, status: int = 200) -> Response:
    return Response.json(
        payload,
        status=status,
        default=CustomJSONEncoder().default,
        headers={"Cache-Control": "no-store"},
    )


def _actor_id_from_actor(actor) -> str | None:
    if isinstance(actor, dict) and actor.get("id") is not None:
        return str(actor["id"])
    return None


def _after_columns(pk_cols, target_cols):
    """Names for the post-update values, distinct from every original column."""
    taken = {name.lower() for name in (*pk_cols, *target_cols)}
    names = []
    for i in range(len(target_cols)):
        name = f"__after_{i}"
        while name in taken:
            name += "_"
        names.append(name)
    return names


def _write_version(conn):
    # data_version changes on commits by other connections. total_changes
    # covers this writer, including changes made while awaiting a validator.
    return (
        conn.execute("PRAGMA main.data_version").fetchone()[0],
        conn.execute("PRAGMA main.schema_version").fetchone()[0],
        conn.total_changes,
    )


async def _validate_staged_values(db, stage, typed_columns):
    """Validate every changed row, without blocking the writer on async plugins."""
    projection = ", ".join(f"new_{i}" for i, _, _ in typed_columns)
    sql = (
        f"SELECT rowid, {projection} FROM {stage} "
        "WHERE rowid > ? ORDER BY rowid LIMIT 500"
    )

    def read_batch(conn):
        # A validator must see exactly the text that SQLite will store.
        text_factory = conn.text_factory
        try:
            conn.text_factory = str
            return conn.execute(sql, (last_id,)).fetchall()
        finally:
            conn.text_factory = text_factory

    last_id = 0
    while True:
        rows = await db.execute_write_fn(read_batch, transaction=False)
        if not rows:
            break
        for row in rows:
            for (_, column, column_type), value in zip(typed_columns, row[1:]):
                error = await column_type.validate(value, db.ds)
                if error:
                    raise BulkUpdateError(f"{column}: {error}")
        last_id = rows[-1][0]


NULL_KEY_ERROR = "Cannot safely bulk edit rows with NULL primary keys"


def _null_keys(key_names):
    return " OR ".join(f"{escape_sqlite(key)} IS NULL" for key in key_names)


def _reject_null_keys(conn, source, key_names):
    if conn.execute(
        f"SELECT 1 FROM {source} WHERE {_null_keys(key_names)} LIMIT 1"
    ).fetchone():
        raise BulkUpdateError(NULL_KEY_ERROR)


def _check_affected_rows(conn, before, affected, expected):
    if affected != expected or conn.total_changes - before != expected:
        raise BulkUpdateError(
            "The write affected rows outside the backup or skipped rows. "
            "Check for triggers, cascading foreign keys or ambiguous keys."
        )


class _UpdateStage:
    """One evaluation of a bulk edit, shared by all queries in the request."""

    def __init__(self, pk_cols, ops):
        self.name = f"temp.bulk_{secrets.token_hex(12)}"
        self.pk_cols = pk_cols
        self.ops = ops
        self.keys = [f"key_{i}" for i in range(len(pk_cols))]
        self.old = [f"old_{i}" for i in range(len(ops))]
        self.new = [f"new_{i}" for i in range(len(ops))]
        # A change in storage class matters too, e.g. 1 -> 1.0 on an
        # untyped column. Compare exact text even if the source is NOCASE.
        self.differences = [
            f"(+{a} COLLATE BINARY IS NOT +{b} OR typeof({a}) != typeof({b}))"
            for a, b in zip(self.old, self.new)
        ]
        self.changed = " OR ".join(self.differences)

    def populate(self, conn, table_sql, where, params, *, dry_run=False, labels=()):
        # Let SQLite derive the target columns' affinities for the proposed
        # values. Unary + strips affinity from the originals, preserving their
        # storage classes. A filter or converter may be non-deterministic.
        source = [escape_sqlite(col) for col in self.pk_cols]
        targets = [escape_sqlite(op.column) for op in self.ops]
        projection = [
            f"+{col} AS {alias}"
            for col, alias in zip(source + targets, self.keys + self.old)
        ] + [f"{col} AS {alias}" for col, alias in zip(targets, self.new)]
        values = source + targets + [f"({op.expr_sql})" for op in self.ops]
        for i, label in enumerate(labels):
            projection.append(f"+{escape_sqlite(label)} AS _lbl_{i}")
            values.append(escape_sqlite(label))
        conn.execute(
            f"CREATE TEMP TABLE {self.name} AS SELECT {', '.join(projection)} "
            f"FROM {table_sql} WHERE 0"
        )
        bindings = [op.python_binding for op in self.ops if op.python_binding]
        with _with_python_converters(conn, bindings, dry_run=dry_run) as trackers:
            count = conn.execute(
                f"INSERT INTO {self.name} SELECT {', '.join(values)} FROM {table_sql}{where}",
                params,
            ).rowcount
        _reject_null_keys(conn, self.name, self.keys)
        return count, [t for t in trackers.values() if t["count"]]


def _undo_order_column(backup_pk_cols, target_cols):
    # The original columns may shadow every alias for SQLite's hidden rowid.
    taken = {name.lower() for name in backup_pk_cols + target_cols}
    name = "__undo_order"
    while name in taken:
        name += "_"
    return name


def _apply_updates(
    conn,
    table_sql,
    pk_cols,
    target_cols,
    source_sql,
    source_keys,
    source_values,
    *,
    undo=False,
):
    """Only pass integer rowids through Python. Binding text keys or values
    would replace invalid UTF-8, potentially matching a different row."""

    def columns(names):
        return ", ".join(escape_sqlite(name) for name in names)

    # Retrace successful writes backwards so each step frees any UNIQUE
    # values needed by an earlier step, e.g. when shifting a list of ranks.
    rowid = _undo_order_column(source_keys, source_values) if undo else "rowid"
    direction = "DESC" if undo else "ASC"
    sql = (
        f"UPDATE OR ABORT {table_sql} SET ({columns(target_cols)}) = "
        f"(SELECT {columns(source_values)} FROM {source_sql} WHERE {rowid} = ?1) "
        f"WHERE ({columns(pk_cols)}) IS "
        f"(SELECT {columns(source_keys)} FROM {source_sql} WHERE {rowid} = ?1)"
    )
    count = conn.executemany(
        sql,
        conn.execute(f"SELECT {rowid} FROM {source_sql} ORDER BY {rowid} {direction}"),
    ).rowcount
    return sql, count


class TableBulkUpdateView(BaseView):
    name = "table-bulk-update"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        try:
            body = await _read_json_dict(request)
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        dry_run = body.get("dry_run", False)
        resolved, error_response = await _resolve_and_authorize(
            self.ds, request, require_view=True
        )
        if error_response is not None:
            return error_response

        db = resolved.db
        table_name = resolved.table
        table_sql = escape_sqlite(table_name)

        pks = await db.primary_keys(table_name)
        use_rowid = not pks
        pk_cols = ["rowid"] if use_rowid else list(pks)
        pk_set = set(pks)

        column_details = await db.table_column_details(table_name)
        if use_rowid and any(col.name.lower() == "rowid" for col in column_details):
            return Response.error(
                ["Cannot safely bulk edit a table with a shadowed rowid"], 400
            )
        column_details_map = {col.name: col for col in column_details}
        all_columns = {col.name for col in column_details}
        if use_rowid:
            all_columns.add("rowid")

        raw_operations = body.get("operations")
        converters = self.ds.get_value_converters()
        try:
            compiled_ops, op_params = _compile_operations(
                raw_operations,
                column_details_map,
                all_columns,
                pk_set,
                converters=converters,
            )
            scope = body.get("scope") or {"mode": "filter", "query_string": ""}
            where_sql, scope_params, is_unfiltered, scope_mode, scope_description = (
                await _build_scope_where(
                    self.ds, request, db, table_name, scope, pk_cols
                )
            )
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        all_params = {**scope_params, **op_params}
        update_sql = _format_update_sql(
            table_name, compiled_ops, where_sql, include_comments=True
        )
        if any(op.uses_custom_sql for op in compiled_ops):
            # Validate only custom-SQL expressions (without temporary Python UDFs)
            custom_only_ops = [op for op in compiled_ops if op.uses_custom_sql]
            custom_sql = _format_update_sql(table_name, custom_only_ops, where_sql)
            try:
                await _validate_custom_sql(
                    self.ds, db, table_name, custom_sql, all_params, request.actor
                )
            except BulkUpdateError as e:
                return Response.error([e.message], e.status)

        scoped_where_clause = f" WHERE {where_sql}" if where_sql else ""

        if dry_run:
            return await self._handle_dry_run(
                db=db,
                table_name=table_name,
                table_sql=table_sql,
                pk_cols=pk_cols,
                use_rowid=use_rowid,
                column_details=column_details,
                column_details_map=column_details_map,
                compiled_ops=compiled_ops,
                all_params=all_params,
                update_sql=update_sql,
                scoped_where_clause=scoped_where_clause,
                is_unfiltered=is_unfiltered,
                scope_description=scope_description,
                body=body,
            )

        # Execution path
        if is_unfiltered and body.get("confirm_all_rows") is not True:
            return Response.error(
                ["Updating all rows without filters requires confirm_all_rows: true"],
                400,
            )

        target_cols = [op.column for op in compiled_ops]
        backup_pk_cols = _backup_pk_columns(pk_cols, use_rowid, target_cols)
        after_cols = _after_columns(backup_pk_cols, target_cols)
        ct_map = await self.ds.get_column_types(db.name, table_name)
        typed_columns = [
            (i, name, ct_map[name])
            for i, name in enumerate(target_cols)
            if name in ct_map
        ]

        plan = _UpdateStage(pk_cols, compiled_ops)
        stage = plan.name
        order_col = _undo_order_column(backup_pk_cols, target_cols)
        backup_columns = ", ".join(
            escape_sqlite(name) for name in backup_pk_cols + target_cols + after_cols
        )
        backup_values = ", ".join(plan.keys + plan.old + plan.new)

        def stage_update(conn):
            check_structured_write_table(conn, table_name)
            if list(table_column_details(conn, table_name)) != list(column_details):
                raise BulkUpdateError(
                    "The table schema changed. Reload and try again.", 409
                )
            scope_count, _ = plan.populate(
                conn, table_sql, scoped_where_clause, all_params
            )
            skipped = conn.execute(
                f"DELETE FROM {stage} WHERE NOT ({plan.changed})"
            ).rowcount
            return scope_count, scope_count - skipped, _write_version(conn)

        now = _utcnow()
        now_iso = _iso_utc(now)
        expires_iso = _iso_utc(now + datetime.timedelta(seconds=UNDO_EXPIRY_SECONDS))
        actor_id = _actor_id_from_actor(request.actor)
        actor_json = (
            json.dumps(request.actor, default=CustomJSONEncoder().default)
            if request.actor is not None
            else None
        )
        operations_json = json.dumps(
            raw_operations, default=CustomJSONEncoder().default
        )
        sql_params_json = json.dumps(all_params, default=CustomJSONEncoder().default)
        columns_json = json.dumps(target_cols)
        pk_columns_json = json.dumps(pk_cols)
        backup_pk_columns_json = json.dumps(backup_pk_cols)

        def run_bulk_update(conn):
            scope_count, changed_count, version = prepared or stage_update(conn)
            if prepared is not None and version != _write_version(conn):
                raise BulkUpdateError(
                    "The database changed during validation. Please retry.", 409
                )
            swept = cleanup_expired_undo_tables(conn, now_iso)
            log_id = None
            undo_table = None
            updated = 0
            if changed_count > 0:
                _ensure_audit_log_table(conn)
                log_sql = escape_sqlite(AUDIT_LOG_TABLE)
                log_cursor = conn.execute(
                    f"""
                    INSERT INTO {log_sql} (
                        action, created_at, expires_at, actor_id, actor_json,
                        table_name, scope_mode, scope_description,
                        operations_json, sql, sql_params_json,
                        columns_json, pk_columns_json, backup_pk_columns_json,
                        row_count, undo_table
                    ) VALUES (
                        'update', :created_at, :expires_at, :actor_id, :actor_json,
                        :table_name, :scope_mode, :scope_description,
                        :operations_json, :sql, :sql_params_json,
                        :columns_json, :pk_columns_json, :backup_pk_columns_json,
                        :row_count, NULL
                    )
                    """,
                    {
                        "created_at": now_iso,
                        "expires_at": expires_iso,
                        "actor_id": actor_id,
                        "actor_json": actor_json,
                        "table_name": table_name,
                        "scope_mode": scope_mode,
                        "scope_description": scope_description,
                        "operations_json": operations_json,
                        "sql": update_sql,
                        "sql_params_json": sql_params_json,
                        "columns_json": columns_json,
                        "pk_columns_json": pk_columns_json,
                        "backup_pk_columns_json": backup_pk_columns_json,
                        "row_count": int(changed_count),
                    },
                )
                log_id = int(log_cursor.lastrowid)
                undo_table = _choose_undo_table_name(conn, log_id, table_name)
                # Preserve the write order explicitly, even after VACUUM.
                # Untyped columns retain the exact SQLite storage classes.
                conn.execute(
                    f"CREATE TABLE {escape_sqlite(undo_table)} "
                    f"({order_col} INTEGER PRIMARY KEY, {backup_columns})"
                )
                conn.execute(
                    f"INSERT INTO {escape_sqlite(undo_table)} "
                    f"SELECT rowid, {backup_values} FROM {stage}"
                )
                conn.execute(
                    f"UPDATE {log_sql} SET undo_table = :undo_table, after_columns_json = :after WHERE id = :id",
                    {
                        "undo_table": undo_table,
                        "after": json.dumps(after_cols),
                        "id": log_id,
                    },
                )
                before = conn.total_changes
                _, updated = _apply_updates(
                    conn, table_sql, pk_cols, target_cols, stage, plan.keys, plan.new
                )
                _check_affected_rows(conn, before, updated, changed_count)

            conn.execute(f"DROP TABLE {stage}")
            return scope_count, updated, log_id, undo_table, bool(swept)

        prepared = None
        try:
            # Usually the entire operation runs in one transaction. Only async
            # validators need to yield the writer. Refuse a stale snapshot before
            # committing any changes to the database.
            if typed_columns:
                prepared = await db.execute_write_fn(stage_update)
                await _validate_staged_values(db, stage, typed_columns)
            scope_count, updated, log_id, undo_table, had_swept = (
                await db.execute_write_fn(run_bulk_update, request=request)
            )
            prepared = None
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)
        except Exception as e:  # noqa: BLE001
            return Response.error([str(e)], 400)
        finally:
            if prepared is not None:
                await db.execute_write_fn(
                    lambda conn: conn.execute(f"DROP TABLE IF EXISTS {stage}")
                )

        if undo_table or had_swept:
            await self.ds.refresh_schemas()
        if undo_table:
            _ensure_undo_sweeper(self.ds)

        if updated > 0:
            await self.ds.track_event(
                UpdateRowsEvent(
                    actor=request.actor,
                    database=db.name,
                    table=table_name,
                    num_rows=updated,
                )
            )

        undo_entry = (
            await latest_undoable_for_table(
                self.ds, db, table_name, actor=request.actor
            )
            if undo_table
            else None
        )
        return _json_response(
            {
                "ok": True,
                "updated": updated,
                "scope_count": scope_count,
                "columns": target_cols,
                "log_id": log_id,
                "undo_available": undo_table is not None,
                "undo_table": undo_table,
                "undo_table_url": (
                    self.ds.urls.table(db.name, undo_table) if undo_table else None
                ),
                "undo_expires_at": expires_iso if undo_table else None,
                "undo_entry": undo_entry,
                "audit_log_table": AUDIT_LOG_TABLE,
                "audit_log_url": f"{self.ds.urls.table(db.name, AUDIT_LOG_TABLE)}?table_name={urllib.parse.quote(table_name)}",
                "sql": update_sql,
                "sql_params": all_params,
            }
        )

    async def _handle_dry_run(
        self,
        *,
        db,
        table_name: str,
        table_sql: str,
        pk_cols: list[str],
        use_rowid: bool,
        column_details,
        column_details_map: dict,
        compiled_ops: list[_CompiledOp],
        all_params: dict,
        update_sql: str,
        scoped_where_clause: str,
        is_unfiltered: bool,
        scope_description: str,
        body: dict,
    ):
        preview_limit = body.get("preview_limit", PREVIEW_DEFAULT_LIMIT)
        if not isinstance(preview_limit, int) or preview_limit < 1:
            preview_limit = PREVIEW_DEFAULT_LIMIT
        preview_limit = min(preview_limit, PREVIEW_MAX_LIMIT)
        changed_only = bool(body.get("changed_only", True))

        time_limit_ms = db.ds.capped_time_limit_ms(PREVIEW_TIME_LIMIT_MS)
        table_label = await db.table_label(table_name)
        label_cols = []
        if table_label is not None:
            for lc in getattr(table_label, "columns", None) or (
                [table_label.column] if getattr(table_label, "column", None) else []
            ):
                if lc in column_details_map and lc not in pk_cols:
                    label_cols.append(lc)

        plan = _UpdateStage(pk_cols, compiled_ops)
        agg_parts = [f"sum({plan.changed}) AS _changed_count"]
        select_parts = ["*"]
        for i, diff in enumerate(plan.differences):
            agg_parts.extend(
                [
                    f"sum({diff}) AS _chg_{i}",
                    f"sum(old_{i} IS NOT NULL AND new_{i} IS NULL) AS _to_null_{i}",
                    f"sum(new_{i} IS NULL) AS _nn_viol_{i}",
                ]
            )
            select_parts.append(f"{diff} AS _diff_{i}")
        preview_where = f" WHERE {plan.changed}" if changed_only else ""

        def preview(conn):
            # Use a fresh connection so the temporary table is private to this
            # preview and no write hooks run. Closing it discards all temp data.
            self.ds._prepare_connection(conn, db.name)
            with sqlite_timelimit(conn, time_limit_ms):
                if not conn.in_transaction:
                    conn.execute("BEGIN")
                count, errors = plan.populate(
                    conn,
                    table_sql,
                    scoped_where_clause,
                    all_params,
                    dry_run=True,
                    labels=label_cols,
                )
                stats = conn.execute(
                    f"SELECT {', '.join(agg_parts)} FROM {plan.name}"
                ).fetchone()
                rows = conn.execute(
                    f"SELECT {', '.join(select_parts)} FROM {plan.name}{preview_where} "
                    f"ORDER BY {', '.join(plan.keys)} LIMIT {preview_limit + 1}"
                ).fetchall()
                return count, stats, rows, errors

        try:
            scope_count, stats_row, raw_preview_rows, conversion_errors = (
                await db.execute_isolated_fn(preview)
            )
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)
        except sqlite3.DatabaseError as e:
            if getattr(e, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                return Response.error(
                    ["Preview timed out on this table; try narrowing your filters"], 400
                )
            return Response.error([str(e)], 400)

        changed_count = int(stats_row["_changed_count"] or 0)
        unchanged_count = max(0, scope_count - changed_count)

        per_column_changes = {}
        null_violations = []
        becomes_null_total = 0
        for idx, op in enumerate(compiled_ops):
            per_column_changes[op.column] = int(stats_row[f"_chg_{idx}"] or 0)
            becomes_null_total += int(stats_row[f"_to_null_{idx}"] or 0)
            if column_details_map[op.column].notnull:
                viol_count = int(stats_row[f"_nn_viol_{idx}"] or 0)
                if viol_count > 0:
                    null_violations.append({"column": op.column, "count": viol_count})

        preview_truncated = len(raw_preview_rows) > preview_limit
        raw_preview_rows = raw_preview_rows[:preview_limit]

        typed_cols = untyped_columns(column_details)
        preview_rows = []
        sample_new_dicts = []
        for row in raw_preview_rows:
            pk_dict = {pk: row[f"key_{i}"] for i, pk in enumerate(pk_cols)}
            pk_vals = [pk_dict[pk] for pk in pk_cols]
            pk_path = path_from_row_pks(
                pk_dict, pk_cols, use_rowid, typed_columns=typed_cols
            )
            pk_display = ", ".join(key_value_display(v) for v in pk_vals)

            label_row = dict(pk_dict)
            for i, lc in enumerate(label_cols):
                label_row[lc] = row[f"_lbl_{i}"]
            for idx, op in enumerate(compiled_ops):
                label_row[op.column] = row[f"old_{idx}"]
            row_label = (
                row_label_from_table_label(label_row, table_label)
                if table_label is not None
                else None
            )

            cells = {}
            row_changed = False
            new_row_dict = {}
            for idx, op in enumerate(compiled_ops):
                old_val = row[f"old_{idx}"]
                new_val = row[f"new_{idx}"]
                is_diff = bool(row[f"_diff_{idx}"])
                if is_diff:
                    row_changed = True
                cells[op.column] = {
                    "old": old_val,
                    "new": new_val,
                    "changed": is_diff,
                }
                new_row_dict[op.column] = new_val
            sample_new_dicts.append(new_row_dict)

            preview_rows.append(
                {
                    "pk_path": pk_path,
                    "pk_display": pk_display,
                    "label": row_label if row_label != pk_display else None,
                    "changed": row_changed,
                    "cells": cells,
                }
            )

        ct_errors = []
        if sample_new_dicts:
            ct_errors = await _validate_column_types(
                self.ds, db.name, table_name, sample_new_dicts
            )
            ct_errors = list(dict.fromkeys(ct_errors))[:10]

        warnings = []
        if is_unfiltered and changed_count > 0:
            warnings.append(
                f"No filters are active — this will update {changed_count:,} of {scope_count:,} total row{'' if scope_count == 1 else 's'} in {table_name}."
            )
        if becomes_null_total > 0 and not null_violations:
            warnings.append(
                f"{becomes_null_total:,} existing non-null cell value{'' if becomes_null_total == 1 else 's'} will become NULL."
            )

        return _json_response(
            {
                "ok": True,
                "dry_run": True,
                "is_unfiltered": is_unfiltered,
                "scope_description": scope_description,
                "scope_count": scope_count,
                "changed_count": changed_count,
                "unchanged_count": unchanged_count,
                "per_column_changes": per_column_changes,
                "null_violations": null_violations,
                "column_type_errors": ct_errors,
                "conversion_errors": conversion_errors,
                "warnings": warnings,
                "undo_will_be_available": changed_count > 0,
                "undo_expiry_seconds": UNDO_EXPIRY_SECONDS,
                "sql": update_sql,
                "sql_params": all_params,
                "columns": [op.column for op in compiled_ops],
                "preview_rows": preview_rows,
                "preview_truncated": preview_truncated,
            }
        )


class TableBulkDeleteView(BaseView):
    name = "table-bulk-delete"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        try:
            body = await _read_json_dict(request)
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        dry_run = body.get("dry_run", False)
        resolved, error_response = await _resolve_and_authorize(
            self.ds, request, require_view=True, required_action="delete-row"
        )
        if error_response is not None:
            return error_response

        db = resolved.db
        table_name = resolved.table
        table_sql = escape_sqlite(table_name)

        pks = await db.primary_keys(table_name)
        use_rowid = not pks
        pk_cols = ["rowid"] if use_rowid else list(pks)

        column_details = await db.table_column_details(table_name)
        if use_rowid and any(col.name.lower() == "rowid" for col in column_details):
            return Response.error(
                ["Cannot safely bulk edit a table with a shadowed rowid"], 400
            )
        column_details_map = {col.name: col for col in column_details}
        writable_cols = [
            col.name for col in column_details if not (col.hidden or col.generated)
        ]

        try:
            scope = body.get("scope") or {"mode": "filter", "query_string": ""}
            where_sql, scope_params, is_unfiltered, scope_mode, scope_description = (
                await _build_scope_where(
                    self.ds, request, db, table_name, scope, pk_cols
                )
            )
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        scoped_where_clause = f" WHERE {where_sql}" if where_sql else ""
        delete_sql = (
            f"DELETE FROM {table_sql}\nWHERE {where_sql}"
            if where_sql
            else f"DELETE FROM {table_sql}"
        )

        if dry_run:
            return await self._handle_dry_run(
                db=db,
                table_name=table_name,
                table_sql=table_sql,
                pk_cols=pk_cols,
                use_rowid=use_rowid,
                column_details=column_details,
                column_details_map=column_details_map,
                writable_cols=writable_cols,
                scope_params=scope_params,
                delete_sql=delete_sql,
                scoped_where_clause=scoped_where_clause,
                is_unfiltered=is_unfiltered,
                scope_description=scope_description,
                body=body,
            )

        if is_unfiltered and body.get("confirm_all_rows") is not True:
            return Response.error(
                ["Deleting all rows without filters requires confirm_all_rows: true"],
                400,
            )

        backup_pk_cols = _backup_pk_columns(pk_cols, use_rowid, writable_cols)
        # Materialize the filter once, including any volatile expressions.
        stage = f"temp.bulk_{secrets.token_hex(12)}"
        backup_select_parts = [
            f"+{escape_sqlite(col)} AS {escape_sqlite(col)}" for col in writable_cols
        ]
        if use_rowid:
            backup_select_parts.insert(
                0, f"+rowid AS {escape_sqlite(backup_pk_cols[0])}"
            )
        backup_select_sql = ", ".join(backup_select_parts)
        key_sql = ", ".join(escape_sqlite(key) for key in pk_cols)
        backup_key_sql = ", ".join(escape_sqlite(key) for key in backup_pk_cols)

        now = _utcnow()
        now_iso = _iso_utc(now)
        expires_iso = _iso_utc(now + datetime.timedelta(seconds=UNDO_EXPIRY_SECONDS))
        actor_id = _actor_id_from_actor(request.actor)
        actor_json = (
            json.dumps(request.actor, default=CustomJSONEncoder().default)
            if request.actor is not None
            else None
        )
        sql_params_json = json.dumps(scope_params, default=CustomJSONEncoder().default)
        columns_json = json.dumps(writable_cols)
        pk_columns_json = json.dumps(pk_cols)
        backup_pk_columns_json = json.dumps(backup_pk_cols)

        def run_bulk_delete(conn):
            check_structured_write_table(conn, table_name)
            swept = cleanup_expired_undo_tables(conn, now_iso)
            if list(table_column_details(conn, table_name)) != list(column_details):
                raise BulkUpdateError(
                    "The table schema changed. Reload and try again.", 409
                )
            conn.execute(
                f"CREATE TEMP TABLE {stage} AS "
                f"SELECT {backup_select_sql} FROM {table_sql}{scoped_where_clause}",
                scope_params,
            )
            _reject_null_keys(conn, stage, backup_pk_cols)
            scope_count = conn.execute(f"SELECT count(*) FROM {stage}").fetchone()[0]

            log_id = None
            undo_table = None
            deleted = 0
            if scope_count > 0:
                _ensure_audit_log_table(conn)
                log_sql = escape_sqlite(AUDIT_LOG_TABLE)
                log_cursor = conn.execute(
                    f"""
                    INSERT INTO {log_sql} (
                        action, created_at, expires_at, actor_id, actor_json,
                        table_name, scope_mode, scope_description,
                        operations_json, sql, sql_params_json,
                        columns_json, pk_columns_json, backup_pk_columns_json,
                        row_count, undo_table
                    ) VALUES (
                        'delete', :created_at, :expires_at, :actor_id, :actor_json,
                        :table_name, :scope_mode, :scope_description,
                        '[]', :sql, :sql_params_json,
                        :columns_json, :pk_columns_json, :backup_pk_columns_json,
                        :row_count, NULL
                    )
                    """,
                    {
                        "created_at": now_iso,
                        "expires_at": expires_iso,
                        "actor_id": actor_id,
                        "actor_json": actor_json,
                        "table_name": table_name,
                        "scope_mode": scope_mode,
                        "scope_description": scope_description,
                        "sql": delete_sql,
                        "sql_params_json": sql_params_json,
                        "columns_json": columns_json,
                        "pk_columns_json": pk_columns_json,
                        "backup_pk_columns_json": backup_pk_columns_json,
                        "row_count": int(scope_count),
                    },
                )
                log_id = int(log_cursor.lastrowid)
                undo_table = _choose_undo_table_name(conn, log_id, table_name)
                conn.execute(
                    f"CREATE TABLE {escape_sqlite(undo_table)} AS SELECT * FROM {stage}"
                )
                conn.execute(
                    f"UPDATE {log_sql} SET undo_table = :undo_table WHERE id = :id",
                    {"undo_table": undo_table, "id": log_id},
                )
                before = conn.total_changes
                cursor = conn.execute(
                    f"DELETE FROM {table_sql} WHERE ({key_sql}) IN "
                    f"(SELECT {backup_key_sql} FROM {stage})"
                )
                _check_affected_rows(conn, before, cursor.rowcount, scope_count)
                deleted = cursor.rowcount
            conn.execute(f"DROP TABLE {stage}")
            return scope_count, deleted, log_id, undo_table, bool(swept)

        try:
            scope_count, deleted, log_id, undo_table, had_swept = (
                await db.execute_write_fn(run_bulk_delete, request=request)
            )
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)
        except Exception as e:  # noqa: BLE001
            return Response.error([str(e)], 400)

        if undo_table or had_swept:
            await self.ds.refresh_schemas()
        if undo_table:
            _ensure_undo_sweeper(self.ds)

        if deleted > 0:
            await self.ds.track_event(
                DeleteRowsEvent(
                    actor=request.actor,
                    database=db.name,
                    table=table_name,
                    num_rows=deleted,
                )
            )

        undo_entry = (
            await latest_undoable_for_table(
                self.ds, db, table_name, actor=request.actor
            )
            if undo_table
            else None
        )
        return _json_response(
            {
                "ok": True,
                "action": "delete",
                "deleted": deleted,
                "scope_count": scope_count,
                "columns": writable_cols,
                "log_id": log_id,
                "undo_available": undo_table is not None,
                "undo_table": undo_table,
                "undo_table_url": (
                    self.ds.urls.table(db.name, undo_table) if undo_table else None
                ),
                "undo_expires_at": expires_iso if undo_table else None,
                "undo_entry": undo_entry,
                "audit_log_table": AUDIT_LOG_TABLE,
                "audit_log_url": f"{self.ds.urls.table(db.name, AUDIT_LOG_TABLE)}?table_name={urllib.parse.quote(table_name)}",
                "sql": delete_sql,
                "sql_params": scope_params,
            }
        )

    async def _handle_dry_run(
        self,
        *,
        db,
        table_name: str,
        table_sql: str,
        pk_cols: list[str],
        use_rowid: bool,
        column_details,
        column_details_map: dict,
        writable_cols: list[str],
        scope_params: dict,
        delete_sql: str,
        scoped_where_clause: str,
        is_unfiltered: bool,
        scope_description: str,
        body: dict,
    ):
        preview_limit = body.get("preview_limit", PREVIEW_DEFAULT_LIMIT)
        if not isinstance(preview_limit, int) or preview_limit < 1:
            preview_limit = PREVIEW_DEFAULT_LIMIT
        preview_limit = min(preview_limit, PREVIEW_MAX_LIMIT)

        time_limit_ms = db.ds.capped_time_limit_ms(PREVIEW_TIME_LIMIT_MS)

        # Pick up to 5 non-PK columns to preview alongside the row PK/label
        pk_set = set(pk_cols)
        preview_cols = [c for c in writable_cols if c not in pk_set][:5]

        table_label = await db.table_label(table_name)
        label_cols = []
        if table_label is not None:
            for lc in getattr(table_label, "columns", None) or (
                [table_label.column] if getattr(table_label, "column", None) else []
            ):
                if (
                    lc in column_details_map
                    and lc not in pk_cols
                    and lc not in preview_cols
                ):
                    label_cols.append(lc)

        select_parts = [
            f"{escape_sqlite(pk)} AS _pk_{i}" for i, pk in enumerate(pk_cols)
        ]
        select_parts.extend(
            [
                "count(*) OVER () AS _scope_count",
                f"max({_null_keys(pk_cols)}) OVER () AS _has_null_key",
            ]
        )
        for i, col in enumerate(preview_cols):
            select_parts.append(f"{escape_sqlite(col)} AS _col_{i}")
        for i, lc in enumerate(label_cols):
            select_parts.append(f"{escape_sqlite(lc)} AS _lbl_{i}")

        order_by = ", ".join(escape_sqlite(pk) for pk in pk_cols)
        preview_sql = (
            f"SELECT {', '.join(select_parts)} FROM {table_sql}"
            f"{scoped_where_clause} ORDER BY {order_by} LIMIT {preview_limit + 1}"
        )
        try:
            preview_res = await db.execute(
                preview_sql, scope_params, custom_time_limit=time_limit_ms
            )
        except QueryInterrupted:
            return Response.error(
                ["Preview query timed out; try narrowing your filters"], 400
            )
        except (sqlite3.DatabaseError, InvalidSql) as e:
            return Response.error([str(e)], 400)

        raw_rows = list(preview_res.rows)
        if raw_rows and raw_rows[0]["_has_null_key"]:
            return Response.error([NULL_KEY_ERROR], 400)
        scope_count = raw_rows[0]["_scope_count"] if raw_rows else 0
        preview_truncated = len(raw_rows) > preview_limit
        raw_rows = raw_rows[:preview_limit]

        typed_cols = untyped_columns(column_details)
        preview_rows = []
        for row in raw_rows:
            pk_dict = {pk: row[f"_pk_{i}"] for i, pk in enumerate(pk_cols)}
            pk_vals = [pk_dict[pk] for pk in pk_cols]
            pk_path = path_from_row_pks(
                pk_dict, pk_cols, use_rowid, typed_columns=typed_cols
            )
            pk_display = ", ".join(key_value_display(v) for v in pk_vals)

            label_row = dict(pk_dict)
            values = {}
            for i, col in enumerate(preview_cols):
                val = row[f"_col_{i}"]
                values[col] = val
                label_row[col] = val
            for i, lc in enumerate(label_cols):
                label_row[lc] = row[f"_lbl_{i}"]
            row_label = (
                row_label_from_table_label(label_row, table_label)
                if table_label is not None
                else None
            )

            preview_rows.append(
                {
                    "pk_path": pk_path,
                    "pk_display": pk_display,
                    "label": row_label if row_label != pk_display else None,
                    "values": values,
                }
            )

        warnings = []
        if is_unfiltered and scope_count > 0:
            warnings.append(
                f"No filters are active — this will delete all {scope_count:,} row{'' if scope_count == 1 else 's'} in {table_name}."
            )

        # Check for incoming foreign keys pointing at this table
        foreign_keys = await db.get_all_foreign_keys()
        incoming_warnings = [
            f"{fk['other_table']}.{fk['other_column']}"
            for fk in foreign_keys.get(table_name, {}).get("incoming", [])
            if not is_internal_bulk_update_table(fk["other_table"])
        ]
        if incoming_warnings:
            warnings.append(
                "Other tables reference this table via foreign keys ("
                + ", ".join(incoming_warnings[:5])
                + "); deleting referenced rows may fail or leave dangling links."
            )

        return _json_response(
            {
                "ok": True,
                "action": "delete",
                "dry_run": True,
                "is_unfiltered": is_unfiltered,
                "scope_description": scope_description,
                "scope_count": scope_count,
                "warnings": warnings,
                "undo_will_be_available": scope_count > 0,
                "undo_expiry_seconds": UNDO_EXPIRY_SECONDS,
                "sql": delete_sql,
                "sql_params": scope_params,
                "preview_columns": preview_cols,
                "preview_rows": preview_rows,
                "preview_truncated": preview_truncated,
            }
        )


class _UndoConflict(BulkUpdateError):
    """The backup is still available, but the whole restore must be refused."""

    def __init__(self, reason, *, pk_display=None, row_path=None):
        super().__init__(f"Cannot undo. {reason} The backup was kept.", 409)
        self.reason = reason
        self.pk_display = pk_display
        self.row_path = row_path

    def response(self, db, table_name, entry):
        body = error_body(self.message, self.status)
        if entry is not None:
            body["entry"] = entry
            body["conflict"] = {
                "message": self.reason,
                "pk_display": self.pk_display,
                "row_url": (
                    db.ds.urls.row(db.name, table_name, self.row_path)
                    if self.row_path is not None
                    else None
                ),
            }
        return _json_response(body, self.status)


class TableBulkUpdateUndoView(BaseView):
    name = "table-bulk-update-undo"

    def __init__(self, datasette):
        self.ds = datasette

    @staticmethod
    def _check_snapshot(
        conn,
        table_name,
        undo_table,
        pk_cols,
        backup_pk_cols,
        target_cols,
        expected_cols,
        *,
        columns=None,
    ):
        """Each backup key must still identify the expected row, or no row for a delete."""
        keys = " AND ".join(
            f"t.{escape_sqlite(pk)} IS +b.{escape_sqlite(bpk)}"
            for pk, bpk in zip(pk_cols, backup_pk_cols)
        )
        # Null backup keys have already been rejected. A null in the joined
        # key therefore identifies a missing row, which has no link.
        found = f"t.{escape_sqlite(pk_cols[0])} IS NOT NULL"
        if expected_cols is None:
            conflict = found
        else:
            # Use the key's normal collation for the indexed lookup above, then
            # compare exact stored keys and values, even on NOCASE columns.
            # A CASE avoids SQLite's expression depth limit on wide tables.
            mismatches = []
            for column, stored in zip(
                pk_cols + target_cols, backup_pk_cols + expected_cols
            ):
                current = f"t.{escape_sqlite(column)}"
                expected = f"b.{escape_sqlite(stored)}"
                mismatches.append(
                    f"WHEN typeof({current}) != typeof({expected})"
                    f" OR +{current} COLLATE BINARY IS NOT +{expected} THEN 1"
                )
            conflict = f"CASE {' '.join(mismatches)} ELSE 0 END"
        key_values = ", ".join(
            f"coalesce(t.{escape_sqlite(pk)}, b.{escape_sqlite(bpk)})"
            for pk, bpk in zip(pk_cols, backup_pk_cols)
        )
        row = conn.execute(
            f"SELECT {found}, {key_values} FROM {escape_sqlite(undo_table)} b "
            f"LEFT JOIN {escape_sqlite(table_name)} t ON {keys} "
            f"WHERE {conflict} LIMIT 1"
        ).fetchone()
        if row is None:
            return
        if columns is None:
            # The final verification saw uncommitted data that will roll back.
            raise _UndoConflict("The original values could not be restored exactly.")
        if expected_cols is None:
            reason = "A deleted row's key is already in use."
        elif row[0]:
            reason = "This row has changed since the bulk update."
        else:
            reason = "This row no longer exists."
        display = ", ".join(key_value_display(v) or "(empty)" for v in row[1:])
        path = None
        # Datasette replaces malformed UTF-8 with U+FFFD on read. A URL
        # built from such a key could point to an entirely different row.
        if row[0] and "\ufffd" not in display:
            path = path_from_row_pks(
                dict(zip(pk_cols, row[1:])),
                pk_cols,
                pk_cols != backup_pk_cols,
                typed_columns=untyped_columns(columns),
            )
        raise _UndoConflict(reason, pk_display=display, row_path=path)

    @classmethod
    def _check_backup(
        cls,
        conn,
        table_name,
        undo_table,
        action,
        target_cols,
        pk_cols,
        backup_pk_cols,
        after_columns_json,
        row_count,
    ):
        """Run the same checks for the preview and inside the write transaction."""
        columns = table_column_details(conn, table_name)
        primary_keys = [
            c.name
            for c in sorted(columns, key=lambda c: c.pk_position)
            if c.pk_position
        ]
        writable = {c.name for c in columns if not (c.hidden or c.generated)}
        if (
            pk_cols != (primary_keys or ["rowid"])
            or (not primary_keys and any(c.name.lower() == "rowid" for c in columns))
            or backup_pk_cols
            != _backup_pk_columns(pk_cols, not primary_keys, target_cols)
            or not set(target_cols) <= writable
            or (action == "update" and set(target_cols).intersection(pk_cols))
        ):
            raise _UndoConflict("The table's keys or columns have changed.")

        expected_cols = None
        if action == "update":
            if not after_columns_json:
                raise _UndoConflict(
                    "This backup predates change tracking. Restore it manually to avoid overwriting later edits."
                )
            try:
                expected_cols = json.loads(after_columns_json)
            except (TypeError, ValueError):
                expected_cols = None
            if expected_cols != _after_columns(backup_pk_cols, target_cols):
                raise _UndoConflict("The backup metadata is incomplete.")

        undo_sql = escape_sqlite(undo_table)
        required = set(backup_pk_cols + target_cols + (expected_cols or []))
        if action == "update":
            required.add(_undo_order_column(backup_pk_cols, target_cols))
        if not required.issubset(table_column_details(conn, undo_table).names):
            raise _UndoConflict("The backup is missing required columns.")
        key_sql = [f"b.{escape_sqlite(c)}" for c in backup_pk_cols]
        null_keys = " OR ".join(f"{key} IS NULL" for key in key_sql)
        if (
            conn.execute(f"SELECT count(*) FROM {undo_sql}").fetchone()[0] != row_count
            or conn.execute(
                f"SELECT 1 FROM {undo_sql} b GROUP BY {', '.join(key_sql)} "
                f"HAVING count(*) != 1 OR {null_keys} LIMIT 1"
            ).fetchone()
        ):
            raise _UndoConflict("Some backup rows are missing or ambiguous.")
        cls._check_snapshot(
            conn,
            table_name,
            undo_table,
            pk_cols,
            backup_pk_cols,
            target_cols,
            expected_cols,
            columns=columns,
        )
        return expected_cols

    async def post(self, request):
        try:
            body = await _read_json_dict(request)
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        resolved, error_response = await _resolve_and_authorize(
            self.ds,
            request,
            require_view=False,
            any_of_actions=("update-row", "delete-row"),
        )
        if error_response is not None:
            return error_response

        raw_log_id = body.get("log_id")
        if raw_log_id is None:
            raw_log_id = body.get("undo_id")
        if isinstance(raw_log_id, bool) or not isinstance(raw_log_id, int):
            return Response.error(["Missing or invalid integer log_id"], 400)

        db = resolved.db
        table_name = resolved.table
        resource = TableResource(database=db.name, table=table_name)
        allowed_map = await self.ds.allowed_many(
            actions=["update-row", "delete-row"],
            resource=resource,
            actor=request.actor,
        )
        can_update = bool(allowed_map.get("update-row"))
        can_delete = bool(allowed_map.get("delete-row"))

        now_iso = _iso_utc(_utcnow())
        actor_id = _actor_id_from_actor(request.actor)
        actor_json = (
            json.dumps(request.actor, default=CustomJSONEncoder().default)
            if request.actor is not None
            else None
        )
        table_sql = escape_sqlite(table_name)
        log_sql = escape_sqlite(AUDIT_LOG_TABLE)

        def run_restore(conn):
            check_structured_write_table(conn, table_name)
            swept = cleanup_expired_undo_tables(conn, now_iso)
            if not _audit_log_exists(conn):
                return ("error", 404, "Audit log entry not found", bool(swept))
            _ensure_audit_log_table(conn)

            row = conn.execute(
                f"""
                SELECT id, action, table_name, columns_json, pk_columns_json,
                       backup_pk_columns_json, undo_table, undone_at, after_columns_json, row_count
                FROM {log_sql}
                WHERE id = :id AND table_name = :table_name
                """,
                {"id": raw_log_id, "table_name": table_name},
            ).fetchone()
            if row is None:
                return ("error", 404, "Audit log entry not found", bool(swept))

            (
                log_id,
                orig_action,
                _tbl,
                columns_json,
                pk_columns_json,
                backup_pk_columns_json,
                undo_table,
                undone_at,
                after_columns_json,
                row_count,
            ) = row

            orig_action = orig_action or "update"
            if orig_action == "delete" and not can_delete:
                return ("error", 403, "Permission denied", bool(swept))
            if orig_action == "update" and not can_update:
                return ("error", 403, "Permission denied", bool(swept))
            if orig_action not in {"update", "delete"}:
                return (
                    "error",
                    400,
                    "Undo audit entries cannot themselves be undone",
                    bool(swept),
                )

            if undone_at is not None:
                return (
                    "error",
                    409,
                    f"This bulk {orig_action} has already been undone",
                    bool(swept),
                )

            if not undo_table or not str(undo_table).startswith(UNDO_TABLE_PREFIX):
                return (
                    "error",
                    410,
                    "Undo backup table has expired and is no longer available",
                    bool(swept),
                )

            backup_exists = conn.execute(
                "SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND name = ?",
                (undo_table,),
            ).fetchone()
            if backup_exists is None:
                conn.execute(
                    f"UPDATE {log_sql} SET undo_table = NULL WHERE id = :id",
                    {"id": log_id},
                )
                return (
                    "error",
                    410,
                    "Undo backup table has expired and is no longer available",
                    True,
                )

            # Check availability first so a request for an expired backup
            # returns 410 even when another backup remains on the stack.
            top_row = conn.execute(
                f"""
                SELECT id FROM {log_sql}
                WHERE table_name = :table_name AND {_active_undo_filter()}
                ORDER BY id DESC
                LIMIT 1
                """,
                {"table_name": table_name, "now": now_iso},
            ).fetchone()
            if top_row is not None and int(top_row[0]) != int(log_id):
                return (
                    "error",
                    409,
                    f"Undo newer bulk operation #{int(top_row[0])} first before undoing #{int(log_id)}",
                    bool(swept),
                )

            target_cols = json.loads(columns_json)
            pk_cols = json.loads(pk_columns_json)
            backup_pk_cols = json.loads(backup_pk_columns_json)
            self._check_backup(
                conn,
                table_name,
                undo_table,
                orig_action,
                target_cols,
                pk_cols,
                backup_pk_cols,
                after_columns_json,
                row_count,
            )

            before = conn.total_changes
            restored = 0

            if orig_action == "delete":
                use_rowid = pk_cols != backup_pk_cols
                insert_target_cols = (["rowid"] if use_rowid else []) + list(
                    target_cols
                )
                select_backup_cols = (list(backup_pk_cols) if use_rowid else []) + list(
                    target_cols
                )
                select_sql = ", ".join(
                    f"b.{escape_sqlite(c)}" for c in select_backup_cols
                )
                insert_cols_sql = ", ".join(
                    escape_sqlite(c) for c in insert_target_cols
                )
                restore_sql = (
                    f"INSERT OR ABORT INTO {table_sql} ({insert_cols_sql}) "
                    f"SELECT {select_sql} FROM {escape_sqlite(undo_table)} b"
                )
                restored = conn.execute(restore_sql).rowcount
            else:
                restore_sql, restored = _apply_updates(
                    conn,
                    table_sql,
                    pk_cols,
                    target_cols,
                    escape_sqlite(undo_table),
                    backup_pk_cols,
                    target_cols,
                    undo=True,
                )

            if restored != row_count or conn.total_changes - before != row_count:
                raise _UndoConflict(
                    "A trigger or cascading foreign key affected other rows or skipped rows."
                )
            # A trigger or a change in column affinity could alter the restored values.
            self._check_snapshot(
                conn,
                table_name,
                undo_table,
                pk_cols,
                backup_pk_cols,
                target_cols,
                target_cols,
            )
            conn.execute(f"DROP TABLE {escape_sqlite(undo_table)}")
            conn.execute(
                f"""
                UPDATE {log_sql}
                SET undo_table = NULL, undone_at = :undone_at, undone_by = :undone_by
                WHERE id = :id
                """,
                {"undone_at": now_iso, "undone_by": actor_id, "id": log_id},
            )

            # Log the undo operation itself in the permanent audit log
            undo_action = f"undo_{orig_action}"
            undo_log_cursor = conn.execute(
                f"""
                INSERT INTO {log_sql} (
                    action, created_at, expires_at, actor_id, actor_json,
                    table_name, scope_mode, scope_description,
                    operations_json, sql, sql_params_json,
                    columns_json, pk_columns_json, backup_pk_columns_json,
                    row_count, undo_table
                ) VALUES (
                    :action, :created_at, NULL, :actor_id, :actor_json,
                    :table_name, 'undo', :scope_description,
                    :operations_json, :sql, :sql_params_json,
                    :columns_json, :pk_columns_json, :backup_pk_columns_json,
                    :row_count, NULL
                )
                """,
                {
                    "action": undo_action,
                    "created_at": now_iso,
                    "actor_id": actor_id,
                    "actor_json": actor_json,
                    "table_name": table_name,
                    "scope_description": f"undo of #{log_id}",
                    "operations_json": json.dumps(
                        [{"undo_log_id": log_id, "original_action": orig_action}]
                    ),
                    "sql": restore_sql,
                    "sql_params_json": json.dumps(
                        {
                            "undo_log_id": log_id,
                            "restored": restored,
                            "missing": 0,
                        }
                    ),
                    "columns_json": columns_json,
                    "pk_columns_json": pk_columns_json,
                    "backup_pk_columns_json": backup_pk_columns_json,
                    "row_count": int(restored),
                },
            )
            undo_log_id = int(undo_log_cursor.lastrowid)
            return ("ok", orig_action, undo_log_id, restored, target_cols)

        try:
            outcome = await db.execute_write_fn(run_restore, request=request)
        except (_UndoConflict, sqlite3.IntegrityError) as e:
            conflict = (
                e
                if isinstance(e, _UndoConflict)
                else _UndoConflict(
                    "Restoring the original values would violate a table constraint."
                )
            )
            # Undo itself only requires write permission. Showing the preview
            # entry or a conflicting key requires permission to view the table.
            entry = None
            if await self.ds.allowed(
                action="view-table", resource=resource, actor=request.actor
            ):
                entry = await latest_undoable_for_table(
                    self.ds,
                    db,
                    table_name,
                    actor=request.actor,
                    permissions=allowed_map,
                )
                if entry and entry["id"] != raw_log_id:
                    entry = None
            return conflict.response(db, table_name, entry)
        except Exception as e:  # noqa: BLE001
            return Response.error([str(e)], 400)

        if outcome[0] == "error":
            _, status_code, message, had_swept = outcome
            if had_swept:
                await self.ds.refresh_schemas()
            return Response.error([message], status_code)

        _, orig_action, undo_log_id, restored, target_cols = outcome
        await self.ds.refresh_schemas()

        if restored > 0:
            if orig_action == "delete":
                await self.ds.track_event(
                    InsertRowsEvent(
                        actor=request.actor,
                        database=db.name,
                        table=table_name,
                        num_rows=restored,
                        ignore=False,
                        replace=False,
                    )
                )
            else:
                await self.ds.track_event(
                    UpdateRowsEvent(
                        actor=request.actor,
                        database=db.name,
                        table=table_name,
                        num_rows=restored,
                    )
                )

        if body.get("flash"):
            msg = (
                f"Undid bulk {orig_action} #{raw_log_id} — restored "
                f"{restored:,} row{'' if restored == 1 else 's'}."
            )
            self.ds.add_message(request, msg, self.ds.INFO)

        next_undo = await latest_undoable_for_table(
            self.ds, db, table_name, actor=request.actor
        )
        return _json_response(
            {
                "ok": True,
                "action": orig_action,
                "log_id": raw_log_id,
                "undo_log_id": undo_log_id,
                "restored": restored,
                "missing": 0,
                "columns": target_cols,
                "undone_at": now_iso,
                "next_undo": next_undo,
            }
        )


class TableBulkUpdateUndoPreviewView(BaseView):
    """Read-only preview of what undoing the top-of-stack bulk operation will
    restore, plus live expiry countdown and remaining stack depth."""

    name = "table-bulk-update-undo-preview"

    def __init__(self, datasette):
        self.ds = datasette

    async def get(self, request):
        resolved, error_response = await _resolve_and_authorize(
            self.ds,
            request,
            require_view=True,
            any_of_actions=("update-row", "delete-row"),
        )
        if error_response is not None:
            return error_response

        db = resolved.db
        table_name = resolved.table
        now = _utcnow()
        now_iso = _iso_utc(now)

        entry = await latest_undoable_for_table(
            self.ds, db, table_name, actor=request.actor, now_iso=now_iso
        )
        if entry is None:
            return Response.error(
                ["No active undo backup is available for this table"], 404
            )

        requested_id = request.args.get("log_id")
        if requested_id:
            try:
                req_int = int(requested_id)
            except ValueError:
                return Response.error(["Invalid log_id"], 400)
            if req_int != entry["id"]:
                return Response.error(
                    [
                        f"Only the most recent operation (#{entry['id']}) can be undone next"
                    ],
                    409,
                )

        log_sql = escape_sqlite(AUDIT_LOG_TABLE)
        target_cols = entry["columns"]
        undo_table = entry["undo_table"]
        undo_sql = escape_sqlite(undo_table)
        action = entry["action"]
        sample_limit = 15
        time_limit_ms = db.ds.capped_time_limit_ms(PREVIEW_TIME_LIMIT_MS)
        log_cols = await db.table_columns(AUDIT_LOG_TABLE)
        after_field = (
            "after_columns_json" if "after_columns_json" in log_cols else "NULL"
        )

        def read_preview(conn):
            with sqlite_timelimit(conn, time_limit_ms):
                detail = conn.execute(
                    f"SELECT pk_columns_json, backup_pk_columns_json, {after_field} "
                    f"FROM {log_sql} WHERE id = ? AND undo_table = ?",
                    (entry["id"], undo_table),
                ).fetchone()
                if detail is None:
                    raise BulkUpdateError(
                        "This undo backup is no longer available.", 410
                    )
                pk_cols = json.loads(detail[0])
                backup_pk_cols = json.loads(detail[1])
                after_cols = TableBulkUpdateUndoView._check_backup(
                    conn,
                    table_name,
                    undo_table,
                    action,
                    target_cols,
                    pk_cols,
                    backup_pk_cols,
                    detail[2],
                    entry["row_count"],
                )
                if action == "delete":
                    preview_cols = [c for c in target_cols if c not in pk_cols][:5]
                else:
                    preview_cols = target_cols[:6]
                # The check above verified that all current values match the backup.
                sample = backup_pk_cols + preview_cols + (after_cols or [])[:6]
                select = ", ".join(f"b.{escape_sqlite(c)}" for c in sample)
                rows = conn.execute(
                    f"SELECT {select} FROM {undo_sql} b LIMIT {sample_limit + 1}"
                ).fetchall()
                return len(pk_cols), preview_cols, rows

        try:
            n_pks, preview_cols, raw_rows = await db.execute_fn(read_preview)
        except _UndoConflict as e:
            return e.response(db, table_name, entry)
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)
        except sqlite3.DatabaseError as e:
            if e.args == ("interrupted",):
                return Response.error(["Undo preview timed out."], 400)
            return Response.error(
                ["Cannot preview undo because the backup or table changed."], 409
            )

        stack_depth = (
            await db.execute(
                f"""
                SELECT count(*)
                FROM {log_sql}
                WHERE table_name = :table_name
                  AND {_active_undo_filter(has_action="action" in log_cols)}
                """,
                {"table_name": table_name, "now": now_iso},
            )
        ).single_value()

        preview_rows = []
        preview_truncated = len(raw_rows) > sample_limit
        for rec in raw_rows[:sample_limit]:
            pk_display = ", ".join(key_value_display(v) for v in rec[:n_pks])
            if action == "delete":
                values = dict(zip(preview_cols, rec[n_pks:]))
                preview_rows.append({"pk_display": pk_display, "values": values})
            else:
                cells = {}
                for i, c in enumerate(preview_cols):
                    restore_val = rec[n_pks + i]
                    current_val = rec[n_pks + len(preview_cols) + i]
                    cells[c] = {
                        "current": current_val,
                        "restore": restore_val,
                        "changed": type(current_val) is not type(restore_val)
                        or current_val != restore_val,
                    }
                preview_rows.append(
                    {
                        "pk_display": pk_display,
                        "row_exists": True,
                        "cells": cells,
                    }
                )

        return _json_response(
            {
                "ok": True,
                "entry": entry,
                "stack_depth": stack_depth,
                "preview_columns": preview_cols,
                "preview_rows": preview_rows,
                "preview_truncated": preview_truncated,
            }
        )


class TableBulkUpdateHistoryView(BaseView):
    """Returns the permanent bulk-update/delete/undo audit log for a table,
    sweeping any expired ``__undo_*`` backup tables first."""

    name = "table-bulk-update-history"

    def __init__(self, datasette):
        self.ds = datasette

    async def get(self, request):
        resolved, error_response = await _resolve_and_authorize(
            self.ds,
            request,
            require_view=True,
            any_of_actions=("update-row", "delete-row"),
        )
        if error_response is not None:
            return error_response

        db = resolved.db
        table_name = resolved.table

        try:
            limit = int(request.args.get("limit") or HISTORY_DEFAULT_LIMIT)
        except ValueError:
            limit = HISTORY_DEFAULT_LIMIT
        limit = max(1, min(limit, HISTORY_MAX_LIMIT))

        now_iso = _iso_utc(_utcnow())

        has_log = (
            await db.execute(
                "SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND name = ?",
                [AUDIT_LOG_TABLE],
            )
        ).first()
        if not has_log:
            return _json_response(
                {
                    "ok": True,
                    "entries": [],
                    "audit_log_table": AUDIT_LOG_TABLE,
                    "audit_log_url": None,
                }
            )

        # Ensure schema migration + sweep any expired backup tables
        def _sweep(conn):
            _ensure_audit_log_table(conn)
            return cleanup_expired_undo_tables(conn, now_iso)

        swept = await db.execute_write_fn(_sweep)
        if swept:
            await self.ds.refresh_schemas()

        log_sql = escape_sqlite(AUDIT_LOG_TABLE)
        res = await db.execute(
            f"""
            SELECT id, action, created_at, expires_at, actor_id, scope_mode,
                   scope_description, columns_json, row_count, sql,
                   CASE WHEN {_active_undo_filter()} THEN undo_table END AS undo_table,
                   undone_at, undone_by
            FROM {log_sql}
            WHERE table_name = :table_name
            ORDER BY id DESC
            LIMIT :limit
            """,
            {"table_name": table_name, "limit": limit, "now": now_iso},
        )

        entries = []
        top_id = None
        for row in res.rows:
            row_id = int(row["id"])
            action = row["action"] or "update"
            undo_table = row["undo_table"]
            # History is newest first. Only the first retained backup is on top.
            if undo_table and top_id is None:
                top_id = row_id
            is_top = row_id == top_id
            blocked_by_id = top_id if undo_table and not is_top else None
            entries.append(
                {
                    "id": row_id,
                    "action": action,
                    "created_at": row["created_at"],
                    "expires_at": row["expires_at"],
                    "actor_id": row["actor_id"],
                    "scope_mode": row["scope_mode"],
                    "scope_description": row["scope_description"],
                    "columns": json.loads(row["columns_json"]),
                    "row_count": int(row["row_count"]),
                    "sql": row["sql"],
                    "undo_table": undo_table,
                    "undo_available": bool(undo_table) and is_top,
                    "has_backup": bool(undo_table),
                    "is_top_of_stack": is_top,
                    "blocked_by_id": blocked_by_id,
                    "undo_table_url": (
                        self.ds.urls.table(db.name, undo_table) if undo_table else None
                    ),
                    "undone_at": row["undone_at"],
                    "undone_by": row["undone_by"],
                }
            )

        return _json_response(
            {
                "ok": True,
                "entries": entries,
                "audit_log_table": AUDIT_LOG_TABLE,
                "audit_log_url": f"{self.ds.urls.table(db.name, AUDIT_LOG_TABLE)}?table_name={urllib.parse.quote(table_name)}",
            }
        )


class TableBulkUpdateDistinctView(BaseView):
    """Distinct values (including NULL and empty string) with row counts in the
    current bulk-update scope, powering the OpenRefine-style Map Values editor."""

    name = "table-bulk-update-distinct"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        try:
            body = await _read_json_dict(request)
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        resolved, error_response = await _resolve_and_authorize(
            self.ds, request, require_view=True
        )
        if error_response is not None:
            return error_response

        db = resolved.db
        table_name = resolved.table
        column = body.get("column")
        table_columns = await db.table_columns(table_name)
        if not isinstance(column, str) or column not in table_columns:
            return Response.error(["column must be a column of this table"], 400)

        limit = body.get("limit", DISTINCT_DEFAULT_LIMIT)
        if not isinstance(limit, int) or limit < 1:
            limit = DISTINCT_DEFAULT_LIMIT
        limit = min(limit, DISTINCT_MAX_LIMIT)

        pks = await db.primary_keys(table_name)
        pk_cols = ["rowid"] if not pks else list(pks)

        try:
            scope = body.get("scope") or {"mode": "filter", "query_string": ""}
            where_sql, scope_params, _, _, _ = await _build_scope_where(
                self.ds, request, db, table_name, scope, pk_cols
            )
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        col_sql = escape_sqlite(column)
        table_sql = escape_sqlite(table_name)
        where_clause = f" WHERE {where_sql}" if where_sql else ""
        time_limit_ms = db.ds.capped_time_limit_ms(PREVIEW_TIME_LIMIT_MS)

        try:
            results = await db.execute(
                f"SELECT {col_sql} AS val, count(*) AS n "
                f"FROM {table_sql}{where_clause} "
                f"GROUP BY {col_sql} "
                f"ORDER BY n DESC, {col_sql} "
                f"LIMIT {limit + 1}",
                scope_params,
                custom_time_limit=time_limit_ms,
            )
        except QueryInterrupted:
            return Response.error(["Timed out loading distinct values"], 400)
        except (sqlite3.DatabaseError, InvalidSql) as e:
            return Response.error([str(e)], 400)

        rows = list(results.rows)
        truncated = len(rows) > limit
        rows = rows[:limit]
        values = [
            {
                "value": row["val"],
                "is_null": row["val"] is None,
                "count": int(row["n"]),
            }
            for row in rows
        ]
        return _json_response(
            {
                "ok": True,
                "column": column,
                "values": values,
                "truncated": truncated,
            }
        )


def _build_bulk_trigger_url(
    datasette,
    database: str,
    table: str,
    fragment_key: str,
    *,
    payload: dict | None = None,
    filters=None,
    query_string: str | None = None,
) -> str:
    url = str(datasette.urls.table(database, table))
    qs_parts = []
    if query_string:
        cleaned = str(query_string).lstrip("?")
        if cleaned:
            qs_parts.append(cleaned)
    if filters:
        if isinstance(filters, dict):
            pairs = []
            for k, v in filters.items():
                if isinstance(v, (list, tuple)):
                    for item in v:
                        pairs.append((k, item))
                else:
                    pairs.append((k, v))
            qs_parts.append(urllib.parse.urlencode(pairs))
        else:
            qs_parts.append(urllib.parse.urlencode(filters))
    if qs_parts:
        url += "?" + "&".join(qs_parts)
    if payload:
        encoded = urllib.parse.quote(
            json.dumps(
                payload, separators=(",", ":"), default=CustomJSONEncoder().default
            ),
            safe="",
        )
        url += f"#{fragment_key}={encoded}"
    else:
        url += f"#{fragment_key}"
    return url


def bulk_update_url(
    datasette,
    database: str,
    table: str,
    *,
    operations: list[dict] | None = None,
    filters=None,
    query_string: str | None = None,
    pks: list[str] | None = None,
    note: str | None = None,
    title: str | None = None,
) -> str:
    """Build a Datasette table URL that opens the Bulk Update Studio dialog
    pre-populated with the given operations, scope, and optional explanation."""
    payload = {}
    if operations is not None:
        payload["operations"] = operations
    if pks:
        payload["pks"] = list(pks)
    if note:
        payload["note"] = note
    if title:
        payload["title"] = title
    return _build_bulk_trigger_url(
        datasette,
        database,
        table,
        "bulk-update",
        payload=payload or None,
        filters=filters,
        query_string=query_string,
    )


def bulk_delete_url(
    datasette,
    database: str,
    table: str,
    *,
    filters=None,
    query_string: str | None = None,
    pks: list[str] | None = None,
    note: str | None = None,
    title: str | None = None,
) -> str:
    """Build a Datasette table URL that opens the Bulk Delete confirmation
    dialog for the given filtered table or selected PKs."""
    payload = {}
    if pks:
        payload["pks"] = list(pks)
    if note:
        payload["note"] = note
    if title:
        payload["title"] = title
    return _build_bulk_trigger_url(
        datasette,
        database,
        table,
        "bulk-delete",
        payload=payload or None,
        filters=filters,
        query_string=query_string,
    )


class TableUndoExpiryView(BaseView):
    """Extend an active ``__undo_*`` backup table's expiration by 24 hours or
    mark it to never expire (``expires_at = NULL``)."""

    name = "table-undo-expiry"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        from datasette.app import DatabaseNotFound, TableNotFound

        try:
            body = await _read_json_dict(request)
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        action = body.get("action")
        if action not in {"extend_24h", "never_expire"}:
            return Response.error(
                ["action must be 'extend_24h' or 'never_expire'"], 400
            )

        try:
            resolved = await self.ds.resolve_table(request)
        except DatabaseNotFound as e:
            return Response.error([f"Database not found: {e.database_name}"], 404)
        except TableNotFound as e:
            return Response.error([f"Table not found: {e.table}"], 404)

        db = resolved.db
        undo_table = resolved.table
        if not db.is_mutable:
            return Response.error(["Database is immutable"], 403)
        if resolved.is_view or not undo_table.startswith(UNDO_TABLE_PREFIX):
            return Response.error(["Table is not an expiring undo backup table"], 400)

        if not await self.ds.allowed(
            action="view-table",
            resource=TableResource(database=db.name, table=undo_table),
            actor=request.actor,
        ):
            return Response.error(["Permission denied"], 403)

        if not await db.table_exists(AUDIT_LOG_TABLE):
            return Response.error(["Undo backup record not found"], 404)

        log_cols = set(await db.table_columns(AUDIT_LOG_TABLE))
        action_select = "action" if "action" in log_cols else "'update' AS action"
        log_sql = escape_sqlite(AUDIT_LOG_TABLE)
        lookup = (
            await db.execute(
                f"""
                SELECT id, {action_select}, table_name, expires_at
                FROM {log_sql}
                WHERE undo_table = :undo_table
                ORDER BY id DESC
                LIMIT 1
                """,
                {"undo_table": undo_table},
            )
        ).first()
        if lookup is None:
            return Response.error(["Undo backup record not found"], 404)

        source_table = lookup["table_name"]
        orig_action = lookup["action"] or "update"
        required_perm = "delete-row" if orig_action == "delete" else "update-row"
        if not await self.ds.allowed(
            action=required_perm,
            resource=TableResource(database=db.name, table=source_table),
            actor=request.actor,
        ):
            return Response.error(["Permission denied"], 403)

        log_id = int(lookup["id"])
        now = _utcnow()

        def run_update_expiry(conn):
            exists = conn.execute(
                "SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND name = ?",
                (undo_table,),
            ).fetchone()
            if exists is None:
                return ("error", 410, "This undo backup table has already expired")

            row = conn.execute(
                f"SELECT expires_at, undo_table FROM {log_sql} WHERE id = :id",
                {"id": log_id},
            ).fetchone()
            if row is None or row[1] != undo_table:
                return ("error", 410, "This undo backup table is no longer active")

            current_expires = _parse_iso_utc(row[0])
            if action == "never_expire":
                new_expires_iso = None
            else:
                base_dt = (
                    current_expires
                    if (current_expires is not None and current_expires > now)
                    else now
                )
                new_expires_iso = _iso_utc(base_dt + datetime.timedelta(hours=24))

            conn.execute(
                f"UPDATE {log_sql} SET expires_at = :expires_at WHERE id = :id",
                {"expires_at": new_expires_iso, "id": log_id},
            )
            return ("ok", new_expires_iso)

        outcome = await db.execute_write_fn(run_update_expiry, request=request)
        if outcome[0] == "error":
            return Response.error([outcome[2]], outcome[1])

        new_expires_iso = outcome[1]
        seconds_remaining = _seconds_until(new_expires_iso)
        return _json_response(
            {
                "ok": True,
                "log_id": log_id,
                "undo_table": undo_table,
                "expires_at": new_expires_iso,
                "never_expires": new_expires_iso is None,
                "seconds_remaining": seconds_remaining,
                "remaining_text": _format_duration_seconds(seconds_remaining),
            }
        )
