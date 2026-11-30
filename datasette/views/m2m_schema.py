"""
Listing, creating and removing a table's many-to-many relationships:

- ``GET /<database>/<table>/-/m2m`` lists them, with link counts
- ``POST /<database>/<table>/-/m2m/-/create`` creates a junction table
- ``POST /<database>/<table>/-/m2m/-/drop`` drops one

The ``/-/`` after ``m2m`` keeps these apart from relationship names.
"""

import json

import sqlite_utils

from datasette.database import QueryInterrupted
from datasette.events import CreateTableEvent, DropTableEvent
from datasette.m2m import (
    JUNCTION_REPEATABLE_DESCRIPTION,
    M2M_COUNT_CAP,
    _all_foreign_keys,
    _displayed_from_relation,
    _same_table,
    _two_foreign_keys,
    detected_m2m_relations_for_table,
    displayed_m2m_relations_for_table,
    junction_kind,
    links_editable_by_default,
    m2m_relation_metadata,
    resolve_m2m_relation,
)
from datasette.m2m_schema import (
    M2MSchemaError,
    create_m2m_in_conn,
    parse_m2m_create_body,
)
from datasette.resources import DatabaseResource, TableResource
from datasette.utils import confirm_from_json, escape_sqlite
from datasette.utils.asgi import BadRequest, NotFound, PayloadTooLarge, Response
from datasette.utils.sqlite import check_structured_write_table

from .base import BaseView

# Why the alter dialog cannot remove a repeatable junction table
JUNCTION_REPEATABLE_REASON = "It is " + JUNCTION_REPEATABLE_DESCRIPTION


async def _json_body(request):
    try:
        return await request.json()
    except json.JSONDecodeError as e:
        raise M2MSchemaError(f"Invalid JSON: {e}")
    except PayloadTooLarge as e:
        raise M2MSchemaError(str(e), 413)


def m2m_config_kind(config):
    """
    ``"list"`` if the table's configuration lists its relationships, so new
    ones are not shown until they are added to the list, ``"off"`` for
    ``m2m: false``, otherwise None.
    """
    m2m = (config or {}).get("m2m")
    if m2m is False:
        return "off"
    if isinstance(m2m, list):
        return "list"
    return None


async def relationship_metadata(datasette, request, db, table, created):
    """
    ``{name: info}`` for the relationships through a junction table that was
    just created, in the shape the ``m2m`` extra uses, plus ``displayed``:
    whether the table's pages show it, which they do not if the table's
    ``m2m`` configuration lists its relationships.
    """
    displayed_names = {
        d.name
        for d in await displayed_m2m_relations_for_table(
            datasette, request, db.name, table
        )
    }
    far_columns = (
        [created.far_column, created.near_column]
        if created.self_referential
        else [None]
    )
    metadata = {}
    for far_column in far_columns:
        try:
            relation = await resolve_m2m_relation(
                datasette, request, db.name, table, created.junction, far_column
            )
        except BadRequest:
            # The actor can create tables but cannot view the new junction
            # table. The write has been committed, so this is still a
            # success, as it is for the create table API: the response
            # just leaves out what needs view-table on the junction.
            continue
        label = (
            f"{relation.other_table} ({relation.far_column})"
            if created.self_referential
            else None
        )
        displayed = await _displayed_from_relation(
            datasette, request, db, relation, label=label
        )
        if displayed is None:
            continue
        info = m2m_relation_metadata(datasette, db, displayed)
        info["displayed"] = displayed.name in displayed_names
        metadata[displayed.name] = info
    return metadata


async def visible_schema_names(datasette, actor, db):
    """
    The names in the schema of ``db`` that ``actor`` can know about, sorted:
    tables and views they have ``view-table`` on, and the indexes and
    triggers of those tables. Used so clients can suggest names that are
    free without listing tables the actor cannot see.
    """
    rows = await db.execute(
        "select type, name, tbl_name from sqlite_master "
        "where name is not null order by name"
    )
    # One bulk permission query for every table and view, as the database
    # page uses to list them, rather than a check for each one
    page = await datasette.allowed_resources(
        "view-table", actor, parent=db.name, limit=1000
    )
    can_view = {resource.child async for resource in page.all()}
    # That query reads the internal catalog, which can be up to a second
    # behind the schema (see refresh_schemas()): tables it does not know
    # about yet, such as one created by the previous request, are checked
    # one at a time
    catalog = {
        row[0]
        for row in await datasette.get_internal_database().execute(
            "select table_name from catalog_tables where database_name = :db "
            "union select view_name from catalog_views where database_name = :db",
            {"db": db.name},
        )
    }
    for type_, name, _ in rows.rows:
        if (
            type_ in ("table", "view")
            and name not in catalog
            and await datasette.allowed(
                action="view-table",
                resource=TableResource(database=db.name, table=name),
                actor=actor,
            )
        ):
            can_view.add(name)
    names = []
    for type_, name, tbl_name in rows.rows:
        table = name if type_ in ("table", "view") else tbl_name
        if table in can_view:
            names.append(name)
    return names


