from __future__ import annotations

import collections
import json
import math
import re
import secrets
import time
import urllib.parse
from dataclasses import dataclass

from datasette.column_types import SQLiteType
from datasette.database import QueryInterrupted
from datasette.events import UpdateRowsEvent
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

PREVIEW_DEFAULT_LIMIT = 25
PREVIEW_MAX_LIMIT = 100
UNDO_MAX_ROWS = 5000
UNDO_MAX_ENTRIES = 20
UNDO_TTL_SECONDS = 30 * 60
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


@dataclass
class _UndoEntry:
    token: str
    database: str
    table: str
    actor: dict | None
    pk_cols: list[str]
    target_cols: list[str]
    rows: list[tuple[list, dict]]
    created_at: float


class _BulkUpdateUndoStore:
    def __init__(
        self,
        max_entries: int = UNDO_MAX_ENTRIES,
        ttl_seconds: int = UNDO_TTL_SECONDS,
    ):
        self._entries: collections.OrderedDict[str, _UndoEntry] = (
            collections.OrderedDict()
        )
        self._max_entries = max_entries
        self._ttl_seconds = ttl_seconds

    def _prune(self):
        now = time.monotonic()
        expired = [
            token
            for token, entry in self._entries.items()
            if now - entry.created_at > self._ttl_seconds
        ]
        for token in expired:
            self._entries.pop(token, None)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def put(
        self,
        *,
        database: str,
        table: str,
        actor: dict | None,
        pk_cols: list[str],
        target_cols: list[str],
        rows: list[tuple[list, dict]],
    ) -> str:
        self._prune()
        token = secrets.token_urlsafe(24)
        self._entries[token] = _UndoEntry(
            token=token,
            database=database,
            table=table,
            actor=actor,
            pk_cols=list(pk_cols),
            target_cols=list(target_cols),
            rows=rows,
            created_at=time.monotonic(),
        )
        self._prune()
        return token

    def pop(
        self, token: str, *, database: str, table: str, actor: dict | None
    ) -> _UndoEntry | None:
        self._prune()
        entry = self._entries.get(token)
        if entry is None:
            return None
        if (
            entry.database != database
            or entry.table != table
            or entry.actor != actor
        ):
            return None
        return self._entries.pop(token, None)


def _undo_store(datasette) -> _BulkUpdateUndoStore:
    store = getattr(datasette, "_bulk_update_undo_store", None)
    if store is None:
        store = _BulkUpdateUndoStore()
        datasette._bulk_update_undo_store = store
    return store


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
            num = int(raw.strip()) if re.fullmatch(r"[+-]?\d+", raw.strip()) else float(raw.strip())
        except ValueError:
            raise BulkUpdateError(f"{label} must be a valid number")
    else:
        raise BulkUpdateError(f"{label} must be a number")
    if isinstance(num, float) and not math.isfinite(num):
        raise BulkUpdateError(f"{label} must be a finite number")
    return num


def _compile_template(template: str, all_columns: set[str], params: dict, next_idx: list[int]) -> str:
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
                raise BulkUpdateError(
                    f"Template references unknown column: {ref_col}"
                )
            parts.append(f"coalesce(CAST({escape_sqlite(ref_col)} AS TEXT), '')")
        pos = match.end()

    if pos < len(template):
        literal = template[pos:]
        p = _param_name(next_idx[0])
        next_idx[0] += 1
        params[p] = literal
        parts.append(f":{p}")

    # Check for unbalanced single braces outside matched tokens
    stripped_literals = _TEMPLATE_TOKEN_RE.sub("", template)
    if "{" in stripped_literals or "}" in stripped_literals:
        raise BulkUpdateError(
            "Template has an unclosed brace; use {{ or }} for literal braces"
        )

    return " || ".join(parts) if parts else "''"


@dataclass
class _CompiledOp:
    column: str
    op: str
    expr_sql: str
    uses_custom_sql: bool = False


