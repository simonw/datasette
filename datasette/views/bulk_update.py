from __future__ import annotations

import asyncio
import contextlib
import datetime
import json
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
    escape_sqlite,
    key_value_display,
    path_from_row_pks,
    sqlite3,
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

AUDIT_LOG_TABLE = "_bulk_update_log"
UNDO_TABLE_PREFIX = "__undo_"
UNDO_EXPIRY_SECONDS = 60 * 60  # 1 hour
UNDO_SWEEP_INTERVAL_SECONDS = 5 * 60  # 5 minutes
UNDO_RESTORE_BATCH_SIZE = 1000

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
    return datetime.datetime.now(datetime.timezone.utc)


def _iso_utc(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_utc(iso_str: str | None) -> datetime.datetime | None:
    if not iso_str:
        return None
    try:
        return datetime.datetime.strptime(iso_str, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.timezone.utc
        )
    except ValueError:
        try:
            dt = datetime.datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=datetime.timezone.utc)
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
    datasette, db_name: str, table_name: str, row_dict: dict
) -> dict:
    table_url = datasette.urls.table(db_name, table_name)
    undo_table = row_dict["undo_table"]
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
        "undo_table_url": datasette.urls.table(db_name, undo_table)
        if undo_table
        else None,
        "audit_log_url": f"{datasette.urls.table(db_name, AUDIT_LOG_TABLE)}?table_name={urllib.parse.quote(table_name)}",
        "undo_path": f"{table_url}/-/bulk-update/undo",
        "preview_path": f"{table_url}/-/bulk-update/undo-preview",
    }


async def latest_undoable_for_table(
    datasette,
    db,
    table_name: str,
    actor=None,
    now_iso: str | None = None,
    *,
    permissions=None,
) -> dict | None:
    """Pure read-only lookup of the top-of-stack undoable bulk operation for
    ``table_name``. Returns None if there is no audit log, the latest
    non-undone bulk operation has expired, or the actor lacks permission."""
    if not db.is_mutable or is_internal_bulk_update_table(table_name):
        return None
    if not await db.table_exists(AUDIT_LOG_TABLE):
        return None

    now_iso = now_iso or _iso_utc(_utcnow())
    log_cols = set(await db.table_columns(AUDIT_LOG_TABLE))
    has_action = "action" in log_cols
    action_select = "action" if has_action else "'update' AS action"
    action_filter = "AND action IN ('update', 'delete')" if has_action else ""

    log_sql = escape_sqlite(AUDIT_LOG_TABLE)
    res = await db.execute(
        f"""
        SELECT id, {action_select}, created_at, expires_at, actor_id,
               scope_description, columns_json, row_count, sql, undo_table
        FROM {log_sql}
        WHERE table_name = :table_name
          {action_filter}
          AND undone_at IS NULL
        ORDER BY id DESC
        LIMIT 1
        """,
        {"table_name": table_name},
    )
    row = res.first()
    if row is None:
        return None

    undo_table = row["undo_table"]
    expires_at = row["expires_at"]
    if (
        not undo_table
        or not str(undo_table).startswith(UNDO_TABLE_PREFIX)
        or (expires_at is not None and expires_at <= now_iso)
    ):
        return None

    if not await db.table_exists(undo_table):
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

    return _format_undo_entry_dict(datasette, db.name, table_name, dict(row))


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
    expired = not never_expires and (seconds_remaining is not None and seconds_remaining <= 0)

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
    conn.execute(
        f"""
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
            row_count INTEGER NOT NULL,
            undo_table TEXT,
            undone_at TEXT,
            undone_by TEXT
        )
        """
    )
    existing_cols = {
        row[1]
        for row in conn.execute(
            f"PRAGMA table_info({escape_sqlite(AUDIT_LOG_TABLE)})"
        ).fetchall()
    }
    if "action" not in existing_cols:
        conn.execute(
            f"ALTER TABLE {escape_sqlite(AUDIT_LOG_TABLE)} "
            "ADD COLUMN action TEXT NOT NULL DEFAULT 'update'"
        )


