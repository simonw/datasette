"""
POST /<database>/<table>/<row-pks>/-/m2m/<relationship> - add and remove
links between a row and rows of another table, by inserting and deleting
rows in the junction table.
"""

import json

from datasette.events import DeleteRowEvent, InsertRowsEvent
from datasette.m2m import (
    _NUMERIC_RE,
    M2M_MAX_SIZE,
    M2M_ROW_DEFAULT_SIZE,
    _displayed_from_relation,
    displayed_m2m_relations_for_table,
    m2m_data_for_rows,
    m2m_size_from_request,
    parse_m2m_name,
    resolve_m2m_relation,
)
from datasette.utils import escape_sqlite, path_from_row_pks, untyped_columns
from datasette.utils.asgi import BadRequest, PayloadTooLarge, Response
from datasette.utils.sqlite import check_structured_write_table

from .base import BaseView
from .row import _resolve_row_and_check_permission

# Most values that can be added or removed in one request
M2M_MAX_WRITE_VALUES = 1000


def _valid_value(value):
    return isinstance(value, (int, float, str)) and not isinstance(value, bool)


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

        try:
            data = await request.json()
        except json.JSONDecodeError as e:
            return Response.error([f"Invalid JSON: {e}"])
        except PayloadTooLarge as e:
            return Response.error([str(e)], 413)
        if not isinstance(data, dict):
            return Response.error(["JSON must be a dictionary"])
        invalid_keys = set(data.keys()) - {"add", "remove"}
        if invalid_keys:
            return Response.error(
                ["Invalid keys: {}".format(", ".join(sorted(invalid_keys)))]
            )
        add = data.get("add") or []
        remove = data.get("remove") or []
        for key, values in (("add", add), ("remove", remove)):
            if not isinstance(values, list) or not all(_valid_value(v) for v in values):
                return Response.error(
                    [f"{key} must be a list of strings or numbers"], 400
                )
            if len(values) > M2M_MAX_WRITE_VALUES:
                return Response.error(
                    [f"{key} can have at most {M2M_MAX_WRITE_VALUES} values"], 400
                )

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
        if add:
            missing = []
            for value in dict.fromkeys(add):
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
                    to_add.append(row[0])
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
            # Other NOT NULL columns without defaults cannot be filled in here
            pks = await db.primary_keys(relation.junction)
            required = [
                column.name
                for column in await db.table_column_details(relation.junction)
                if column.notnull
                and column.default_value is None
                and not getattr(column, "generated", None)
                and column.name not in (relation.near_column, relation.far_column)
                and not (
                    pks == [column.name]
                    and (column.type or "").strip().upper() == "INTEGER"
                )
            ]
            if required:
                return Response.error(
                    [
                        "Cannot add links through {}: column{} {} must be set, so "
                        "insert rows into the {} table directly".format(
                            relation.junction,
                            "s" if len(required) > 1 else "",
                            ", ".join(required),
                            relation.junction,
                        )
                    ],
                    400,
                )

        junction_sql = escape_sqlite(relation.junction)
        near_sql = escape_sqlite(relation.near_column)
        far_sql = escape_sqlite(relation.far_column)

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
            for value in remove:
                cursor = conn.execute(
                    f"delete from {junction_sql} where {near_sql} = :near and "
                    + far_matches(value, "far"),
                    {"near": near_value, "far": value},
                )
                removed += cursor.rowcount
            for value in to_add:
                cursor = conn.execute(
                    f"insert into {junction_sql} ({near_sql}, {far_sql}) "
                    f"select :near, :far where not exists ("
                    f"select 1 from {junction_sql} where {near_sql} = :near "
                    f"and {far_sql} = :far)",
                    {"near": near_value, "far": value},
                )
                added += cursor.rowcount
            return added, removed

        try:
            added, removed = await db.execute_write_fn(write, request=request)
        except Exception as e:  # noqa: BLE001
            # Mirrors the other write endpoints
            return Response.error([str(e)], 400)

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
            "name": displayed.name,
            "row_path": row_path,
            "can_add": displayed.can_add,
            "can_remove": displayed.can_remove,
            "timed_out": info.get("timed_out", False),
        }
        result.update(info.get("rows", {}).get(row_path) or {})
        return Response.json(result)
