import json
import re
import time
import urllib.parse
from typing import Annotated, Any, Literal

import sqlite_utils
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError
from sqlite_utils.db import DEFAULT as SQLITE_UTILS_DEFAULT
from sqlite_utils.utils import suggest_column_types

from datasette.column_types import SQLiteType
from datasette.database import QueryInterrupted
from datasette.events import AlterTableEvent, CreateTableEvent, InsertRowsEvent
from datasette.m2m_schema import (
    MAX_M2M_PER_CREATE_TABLE,
    M2MSchemaError,
    _free_name,
    _names_in_use,
    create_m2m_in_conn,
    parse_m2m_create_body,
)
from datasette.resources import DatabaseResource, TableResource
from datasette.utils import (
    WriteJsonValueError,
    decode_write_json_rows,
    escape_sqlite,
    get_outbound_foreign_keys,
    refresh_schema,
    table_column_details,
)
from datasette.utils.asgi import NotFound, PayloadTooLarge, Response
from datasette.utils.permissions import (
    SKIP_PERMISSION_CHECKS,
    gather_permission_sql_from_hooks,
    resolve_permissions_with_candidates,
)
from datasette.utils.sqlite import (
    check_structured_write_table,
    sqlite_hidden_table_names,
)

from .base import BaseView
from .m2m_schema import (
    check_m2m_create_permissions,
    check_m2m_drop,
    drop_junction_in_conn,
    m2m_config_kind,
    m2m_created_events,
    m2m_dropped_events,
    relationship_metadata,
)

CREATE_TABLE_COLUMN_TYPES = ["text", "integer", "float", "blob"]
CREATE_TABLE_SQLITE_TYPES = {
    "text": SQLiteType.TEXT,
    "integer": SQLiteType.INTEGER,
    "float": SQLiteType.REAL,
    "blob": SQLiteType.BLOB,
}
CREATE_TABLE_TYPE_FOR_SQLITE_TYPE = {
    sqlite_type: column_type
    for column_type, sqlite_type in CREATE_TABLE_SQLITE_TYPES.items()
}
TABLE_NAME_RE = re.compile(r"^(?!sqlite_)[^\n]+$")
ALTER_TABLE_COLUMN_TYPES = CREATE_TABLE_COLUMN_TYPES
ALTER_TABLE_TYPE_FOR_SQLITE_TYPE = {
    SQLiteType.TEXT: "text",
    SQLiteType.INTEGER: "integer",
    SQLiteType.REAL: "float",
    SQLiteType.BLOB: "blob",
}
FOREIGN_KEY_SUGGESTION_ROW_LIMIT = 500
FOREIGN_KEY_SUGGESTION_TIME_LIMIT_MS = 50
FOREIGN_KEY_SUGGESTION_TOTAL_TIME_LIMIT_MS = 200


def _foreign_key_targets(conn):
    """
    ``[{"fk_table", "fk_column", "type"}]`` for every table with a
    single-column primary key, ``type`` being that column's affinity.

    One query joins ``sqlite_master`` to the ``pragma_table_info()``
    table-valued function. That function is resolved like an ordinary
    relation name, so a table or view called ``pragma_table_info`` (in any
    attached database, any case) would shadow it, breaking the query or
    spoofing the primary keys it reports: if there is one, this runs a
    ``PRAGMA table_info`` statement for each table instead, which is much
    slower with many tables.
    """
    refresh_schema(conn)
    if _pragma_table_info_is_shadowed(conn):
        return _foreign_key_targets_one_table_at_a_time(conn)
    pks = {}
    for table, column, type_ in conn.execute(
        "select m.name, p.name, p.type from sqlite_master as m "
        "join pragma_table_info(m.name) as p "
        "where m.type = 'table' and m.name not like 'sqlite_%' and p.pk > 0 "
        "order by m.name"
    ).fetchall():
        pks.setdefault(table, []).append((column, type_))
    return [
        {
            "fk_table": table,
            "fk_column": columns[0][0],
            "type": _sqlite_type_affinity(columns[0][1]),
        }
        for table, columns in pks.items()
        if len(columns) == 1
    ]


def _pragma_table_info_is_shadowed(conn):
    """
    True if a table, view or anything else named ``pragma_table_info``, in
    any letter case, exists in any database this connection has attached,
    including ``temp``
    """
    # The PRAGMA statement, as pragma_database_list() could be shadowed too
    schemas = [row[1] for row in conn.execute("PRAGMA database_list").fetchall()]
    if "temp" not in schemas:
        schemas.append("temp")
    for schema in schemas:
        if conn.execute(
            f"select 1 from {escape_sqlite(schema)}.sqlite_master "
            "where lower(name) = 'pragma_table_info' limit 1"
        ).fetchall():
            return True
    return False


def _foreign_key_targets_one_table_at_a_time(conn):
    "``_foreign_key_targets()``, with a ``PRAGMA table_info`` for each table"
    targets = []
    for (table,) in conn.execute(
        "select name from sqlite_master where type = 'table' "
        "and name not like 'sqlite_%' order by name"
    ).fetchall():
        pks = [
            column
            for column in table_column_details(conn, table)
            if column.pk_position and not (column.hidden or column.generated)
        ]
        if len(pks) == 1:
            targets.append(
                {
                    "fk_table": table,
                    "fk_column": pks[0].name,
                    "type": _sqlite_type_affinity(pks[0].type),
                }
            )
    return targets


class ForeignKeySuggestionTimedOut(Exception):
    pass


def _sqlite_type_affinity(type_name):
    type_name = (type_name or "").upper()
    if "INT" in type_name:
        return "integer"
    if any(token in type_name for token in ("CHAR", "CLOB", "TEXT")):
        return "text"
    if "BLOB" in type_name or not type_name:
        return "blob"
    if any(
        token in type_name
        for token in ("REAL", "FLOA", "DOUB")  # codespell:ignore doub
    ):
        return "real"
    return "numeric"


def _foreign_key_type_compatible(source_affinity, target_affinity):
    if source_affinity == target_affinity:
        return True
    numeric_affinities = {"integer", "real", "numeric"}
    if source_affinity == "numeric":
        return target_affinity in numeric_affinities
    if target_affinity == "numeric":
        return source_affinity in numeric_affinities
    return False


def _public_foreign_key_target(target):
    return {
        "fk_table": target["fk_table"],
        "fk_column": target["fk_column"],
        "type": target["type"],
    }


async def _filter_visible_foreign_key_targets(datasette, actor, database_name, targets):
    if not targets:
        return []

    permission_sqls = await gather_permission_sql_from_hooks(
        datasette=datasette,
        actor=actor,
        action="view-table",
    )
    if permission_sqls is SKIP_PERMISSION_CHECKS:
        return targets

    candidate_tables = list(dict.fromkeys(target["fk_table"] for target in targets))
    permission_rows = await resolve_permissions_with_candidates(
        datasette.get_internal_database(),
        actor,
        permission_sqls,
        [(database_name, table_name) for table_name in candidate_tables],
        "view-table",
    )
    visible_tables = {row["child"] for row in permission_rows if bool(row["allow"])}
    return [target for target in targets if target["fk_table"] in visible_tables]