async def visible_schema_name_set(datasette, actor, db):
    "``visible_schema_names()``, lower-cased, for ``create_m2m_in_conn()``"
    return {name.lower() for name in await visible_schema_names(datasette, actor, db)}


async def check_m2m_create_permissions(
    datasette, request, db, table, create, new_table=False
):
    """
    Raise ``M2MSchemaError`` unless the actor can create a relationship
    between ``table`` and ``create.other_table``: ``create-table`` on the
    database, and ``view-table`` on both tables. A table the actor cannot
    see is reported as not found. ``new_table`` is True if ``table`` is
    about to be created, so it can be linked to itself.
    """
    if not db.is_mutable:
        raise M2MSchemaError("Database is immutable", 403)
    if not await datasette.allowed(
        action="create-table",
        resource=DatabaseResource(database=db.name),
        actor=request.actor,
    ):
        raise M2MSchemaError("Permission denied: need create-table", 403)
    if new_table and create.other_table.lower() == table.lower():
        return
    if not create.create_other_table:
        other = create.other_table
        if not (
            (await db.table_exists(other) or await db.view_exists(other))
            and await datasette.allowed(
                action="view-table",
                resource=TableResource(database=db.name, table=other),
                actor=request.actor,
            )
        ):
            raise M2MSchemaError(f"Table not found: {other}", 404)


async def m2m_created_events(datasette, request, db, created_list):
    for created in created_list:
        for table_name, schema in created.created_tables:
            await datasette.track_event(
                CreateTableEvent(
                    request.actor,
                    database=db.name,
                    table=table_name,
                    schema=schema,
                )
            )


async def _resolve_writable_table(datasette, request):
    try:
        resolved = await datasette.resolve_table(request)
    except NotFound as e:
        raise M2MSchemaError(e.args[0], 404)
    if resolved.is_view:
        raise M2MSchemaError("Views cannot have many-to-many relationships")
    if not await datasette.allowed(
        action="view-table",
        resource=TableResource(database=resolved.db.name, table=resolved.table),
        actor=request.actor,
    ):
        raise M2MSchemaError("Permission denied: need view-table", 403)
    return resolved


class M2MCreateView(BaseView):
    name = "m2m-create"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        try:
            return await self._post(request)
        except M2MSchemaError as e:
            return Response.error([e.message], e.status)

    async def _post(self, request):
        resolved = await _resolve_writable_table(self.ds, request)
        db = resolved.db
        table = resolved.table
        data = await _json_body(request)
        create = parse_m2m_create_body(data)
        await check_m2m_create_permissions(self.ds, request, db, table, create)

        visible_names = await visible_schema_name_set(self.ds, request.actor, db)

        def write(conn):
            check_structured_write_table(conn, table)
            return create_m2m_in_conn(conn, table, create, visible_names)

        try:
            created = await db.execute_write_fn(write, request=request)
        except M2MSchemaError:
            raise
        except Exception as e:  # noqa: BLE001
            # Errors from SQLite or a write_wrapper hook, nothing was written
            raise M2MSchemaError(str(e))
        await m2m_created_events(self.ds, request, db, [created])
        config = await self.ds.table_config(db.name, table)
        return Response.json(
            {
                "ok": True,
                "database": db.name,
                "table": table,
                "other_table": created.other_table,
                "junction": created.junction,
                "junction_url": self.ds.absolute_url(
                    request, self.ds.urls.table(db.name, created.junction)
                ),
                "created_tables": [name for name, _ in created.created_tables],
                "schema": created.created_tables[-1][1],
                "m2m_config": m2m_config_kind(config),
                "m2m": await relationship_metadata(
                    self.ds, request, db, table, created
                ),
            },
            status=201,
        )