def _compile_operations(
    raw_ops,
    column_details_map: dict,
    all_columns: set[str],
    pk_set: set[str],
) -> tuple[list[_CompiledOp], dict]:
    if not isinstance(raw_ops, list) or not raw_ops:
        raise BulkUpdateError("At least one update operation is required")
    if len(raw_ops) > 50:
        raise BulkUpdateError("Too many operations in a single bulk update")

    compiled: list[_CompiledOp] = []
    seen_columns: set[str] = set()
    params: dict = {}
    next_idx = [0]

    def alloc_param(val):
        p = _param_name(next_idx[0])
        next_idx[0] += 1
        params[p] = val
        return f":{p}"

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

        elif op == "trim":
            side = item.get("side", "both")
            fn = {"both": "trim", "left": "ltrim", "right": "rtrim"}.get(side)
            if not fn:
                raise BulkUpdateError(f"Invalid trim side: {side!r}")
            expr_sql = f"{fn}({col_sql})"

        elif op == "lower":
            expr_sql = f"lower({col_sql})"

        elif op == "upper":
            expr_sql = f"upper({col_sql})"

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
            expr_sql = (
                f"CASE WHEN {col_sql} IS NULL THEN NULL ELSE {inner} END"
            )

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
                else_val = _coerce_value_for_column(
                    item.get("else_value"), col_detail
                )
                else_sql = "NULL" if else_val is None else alloc_param(else_val)
            else:
                raise BulkUpdateError(f"Invalid else_mode: {else_mode!r}")

            if when_clauses:
                expr_sql = (
                    "CASE " + " ".join(when_clauses) + f" ELSE {else_sql} END"
                )
            else:
                expr_sql = else_sql

        elif op == "sql":
            expression = item.get("expression")
            if not isinstance(expression, str) or not expression.strip():
                raise BulkUpdateError(
                    f"SQL expression cannot be empty for column {column!r}"
                )
            if ";" in expression:
                raise BulkUpdateError(
                    "SQL expression cannot contain semicolons"
                )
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
            )
        )

    return compiled, params