def _singular(name):
    if name.endswith("ies") and len(name) > 3:
        return name[:-3] + "y"
    if name.endswith("s") and len(name) > 1:
        return name[:-1]
    return name


def _foreign_key_name_reasons(source_column, target):
    source = source_column.lower()
    table = target["fk_table"].lower()
    singular_table = _singular(table)
    column = target["fk_column"].lower()
    possible_names = {
        f"{table}_{column}",
        f"{singular_table}_{column}",
    }
    if column == "id":
        possible_names.update(
            {
                f"{table}_id",
                f"{singular_table}_id",
            }
        )
    return ["name_match"] if source in possible_names else []


def _foreign_key_option_sort_key(source_column, target):
    has_name_match = bool(_foreign_key_name_reasons(source_column, target))
    return (
        0 if has_name_match else 1,
        target["fk_table"],
        target["fk_column"],
    )


def _foreign_key_suggestion_metadata(conn, table_name):
    hidden_tables = set(sqlite_hidden_table_names(conn))
    source_columns = [
        {
            "column": column.name,
            "type": (column.type or "").upper(),
            "affinity": _sqlite_type_affinity(column.type),
        }
        for column in table_column_details(conn, table_name)
        if not (column.hidden or column.generated)
    ]
    current_by_column = {
        fk["column"]: {
            "fk_table": fk["other_table"],
            "fk_column": fk["other_column"],
        }
        for fk in get_outbound_foreign_keys(conn, table_name)
    }
    table_names = [
        row[0]
        for row in conn.execute(
            "select name from sqlite_master where type = 'table' order by name"
        ).fetchall()
        if not row[0].startswith("sqlite_")
    ]
    targets = []
    for candidate_table in table_names:
        if candidate_table == table_name or candidate_table in hidden_tables:
            continue
        columns = [column for column in table_column_details(conn, candidate_table)]
        pks = [
            column
            for column in columns
            if column.pk_position and not (column.hidden or column.generated)
        ]
        pks.sort(key=lambda column: column.pk_position)
        if len(pks) != 1:
            continue
        pk = pks[0]
        targets.append(
            {
                "fk_table": candidate_table,
                "fk_column": pk.name,
                "type": (pk.type or "").upper(),
                "affinity": _sqlite_type_affinity(pk.type),
            }
        )
    return source_columns, targets, current_by_column


async def _foreign_key_suggestion_samples(db, table_name, columns):
    if not columns:
        return 0, {}
    sql = "select {} from {} limit {}".format(
        ", ".join(escape_sqlite(column) for column in columns),
        escape_sqlite(table_name),
        FOREIGN_KEY_SUGGESTION_ROW_LIMIT,
    )
    try:
        results = await db.execute(
            sql,
            custom_time_limit=db.ds.capped_time_limit_ms(
                FOREIGN_KEY_SUGGESTION_TIME_LIMIT_MS
            ),
            log_sql_errors=False,
        )
    except QueryInterrupted as e:
        raise ForeignKeySuggestionTimedOut from e
    values_by_column = {column: [] for column in columns}
    seen_by_column = {column: set() for column in columns}
    for row in results.rows:
        for column in columns:
            value = row[column]
            if value is None or value in seen_by_column[column]:
                continue
            seen_by_column[column].add(value)
            values_by_column[column].append(value)
    return len(results.rows), values_by_column


async def _foreign_key_suggestion_values_exist(db, target, values, time_limit_ms):
    if not values:
        return False
    sql = "select {} from {} where {} in ({})".format(
        escape_sqlite(target["fk_column"]),
        escape_sqlite(target["fk_table"]),
        escape_sqlite(target["fk_column"]),
        ", ".join("?" for _ in values),
    )
    try:
        results = await db.execute(
            sql,
            params=values,
            custom_time_limit=db.ds.capped_time_limit_ms(time_limit_ms),
            log_sql_errors=False,
        )
    except QueryInterrupted as e:
        raise ForeignKeySuggestionTimedOut from e
    found = {row[0] for row in results.rows}
    return all(value in found for value in values)


def m2m_table_search_path(datasette, database_name):
    "The jump API URL that the Relationships form searches the database's tables with"
    return "{}?{}".format(
        datasette.urls.path("/-/jump.json"),
        urllib.parse.urlencode({"type": "table", "database": database_name}),
    )


async def _create_table_ui_context(
    datasette, request, db, database_name, database_action_permissions
):
    if not db.is_mutable:
        return None
    if not database_action_permissions.get("create-table"):
        return None
    data = {
        "path": f"{datasette.urls.database(database_name)}/-/create",
        "foreignKeyTargetsPath": f"{datasette.urls.database(database_name)}/-/foreign-key-targets",
        "m2mTableSearchPath": m2m_table_search_path(datasette, database_name),
        "databaseName": database_name,
        "columnTypes": CREATE_TABLE_COLUMN_TYPES,
        "defaultExpressions": default_expression_options(),
        "canInsertRows": bool(
            await datasette.allowed_check(
                action="insert-row",
                resource=DatabaseResource(database=database_name),
                actor=request.actor,
            )
        ),
        # For offering to drop a table after importing data into it failed
        "canDropTable": bool(
            await datasette.allowed_check(
                action="drop-table",
                resource=TableResource(database=database_name, table="__new_table__"),
                actor=request.actor,
            )
        ),
        "maxPostBodyBytes": datasette.setting("max_post_body_bytes"),
    }
    can_set_column_type = await datasette.allowed_check(
        action="set-column-type",
        resource=TableResource(database=database_name, table="__new_table__"),
        actor=request.actor,
    )
    if can_set_column_type:
        data["customColumnTypes"] = _custom_column_type_options_for_create_table(
            datasette
        )
    return data


def _custom_column_type_options_for_create_table(datasette):
    options = []
    for name, ct_cls in sorted(datasette._column_types.items()):
        sqlite_types = getattr(ct_cls, "sqlite_types", None)
        if sqlite_types is None:
            option_sqlite_types = CREATE_TABLE_COLUMN_TYPES[:]
        else:
            option_sqlite_types = [
                create_table_type
                for create_table_type, sqlite_type in CREATE_TABLE_SQLITE_TYPES.items()
                if sqlite_type in sqlite_types
            ]
        if not option_sqlite_types:
            continue
        option = {
            "name": name,
            "description": ct_cls.description,
            "sqliteTypes": option_sqlite_types,
        }
        if sqlite_types is not None and len(sqlite_types) == 1:
            fixed_sqlite_type = CREATE_TABLE_TYPE_FOR_SQLITE_TYPE.get(sqlite_types[0])
            if fixed_sqlite_type is not None:
                option["fixedSqliteType"] = fixed_sqlite_type
        options.append(option)
    return options


