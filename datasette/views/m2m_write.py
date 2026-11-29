"""
POST /<database>/<table>/<row-pks>/-/m2m/<relationship> - add and remove
links between a row and rows of another table, by inserting and deleting
rows in the junction table.
"""

import json

from datasette.events import DeleteRowEvent, InsertRowsEvent, UpdateRowEvent
from datasette.m2m import (
    _NUMERIC_RE,
    M2M_MAX_SIZE,
    M2M_ROW_DEFAULT_SIZE,
    _displayed_from_relation,
    displayed_m2m_relations_for_table,
    extra_column_required,
    m2m_data_for_rows,
    m2m_size_from_request,
    parse_m2m_name,
    resolve_m2m_relation,
)
from datasette.utils import (
    WriteJsonValueError,
    decode_write_json_row,
    escape_sqlite,
    path_from_row_pks,
    untyped_columns,
)
from datasette.utils.asgi import BadRequest, PayloadTooLarge, Response
from datasette.utils.sqlite import check_structured_write_table

from .base import BaseView
from .row import _resolve_row_and_check_permission
from .table import _validate_column_types

# Most values that can be added or removed in one request
M2M_MAX_WRITE_VALUES = 1000


def _valid_value(value):
    return isinstance(value, (int, float, str)) and not isinstance(value, bool)


class _ItemError(ValueError):
    pass


class _NotLinked(Exception):
    def __init__(self, value):
        super().__init__(value)
        self.value = value


def _valid_extra_value(value):
    return value is None or isinstance(value, (int, float, str, bytes))


def _parse_item(item, key, relation, extra_columns):
    """
    ``(value, through)`` for one item of ``add`` or ``update``: a bare value,
    or ``{"value": v, "through": {column: value}}``. ``through`` may only
    name the junction table's extra columns.
    """
    if not isinstance(item, dict):
        if key == "update":
            raise _ItemError(
                'update items must be objects like {"value": 1, "through": '
                '{"column": "value"}}'
            )
        if not _valid_value(item):
            raise _ItemError(f"{key} must be a list of strings or numbers")
        return item, {}
    invalid = set(item) - {"value", "through"}
    if invalid:
        raise _ItemError(
            "Invalid keys in {} item: {}".format(key, ", ".join(sorted(invalid)))
        )
    value = item.get("value")
    if not _valid_value(value):
        raise _ItemError(f"Each {key} item needs a value that is a string or number")
    through = item.get("through")
    if through is None:
        through = {}
    if not isinstance(through, dict):
        raise _ItemError(
            f"through must be an object, in {key} item {json.dumps(value)}"
        )
    if key == "update" and not through:
        raise _ItemError(
            f"update item {json.dumps(value)} needs a through object with at least "
            "one column"
        )
    unknown = [c for c in through if c not in extra_columns]
    if unknown:
        if extra_columns:
            raise _ItemError(
                "Unknown column{} for {}: {}. Its extra columns are: {}".format(
                    "s" if len(unknown) > 1 else "",
                    relation.junction,
                    ", ".join(unknown),
                    ", ".join(extra_columns),
                )
            )
        raise _ItemError(f"{relation.junction} has no extra columns to set")
    try:
        through = decode_write_json_row(through)
    except WriteJsonValueError as e:
        raise _ItemError(str(e))
    for column, column_value in through.items():
        if isinstance(column_value, bool):
            through[column] = int(column_value)
        elif not _valid_extra_value(column_value):
            raise _ItemError(
                f"Invalid value for {column}: must be a string, number or null"
            )
    return value, through


def _not_editable_message(displayed, table):
    junction = displayed.relation.junction
    return (
        f"Cannot edit links through {junction}: it is not a simple junction "
        "table, because it has columns other than its two foreign keys and its "
        "primary key is not those two columns, or it does not have exactly two "
        f"foreign keys. Edit rows in the {junction} table directly, or list "
        f"{displayed.name} in the m2m configuration for {table} to edit "
        "links through it here"
    )


async def _find_relation(datasette, request, db, table, name):
    for displayed in await displayed_m2m_relations_for_table(
        datasette, request, db.name, table
    ):
        if displayed.name == name:
            return displayed
    # Relationships that are not displayed automatically can still be edited
    junction, far_column = parse_m2m_name(name)
    relation = await resolve_m2m_relation(
        datasette, request, db.name, table, junction, far_column
    )
    displayed = await _displayed_from_relation(datasette, request, db, relation)
    if displayed is None:
        raise BadRequest(f"Invalid m2m relationship: {name}")
    return displayed