async def _junction_for_table(datasette, request, db, table, junction):
    """
    ``(pairs, kind)`` for ``junction`` if it is a table with exactly two
    single-column foreign keys, at least one of them to ``table``, that the
    actor can see. Raises ``M2MSchemaError`` otherwise.
    """
    not_found = M2MSchemaError(
        f"{junction} is not a many-to-many junction table for {table}"
    )
    if not isinstance(junction, str) or not await db.table_exists(junction):
        raise not_found
    if not await datasette.allowed(
        action="view-table",
        resource=TableResource(database=db.name, table=junction),
        actor=request.actor,
    ):
        raise not_found
    fks = [row for row in await _all_foreign_keys(db) if _same_table(row[0], junction)]
    pairs = _two_foreign_keys(fks)
    if pairs is None or not any(_same_table(other, table) for _, other in pairs):
        raise not_found
    return pairs, await junction_kind(db, junction)


async def _extra_column_names(db, junction, pairs):
    "The extra columns of a junction table, see junction_extra_columns()"
    fk_columns = {column for column, _ in pairs}
    pks = await db.primary_keys(junction)
    return [
        column.name
        for column in await db.table_column_details(junction)
        if column.name not in fk_columns
        and not column.hidden
        and not column.generated
        and not (
            pks == [column.name] and (column.type or "").strip().upper() == "INTEGER"
        )
    ]


async def _count_capped(datasette, db, table):
    "``(count, capped, timed_out)`` for the rows of ``table``, up to the cap"
    try:
        count = (
            await db.execute(
                f"select count(*) from (select 1 from {escape_sqlite(table)} limit {M2M_COUNT_CAP + 1})",
                custom_time_limit=datasette.setting("facet_time_limit_ms"),
            )
        ).single_value()
    except QueryInterrupted:
        return None, False, True
    if count > M2M_COUNT_CAP:
        return M2M_COUNT_CAP, True, False
    return count, False, False


async def check_m2m_drop(datasette, request, db, table, junction):
    """
    Raise ``M2MSchemaError`` unless the actor can remove the relationship
    through ``junction``: it must be a junction table of ``table`` whose
    links can be edited (see ``links_editable_by_default()``),
    and the actor needs ``drop-table`` on it. Returns ``(pairs, names)``,
    the junction's foreign keys and the names of the relationships of
    ``table`` that go through it.
    """
    if not db.is_mutable:
        raise M2MSchemaError("Database is immutable", 403)
    pairs, kind = await _junction_for_table(datasette, request, db, table, junction)
    if not links_editable_by_default(kind):
        raise M2MSchemaError(
            f"Cannot remove {junction}: it is {JUNCTION_REPEATABLE_DESCRIPTION}, "
            "so its rows may hold data of their own. Drop the table itself if "
            "you want to delete it"
        )
    if not await datasette.allowed(
        action="drop-table",
        resource=TableResource(database=db.name, table=junction),
        actor=request.actor,
    ):
        raise M2MSchemaError(f"Permission denied: need drop-table on {junction}", 403)
    names = sorted(
        d.name
        for d in await detected_m2m_relations_for_table(
            datasette, request, db.name, table
        )
        if d.relation.junction == junction
    )
    return pairs, names


def drop_junction_in_conn(conn, junction):
    "Drop the junction table, returning the number of rows it held"
    row_count = conn.execute(
        f"select count(*) from {escape_sqlite(junction)}"
    ).fetchone()[0]
    sqlite_utils.Database(conn)[junction].drop()
    return row_count


async def m2m_dropped_events(datasette, request, db, dropped):
    "Events and a flash message for each ``(junction, row_count)`` dropped"
    for junction, row_count in dropped:
        await datasette.track_event(
            DropTableEvent(actor=request.actor, database=db.name, table=junction)
        )
        datasette.add_message(
            request,
            "Removed the relationship through {}: dropped the table and its {} "
            "row{}".format(junction, f"{row_count:,}", "" if row_count == 1 else "s"),
            datasette.WARNING,
        )