SqliteApiType = Literal["text", "integer", "float", "blob"]
DEFAULT_EXPRESSIONS = {
    "current_timestamp": {
        "sql": "CURRENT_TIMESTAMP",
        "label": "Current timestamp in UTC, e.g. 2026-05-01 13:34:00",
        "sqliteType": "text",
    },
    "current_date": {
        "sql": "CURRENT_DATE",
        "label": "Current date in UTC, e.g. 2026-05-01",
        "sqliteType": "text",
    },
    "current_time": {
        "sql": "CURRENT_TIME",
        "label": "Current time in UTC, e.g. 13:34:00",
        "sqliteType": "text",
    },
    "current_unixtime": {
        "sql": "(CAST(strftime('%s', 'now') AS INTEGER))",
        "label": "Current Unix time, integer seconds since the epoch",
        "sqliteType": "integer",
    },
    "current_unixtime_ms": {
        "sql": "(CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER))",
        "label": "Current Unix time, integer milliseconds since the epoch",
        "sqliteType": "integer",
    },
}
DefaultExpr = str
DEFAULT_EXPR_SQL = {
    name: metadata["sql"] for name, metadata in DEFAULT_EXPRESSIONS.items()
}


def _strip_wrapping_parentheses(expression):
    expression = expression.strip()
    while expression.startswith("(") and expression.endswith(")"):
        depth = 0
        in_single_quote = False
        wraps_whole_expression = True
        i = 0
        while i < len(expression):
            char = expression[i]
            if char == "'":
                if (
                    in_single_quote
                    and i + 1 < len(expression)
                    and expression[i + 1] == "'"
                ):
                    i += 2
                    continue
                in_single_quote = not in_single_quote
            elif not in_single_quote:
                if char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                    if depth == 0 and i != len(expression) - 1:
                        wraps_whole_expression = False
                        break
            i += 1
        if not wraps_whole_expression or depth != 0 or in_single_quote:
            break
        expression = expression[1:-1].strip()
    return expression


def _default_expression_lookup_key(expression):
    return re.sub(r"\s+", " ", _strip_wrapping_parentheses(expression)).lower()


DEFAULT_EXPR_BY_SQL = {
    _default_expression_lookup_key(sql): name for name, sql in DEFAULT_EXPR_SQL.items()
}


def default_expr_for_sql(expression):
    if expression is None:
        return None
    return DEFAULT_EXPR_BY_SQL.get(_default_expression_lookup_key(expression))


def _quoted_options(options):
    if len(options) == 1:
        return f"'{options[0]}'"
    return "{} or '{}'".format(
        ", ".join(f"'{option}'" for option in options[:-1]),
        options[-1],
    )


def _default_expr_error_message():
    return f"Input should be {_quoted_options(list(DEFAULT_EXPRESSIONS))}"


def default_expression_options():
    return [
        {
            "value": value,
            "label": metadata["label"],
            "sqliteType": metadata["sqliteType"],
        }
        for value, metadata in DEFAULT_EXPRESSIONS.items()
    ]


class _StrictPydanticModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _DefaultArgsMixin(_StrictPydanticModel):
    default: Any | None = None
    default_expr: DefaultExpr | None = None

    @field_validator("default_expr")
    @classmethod
    def validate_default_expr_value(cls, value):
        if value is not None and value not in DEFAULT_EXPRESSIONS:
            raise PydanticCustomError("default_expr", _default_expr_error_message())
        return value

    @model_validator(mode="after")
    def validate_default_fields(self):
        has_default = "default" in self.model_fields_set
        has_default_expr = "default_expr" in self.model_fields_set
        if has_default and has_default_expr:
            raise ValueError("default and default_expr cannot both be provided")
        if has_default_expr and self.default_expr is None:
            raise ValueError("default_expr cannot be null")
        return self


class CreateTableColumn(_DefaultArgsMixin):

    name: Any = None
    type: Any = "text"
    fk_table: str | None = None
    fk_column: str | None = None
    not_null: bool = False

    @model_validator(mode="after")
    def validate_column(self):
        if not self.name or not isinstance(self.name, str):
            raise PydanticCustomError("create_table", "Column name is required")
        if not self.type:
            self.type = "text"
        elif self.type not in CREATE_TABLE_COLUMN_TYPES:
            raise PydanticCustomError(
                "create_table", "Unsupported column type: {type}", {"type": self.type}
            )
        if self.fk_column and not self.fk_table:
            raise PydanticCustomError(
                "create_table_with_location",
                "fk_column requires fk_table",
            )
        return self


class CreateTableRequest(_StrictPydanticModel):
    table: Any = None
    rows: Any = None
    row: Any = None
    columns: list[CreateTableColumn] | None = None
    pk: Any = None
    pks: Any = None
    ignore: bool | None = None
    replace: bool | None = None
    alter: bool | None = None
    m2m: Any = None

    @field_validator("columns", mode="before")
    @classmethod
    def validate_columns_list(cls, value):
        if value is None:
            return value
        if not isinstance(value, list):
            raise PydanticCustomError("create_table", "columns must be a list")
        if not all(isinstance(column, dict) for column in value):
            raise PydanticCustomError(
                "create_table", "columns must be a list of objects"
            )
        return value

    @model_validator(mode="after")
    def validate_request(self):
        if not self.table:
            raise PydanticCustomError("create_table", "Table is required")
        if not isinstance(self.table, str) or not TABLE_NAME_RE.match(self.table):
            raise PydanticCustomError("create_table", "Invalid table name")
        if not self.columns and not self.rows and not self.row:
            raise PydanticCustomError(
                "create_table", "columns, rows or row is required"
            )
        if self.rows and self.row:
            raise PydanticCustomError(
                "create_table", "Cannot specify both rows and row"
            )
        if self.columns and (self.rows or self.row):
            raise PydanticCustomError(
                "create_table", "Cannot specify columns with rows or row"
            )
        if self.columns is not None:
            seen = set()
            duplicates = []
            for column in self.columns:
                if column.name in seen and column.name not in duplicates:
                    duplicates.append(column.name)
                seen.add(column.name)
            if duplicates:
                raise PydanticCustomError(
                    "create_table",
                    "Duplicate column name: {names}",
                    {"names": ", ".join(duplicates)},
                )
        if self.rows is not None:
            if not isinstance(self.rows, list):
                raise PydanticCustomError("create_table", "rows must be a list")
            if not all(isinstance(row, dict) for row in self.rows):
                raise PydanticCustomError(
                    "create_table", "rows must be a list of objects"
                )
        if self.pk is not None and not isinstance(self.pk, str):
            raise PydanticCustomError("create_table", "pk must be a string")
        if self.pk and self.pks:
            raise PydanticCustomError("create_table", "Cannot specify both pk and pks")
        if self.pks is not None:
            if not isinstance(self.pks, list):
                raise PydanticCustomError("create_table", "pks must be a list")
            if not all(isinstance(pk, str) for pk in self.pks):
                raise PydanticCustomError(
                    "create_table", "pks must be a list of strings"
                )
        if self.m2m is not None:
            if not isinstance(self.m2m, list):
                raise PydanticCustomError("create_table", "m2m must be a list")
            if len(self.m2m) > MAX_M2M_PER_CREATE_TABLE:
                raise PydanticCustomError(
                    "create_table",
                    "m2m can create at most {max} relationships",
                    {"max": MAX_M2M_PER_CREATE_TABLE},
                )
        if self.ignore and self.replace:
            raise PydanticCustomError(
                "create_table", "ignore and replace are mutually exclusive"
            )
        if {"ignore", "replace"} & self.model_fields_set:
            if not self.row and not self.rows:
                raise PydanticCustomError(
                    "create_table", "ignore and replace require row or rows"
                )
            if not self.pk and not self.pks:
                raise PydanticCustomError(
                    "create_table", "ignore and replace require pk or pks"
                )
        return self

    @property
    def rows_list(self):
        return [self.row] if self.row else self.rows

    @property
    def foreign_keys(self):
        if not self.columns:
            return None
        foreign_keys = []
        for column in self.columns:
            if column.fk_table and column.fk_column:
                foreign_keys.append((column.name, column.fk_table, column.fk_column))
            elif column.fk_table:
                foreign_keys.append((column.name, column.fk_table))
        return foreign_keys or None