async def _validate_custom_sql(
    datasette, db, table_name: str, update_sql: str, params: dict, actor
):
    if not await datasette.allowed(
        action="execute-sql",
        resource=DatabaseResource(database=db.name),
        actor=actor,
    ):
        raise BulkUpdateError(
            "Permission denied: custom SQL expressions require execute-sql permission",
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
    """Build (where_sql, params, is_unfiltered, scope_description)."""
    if not isinstance(scope, dict):
        raise BulkUpdateError("scope must be an object")
    mode = scope.get("mode", "filter")
    if mode not in {"filter", "pks", "all"}:
        raise BulkUpdateError(f"Invalid scope mode: {mode!r}")

    if mode == "all":
        return "", {}, True, "all rows in table"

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
                raise BulkUpdateError(
                    "Row identifier does not match table primary key"
                )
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
        return "", {}, True, "all rows in table"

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
        return "", {}, True, "all rows in table"

    where_sql = " AND ".join(f"({clause})" for clause in where_clauses)
    description = filters.human_description_en(
        extra=extra_human_descriptions
        + [
            ew["text"]
            for ew in extra_context.get("extra_wheres_for_ui", [])
        ]
    )
    return where_sql, dict(filter_params), False, description or "filtered rows"


def _format_update_sql(
    table_name: str,
    compiled_ops: list[_CompiledOp],
    where_sql: str,
) -> str:
    set_lines = [
        f"  {escape_sqlite(op.column)} = {op.expr_sql}" for op in compiled_ops
    ]
    sql = f"UPDATE {escape_sqlite(table_name)}\nSET\n" + ",\n".join(set_lines)
    if where_sql:
        sql += f"\nWHERE {where_sql}"
    return sql


def _changed_predicate(compiled_ops: list[_CompiledOp]) -> str:
    checks = [
        f"({escape_sqlite(op.column)} IS NOT ({op.expr_sql}))"
        for op in compiled_ops
    ]
    return " OR ".join(checks)


def _combine_where(*clauses: str) -> str:
    active = [c for c in clauses if c]
    if not active:
        return ""
    if len(active) == 1:
        return active[0]
    return " AND ".join(f"({c})" for c in active)


async def _resolve_and_authorize(datasette, request, *, require_view: bool):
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

    if not await datasette.allowed(
        action="update-row", resource=resource, actor=request.actor
    ):
        return None, Response.error(["Permission denied"], 403)

    if require_view and not await datasette.allowed(
        action="view-table", resource=resource, actor=request.actor
    ):
        return None, Response.error(["Permission denied"], 403)

    if not db.is_mutable:
        return None, Response.error(["Database is immutable"], 403)

    if resolved.is_view:
        return None, Response.error(["Cannot bulk update a view"], 400)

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
        # Preview or reading/filtering rows always requires view-table so
        # update-row alone cannot disclose table contents.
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

        try:
            compiled_ops, op_params = _compile_operations(
                body.get("operations"),
                column_details_map,
                all_columns,
                pk_set,
            )
            scope = body.get("scope") or {"mode": "filter", "query_string": ""}
            where_sql, scope_params, is_unfiltered, scope_description = (
                await _build_scope_where(
                    self.ds, request, db, table_name, scope, pk_cols
                )
            )
        except BulkUpdateError as e:
            return Response.error([e.message], e.status)

        all_params = {**scope_params, **op_params}
        update_sql = _format_update_sql(table_name, compiled_ops, where_sql)

        if any(op.uses_custom_sql for op in compiled_ops):
            try:
                await _validate_custom_sql(
                    self.ds, db, table_name, update_sql, all_params, request.actor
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
                [
                    "Updating all rows without filters requires confirm_all_rows: true"
                ],
                400,
            )

        # Validate column types against affected new values before writing
        ct_map = await self.ds.get_column_types(db.name, table_name)
        if ct_map:
            targeted_ct_cols = [
                op for op in compiled_ops if op.column in ct_map
            ]
            if targeted_ct_cols:
                select_new = ", ".join(
                    f"({op.expr_sql}) AS {escape_sqlite(op.column)}"
                    for op in targeted_ct_cols
                )
                try:
                    check_res = await db.execute(
                        f"SELECT DISTINCT {select_new} FROM {table_sql}{changed_where_clause} LIMIT 500",
                        all_params,
                    )
                except (sqlite3.DatabaseError, InvalidSql) as e:
                    return Response.error([str(e)], 400)
                sample_dicts = [dict(row) for row in check_res.rows]
                ct_errors = await _validate_column_types(
                    self.ds, db.name, table_name, sample_dicts
                )
                if ct_errors:
                    return Response.error(ct_errors[:10], 400)

        target_cols = [op.column for op in compiled_ops]
        select_snap_cols = ", ".join(
            [escape_sqlite(pk) for pk in pk_cols]
            + [escape_sqlite(col) for col in target_cols]
        )
        # Only update rows whose values actually change so rowcount and undo
        # snapshot accurately reflect real mutations.
        exec_update_sql = _format_update_sql(table_name, compiled_ops, where_changed)

        def run_bulk_update(conn):
            check_structured_write_table(conn, table_name)
            scope_count = conn.execute(
                f"SELECT count(*) FROM {table_sql}{scoped_where_clause}",
                all_params,
            ).fetchone()[0]
            changed_count = conn.execute(
                f"SELECT count(*) FROM {table_sql}{changed_where_clause}",
                all_params,
            ).fetchone()[0]

            snapshot_rows = None
            if 0 < changed_count <= UNDO_MAX_ROWS:
                snap_cursor = conn.execute(
                    f"SELECT {select_snap_cols} FROM {table_sql}{changed_where_clause}",
                    all_params,
                )
                snapshot_rows = []
                n_pks = len(pk_cols)
                for row in snap_cursor.fetchall():
                    pk_vals = list(row[:n_pks])
                    old_vals = {
                        col: row[n_pks + idx]
                        for idx, col in enumerate(target_cols)
                    }
                    snapshot_rows.append((pk_vals, old_vals))

            if changed_count > 0:
                cursor = conn.execute(exec_update_sql, all_params)
                updated = cursor.rowcount
            else:
                updated = 0
            return scope_count, updated, snapshot_rows

        try:
            scope_count, updated, snapshot_rows = await db.execute_write_fn(
                run_bulk_update, request=request
            )
        except Exception as e:  # noqa: BLE001
            return Response.error([str(e)], 400)

        undo_token = None
        if snapshot_rows:
            undo_token = _undo_store(self.ds).put(
                database=db.name,
                table=table_name,
                actor=request.actor,
                pk_cols=pk_cols,
                target_cols=target_cols,
                rows=snapshot_rows,
            )

        if updated > 0:
            await self.ds.track_event(
                UpdateRowsEvent(
                    actor=request.actor,
                    database=db.name,
                    table=table_name,
                    num_rows=updated,
                )
            )

        return _json_response(
            {
                "ok": True,
                "updated": updated,
                "scope_count": scope_count,
                "columns": target_cols,
                "undo_available": undo_token is not None,
                "undo_token": undo_token,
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

        # 1. Single aggregate query for total scope count, total changed count,
        # per-column change counts, and NOT NULL violation counts!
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

        stats_sql = f"SELECT {', '.join(agg_parts)} FROM {table_sql}{scoped_where_clause}"
        try:
            stats_res = await db.execute(
                stats_sql, all_params, custom_time_limit=time_limit_ms
            )
        except QueryInterrupted:
            return Response.error(
                ["Preview timed out on this table; try narrowing your filters"],
                400,
            )
        except (sqlite3.DatabaseError, InvalidSql) as e:
            return Response.error([str(e)], 400)

        stats_row = stats_res.first()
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
                    null_violations.append(
                        {"column": op.column, "count": viol_count}
                    )

        # 2. Fetch sample before/after rows
        table_label = await db.table_label(table_name)
        label_cols = []
        if table_label is not None:
            for lc in getattr(table_label, "columns", None) or (
                [table_label.column] if getattr(table_label, "column", None) else []
            ):
                if lc in column_details_map and lc not in pk_cols:
                    label_cols.append(lc)

        select_parts = [f"{escape_sqlite(pk)} AS _pk_{i}" for i, pk in enumerate(pk_cols)]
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

        try:
            preview_res = await db.execute(
                preview_sql, all_params, custom_time_limit=time_limit_ms
            )
        except QueryInterrupted:
            return Response.error(
                ["Preview query timed out; try narrowing your filters"], 400
            )
        except (sqlite3.DatabaseError, InvalidSql) as e:
            return Response.error([str(e)], 400)

        raw_preview_rows = list(preview_res.rows)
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

        # Validate Datasette column types on previewed rows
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
        if changed_count > UNDO_MAX_ROWS:
            warnings.append(
                f"Affects more than {UNDO_MAX_ROWS:,} rows — one-click undo will not be available for this update."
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
                "warnings": warnings,
                "undo_will_be_available": 0 < changed_count <= UNDO_MAX_ROWS,
                "sql": update_sql,
                "sql_params": all_params,
                "columns": [op.column for op in compiled_ops],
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
            self.ds, request, require_view=False
        )
        if error_response is not None:
            return error_response

        token = body.get("undo_token")
        if not isinstance(token, str) or not token:
            return Response.error(["Missing undo_token"], 400)

        entry = _undo_store(self.ds).pop(
            token,
            database=resolved.db.name,
            table=resolved.table,
            actor=request.actor,
        )
        if entry is None:
            return Response.error(
                ["Undo snapshot not found or expired"], 404
            )

        table_sql = escape_sqlite(resolved.table)
        set_clause = ", ".join(
            f"{escape_sqlite(col)} = :_set_{i}"
            for i, col in enumerate(entry.target_cols)
        )
        pk_where_parts = []
        for i, pk in enumerate(entry.pk_cols):
            pk_where_parts.append(f"{escape_sqlite(pk)} IS :_pk_{i}")
        restore_sql = (
            f"UPDATE {table_sql} SET {set_clause} "
            f"WHERE {' AND '.join(pk_where_parts)}"
        )

        def run_restore(conn):
            check_structured_write_table(conn, resolved.table)
            restored = 0
            missing = 0
            for pk_vals, old_vals in entry.rows:
                params = {
                    f"_set_{i}": old_vals[col]
                    for i, col in enumerate(entry.target_cols)
                }
                for i, pk_val in enumerate(pk_vals):
                    params[f"_pk_{i}"] = pk_val
                cursor = conn.execute(restore_sql, params)
                if cursor.rowcount > 0:
                    restored += cursor.rowcount
                else:
                    missing += 1
            return restored, missing

        try:
            restored, missing = await resolved.db.execute_write_fn(
                run_restore, request=request
            )
        except Exception as e:  # noqa: BLE001
            return Response.error([str(e)], 400)

        if restored > 0:
            await self.ds.track_event(
                UpdateRowsEvent(
                    actor=request.actor,
                    database=resolved.db.name,
                    table=resolved.table,
                    num_rows=restored,
                )
            )

        return _json_response(
            {
                "ok": True,
                "restored": restored,
                "missing": missing,
                "columns": entry.target_cols,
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
            where_sql, scope_params, _, _ = await _build_scope_where(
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