class M2MWriteView(BaseView):
    name = "row-m2m"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        ok, resolved = await _resolve_row_and_check_permission(
            self.ds, request, "view-table"
        )
        if not ok:
            return resolved
        db = resolved.db
        table = resolved.table
        name = request.url_vars["m2m"]
        try:
            displayed = await _find_relation(self.ds, request, db, table, name)
        except BadRequest as e:
            return Response.error([str(e)], 404)
        relation = displayed.relation
        if not displayed.editable:
            return Response.error([_not_editable_message(displayed, table)], 400)

        try:
            data = await request.json()
        except json.JSONDecodeError as e:
            return Response.error([f"Invalid JSON: {e}"])
        except PayloadTooLarge as e:
            return Response.error([str(e)], 413)
        if not isinstance(data, dict):
            return Response.error(["JSON must be a dictionary"])
        invalid_keys = set(data.keys()) - {"add", "remove", "update"}
        if invalid_keys:
            return Response.error(
                ["Invalid keys: {}".format(", ".join(sorted(invalid_keys)))]
            )
        add = data.get("add") or []
        remove = data.get("remove") or []
        update = data.get("update") or []
        for key, values in (("add", add), ("remove", remove), ("update", update)):
            if not isinstance(values, list):
                return Response.error([f"{key} must be a list"], 400)
            if len(values) > M2M_MAX_WRITE_VALUES:
                return Response.error(
                    [f"{key} can have at most {M2M_MAX_WRITE_VALUES} values"], 400
                )
        if not all(_valid_value(v) for v in remove):
            return Response.error(["remove must be a list of strings or numbers"], 400)

        extra_columns = {c.name: c for c in displayed.extra_columns}

        # add items are a value, or {"value": v, "through": {column: value}}
        # with values for the junction table's extra columns. update items
        # always have both.
        try:
            add_items = [
                _parse_item(item, "add", relation, extra_columns) for item in add
            ]
            update_items = [
                _parse_item(item, "update", relation, extra_columns) for item in update
            ]
        except _ItemError as e:
            return Response.error([str(e)], 400)
        ct_errors = await _validate_column_types(
            self.ds,
            db.name,
            relation.junction,
            [through for _, through in add_items + update_items if through],
        )
        if ct_errors:
            return Response.error(ct_errors, 400)

        if not db.is_mutable:
            return Response.error(["Database is immutable"], 403)
        if add and not displayed.can_add:
            return Response.error(
                [f"Permission denied: need insert-row on {relation.junction}"], 403
            )
        if remove and not displayed.can_remove:
            return Response.error(
                [f"Permission denied: need delete-row on {relation.junction}"], 403
            )
        if update and not displayed.can_update:
            return Response.error(
                [f"Permission denied: need update-row on {relation.junction}"], 403
            )
        if update and not displayed.unique_pair:
            return Response.error(
                [
                    (
                        f"Cannot update links through {relation.junction}: it can "
                        "link the same pair of rows more than once, so a value "
                        "does not identify one row. Update rows in the "
                        f"{relation.junction} table directly"
                    )
                ],
                400,
            )

        try:
            near_value = resolved.row[relation.table_column]
        except (KeyError, IndexError):
            return Response.error(
                [f"Row has no {relation.table_column} column to link with"], 400
            )

        # Values to add must exist in the other table. The value stored in the
        # junction table is the other table's own value, so "3" sent for an
        # integer key is stored as 3.
        to_add = []
        if add_items:
            # Extra NOT NULL columns without defaults must be given a value
            required = [
                column.name
                for column in displayed.extra_columns
                if extra_column_required(column)
            ]
            for value, through in add_items:
                unset = [c for c in required if through.get(c) is None]
                if unset:
                    return Response.error(
                        [
                            "Cannot add {} through {}: column{} {} must be set, "
                            'for example {{"value": {}, "through": {{{}}}}}'.format(
                                json.dumps(value),
                                relation.junction,
                                "s" if len(unset) > 1 else "",
                                ", ".join(unset),
                                json.dumps(value),
                                ", ".join(f'"{c}": ...' for c in unset),
                            )
                        ],
                        400,
                    )
            missing = []
            seen = set()
            for value, through in add_items:
                if json.dumps(value) in seen:
                    continue
                seen.add(json.dumps(value))
                rows = await db.execute(
                    "select {col} from {other} where {col} = :value limit 1".format(
                        col=escape_sqlite(relation.other_column),
                        other=escape_sqlite(relation.other_table),
                    ),
                    {"value": value},
                )
                row = rows.first()
                if row is None:
                    missing.append(value)
                else:
                    to_add.append((row[0], through))
            if missing:
                return Response.error(
                    [
                        "Values not found in {}.{}: {}".format(
                            relation.other_table,
                            relation.other_column,
                            ", ".join(json.dumps(v) for v in missing),
                        )
                    ],
                    400,
                )

        junction_sql = escape_sqlite(relation.junction)
        near_sql = escape_sqlite(relation.near_column)
        far_sql = escape_sqlite(relation.far_column)
        junction_pks = await db.primary_keys(relation.junction) or ["rowid"]

        def far_matches(value, param):
            if (
                relation.far_column_untyped
                and isinstance(value, str)
                and _NUMERIC_RE.match(value.strip())
            ):
                return (
                    f"({far_sql} = :{param} or {far_sql} = cast(:{param} as numeric))"
                )
            return f"{far_sql} = :{param}"

        def write(conn):
            check_structured_write_table(conn, relation.junction)
            removed = added = 0
            updated_pks = []
            for value in remove:
                cursor = conn.execute(
                    f"delete from {junction_sql} where {near_sql} = :near and "
                    + far_matches(value, "far"),
                    {"near": near_value, "far": value},
                )
                removed += cursor.rowcount
            for value, through in update_items:
                where = f"{near_sql} = :near and " + far_matches(value, "far")
                params = {"near": near_value, "far": value}
                pks = conn.execute(
                    "select {} from {} where {}".format(
                        ", ".join(escape_sqlite(pk) for pk in junction_pks),
                        junction_sql,
                        where,
                    ),
                    params,
                ).fetchall()
                if not pks:
                    raise _NotLinked(value)
                columns = list(through)
                for i, column in enumerate(columns):
                    params[f"u{i}"] = through[column]
                conn.execute(
                    "update {} set {} where {}".format(
                        junction_sql,
                        ", ".join(
                            f"{escape_sqlite(column)} = :u{i}"
                            for i, column in enumerate(columns)
                        ),
                        where,
                    ),
                    params,
                )
                updated_pks.extend(list(row) for row in pks)
            for value, through in to_add:
                # Extra columns that are not given keep their defaults
                columns = list(through)
                params = {"near": near_value, "far": value}
                for i, column in enumerate(columns):
                    params[f"a{i}"] = through[column]
                cursor = conn.execute(
                    "insert into {j} ({cols}) select {values} where not exists ("
                    "select 1 from {j} where {near} = :near and {far} = :far)".format(
                        j=junction_sql,
                        cols=", ".join(
                            [near_sql, far_sql] + [escape_sqlite(c) for c in columns]
                        ),
                        values=", ".join(
                            [":near", ":far"] + [f":a{i}" for i in range(len(columns))]
                        ),
                        near=near_sql,
                        far=far_sql,
                    ),
                    params,
                )
                added += cursor.rowcount
            return added, removed, updated_pks

        try:
            added, removed, updated_pks = await db.execute_write_fn(
                write, request=request
            )
        except _NotLinked as e:
            # Nothing was written: the whole request is one transaction
            return Response.error(
                [f"Cannot update {json.dumps(e.value)}: it is not linked to this row"],
                400,
            )
        except Exception as e:  # noqa: BLE001
            # Mirrors the other write endpoints
            return Response.error([str(e)], 400)

        for pks in updated_pks:
            await self.ds.track_event(
                UpdateRowEvent(
                    actor=request.actor,
                    database=db.name,
                    table=relation.junction,
                    pks=pks,
                )
            )
        if added:
            await self.ds.track_event(
                InsertRowsEvent(
                    actor=request.actor,
                    database=db.name,
                    table=relation.junction,
                    num_rows=added,
                    ignore=True,
                    replace=False,
                )
            )
        if removed:
            # The junction rows have no single primary key to report, so the
            # event names the row whose links were removed
            await self.ds.track_event(
                DeleteRowEvent(
                    actor=request.actor,
                    database=db.name,
                    table=relation.junction,
                    pks=[near_value],
                )
            )

        try:
            size = m2m_size_from_request(request, M2M_ROW_DEFAULT_SIZE)
        except BadRequest:
            size = M2M_ROW_DEFAULT_SIZE
        size = min(size, M2M_MAX_SIZE)
        row_path = path_from_row_pks(
            resolved.row,
            resolved.pks,
            not resolved.pks,
            typed_columns=untyped_columns(await db.table_column_details(table)),
        )
        m2m = await m2m_data_for_rows(
            self.ds,
            request,
            db,
            table,
            [resolved.row],
            resolved.pks,
            size,
            row_paths=[row_path],
            displayed_relations=[displayed],
        )
        info = m2m.get(displayed.name) or {}
        result = {
            "ok": True,
            "added": added,
            "removed": removed,
            "updated": len(updated_pks),
            "name": displayed.name,
            "row_path": row_path,
            "can_add": displayed.can_add,
            "can_remove": displayed.can_remove,
            "can_update": displayed.can_update,
            "timed_out": info.get("timed_out", False),
        }
        result.update(info.get("rows", {}).get(row_path) or {})
        return Response.json(result)