class AddColumnArgs(_DefaultArgsMixin):
    name: str
    type: SqliteApiType = "text"
    not_null: bool = False


class RenameColumnArgs(_StrictPydanticModel):
    name: str
    to: str


class RenameTableArgs(_StrictPydanticModel):
    to: str

    @field_validator("to")
    @classmethod
    def validate_table_name(cls, v):
        if not TABLE_NAME_RE.match(v):
            raise PydanticCustomError(
                "alter_table_rename_table",
                "Invalid table name",
            )
        return v


class AlterColumnArgs(_DefaultArgsMixin):
    name: str
    type: SqliteApiType | None = None
    not_null: bool | None = None

    @model_validator(mode="after")
    def require_change(self):
        if not (
            {"type", "not_null", "default", "default_expr"} & self.model_fields_set
        ):
            raise ValueError(
                "At least one of type, not_null, default or default_expr must be provided"
            )
        return self


class DropColumnArgs(_StrictPydanticModel):
    name: str


class SetPrimaryKeyArgs(_StrictPydanticModel):
    columns: list[str] = Field(min_length=1)


class ReorderColumnsArgs(_StrictPydanticModel):
    columns: list[str] = Field(min_length=1)


class ForeignKeyArgs(_StrictPydanticModel):
    column: str
    fk_table: str | None = None
    fk_column: str | None = None

    @model_validator(mode="after")
    def validate_foreign_key(self):
        if self.fk_column and not self.fk_table:
            raise PydanticCustomError(
                "alter_table_foreign_key",
                "fk_column requires fk_table",
            )
        if not self.fk_table:
            raise PydanticCustomError(
                "alter_table_foreign_key",
                "fk_table is required",
            )
        return self

    @property
    def tuple(self):
        if self.fk_column:
            return (self.column, self.fk_table, self.fk_column)
        return (self.column, self.fk_table)


class DropForeignKeyArgs(_StrictPydanticModel):
    column: str


class SetForeignKeysArgs(_StrictPydanticModel):
    foreign_keys: list[ForeignKeyArgs]


class AddColumnOperation(_StrictPydanticModel):
    op: Literal["add_column"]
    args: AddColumnArgs


class RenameColumnOperation(_StrictPydanticModel):
    op: Literal["rename_column"]
    args: RenameColumnArgs


class RenameTableOperation(_StrictPydanticModel):
    op: Literal["rename_table"]
    args: RenameTableArgs


class AlterColumnOperation(_StrictPydanticModel):
    op: Literal["alter_column"]
    args: AlterColumnArgs


class DropColumnOperation(_StrictPydanticModel):
    op: Literal["drop_column"]
    args: DropColumnArgs


class SetPrimaryKeyOperation(_StrictPydanticModel):
    op: Literal["set_primary_key"]
    args: SetPrimaryKeyArgs


class ReorderColumnsOperation(_StrictPydanticModel):
    op: Literal["reorder_columns"]
    args: ReorderColumnsArgs


class AddForeignKeyOperation(_StrictPydanticModel):
    op: Literal["add_foreign_key"]
    args: ForeignKeyArgs


class DropForeignKeyOperation(_StrictPydanticModel):
    op: Literal["drop_foreign_key"]
    args: DropForeignKeyArgs


class SetForeignKeysOperation(_StrictPydanticModel):
    op: Literal["set_foreign_keys"]
    args: SetForeignKeysArgs


class AddM2MOperation(_StrictPydanticModel):
    op: Literal["add_m2m"]
    # The same shape as an item in the create table API's m2m list, parsed
    # by parse_m2m_create_body()
    args: dict[str, Any]


class DropM2MArgs(_StrictPydanticModel):
    junction: str = Field(min_length=1)


class DropM2MOperation(_StrictPydanticModel):
    op: Literal["drop_m2m"]
    args: DropM2MArgs


# Operations that create or drop junction tables rather than change the table
M2M_OPERATIONS = {"add_m2m", "drop_m2m"}


AlterTableOperation = Annotated[
    AddColumnOperation
    | RenameColumnOperation
    | RenameTableOperation
    | AlterColumnOperation
    | DropColumnOperation
    | SetPrimaryKeyOperation
    | ReorderColumnsOperation
    | AddForeignKeyOperation
    | DropForeignKeyOperation
    | SetForeignKeysOperation
    | AddM2MOperation
    | DropM2MOperation,
    Field(discriminator="op"),
]


class AlterTableRequest(_StrictPydanticModel):
    operations: list[AlterTableOperation] = Field(min_length=1)


def _pydantic_errors(validation_error):
    errors = []
    for error in validation_error.errors():
        location = ".".join(str(item) for item in error["loc"])
        message = error["msg"]
        errors.append(f"{location}: {message}" if location else message)
    return errors


def _create_table_pydantic_errors(validation_error):
    errors = validation_error.errors()
    invalid_keys = sorted(
        str(error["loc"][0])
        for error in errors
        if error["type"] == "extra_forbidden" and len(error["loc"]) == 1
    )
    if invalid_keys:
        return ["Invalid keys: {}".format(", ".join(invalid_keys))]

    output = []
    for error in errors:
        message = error["msg"]
        if error["type"] == "create_table":
            output.append(message)
            continue
        location = ".".join(str(item) for item in error["loc"])
        output.append(f"{location}: {message}" if location else message)
    return output


def _table_schema_from_conn(conn, table_name):
    row = conn.execute(
        "select sql from sqlite_master where type = 'table' and name = ?",
        [table_name],
    ).fetchone()
    return row[0] if row else None


def _column_is_indexed(conn, table_name, column):
    """
    True if lookups on ``column`` can use an index: it is the table's
    ``INTEGER PRIMARY KEY``, or the first column of an index that is not
    partial, which includes the indexes SQLite creates for primary keys and
    unique constraints.
    """
    quoted_table = escape_sqlite(table_name)
    pks = [
        row
        for row in conn.execute(f"PRAGMA table_info({quoted_table})").fetchall()
        if row[5]
    ]
    if len(pks) == 1 and pks[0][1] == column and pks[0][2].upper() == "INTEGER":
        return True
    for index in conn.execute(f"PRAGMA index_list({quoted_table})").fetchall():
        # Rows are (seq, name, unique, origin, partial)
        if len(index) > 4 and index[4]:
            continue
        first = conn.execute(f"PRAGMA index_info({escape_sqlite(index[1])})").fetchone()
        if first is not None and first[2] == column:
            return True
    return False