def cleanup_expired_undo_tables(
    conn, now_iso: str | None = None
) -> list[tuple[int, str]]:
    """Drop any expired ``__undo_*`` backup tables and clear ``undo_table`` in
    ``_bulk_update_log`` while keeping the audit log rows permanently."""
    if not _audit_log_exists(conn):
        return []
    now_iso = now_iso or _iso_utc(_utcnow())
    log_sql = escape_sqlite(AUDIT_LOG_TABLE)
    expired_rows = conn.execute(
        f"SELECT id, undo_table FROM {log_sql} "
        f"WHERE undo_table IS NOT NULL AND expires_at IS NOT NULL AND expires_at <= :now",
        {"now": now_iso},
    ).fetchall()
    swept: list[tuple[int, str]] = []
    for log_id, undo_table in expired_rows:
        if isinstance(undo_table, str) and undo_table.startswith(UNDO_TABLE_PREFIX):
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
    taken = set(target_cols)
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

                        def _sweep(conn):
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
                    except Exception:  # noqa: BLE001
                        continue
                if any_dropped:
                    try:
                        await ds.refresh_schemas()
                    except Exception:  # noqa: BLE001
                        pass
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
    check_fn_name: str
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
                if not dry_run and on_error == "fail":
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

        def _check(value):
            if value is None and not handle_null:
                return 0
            try:
                raw_fn(value)
                return 0
            except Exception as e:  # noqa: BLE001
                tracker["count"] += 1
                if len(tracker["samples"]) < 5:
                    tracker["samples"].append(
                        {"value": value, "error": str(e)}
                    )
                return 1

        return _udf, _check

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
            udf_fn, check_fn = _make_udf(binding, tracker)
            conn.create_function(binding.fn_name, 1, udf_fn)
            registered_names.append(binding.fn_name)
            if dry_run:
                conn.create_function(binding.check_fn_name, 1, check_fn)
                registered_names.append(binding.check_fn_name)
        yield error_trackers
        if not dry_run and fatal_error[0] is not None:
            raise BulkUpdateError(fatal_error[0], status=400)
    finally:
        for name in registered_names:
            try:
                conn.create_function(name, 1, None)
            except Exception:  # noqa: BLE001
                pass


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

    def compile_converter(column: str, col_sql: str, conv_name: str, raw_options, on_error: str):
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
        check_fn_name = f"_bu_conv_check_{c_idx}"
        try:
            raw_fn = converter.make_converter(validated_opts)
        except Exception as e:  # noqa: BLE001
            raise BulkUpdateError(f"Invalid converter configuration: {e}")
        opts_summary = ", ".join(
            f"{k}={json.dumps(v)}" for k, v in validated_opts.items()
        )
        comment_args = f"{opts_summary}, on_error={json.dumps(on_error)}" if opts_summary else f"on_error={json.dumps(on_error)}"
        binding = _PythonConverterBinding(
            fn_name=fn_name,
            check_fn_name=check_fn_name,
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
    return where_sql, dict(filter_params), False, "filter", description or "filtered rows"


def _format_update_sql(
    table_name: str,
    compiled_ops: list[_CompiledOp],
    where_sql: str,
    *,
    include_comments: bool = False,
) -> str:
    set_lines = [
        f"  {escape_sqlite(op.column)} = {op.expr_sql}" for op in compiled_ops
    ]
    sql = f"UPDATE {escape_sqlite(table_name)}\nSET\n" + ",\n".join(set_lines)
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


def _changed_predicate(compiled_ops: list[_CompiledOp]) -> str:
    checks = [
        f"({escape_sqlite(op.column)} IS NOT ({op.expr_sql}))" for op in compiled_ops
    ]
    return " OR ".join(checks)


def _combine_where(*clauses: str) -> str:
    active = [c for c in clauses if c]
    if not active:
        return ""
    if len(active) == 1:
        return active[0]
    return " AND ".join(f"({c})" for c in active)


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
    elif required_action:
        if not await datasette.allowed(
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


class TableBulkUpdateView(BaseView):
    name = "table-bulk-update"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        try:
            body = await _read_json_dict(request)
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        dry_run = bool(body.get("dry_run", False))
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
        python_bindings = [
            op.python_binding
            for op in compiled_ops
            if op.python_binding is not None
        ]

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

        changed_pred = _changed_predicate(compiled_ops)
        where_changed = _combine_where(where_sql, changed_pred)
        scoped_where_clause = f" WHERE {where_sql}" if where_sql else ""
        changed_where_clause = f" WHERE {where_changed}" if where_changed else ""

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
                changed_where_clause=changed_where_clause,
                is_unfiltered=is_unfiltered,
                scope_description=scope_description,
                body=body,
            )

        # Execution path
        if is_unfiltered and not body.get("confirm_all_rows"):
            return Response.error(
                ["Updating all rows without filters requires confirm_all_rows: true"],
                400,
            )

        # Validate Datasette column types against affected new values before writing
        ct_map = await self.ds.get_column_types(db.name, table_name)
        if ct_map:
            targeted_ct_cols = [op for op in compiled_ops if op.column in ct_map]
            if targeted_ct_cols:
                select_new = ", ".join(
                    f"({op.expr_sql}) AS {escape_sqlite(op.column)}"
                    for op in targeted_ct_cols
                )
                ct_sql = f"SELECT DISTINCT {select_new} FROM {table_sql}{changed_where_clause} LIMIT 500"
                try:
                    if python_bindings:
                        def _read_ct(conn):
                            with _with_python_converters(conn, python_bindings, dry_run=False):
                                cur = conn.execute(ct_sql, all_params)
                                cols = [d[0] for d in cur.description]
                                return [dict(zip(cols, r)) for r in cur.fetchall()]

                        sample_dicts = await db.execute_fn(_read_ct)
                    else:
                        check_res = await db.execute(ct_sql, all_params)
                        sample_dicts = [dict(row) for row in check_res.rows]
                except (BulkUpdateError, sqlite3.DatabaseError, InvalidSql) as e:
                    msg = e.message if isinstance(e, BulkUpdateError) else str(e)
                    return Response.error([msg], 400)
                ct_errors = await _validate_column_types(
                    self.ds, db.name, table_name, sample_dicts
                )
                if ct_errors:
                    return Response.error(ct_errors[:10], 400)

        target_cols = [op.column for op in compiled_ops]
        backup_pk_cols = _backup_pk_columns(pk_cols, use_rowid, target_cols)
        backup_select_parts = []
        for src_pk, dst_pk in zip(pk_cols, backup_pk_cols):
            if src_pk == dst_pk:
                backup_select_parts.append(escape_sqlite(src_pk))
            else:
                backup_select_parts.append(
                    f"{escape_sqlite(src_pk)} AS {escape_sqlite(dst_pk)}"
                )
        backup_select_parts.extend(escape_sqlite(col) for col in target_cols)
        backup_select_sql = ", ".join(backup_select_parts)

        exec_update_sql = _format_update_sql(table_name, compiled_ops, where_changed)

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
            check_structured_write_table(conn, table_name)
            swept = cleanup_expired_undo_tables(conn, now_iso)
            with _with_python_converters(conn, python_bindings, dry_run=False):
                scope_count = conn.execute(
                    f"SELECT count(*) FROM {table_sql}{scoped_where_clause}",
                    all_params,
                ).fetchone()[0]
                changed_count = conn.execute(
                    f"SELECT count(*) FROM {table_sql}{changed_where_clause}",
                    all_params,
                ).fetchone()[0]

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
                    conn.execute(
                        f"CREATE TABLE {escape_sqlite(undo_table)} AS "
                        f"SELECT {backup_select_sql} FROM {table_sql}{changed_where_clause}",
                        all_params,
                    )
                    conn.execute(
                        f"UPDATE {log_sql} SET undo_table = :undo_table WHERE id = :id",
                        {"undo_table": undo_table, "id": log_id},
                    )
                    cursor = conn.execute(exec_update_sql, all_params)
                    updated = cursor.rowcount
                    if updated != changed_count:
                        conn.execute(
                            f"UPDATE {log_sql} SET row_count = :row_count WHERE id = :id",
                            {"row_count": int(updated), "id": log_id},
                        )

                return scope_count, updated, log_id, undo_table, bool(swept)

        try:
            scope_count, updated, log_id, undo_table, had_swept = (
                await db.execute_write_fn(run_bulk_update, request=request)
            )
        except Exception as e:  # noqa: BLE001
            return Response.error([str(e)], 400)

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
            await latest_undoable_for_table(self.ds, db, table_name, actor=request.actor)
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
        changed_where_clause: str,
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
        python_bindings = [
            op.python_binding
            for op in compiled_ops
            if op.python_binding is not None
        ]

        agg_parts = ["count(*) AS _scope_count"]
        agg_parts.append(
            f"coalesce(sum(CASE WHEN {_changed_predicate(compiled_ops)} THEN 1 ELSE 0 END), 0) AS _changed_count"
        )
        for idx, op in enumerate(compiled_ops):
            col_sql = escape_sqlite(op.column)
            agg_parts.append(
                f"coalesce(sum(CASE WHEN {col_sql} IS NOT ({op.expr_sql}) THEN 1 ELSE 0 END), 0) AS _chg_{idx}"
            )
            agg_parts.append(
                f"coalesce(sum(CASE WHEN {col_sql} IS NOT NULL AND ({op.expr_sql}) IS NULL THEN 1 ELSE 0 END), 0) AS _to_null_{idx}"
            )
            if column_details_map[op.column].notnull:
                agg_parts.append(
                    f"coalesce(sum(CASE WHEN ({op.expr_sql}) IS NULL THEN 1 ELSE 0 END), 0) AS _nn_viol_{idx}"
                )
            if op.python_binding is not None:
                agg_parts.append(
                    f"coalesce(sum({op.python_binding.check_fn_name}({col_sql})), 0) AS _conv_err_{idx}"
                )

        stats_sql = (
            f"SELECT {', '.join(agg_parts)} FROM {table_sql}{scoped_where_clause}"
        )

        table_label = await db.table_label(table_name)
        label_cols = []
        if table_label is not None:
            for lc in getattr(table_label, "columns", None) or (
                [table_label.column] if getattr(table_label, "column", None) else []
            ):
                if lc in column_details_map and lc not in pk_cols:
                    label_cols.append(lc)

        select_parts = [
            f"{escape_sqlite(pk)} AS _pk_{i}" for i, pk in enumerate(pk_cols)
        ]
        for i, lc in enumerate(label_cols):
            select_parts.append(f"{escape_sqlite(lc)} AS _lbl_{i}")
        for idx, op in enumerate(compiled_ops):
            col_sql = escape_sqlite(op.column)
            select_parts.append(f"{col_sql} AS _old_{idx}")
            select_parts.append(f"({op.expr_sql}) AS _new_{idx}")
            select_parts.append(
                f"CASE WHEN {col_sql} IS NOT ({op.expr_sql}) THEN 1 ELSE 0 END AS _diff_{idx}"
            )

        preview_where = changed_where_clause if changed_only else scoped_where_clause
        order_by = ", ".join(escape_sqlite(pk) for pk in pk_cols)
        preview_sql = (
            f"SELECT {', '.join(select_parts)} FROM {table_sql}"
            f"{preview_where} ORDER BY {order_by} LIMIT {preview_limit + 1}"
        )

        conversion_errors = []
        try:
            if python_bindings:
                def _run_dry_with_python(conn):
                    with _with_python_converters(conn, python_bindings, dry_run=True) as trackers:
                        s_cur = conn.execute(stats_sql, all_params)
                        s_cols = [d[0] for d in s_cur.description]
                        s_row = dict(zip(s_cols, s_cur.fetchone()))

                        p_cur = conn.execute(preview_sql, all_params)
                        p_cols = [d[0] for d in p_cur.description]
                        p_rows = [dict(zip(p_cols, r)) for r in p_cur.fetchall()]
                        c_errs = [
                            t for t in trackers.values() if t["count"] > 0
                        ]
                        return s_row, p_rows, c_errs

                stats_row, raw_preview_rows, conversion_errors = await db.execute_fn(
                    _run_dry_with_python
                )
            else:
                stats_res = await db.execute(
                    stats_sql, all_params, custom_time_limit=time_limit_ms
                )
                stats_row = stats_res.first()
                preview_res = await db.execute(
                    preview_sql, all_params, custom_time_limit=time_limit_ms
                )
                raw_preview_rows = list(preview_res.rows)
        except QueryInterrupted:
            return Response.error(
                ["Preview timed out on this table; try narrowing your filters"],
                400,
            )
        except (sqlite3.DatabaseError, InvalidSql) as e:
            return Response.error([str(e)], 400)

        scope_count = int(stats_row["_scope_count"] or 0)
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
            pk_dict = {pk: row[f"_pk_{i}"] for i, pk in enumerate(pk_cols)}
            pk_vals = [pk_dict[pk] for pk in pk_cols]
            pk_path = path_from_row_pks(
                pk_dict, pk_cols, use_rowid, typed_columns=typed_cols
            )
            pk_display = ", ".join(key_value_display(v) for v in pk_vals)

            label_row = dict(pk_dict)
            for i, lc in enumerate(label_cols):
                label_row[lc] = row[f"_lbl_{i}"]
            for idx, op in enumerate(compiled_ops):
                label_row[op.column] = row[f"_old_{idx}"]
            row_label = (
                row_label_from_table_label(label_row, table_label)
                if table_label is not None
                else None
            )

            cells = {}
            row_changed = False
            new_row_dict = {}
            for idx, op in enumerate(compiled_ops):
                old_val = row[f"_old_{idx}"]
                new_val = row[f"_new_{idx}"]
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

        dry_run = bool(body.get("dry_run", False))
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
        column_details_map = {col.name: col for col in column_details}
        writable_cols = [
            col.name
            for col in column_details
            if not (col.hidden or col.generated)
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

        if is_unfiltered and not body.get("confirm_all_rows"):
            return Response.error(
                ["Deleting all rows without filters requires confirm_all_rows: true"],
                400,
            )

        backup_pk_cols = _backup_pk_columns(pk_cols, use_rowid, writable_cols)
        backup_select_parts = []
        if use_rowid:
            backup_select_parts.append(
                f"{escape_sqlite('rowid')} AS {escape_sqlite(backup_pk_cols[0])}"
            )
        backup_select_parts.extend(escape_sqlite(col) for col in writable_cols)
        backup_select_sql = ", ".join(backup_select_parts)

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
            scope_count = conn.execute(
                f"SELECT count(*) FROM {table_sql}{scoped_where_clause}",
                scope_params,
            ).fetchone()[0]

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
                    f"CREATE TABLE {escape_sqlite(undo_table)} AS "
                    f"SELECT {backup_select_sql} FROM {table_sql}{scoped_where_clause}",
                    scope_params,
                )
                conn.execute(
                    f"UPDATE {log_sql} SET undo_table = :undo_table WHERE id = :id",
                    {"undo_table": undo_table, "id": log_id},
                )
                cursor = conn.execute(delete_sql, scope_params)
                deleted = cursor.rowcount
                if deleted != scope_count:
                    conn.execute(
                        f"UPDATE {log_sql} SET row_count = :row_count WHERE id = :id",
                        {"row_count": int(deleted), "id": log_id},
                    )
            return scope_count, deleted, log_id, undo_table, bool(swept)

        try:
            scope_count, deleted, log_id, undo_table, had_swept = (
                await db.execute_write_fn(run_bulk_delete, request=request)
            )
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
            await latest_undoable_for_table(self.ds, db, table_name, actor=request.actor)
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

        try:
            count_res = await db.execute(
                f"SELECT count(*) AS _scope_count FROM {table_sql}{scoped_where_clause}",
                scope_params,
                custom_time_limit=time_limit_ms,
            )
        except QueryInterrupted:
            return Response.error(
                ["Preview timed out on this table; try narrowing your filters"], 400
            )
        except (sqlite3.DatabaseError, InvalidSql) as e:
            return Response.error([str(e)], 400)

        scope_count = int(count_res.first()["_scope_count"] or 0)

        # Pick up to 5 non-PK columns to preview alongside the row PK/label
        pk_set = set(pk_cols)
        preview_cols = [c for c in writable_cols if c not in pk_set][:5]

        table_label = await db.table_label(table_name)
        label_cols = []
        if table_label is not None:
            for lc in getattr(table_label, "columns", None) or (
                [table_label.column] if getattr(table_label, "column", None) else []
            ):
                if lc in column_details_map and lc not in pk_cols and lc not in preview_cols:
                    label_cols.append(lc)

        select_parts = [
            f"{escape_sqlite(pk)} AS _pk_{i}" for i, pk in enumerate(pk_cols)
        ]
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
        incoming_warnings = []
        try:
            _, incoming_fks = await db.get_all_foreign_keys()
            for fk in incoming_fks.get(table_name, []):
                other_table = fk.get("other_table")
                other_col = fk.get("other_column")
                if other_table and not is_internal_bulk_update_table(other_table):
                    incoming_warnings.append(f"{other_table}.{other_col}")
        except Exception:  # noqa: BLE001
            pass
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


class TableBulkUpdateUndoView(BaseView):
    name = "table-bulk-update-undo"

    def __init__(self, datasette):
        self.ds = datasette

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
                       backup_pk_columns_json, undo_table, undone_at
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

            # Enforce strict per-table LIFO undo order so an older backup
            # cannot clobber a newer bulk update or delete.
            top_row = conn.execute(
                f"""
                SELECT id FROM {log_sql}
                WHERE table_name = :table_name
                  AND action IN ('update', 'delete')
                  AND undone_at IS NULL
                ORDER BY id DESC
                LIMIT 1
                """,
                {"table_name": table_name},
            ).fetchone()
            if top_row is not None and int(top_row[0]) != int(log_id):
                return (
                    "error",
                    409,
                    f"Undo newer bulk operation #{int(top_row[0])} first before undoing #{int(log_id)}",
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

            target_cols = json.loads(columns_json)
            pk_cols = json.loads(pk_columns_json)
            backup_pk_cols = json.loads(backup_pk_columns_json)

            restored = 0
            missing = 0

            if orig_action == "delete":
                use_rowid = pk_cols == ["rowid"]
                insert_target_cols = (["rowid"] if use_rowid else []) + list(target_cols)
                select_backup_cols = (list(backup_pk_cols) if use_rowid else []) + list(
                    target_cols
                )
                select_sql = ", ".join(escape_sqlite(c) for c in select_backup_cols)
                insert_cols_sql = ", ".join(escape_sqlite(c) for c in insert_target_cols)
                placeholders = ", ".join(
                    f":_v_{i}" for i in range(len(insert_target_cols))
                )
                restore_sql = (
                    f"INSERT OR IGNORE INTO {table_sql} ({insert_cols_sql}) "
                    f"VALUES ({placeholders})"
                )
                read_cursor = conn.execute(
                    f"SELECT {select_sql} FROM {escape_sqlite(undo_table)}"
                )
                while True:
                    batch = read_cursor.fetchmany(UNDO_RESTORE_BATCH_SIZE)
                    if not batch:
                        break
                    for rec in batch:
                        params = {f"_v_{i}": rec[i] for i in range(len(insert_target_cols))}
                        u_cursor = conn.execute(restore_sql, params)
                        if u_cursor.rowcount > 0:
                            restored += u_cursor.rowcount
                        else:
                            missing += 1
            else:
                select_cols = ", ".join(
                    [escape_sqlite(col) for col in backup_pk_cols]
                    + [escape_sqlite(col) for col in target_cols]
                )
                set_clause = ", ".join(
                    f"{escape_sqlite(col)} = :_set_{i}"
                    for i, col in enumerate(target_cols)
                )
                pk_where = " AND ".join(
                    f"{escape_sqlite(pk)} IS :_pk_{i}" for i, pk in enumerate(pk_cols)
                )
                restore_sql = f"UPDATE {table_sql} SET {set_clause} WHERE {pk_where}"

                n_pks = len(pk_cols)
                read_cursor = conn.execute(
                    f"SELECT {select_cols} FROM {escape_sqlite(undo_table)}"
                )
                while True:
                    batch = read_cursor.fetchmany(UNDO_RESTORE_BATCH_SIZE)
                    if not batch:
                        break
                    for rec in batch:
                        params = {f"_pk_{i}": rec[i] for i in range(n_pks)}
                        for i in range(len(target_cols)):
                            params[f"_set_{i}"] = rec[n_pks + i]
                        u_cursor = conn.execute(restore_sql, params)
                        if u_cursor.rowcount > 0:
                            restored += u_cursor.rowcount
                        else:
                            missing += 1

            conn.execute(f"DROP TABLE IF EXISTS {escape_sqlite(undo_table)}")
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
                            "missing": missing,
                        }
                    ),
                    "columns_json": columns_json,
                    "pk_columns_json": pk_columns_json,
                    "backup_pk_columns_json": backup_pk_columns_json,
                    "row_count": int(restored),
                },
            )
            undo_log_id = int(undo_log_cursor.lastrowid)
            return ("ok", orig_action, undo_log_id, restored, missing, target_cols)

        try:
            outcome = await db.execute_write_fn(run_restore, request=request)
        except Exception as e:  # noqa: BLE001
            return Response.error([str(e)], 400)

        if outcome[0] == "error":
            _, status_code, message, had_swept = outcome
            if had_swept:
                await self.ds.refresh_schemas()
            return Response.error([message], status_code)

        _, orig_action, undo_log_id, restored, missing, target_cols = outcome
        await self.ds.refresh_schemas()

        if restored > 0:
            if orig_action == "delete":
                await self.ds.track_event(
                    InsertRowsEvent(
                        actor=request.actor,
                        database=db.name,
                        table=table_name,
                        num_rows=restored,
                        ignore=True,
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
                f"{restored:,} row{'' if restored == 1 else 's'}"
                + (
                    f" ({missing:,} skipped)"
                    if missing
                    else ""
                )
                + "."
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
                "missing": missing,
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
                    [f"Only the most recent operation (#{entry['id']}) can be undone next"],
                    409,
                )

        log_sql = escape_sqlite(AUDIT_LOG_TABLE)
        detail_row = (
            await db.execute(
                f"""
                SELECT pk_columns_json, backup_pk_columns_json
                FROM {log_sql}
                WHERE id = :id
                """,
                {"id": entry["id"]},
            )
        ).first()
        pk_cols = json.loads(detail_row["pk_columns_json"])
        backup_pk_cols = json.loads(detail_row["backup_pk_columns_json"])
        target_cols = entry["columns"]
        undo_table = entry["undo_table"]
        undo_sql = escape_sqlite(undo_table)
        table_sql = escape_sqlite(table_name)
        action = entry["action"]

        # Count how many unexpired non-undone operations sit on the stack
        stack_rows = (
            await db.execute(
                f"""
                SELECT id, undo_table, expires_at
                FROM {log_sql}
                WHERE table_name = :table_name
                  AND action IN ('update', 'delete')
                  AND undone_at IS NULL
                ORDER BY id DESC
                LIMIT 20
                """,
                {"table_name": table_name},
            )
        ).rows
        stack_depth = 0
        for sr in stack_rows:
            if (
                sr["undo_table"]
                and (sr["expires_at"] is None or sr["expires_at"] > now_iso)
            ):
                stack_depth += 1
            else:
                break

        sample_limit = 15
        preview_rows = []
        preview_truncated = False

        if action == "delete":
            pk_set = set(pk_cols)
            use_rowid = pk_cols == ["rowid"]
            preview_cols = [c for c in target_cols if c not in pk_set][:5]
            select_cols = [
                f"{escape_sqlite(bpk)} AS _pk_{i}"
                for i, bpk in enumerate(backup_pk_cols)
            ] + [
                f"{escape_sqlite(c)} AS _col_{i}"
                for i, c in enumerate(preview_cols)
            ]
            raw_rows = list(
                (
                    await db.execute(
                        f"SELECT {', '.join(select_cols)} FROM {undo_sql} LIMIT {sample_limit + 1}"
                    )
                ).rows
            )
            preview_truncated = len(raw_rows) > sample_limit
            for rec in raw_rows[:sample_limit]:
                pk_vals = [rec[f"_pk_{i}"] for i in range(len(pk_cols))]
                pk_display = ", ".join(key_value_display(v) for v in pk_vals)
                values = {c: rec[f"_col_{i}"] for i, c in enumerate(preview_cols)}
                preview_rows.append({"pk_display": pk_display, "values": values})
        else:
            preview_cols = list(target_cols)[:6]
            select_cols = [
                f"{escape_sqlite(bpk)} AS _pk_{i}"
                for i, bpk in enumerate(backup_pk_cols)
            ] + [
                f"{escape_sqlite(c)} AS _old_{i}"
                for i, c in enumerate(preview_cols)
            ]
            raw_rows = list(
                (
                    await db.execute(
                        f"SELECT {', '.join(select_cols)} FROM {undo_sql} LIMIT {sample_limit + 1}"
                    )
                ).rows
            )
            preview_truncated = len(raw_rows) > sample_limit
            pk_where = " AND ".join(
                f"{escape_sqlite(pk)} IS :_pk_{i}" for i, pk in enumerate(pk_cols)
            )
            cur_select = ", ".join(escape_sqlite(c) for c in preview_cols)
            for rec in raw_rows[:sample_limit]:
                pk_vals = [rec[f"_pk_{i}"] for i in range(len(pk_cols))]
                pk_display = ", ".join(key_value_display(v) for v in pk_vals)
                cur_row = (
                    await db.execute(
                        f"SELECT {cur_select} FROM {table_sql} WHERE {pk_where} LIMIT 1",
                        {f"_pk_{i}": v for i, v in enumerate(pk_vals)},
                    )
                ).first()
                cells = {}
                for i, c in enumerate(preview_cols):
                    restore_val = rec[f"_old_{i}"]
                    current_val = cur_row[i] if cur_row is not None else None
                    cells[c] = {
                        "current": current_val,
                        "restore": restore_val,
                        "changed": cur_row is not None and current_val != restore_val,
                    }
                preview_rows.append(
                    {
                        "pk_display": pk_display,
                        "row_exists": cur_row is not None,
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
                   undo_table, undone_at, undone_by
            FROM {log_sql}
            WHERE table_name = :table_name
            ORDER BY id DESC
            LIMIT :limit
            """,
            {"table_name": table_name, "limit": limit},
        )

        # Identify top-of-stack non-undone update/delete entry for LIFO enforcement
        top_row = (
            await db.execute(
                f"""
                SELECT id FROM {log_sql}
                WHERE table_name = :table_name
                  AND action IN ('update', 'delete')
                  AND undone_at IS NULL
                ORDER BY id DESC
                LIMIT 1
                """,
                {"table_name": table_name},
            )
        ).first()
        top_id = int(top_row["id"]) if top_row is not None else None

        entries = []
        for row in res.rows:
            row_id = int(row["id"])
            action = row["action"] or "update"
            undo_table = row["undo_table"]
            is_mutation = action in {"update", "delete"}
            is_top = is_mutation and row_id == top_id
            blocked_by_id = (
                top_id
                if (is_mutation and undo_table and top_id is not None and row_id != top_id)
                else None
            )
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
            json.dumps(payload, separators=(",", ":"), default=CustomJSONEncoder().default),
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