class M2MDropView(BaseView):
    name = "m2m-drop"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        try:
            return await self._post(request)
        except M2MSchemaError as e:
            return Response.error([e.message], e.status)

    async def _post(self, request):
        resolved = await _resolve_writable_table(self.ds, request)
        db = resolved.db
        table = resolved.table
        if not db.is_mutable:
            raise M2MSchemaError("Database is immutable", 403)
        data = await _json_body(request)
        if not isinstance(data, dict):
            raise M2MSchemaError("JSON must be an object")
        invalid = sorted(set(data) - {"junction", "confirm"})
        if invalid:
            raise M2MSchemaError("Invalid keys: {}".format(", ".join(invalid)))
        junction = data.get("junction")
        if not junction:
            raise M2MSchemaError("junction is required")
        try:
            confirm = confirm_from_json(data)
        except ValueError as e:
            raise M2MSchemaError(str(e))
        pairs, names = await check_m2m_drop(self.ds, request, db, table, junction)
        extra_columns = await _extra_column_names(db, junction, pairs)
        if not confirm:
            return Response.json(
                {
                    "ok": True,
                    "database": db.name,
                    "table": table,
                    "junction": junction,
                    "row_count": (
                        await db.execute(
                            f"select count(*) from {escape_sqlite(junction)}"
                        )
                    ).single_value(),
                    "extra_columns": extra_columns,
                    "relationships": names,
                    "message": 'Pass "confirm": true to confirm',
                }
            )

        try:
            row_count = await db.execute_write_fn(
                lambda conn: drop_junction_in_conn(conn, junction), request=request
            )
        except Exception as e:  # noqa: BLE001
            raise M2MSchemaError(str(e))
        await m2m_dropped_events(self.ds, request, db, [(junction, row_count)])
        return Response.json(
            {
                "ok": True,
                "database": db.name,
                "table": table,
                "junction": junction,
                "row_count": row_count,
                "relationships": names,
            }
        )


class M2MRelationshipsView(BaseView):
    name = "m2m-relationships"

    def __init__(self, datasette):
        self.ds = datasette

    async def get(self, request):
        try:
            return await self._get(request)
        except M2MSchemaError as e:
            return Response.error([e.message], e.status)

    async def _get(self, request):
        resolved = await _resolve_writable_table(self.ds, request)
        db = resolved.db
        table = resolved.table
        config = await self.ds.table_config(db.name, table)
        displayed = await displayed_m2m_relations_for_table(
            self.ds, request, db.name, table
        )
        displayed_names = {d.name for d in displayed}
        # Relationships the heuristic finds, then configured ones it does not
        relationships = list(
            await detected_m2m_relations_for_table(self.ds, request, db.name, table)
        )
        seen = {d.name for d in relationships}
        relationships.extend(d for d in displayed if d.name not in seen)
        by_junction = {}
        for d in relationships:
            by_junction.setdefault(d.relation.junction, []).append(d)
        can_create = db.is_mutable and await self.ds.allowed(
            action="create-table",
            resource=DatabaseResource(database=db.name),
            actor=request.actor,
        )
        junctions = []
        for junction, items in by_junction.items():
            kind = await junction_kind(db, junction)
            editable = links_editable_by_default(kind)
            can_drop = (
                editable
                and db.is_mutable
                and await self.ds.allowed(
                    action="drop-table",
                    resource=TableResource(database=db.name, table=junction),
                    actor=request.actor,
                )
            )
            links, links_capped, links_timed_out = await _count_capped(
                self.ds, db, junction
            )
            first = items[0]
            junctions.append(
                {
                    "junction": junction,
                    "junction_url": self.ds.urls.table(db.name, junction),
                    "other_table": first.relation.other_table,
                    "self_referential": _same_table(first.relation.other_table, table),
                    "links": links,
                    "links_capped": links_capped,
                    "links_timed_out": links_timed_out,
                    "junction_kind": kind,
                    "extra_columns": [c.name for c in first.extra_columns],
                    "displayed": any(d.name in displayed_names for d in items),
                    "can_remove": bool(can_drop),
                    "read_only_reason": (
                        None if editable else JUNCTION_REPEATABLE_REASON
                    ),
                    "relationships": [
                        dict(
                            m2m_relation_metadata(self.ds, db, d),
                            displayed=d.name in displayed_names,
                        )
                        for d in items
                    ],
                }
            )
        table_url = self.ds.urls.table(db.name, table)
        data = {
            "ok": True,
            "database": db.name,
            "table": table,
            "primary_keys": await db.primary_keys(table),
            "m2m_config": m2m_config_kind(config),
            "can_create": bool(can_create),
            "create_path": f"{table_url}/-/m2m/-/create",
            "drop_path": f"{table_url}/-/m2m/-/drop",
            "junctions": junctions,
        }
        if can_create:
            # So the UI can suggest a junction table name that is free
            # Only the names the actor can see: the API picks a free name
            # when none is given, and says a hidden one is not available
            data["names_in_use"] = await visible_schema_names(
                self.ds, request.actor, db
            )
        return Response.json(data)