def _index_foreign_key_columns(conn, table_name, columns):
    """
    Create an index on each of ``columns``, the columns that this request
    has just made into foreign keys, named ``idx_<table>_<column>`` as
    sqlite-utils names them. Columns that are already indexed are skipped.
    """
    created = []
    names_in_use = _names_in_use(conn)
    for column in dict.fromkeys(columns):
        if _column_is_indexed(conn, table_name, column):
            continue
        index_name = _free_name(f"idx_{table_name}_{column}", names_in_use)
        conn.execute(
            f"CREATE INDEX {escape_sqlite(index_name)} ON "
            f"{escape_sqlite(table_name)} ({escape_sqlite(column)})"
        )
        names_in_use.add(index_name.lower())
        created.append(index_name)
    return created


def _primary_key_value(columns):
    if len(columns) == 1:
        return columns[0]
    return tuple(columns)


def _default_expression_sql(default_expr):
    return DEFAULT_EXPR_SQL[default_expr]


def _literal_default(db, value):
    if isinstance(value, str):
        return db.quote(value)
    return value


def _not_null_primary_keys(pk_names, integer_columns):
    """
    Return the primary key columns that should be created as NOT NULL.

    SQLite allows NULL in a primary key, and lets several rows share that NULL
    key - see #2807. A single integer primary key is the exception: it is an
    alias for the rowid and can never be NULL, so it needs no constraint.

    ``integer_columns`` maps each column name to True if it is an integer
    column. Names are matched case-insensitively because SQLite resolves
    identifiers that way: pk "code" makes a column named "Code" the primary key.
    """
    folded = {name.lower() for name in pk_names}
    matches = [name for name in integer_columns if name.lower() in folded]
    if len(folded) == 1 and len(matches) == 1 and integer_columns[matches[0]]:
        return []
    return matches


def _check_renamed_columns(columns, rename, drop):
    """
    Raise ValueError if renaming would give two columns the same name.

    table.transform() copies both columns into the one that is left, so the
    values of the other column would be lost. All renames happen at once, after
    columns are dropped, so two columns can swap names and a column can take
    the name of one that is dropped. Column names in SQLite ignore case.
    """
    rename = {name.lower(): to for name, to in rename.items()}
    drop = {name.lower() for name in drop}
    names = {}
    for column in columns:
        if column.lower() in drop:
            continue
        to = rename.get(column.lower(), column)
        other = names.setdefault(to.lower(), column)
        if other != column:
            renamed = column if column.lower() in rename else other
            raise ValueError(
                f"Cannot rename column {renamed} to {to}: "
                "another column would have the same name"
            )


class TableCreateView(BaseView):
    name = "table-create"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        db = await self.ds.resolve_database(request)
        database_name = db.name

        # Must have create-table permission
        if not await self.ds.allowed(
            action="create-table",
            resource=DatabaseResource(database=database_name),
            actor=request.actor,
        ):
            return Response.error(["Permission denied"], 403)

        if not db.is_mutable:
            return Response.error(["Database is immutable"], 403)

        try:
            data = await request.json()
        except json.JSONDecodeError as e:
            return Response.error([f"Invalid JSON: {e}"])
        except PayloadTooLarge as e:
            return Response.error([str(e)], 413)

        if not isinstance(data, dict):
            return Response.error(["JSON must be an object"])

        try:
            create_request = CreateTableRequest.model_validate(data)
        except ValidationError as e:
            return Response.error(_create_table_pydantic_errors(e))

        ignore = create_request.ignore
        replace = create_request.replace

        # Checked before anything else, so that nothing is created for a
        # request with too many rows
        max_insert_rows = self.ds.setting("max_insert_rows")
        if len(create_request.rows or []) > max_insert_rows:
            return Response.error(
                [f"Too many rows, maximum allowed is {max_insert_rows}"]
            )

        table_name = create_request.table
        table_exists = await db.table_exists(table_name)

        # Many-to-many relationships to create along with the new table
        m2m_creates = []
        if create_request.m2m:
            if table_exists:
                return Response.error(
                    ["m2m can only be used when creating a new table"]
                )
            for index, item in enumerate(create_request.m2m):
                try:
                    m2m_create = parse_m2m_create_body(item)
                    await check_m2m_create_permissions(
                        self.ds, request, db, table_name, m2m_create, new_table=True
                    )
                except M2MSchemaError as e:
                    return Response.error([f"m2m.{index}: {e.message}"], e.status)
                m2m_creates.append(m2m_create)
        table_resource = TableResource(database=database_name, table=table_name)

        # Replacing rows requires update-row permission
        if replace and not await self.ds.allowed(
            action="update-row",
            resource=table_resource,
            actor=request.actor,
        ):
            return Response.error(["Permission denied: need update-row"], 403)

        columns = create_request.columns
        rows = create_request.rows_list

        if rows:
            # Must have insert-row permission
            if not await self.ds.allowed(
                action="insert-row",
                resource=table_resource,
                actor=request.actor,
            ):
                return Response.error(["Permission denied: need insert-row"], 403)
            try:
                rows = decode_write_json_rows(rows)
            except WriteJsonValueError as e:
                return Response.error([str(e)], 400)

        alter = False
        if rows:
            if not table_exists:
                # if table is being created for the first time, alter=True
                alter = True
            else:
                # alter=True only if they request it AND they have permission
                if create_request.alter:
                    if not await self.ds.allowed(
                        action="alter-table",
                        resource=table_resource,
                        actor=request.actor,
                    ):
                        return Response.error(
                            ["Permission denied: need alter-table"], 403
                        )
                    alter = True

        pk = create_request.pk
        pks = create_request.pks

        # If table exists already, read pks from that instead
        if table_exists:
            actual_pks = await db.primary_keys(table_name)
            # if pk passed and table already exists check it does not change
            bad_pks = False
            if (
                len(actual_pks) == 1
                and pk
                and pk != actual_pks[0]
                or len(actual_pks) > 1
                and pks
                and set(pks) != set(actual_pks)
            ):
                bad_pks = True
            if bad_pks:
                return Response.error(["pk cannot be changed for existing table"])
            pks = actual_pks

        initial_schema = None
        if table_exists:
            initial_schema = await db.execute_fn(
                lambda conn: sqlite_utils.Database(conn)[table_name].schema
            )

        def create_table(conn):
            check_structured_write_table(conn, table_name, allow_missing=True)
            db_for_write = sqlite_utils.Database(conn)
            table = db_for_write[table_name]
            pk_names = pks if pks else ([pk] if pk else [])
            if rows:
                if not table.exists():
                    # insert_all() would create the table from these rows, but
                    # it checks not_null against the columns in its first batch
                    # of rows. Create the table here instead, from every row.
                    column_types = suggest_column_types(rows)
                    not_null = _not_null_primary_keys(
                        pk_names,
                        {
                            name: column_type is int
                            for name, column_type in column_types.items()
                        },
                    )
                    if not_null:
                        table.create(column_types, pk=pks or pk, not_null=not_null)
                table.insert_all(
                    rows, pk=pks or pk, ignore=ignore, replace=replace, alter=alter
                )
            else:
                pk_not_null = _not_null_primary_keys(
                    pk_names,
                    {column.name: column.type == "integer" for column in columns},
                )
                not_null = [
                    column.name
                    for column in columns
                    if column.not_null or column.name in pk_not_null
                ]
                defaults = {}
                for column in columns:
                    if "default_expr" in column.model_fields_set:
                        defaults[column.name] = _default_expression_sql(
                            column.default_expr
                        )
                    elif (
                        "default" in column.model_fields_set
                        and column.default is not None
                    ):
                        defaults[column.name] = _literal_default(
                            db_for_write, column.default
                        )
                table.create(
                    {column.name: column.type for column in columns},
                    pk=pks or pk,
                    foreign_keys=create_request.foreign_keys,
                    not_null=not_null or None,
                    defaults=defaults or None,
                )
                if create_request.foreign_keys:
                    _index_foreign_key_columns(
                        conn,
                        table.name,
                        [fk[0] for fk in create_request.foreign_keys],
                    )
            m2m_created = []
            for index, m2m_create in enumerate(m2m_creates):
                try:
                    m2m_created.append(create_m2m_in_conn(conn, table.name, m2m_create))
                except M2MSchemaError as e:
                    # Rolls back the whole request, the new table included
                    raise M2MSchemaError(f"m2m.{index}: {e.message}", e.status)
            return table.schema, m2m_created

        try:
            schema, m2m_created = await db.execute_write_fn(
                create_table, request=request
            )
        except M2MSchemaError as e:
            return Response.error([e.message], e.status)
        except Exception as e:  # noqa: BLE001
            # TODO: narrow to expected write errors so Datasette bugs surface as 500s
            return Response.error([str(e)])

        if initial_schema is not None and initial_schema != schema:
            await self.ds.track_event(
                AlterTableEvent(
                    request.actor,
                    database=database_name,
                    table=table_name,
                    before_schema=initial_schema,
                    after_schema=schema,
                )
            )

        table_url = self.ds.absolute_url(
            request, self.ds.urls.table(db.name, table_name)
        )
        table_api_url = self.ds.absolute_url(
            request, self.ds.urls.table(db.name, table_name, format="json")
        )
        details = {
            "ok": True,
            "database": db.name,
            "table": table_name,
            "table_url": table_url,
            "table_api_url": table_api_url,
            "schema": schema,
        }
        if rows:
            details["row_count"] = len(rows)

        if not table_exists:
            # So that the new table is listed straight away: schema
            # refreshes are otherwise throttled to one a second
            await self.ds.refresh_schemas(force=True)
            # Only log creation if we created a table
            await self.ds.track_event(
                CreateTableEvent(
                    request.actor, database=db.name, table=table_name, schema=schema
                )
            )
        if rows:
            await self.ds.track_event(
                InsertRowsEvent(
                    request.actor,
                    database=db.name,
                    table=table_name,
                    num_rows=len(rows),
                    ignore=ignore,
                    replace=replace,
                )
            )
        if m2m_creates:
            await m2m_created_events(self.ds, request, db, m2m_created)
            details["m2m"] = {}
            details["created_tables"] = [table_name]
            for created in m2m_created:
                details["created_tables"].extend(
                    name for name, _ in created.created_tables
                )
                details["m2m"].update(
                    await relationship_metadata(
                        self.ds, request, db, table_name, created
                    )
                )
        return Response.json(details, status=201)


class DatabaseForeignKeyTargetsView(BaseView):
    name = "database-foreign-key-targets"

    def __init__(self, datasette):
        self.ds = datasette

    async def get(self, request):
        db = await self.ds.resolve_database(request)
        database_name = db.name

        table_name = request.args.get("table")
        # Either permission suffices. Prefer the more specific table permission.
        can_alter_table = None
        if table_name and await db.table_exists(table_name):
            can_alter_table = await self.ds.allowed_check(
                action="alter-table",
                resource=TableResource(database=database_name, table=table_name),
                actor=request.actor,
            )
        if can_alter_table:
            can_alter_table.used()
        elif not await self.ds.allowed(
            action="create-table",
            resource=DatabaseResource(database=database_name),
            actor=request.actor,
        ):
            return Response.error(["Permission denied: need create-table"], 403)

        hidden_tables = await db.execute_fn(
            lambda conn: set(sqlite_hidden_table_names(conn))
        )
        targets = [
            target
            for target in await db.execute_fn(_foreign_key_targets)
            if target["fk_table"] not in hidden_tables
        ]
        targets = await _filter_visible_foreign_key_targets(
            self.ds, request.actor, database_name, targets
        )
        return Response.json(
            {
                "ok": True,
                "database": database_name,
                "targets": targets,
            }
        )


class TableForeignKeySuggestionsView(BaseView):
    name = "table-foreign-key-suggestions"

    def __init__(self, datasette):
        self.ds = datasette

    async def get(self, request):
        try:
            resolved = await self.ds.resolve_table(request)
        except NotFound as e:
            return Response.error([e.args[0]], 404)

        db = resolved.db
        database_name = db.name
        table_name = resolved.table

        if resolved.is_view:
            return Response.error(["Cannot suggest foreign keys for a view"], 400)

        if not await self.ds.allowed(
            action="alter-table",
            resource=TableResource(database=database_name, table=table_name),
            actor=request.actor,
        ):
            return Response.error(["Permission denied: need alter-table"], 403)

        source_columns, targets, current_by_column = await db.execute_fn(
            lambda conn: _foreign_key_suggestion_metadata(conn, table_name)
        )
        targets = await _filter_visible_foreign_key_targets(
            self.ds, request.actor, database_name, targets
        )
        visible_target_tables = {target["fk_table"] for target in targets}
        current_by_column = {
            column: current
            for column, current in current_by_column.items()
            if current["fk_table"] in visible_target_tables
        }

        columns = []
        options_by_column = {}
        for source_column in source_columns:
            options = sorted(
                [
                    target
                    for target in targets
                    if _foreign_key_type_compatible(
                        source_column["affinity"], target["affinity"]
                    )
                ],
                key=lambda target: _foreign_key_option_sort_key(
                    source_column["column"], target
                ),
            )
            options_by_column[source_column["column"]] = options
            columns.append(
                {
                    "column": source_column["column"],
                    "type": source_column["type"],
                    "affinity": source_column["affinity"],
                    "current": current_by_column.get(source_column["column"]),
                    "suggestions": [],
                    "options": [
                        _public_foreign_key_target(option) for option in options
                    ],
                }
            )

        columns_to_sample = [
            column["column"]
            for column in columns
            if options_by_column[column["column"]]
        ]
        row_check = {
            "attempted": bool(columns_to_sample),
            "status": "completed" if columns_to_sample else "skipped",
            "row_limit": FOREIGN_KEY_SUGGESTION_ROW_LIMIT,
            "sampled_rows": 0,
            "checked_options": 0,
        }

        try:
            sampled_rows, values_by_column = await _foreign_key_suggestion_samples(
                db, table_name, columns_to_sample
            )
            row_check["sampled_rows"] = sampled_rows
            deadline = time.perf_counter() + (
                FOREIGN_KEY_SUGGESTION_TOTAL_TIME_LIMIT_MS / 1000
            )
            for column_info in columns:
                values = values_by_column.get(column_info["column"]) or []
                if not values:
                    continue
                for option in options_by_column[column_info["column"]]:
                    remaining_ms = int((deadline - time.perf_counter()) * 1000)
                    if remaining_ms <= 0:
                        raise ForeignKeySuggestionTimedOut
                    if await _foreign_key_suggestion_values_exist(
                        db,
                        option,
                        values,
                        min(FOREIGN_KEY_SUGGESTION_TIME_LIMIT_MS, remaining_ms),
                    ):
                        reasons = [
                            "type_match",
                            "sample_values_exist",
                        ] + _foreign_key_name_reasons(column_info["column"], option)
                        column_info["suggestions"].append(
                            {
                                "fk_table": option["fk_table"],
                                "fk_column": option["fk_column"],
                                "confidence": "sampled",
                                "sampled_values": len(values),
                                "reasons": reasons,
                            }
                        )
                    row_check["checked_options"] += 1
        except ForeignKeySuggestionTimedOut:
            row_check["status"] = "timed_out"

        return Response.json(
            {
                "ok": True,
                "database": database_name,
                "table": table_name,
                "row_check": row_check,
                "columns": columns,
            }
        )


class TableAlterView(BaseView):
    name = "table-alter"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        try:
            resolved = await self.ds.resolve_table(request)
        except NotFound as e:
            return Response.error([e.args[0]], 404)

        db = resolved.db
        database_name = db.name
        table_name = resolved.table

        try:
            data = await request.json()
        except json.JSONDecodeError as e:
            data = e
        except PayloadTooLarge as e:
            return Response.error([str(e)], 413)

        # A request that only adds or drops relationships does not need
        # alter-table: see _check_m2m_operations() for what it does need
        only_m2m = (
            isinstance(data, dict)
            and isinstance(data.get("operations"), list)
            and bool(data["operations"])
            and all(
                isinstance(operation, dict) and operation.get("op") in M2M_OPERATIONS
                for operation in data["operations"]
            )
        )
        if not only_m2m and not await self.ds.allowed(
            action="alter-table",
            resource=TableResource(database=database_name, table=table_name),
            actor=request.actor,
        ):
            return Response.error(["Permission denied: need alter-table"], 403)

        if not db.is_mutable:
            return Response.error(["Database is immutable"], 403)

        if isinstance(data, json.JSONDecodeError):
            return Response.error([f"Invalid JSON: {data}"], 400)

        if not isinstance(data, dict):
            return Response.error(["JSON must be a dictionary"], 400)

        try:
            alter_request = AlterTableRequest.model_validate(data)
        except ValidationError as e:
            return Response.error(_pydantic_errors(e), 400)

        try:
            m2m_adds, m2m_drops = await self._check_m2m_operations(
                request, resolved, alter_request.operations
            )
        except M2MSchemaError as e:
            return Response.error([e.message], e.status)

        def alter_table(conn):
            before_schema = _table_schema_from_conn(conn, table_name)
            # Drop junction tables first, so a new relationship or the
            # table's new name can reuse a dropped junction's name
            dropped = [
                (junction, drop_junction_in_conn(conn, junction))
                for _, junction, _ in m2m_drops
            ]

            def apply_operations(operation_conn):
                db_for_write = sqlite_utils.Database(operation_conn)
                table = db_for_write[table_name]
                current_table_name = table_name

                add_columns = []
                types = {}
                rename = {}
                rename_table_to = None
                drop = set()
                not_null = {}
                defaults = {}
                column_order = None
                pk = SQLITE_UTILS_DEFAULT
                add_foreign_keys = []
                drop_foreign_keys = []
                foreign_keys = None

                for operation in alter_request.operations:
                    if operation.op in M2M_OPERATIONS:
                        continue
                    args = operation.args
                    if operation.op == "add_column":
                        if args.not_null and not (
                            (
                                "default" in args.model_fields_set
                                and args.default is not None
                            )
                            or "default_expr" in args.model_fields_set
                        ):
                            raise ValueError(
                                "add_column args.default or args.default_expr is required when not_null is true"
                            )
                        add_columns.append(args)
                        if "default" in args.model_fields_set and not args.not_null:
                            defaults[args.name] = _literal_default(
                                db_for_write, args.default
                            )
                        if (
                            "default_expr" in args.model_fields_set
                            and not args.not_null
                        ):
                            defaults[args.name] = _default_expression_sql(
                                args.default_expr
                            )
                    elif operation.op == "rename_table":
                        rename_table_to = args.to
                    elif operation.op == "rename_column":
                        rename[args.name] = args.to
                    elif operation.op == "alter_column":
                        if args.type is not None:
                            types[args.name] = args.type
                        if args.not_null is not None:
                            not_null[args.name] = args.not_null
                        if "default" in args.model_fields_set:
                            defaults[args.name] = (
                                None
                                if args.default is None
                                else _literal_default(db_for_write, args.default)
                            )
                        if "default_expr" in args.model_fields_set:
                            defaults[args.name] = _default_expression_sql(
                                args.default_expr
                            )
                    elif operation.op == "drop_column":
                        drop.add(args.name)
                    elif operation.op == "set_primary_key":
                        pk = _primary_key_value(args.columns)
                    elif operation.op == "reorder_columns":
                        column_order = args.columns
                    elif operation.op == "add_foreign_key":
                        add_foreign_keys.append(args.tuple)
                    elif operation.op == "drop_foreign_key":
                        drop_foreign_keys.append(args.column)
                    elif operation.op == "set_foreign_keys":
                        foreign_keys = [fk.tuple for fk in args.foreign_keys]

                # The foreign keys that this request creates: the ones that
                # add_foreign_key or set_foreign_keys name and that the table
                # did not already have. set_foreign_keys lists every foreign
                # key on the table, including ones created outside Datasette,
                # and those are left as they are
                new_foreign_key_columns = []
                requested_foreign_keys = add_foreign_keys + (foreign_keys or [])
                if requested_foreign_keys:
                    existing_foreign_keys = {
                        (
                            rename.get(fk["column"], fk["column"]),
                            fk["other_table"].lower(),
                        )
                        for fk in get_outbound_foreign_keys(operation_conn, table_name)
                    }
                    new_foreign_key_columns = [
                        fk[0]
                        for fk in requested_foreign_keys
                        if (fk[0], fk[1].lower()) not in existing_foreign_keys
                    ]

                # Use a savepoint inside execute_write_fn's transaction so
                # write_wrapper hooks can still reject and roll back the write.
                with db_for_write.atomic():
                    for column in add_columns:
                        not_null_default = None
                        if column.not_null:
                            if "default_expr" in column.model_fields_set:
                                not_null_default = _default_expression_sql(
                                    column.default_expr
                                )
                            else:
                                not_null_default = _literal_default(
                                    db_for_write, column.default
                                )
                        table.add_column(
                            column.name,
                            column.type,
                            not_null_default=not_null_default,
                        )

                    should_transform = any(
                        (
                            types,
                            rename,
                            drop,
                            not_null,
                            defaults,
                            column_order is not None,
                            pk is not SQLITE_UTILS_DEFAULT,
                            add_foreign_keys,
                            drop_foreign_keys,
                            foreign_keys is not None,
                        )
                    )
                    if should_transform:
                        _check_renamed_columns(table.columns_dict, rename, drop)
                        table.transform(
                            types=types or None,
                            rename=rename or None,
                            drop=drop or None,
                            pk=pk,
                            not_null=not_null or None,
                            defaults=defaults or None,
                            column_order=column_order,
                            add_foreign_keys=add_foreign_keys or None,
                            drop_foreign_keys=drop_foreign_keys or None,
                            foreign_keys=foreign_keys,
                        )
                    if new_foreign_key_columns:
                        _index_foreign_key_columns(
                            operation_conn, current_table_name, new_foreign_key_columns
                        )
                    if (
                        rename_table_to is not None
                        and rename_table_to != current_table_name
                    ):
                        # With PRAGMA legacy_alter_table on, which is the default
                        # in some builds of SQLite including the one that ships
                        # with macOS, a rename only updates the foreign keys that
                        # reference the table if PRAGMA foreign_keys is on too.
                        # Turn it off for the rename so they always follow it.
                        # The pragma was added in SQLite 3.26.0 - an unknown
                        # pragma returns no rows
                        legacy_row = operation_conn.execute(
                            "PRAGMA legacy_alter_table"
                        ).fetchone()
                        legacy_alter_table = bool(legacy_row and legacy_row[0])
                        if legacy_alter_table:
                            operation_conn.execute("PRAGMA legacy_alter_table = OFF")
                        try:
                            operation_conn.execute(
                                f"alter table {escape_sqlite(current_table_name)} rename to {escape_sqlite(rename_table_to)}"
                            )
                        finally:
                            if legacy_alter_table:
                                operation_conn.execute("PRAGMA legacy_alter_table = ON")
                        current_table_name = rename_table_to

                return current_table_name, _table_schema_from_conn(
                    operation_conn, current_table_name
                )

            after_table_name, after_schema = apply_operations(conn)
            # Then create relationships, for the table under its new name
            # and with its new primary key
            created = []
            for index, m2m_create in m2m_adds:
                try:
                    check_structured_write_table(conn, after_table_name)
                    created.append(
                        create_m2m_in_conn(conn, after_table_name, m2m_create)
                    )
                except M2MSchemaError as e:
                    # Rolls back the whole request
                    raise M2MSchemaError(f"operations.{index}: {e.message}", e.status)
            return before_schema, after_schema, after_table_name, dropped, created

        try:
            (
                before_schema,
                after_schema,
                after_table_name,
                m2m_dropped,
                m2m_created,
            ) = await db.execute_write_fn(alter_table, request=request)
        except M2MSchemaError as e:
            return Response.error([e.message], e.status)
        except Exception as e:  # noqa: BLE001
            # TODO: narrow to expected write errors so Datasette bugs surface as 500s
            return Response.error([str(e)], 400)

        if m2m_dropped:
            await m2m_dropped_events(self.ds, request, db, m2m_dropped)

        altered = before_schema != after_schema
        if altered:
            await self.ds.track_event(
                AlterTableEvent(
                    request.actor,
                    database=database_name,
                    table=after_table_name,
                    before_schema=before_schema,
                    after_schema=after_schema,
                )
            )

        table_url = self.ds.absolute_url(
            request, self.ds.urls.table(database_name, after_table_name)
        )
        table_api_url = self.ds.absolute_url(
            request, self.ds.urls.table(database_name, after_table_name, format="json")
        )
        details = {
            "ok": True,
            "database": database_name,
            "table": after_table_name,
            "table_url": table_url,
            "table_api_url": table_api_url,
            "altered": altered,
            "schema": after_schema,
            "before_schema": before_schema,
            "operations_applied": len(alter_request.operations),
        }
        if m2m_adds or m2m_drops:
            await m2m_created_events(self.ds, request, db, m2m_created)
            config = await self.ds.table_config(database_name, after_table_name)
            details["m2m_config"] = m2m_config_kind(config)
            details["created_tables"] = [
                name for created in m2m_created for name, _ in created.created_tables
            ]
            details["dropped_tables"] = [junction for junction, _ in m2m_dropped]
            details["m2m"] = {}
            for created in m2m_created:
                details["m2m"].update(
                    await relationship_metadata(
                        self.ds, request, db, after_table_name, created
                    )
                )
            details["m2m_dropped"] = [
                {
                    "junction": junction,
                    "row_count": row_count,
                    "relationships": names,
                }
                for (junction, row_count), (_, _, names) in zip(m2m_dropped, m2m_drops)
            ]
        return Response.json(details, status=200)

    async def _check_m2m_operations(self, request, resolved, operations):
        """
        Parse and check the add_m2m and drop_m2m operations before anything
        is written, raising ``M2MSchemaError``. Returns ``(adds, drops)``:
        ``[(index, M2MCreateRequest)]`` and ``[(index, junction, names)]``.
        """
        db = resolved.db
        table_name = resolved.table
        if not any(operation.op in M2M_OPERATIONS for operation in operations):
            return [], []
        if resolved.is_view:
            raise M2MSchemaError("Views cannot have many-to-many relationships")
        if not await self.ds.allowed(
            action="view-table",
            resource=TableResource(database=db.name, table=table_name),
            actor=request.actor,
        ):
            raise M2MSchemaError("Permission denied: need view-table", 403)
        final_table_name = table_name
        for operation in operations:
            if operation.op == "rename_table":
                final_table_name = operation.args.to
        adds = []
        drops = []
        for index, operation in enumerate(operations):
            try:
                if operation.op == "add_m2m":
                    m2m_create = parse_m2m_create_body(operation.args)
                    links_itself = not m2m_create.create_other_table and (
                        m2m_create.other_table.lower()
                        in (table_name.lower(), final_table_name.lower())
                    )
                    if links_itself:
                        # The table itself, by its old or its new name
                        m2m_create.other_table = final_table_name
                    await check_m2m_create_permissions(
                        self.ds,
                        request,
                        db,
                        final_table_name,
                        m2m_create,
                        new_table=links_itself,
                    )
                    adds.append((index, m2m_create))
                elif operation.op == "drop_m2m":
                    junction = operation.args.junction
                    if any(junction.lower() == d[1].lower() for d in drops):
                        raise M2MSchemaError(f"{junction} is dropped more than once")
                    _, names = await check_m2m_drop(
                        self.ds, request, db, table_name, junction
                    )
                    drops.append((index, junction, names))
            except M2MSchemaError as e:
                raise M2MSchemaError(f"operations.{index}: {e.message}", e.status)
        if len(adds) > MAX_M2M_PER_CREATE_TABLE:
            raise M2MSchemaError(
                f"add_m2m can create at most {MAX_M2M_PER_CREATE_TABLE} "
                "relationships in one request"
            )
        return adds, drops
