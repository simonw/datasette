import itertools
from dataclasses import dataclass, field
from typing import ClassVar

from markupsafe import Markup

from datasette.column_types import SQLiteType
from datasette.database import QueryInterrupted
from datasette.extras import Extra, ExtraExample, ExtraRegistry, ExtraScope, Provider
from datasette.facets import M2MFacet, start_suggest_deadline
from datasette.incoming_columns import incoming_cells_for_rows
from datasette.labels import label_info
from datasette.m2m import (
    M2M_PREFIX,
    M2M_ROW_DEFAULT_SIZE,
    M2M_TABLE_DEFAULT_SIZE,
    M2MUnavailable,
    detected_m2m_relations_for_table,
    displayed_m2m_relations_for_table,
    incoming_foreign_key_details,
    m2m_data_for_rows,
    m2m_display_available,
    m2m_failed,
    m2m_filter_ui,
    m2m_full_from_request,
    m2m_size_from_request,
    m2m_through_for_rows,
    row_paths_for_rows,
)
from datasette.m2m_html import m2m_cells_for_rows
from datasette.plugins import pm
from datasette.relationship_columns import (
    REF_FILTER_PREFIX,
    ref_filter_ui,
    relationship_column_choices,
    table_columns,
    table_relationships,
)
from datasette.resources import DatabaseResource, TableResource
from datasette.utils import (
    await_me_maybe,
    call_with_supported_arguments,
    row_has_null_primary_key,
    rowid_column_name,
    table_xinfo_hidden,
    to_css_class,
    untyped_columns,
)
from datasette.utils.asgi import BadRequest


@dataclass(frozen=True)
class TableExtraContext:
    datasette: object
    request: object
    resolved: object
    db: object
    database_name: str
    table_name: str
    is_view: bool
    private: bool
    rows: list
    columns: list
    expanded_columns: list
    results_description: list
    table_columns: list
    pks: list
    count_sql: str
    from_sql: str
    from_sql_params: dict
    nocount: object
    nofacet: object
    nosuggest: object
    next_arg: object
    next_url: str | None
    sql: str
    sql_no_order_no_limit: str
    params: dict
    table_metadata: dict
    filters: object
    extra_human_descriptions: list
    sort: str | None
    sort_desc: str | None
    sortable_columns: set
    extras: set
    extra_registry: ExtraRegistry
    display_columns_and_rows: object
    run_sequential: object
    query_name: str | None = None
    scope: ExtraScope = ExtraScope.TABLE
    # {column: other_table} for foreign keys to tables with no label column
    foreign_key_links: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RowExtraContext:
    datasette: object
    request: object
    db: object
    database_name: str
    table_name: str
    private: bool
    rows: list
    columns: list
    pks: list
    pk_values: list
    sql: str
    params: dict
    extras: set
    extra_registry: ExtraRegistry
    foreign_key_tables: object
    incoming_foreign_keys: object
    is_view: bool = False
    scope: ExtraScope = ExtraScope.ROW


@dataclass(frozen=True)
class QueryExtraContext:
    datasette: object
    request: object
    db: object
    database_name: str
    private: bool
    rows: list
    columns: list
    sql: str | None
    params: dict
    query_name: str | None
    metadata: dict
    extras: set
    extra_registry: ExtraRegistry
    table_name: str | None = None
    is_view: bool = False
    pks: list | None = None
    scope: ExtraScope = ExtraScope.QUERY


class CountSqlExtra(Extra):
    description = "SQL query string used to calculate the total count for the current table view, including active filters."
    example = ExtraExample("/fixtures/facetable.json?_size=0&_extra=count_sql")
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        return context.count_sql


class CountExtra(Extra):
    description = "Total count of rows matching these filters"
    example = ExtraExample("/fixtures/facetable.json?_extra=count")
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    expensive = True

    async def resolve(self, context):
        count = None
        if (
            not context.db.is_mutable
            and context.datasette.inspect_data
            and context.count_sql == f"select count(*) from {context.table_name} "
        ):
            try:
                count = context.datasette.inspect_data[context.database_name]["tables"][
                    context.table_name
                ]["count"]
            except KeyError:
                pass

        if context.count_sql and count is None and not context.nocount:
            count_sql_limited = f"select count(*) from (select * {context.from_sql} limit {context.db.count_limit + 1})"
            try:
                count_rows = list(
                    await context.db.execute(count_sql_limited, context.from_sql_params)
                )
                count = count_rows[0][0]
            except QueryInterrupted:
                pass
        return count


def count_is_truncated(datasette, db, database_name, table_name, count_sql, count):
    if count != db.count_limit + 1:
        return False
    if (
        not db.is_mutable
        and datasette.inspect_data
        and count_sql == f"select count(*) from {table_name} "
    ):
        try:
            datasette.inspect_data[database_name]["tables"][table_name]["count"]
            return False
        except KeyError:
            pass
    return True


class CountTruncatedExtra(Extra):
    description = "True if the count hit Datasette's counting limit, meaning the real number of matching rows is at least the reported count."
    example = ExtraExample("/fixtures/facetable.json?_extra=count,count_truncated")
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    expensive = True

    async def resolve(self, context, count):
        return count_is_truncated(
            context.datasette,
            context.db,
            context.database_name,
            context.table_name,
            context.count_sql,
            count,
        )


class FacetInstancesProvider(Provider):
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context, count):
        facet_instances = []
        facet_classes = list(
            itertools.chain.from_iterable(pm.hook.register_facet_classes())
        )
        for facet_class in facet_classes:
            facet_instances.append(
                facet_class(
                    context.datasette,
                    context.request,
                    context.database_name,
                    sql=context.sql_no_order_no_limit,
                    params=context.from_sql_params,
                    table=context.table_name,
                    table_config=context.table_metadata,
                    row_count=count,
                )
            )
        return facet_instances


class FacetResultsExtra(Extra):
    description = "Results of facets calculated against this data. A dictionary with ``results`` and ``timed_out`` keys: ``results`` maps facet names to facet dictionaries with ``name``, ``type``, ``results`` and URL keys, and each facet result item includes ``value``, ``label``, ``count`` and ``toggle_url``."
    example = ExtraExample(
        value={
            "results": {
                "state": {
                    "name": "state",
                    "type": "column",
                    "results": [
                        {"value": "CA", "label": "CA", "count": 10},
                        {"value": "MI", "label": "MI", "count": 4},
                    ],
                }
            },
            "timed_out": [],
        },
        note="Shape abbreviated from /fixtures/facetable.json?_facet=state&_extra=facet_results.",
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    expensive = True
    docs_note = "See :ref:`facets` for details of how facets work."

    async def resolve(self, context, facet_instances):
        facet_results = {}
        facets_timed_out = []

        if not context.nofacet:
            facet_awaitables = [facet.facet_results() for facet in facet_instances]
            facet_awaitable_results = await context.run_sequential(*facet_awaitables)
            for (
                instance_facet_results,
                instance_facets_timed_out,
            ) in facet_awaitable_results:
                for facet_info in instance_facet_results:
                    base_key = facet_info["name"]
                    key = base_key
                    i = 1
                    while key in facet_results:
                        i += 1
                        key = f"{base_key}_{i}"
                    facet_results[key] = facet_info
                facets_timed_out.extend(instance_facets_timed_out)

        return {
            "results": facet_results,
            "timed_out": facets_timed_out,
        }


class FacetsTimedOutExtra(Extra):
    description = (
        "List of names of facet calculations that exceeded the facet time limit."
    )
    example = ExtraExample(
        "/fixtures/facetable.json?_facet=state&_extra=facets_timed_out",
        note=(
            "A list of the names of any facets that exceeded the "
            ":ref:`setting_facet_time_limit_ms` time limit - an empty list "
            "if every facet calculation completed."
        ),
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context, facet_results):
        return facet_results["timed_out"]


class SuggestedFacetsExtra(Extra):
    description = "Suggestions for facets that might return interesting results. Each item is a dictionary with ``name`` and ``toggle_url`` keys, and may include extra keys such as ``type`` or ``label`` depending on the facet class."
    example = ExtraExample(
        value=[
            {
                "name": "state",
                "toggle_url": "http://localhost/fixtures/facetable.json?_extra=suggested_facets&_facet=state",
            }
        ],
        note="Shape abbreviated from /fixtures/facetable.json?_extra=suggested_facets.",
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    expensive = True
    docs_note = (
        "Suggestions are controlled by the :ref:`setting_suggest_facets` setting."
    )

    async def resolve(self, context, facet_instances):
        suggested_facets = []
        if (
            context.datasette.setting("suggest_facets")
            and context.datasette.setting("default_allow_facet")
            and not context.next_arg
            and not context.nofacet
            and not context.nosuggest
        ):
            start_suggest_deadline(context.datasette, facet_instances)
            for facet in facet_instances:
                if facet.suggest_time_exceeded():
                    break
                (suggest_result,) = await context.run_sequential(facet.suggest())
                suggested_facets.extend(suggest_result)
        return suggested_facets


class HumanDescriptionEnExtra(Extra):
    description = "Human-readable description of the filters"
    example = ExtraExample(
        "/fixtures/facetable.json?state=CA&_sort=pk&_extra=human_description_en"
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        human_description_en = context.filters.human_description_en(
            extra=context.extra_human_descriptions
        )
        if context.sort or context.sort_desc:
            sorted_by = "sorted by {}{}".format(
                (context.sort or context.sort_desc),
                " descending" if context.sort_desc else "",
            )
            human_description_en = " ".join(
                [b for b in [human_description_en, sorted_by] if b]
            )
        return human_description_en


class HumanDescriptionHtmlExtra(Extra):
    name = "human_description_html"
    description = (
        "``human_description_en`` as HTML for the table page. Filter values "
        "that are keys of rows in other tables are shown as their labels, in "
        '``<span class="filter-pill">`` elements. Resolving this also sets '
        "``filters.value_labels``, the labels for the keys in filters on "
        "foreign key columns, which the filter form shows."
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    public = False

    async def resolve(self, context):
        filters = context.filters
        if not getattr(context, "is_view", False):
            filters.value_labels = await filter_value_labels(
                context.datasette,
                context.request,
                context.db,
                context.table_name,
                filters,
            )
        description = filters.human_description_html(
            extra=context.extra_human_descriptions
        )
        if context.sort or context.sort_desc:
            sorted_by = Markup("sorted by {}{}").format(
                (context.sort or context.sort_desc),
                " descending" if context.sort_desc else "",
            )
            description = Markup(" ").join(b for b in [description, sorted_by] if b)
        return description


async def filter_value_labels(datasette, request, db, table, filters):
    """
    ``{column: {str(key): label}}`` for the filters on foreign key columns
    whose values are keys: =, !=, in and not in
    """
    foreign_key_columns = {
        fk["column"] for fk in await db.foreign_keys_for_table(table)
    }
    value_labels = {}
    for column, lookup, value in filters.selections():
        if column not in foreign_key_columns or lookup not in filters.label_lookups:
            continue
        try:
            keys = filters.label_values(lookup, value)
        except BadRequest:
            continue
        expanded = await datasette.expand_foreign_keys(
            request.actor, db.name, table, column, keys
        )
        value_labels.setdefault(column, {}).update(
            {str(key): str(label) for (_, key), label in expanded.items()}
        )
    return value_labels


class ColumnsExtra(Extra):
    description = "List of column names returned by this table, row or query."
    example = ExtraExample("/fixtures/facetable.json?_extra=columns")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/simple_primary_key/1.json?_extra=columns"
        ),
        ExtraScope.QUERY: ExtraExample(
            "/fixtures/-/query.json?sql=select+1+as+one&_extra=columns"
        ),
    }
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        return context.columns


class AllColumnsExtra(Extra):
    description = "List of all column names in the table, regardless of ``_col=`` or ``_nocol=`` filtering."
    example = ExtraExample("/fixtures/facetable.json?_col=pk&_extra=all_columns")
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        return list(context.table_columns)


class PrimaryKeysExtra(Extra):
    description = "List of primary key column names for this table, or an empty list if the table has no explicit primary key."
    example = ExtraExample("/fixtures/facetable.json?_extra=primary_keys")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/simple_primary_key/1.json?_extra=primary_keys"
        )
    }
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE, ExtraScope.ROW}

    async def resolve(self, context):
        return context.pks


class RowPathsExtra(Extra):
    description = (
        "The path of each row in ``rows``, in the same order: the part of "
        "its row page URL after the table, such as ``3`` for "
        "``/fixtures/facetable/3``. A path is the row's primary key values, "
        "tilde-encoded and joined with commas, or its ``rowid`` for a table "
        "with no primary key, and ``null`` for a row with a ``null`` primary "
        "key, which has no row page. The whole extra is ``null`` for views."
    )
    example = ExtraExample("/fixtures/compound_primary_key.json?_extra=row_paths")
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        if context.is_view:
            return None
        typed_pks = untyped_columns(
            await context.db.table_column_details(context.table_name)
        )
        rowid_col = "rowid" if context.pks else rowid_column_name(context.table_columns)
        if not context.pks and rowid_col is None:
            return [None] * len(context.rows)
        return [
            None if row_has_null_primary_key(row, context.pks) else row_path
            for row, row_path in zip(
                context.rows,
                row_paths_for_rows(
                    context.rows, context.pks, typed_pks, rowid_column=rowid_col
                ),
            )
        ]


def column_detail_as_json(column):
    return {
        "type": column.type or "",
        "sqlite_type": SQLiteType.from_declared_type(column.type).value,
        "notnull": bool(column.notnull),
        "default": column.default_value,
        "is_pk": bool(column.pk_position),
        "pk_position": column.pk_position,
        "hidden": table_xinfo_hidden(column),
    }


class ColumnDetailsExtra(Extra):
    description = (
        "SQLite schema details for columns in this table. The dictionary maps "
        "column names to objects describing the schema for each column."
    )
    docs_note = (
        "Each object has ``type`` as the declared type string returned by "
        'SQLite, or ``""`` if no type was declared; ``sqlite_type`` as the '
        "normalized SQLite affinity, one of ``TEXT``, ``INTEGER``, ``REAL``, "
        "``BLOB`` or ``NUMERIC``; ``notnull`` as a boolean; ``default`` "
        'as the raw SQL default expression string, such as ``"42"``, '
        "``\"'hello'\"`` or ``\"datetime('now')\"``, or ``null`` if there is "
        "no default; ``is_pk`` as a boolean; ``pk_position`` as the integer "
        "primary key position reported by SQLite, or ``0`` for columns that "
        "are not part of the primary key; and ``hidden`` as the integer value "
        "reported by SQLite's ``PRAGMA table_xinfo``. ``hidden`` is ``0`` for "
        "normal columns, ``1`` for hidden virtual table columns, ``2`` for "
        "virtual generated columns and ``3`` for stored generated columns."
    )
    example = ExtraExample("/fixtures/binary_data.json?_size=0&_extra=column_details")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/binary_data/1.json?_extra=column_details"
        )
    }
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE, ExtraScope.ROW}

    async def resolve(self, context):
        column_details = await context.datasette._get_resource_column_details(
            context.database_name, context.table_name
        )
        return {
            column_name: column_detail_as_json(column)
            for column_name, column in column_details.items()
        }


class ActionsExtra(Extra):
    description = 'Async callable returning table or view actions made available by core and plugin hooks. Each item is either a link with ``href``, ``label`` and optional ``description`` keys, or a button with ``type: "button"``, ``label``, optional ``description`` and optional ``attrs``. See :ref:`plugin_actions`, :ref:`plugin_hook_table_actions` and :ref:`plugin_hook_view_actions`.'
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    # Returns an async function for the HTML templates - not JSON serializable
    public = False

    async def resolve(self, context):
        async def actions():
            links = []
            kwargs = {
                "datasette": context.datasette,
                "database": context.database_name,
                "actor": context.request.actor,
                "request": context.request,
            }
            if context.is_view:
                kwargs["view"] = context.table_name
                method = pm.hook.view_actions
            else:
                kwargs["table"] = context.table_name
                method = pm.hook.table_actions
                # Resolve the registered table-level actions for this table
                # and the database-level actions for its database in two
                # batched queries, seeding the request permission cache so
                # that allowed() calls made inside the plugin hooks below
                # are served from the cache
                datasette = context.datasette
                await precompute_table_action_permissions(
                    datasette,
                    context.request.actor,
                    context.database_name,
                    context.table_name,
                )
                await precompute_database_action_permissions(
                    datasette, context.request.actor, context.database_name
                )
            for hook in method(**kwargs):
                extra_links = await await_me_maybe(hook)
                if extra_links:
                    links.extend(extra_links)
            return links

        return actions


async def precompute_table_action_permissions(
    datasette, actor, database_name, table_name
):
    await datasette.allowed_many(
        actions=[
            name
            for name, action in datasette.actions.items()
            if action.resource_class is TableResource
        ],
        resource=TableResource(database_name, table_name),
        actor=actor,
    )


async def precompute_database_action_permissions(datasette, actor, database_name):
    await datasette.allowed_many(
        actions=[
            name
            for name, action in datasette.actions.items()
            if action.resource_class is DatabaseResource
        ],
        resource=DatabaseResource(database_name),
        actor=actor,
    )


class IsViewExtra(Extra):
    description = "Whether this resource is a view instead of a table"
    example = ExtraExample("/fixtures/simple_view.json?_extra=is_view")
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        return context.is_view


class DebugExtra(Extra):
    description = "Extra debug information dictionary. This is intended for development only and its shape is not part of the stable template contract."
    docs_note = (
        "The contents of this block are not a stable part of the Datasette "
        "API and may change without warning."
    )
    example = ExtraExample("/fixtures/facetable.json?_extra=debug")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/simple_primary_key/1.json?_extra=debug"
        ),
        ExtraScope.QUERY: ExtraExample(
            "/fixtures/-/query.json?sql=select+1+as+one&_extra=debug"
        ),
    }
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        debug = {
            "url_vars": context.request.url_vars,
        }
        if context.scope == ExtraScope.TABLE:
            debug["resolved"] = repr(context.resolved)
            debug["nofacet"] = context.nofacet
            debug["nosuggest"] = context.nosuggest
        elif context.scope == ExtraScope.ROW:
            debug["resolved"] = {
                "table": context.table_name,
                "sql": context.sql,
                "params": context.params,
                "pks": context.pks,
                "pk_values": context.pk_values,
            }
        return debug


class RequestExtra(Extra):
    description = "Dictionary with request details: ``url``, ``path``, ``full_path``, ``host`` and ``args`` where ``args`` maps query string parameter names to their values."
    example = ExtraExample("/fixtures/facetable.json?_extra=request")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/simple_primary_key/1.json?_extra=request"
        ),
        ExtraScope.QUERY: ExtraExample(
            "/fixtures/-/query.json?sql=select+1+as+one&_extra=request"
        ),
    }
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        return {
            "url": context.request.url,
            "path": context.request.path,
            "full_path": context.request.full_path,
            "host": context.request.host,
            "args": context.request.args._data,
        }


class DisplayColumnsAndRowsProvider(Provider):
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        can_link = not context.is_view and bool(
            context.pks or rowid_column_name(context.table_columns)
        )
        display_columns, display_rows = await context.display_columns_and_rows(
            context.datasette,
            context.database_name,
            context.table_name,
            context.results_description,
            context.rows,
            link_column=can_link,
            truncate_cells=context.datasette.setting("truncate_cells_html"),
            sortable_columns=context.sortable_columns,
            request=context.request,
            foreign_key_links=context.foreign_key_links,
        )
        return {
            "columns": display_columns,
            "rows": display_rows,
        }


class DisplayColumnsExtra(Extra):
    description = "Column metadata used by the HTML table display. Each item includes ``name``, ``sortable``, ``is_pk``, ``type``, ``notnull``, ``description``, ``column_type``, ``column_type_config`` and ``has_fks`` keys. ``has_fks`` is true when at least one cell in the column is displayed as a link to a foreign key row."
    example = ExtraExample(
        value=[
            {
                "name": "pk",
                "sortable": True,
                "is_pk": True,
                "type": "INTEGER",
                "notnull": 0,
            },
            {
                "name": "created",
                "sortable": True,
                "is_pk": False,
                "type": "TEXT",
                "notnull": 0,
                "description": None,
                "column_type": None,
                "column_type_config": None,
            },
        ],
        note="Shape abbreviated from /fixtures/facetable.json?_size=1&_extra=display_columns.",
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context, display_columns_and_rows):
        return display_columns_and_rows["columns"]


class DisplayRowsExtra(Extra):
    description = "Rows formatted for the HTML table display. Each row is iterable and contains cell dictionaries with ``column``, ``value``, ``raw`` and ``value_type`` keys; table pages may also provide ``pk_path``, ``row_path`` and ``row_label`` attributes on each row object."
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    # Contains markupsafe values - not JSON serializable
    public = False

    async def resolve(self, context, display_columns_and_rows):
        return display_columns_and_rows["rows"]


class RenderCellExtra(Extra):
    description = "Rendered HTML for each cell using the render_cell plugin hook"
    docs_note = (
        "See the :ref:`render_cell() plugin hook <plugin_hook_render_cell>` "
        "documentation."
    )
    example = ExtraExample(
        value={
            "rows": [
                {"id": 1, "content": "hello"},
                {"id": 4, "content": "RENDER_CELL_DEMO"},
            ],
            "render_cell": [
                {},
                {"content": "<strong>Custom rendered HTML</strong>"},
            ],
        },
        note=(
            "The ``render_cell`` array has one item per row, in the same order as "
            "the ``rows`` array. Each object is keyed by column name. Only columns "
            "whose rendered value differs from the default are included."
        ),
    )
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            value={
                "row": {"id": 4, "content": "RENDER_CELL_DEMO"},
                "render_cell": {"content": "<strong>Custom rendered HTML</strong>"},
            },
            note=(
                "The ``render_cell`` object is keyed by column name. Only columns "
                "whose rendered value differs from the default are included. If a "
                "``?_shape=`` is specified ``render_cell`` is instead a list with "
                "one item, matching the ``rows`` list."
            ),
        ),
        ExtraScope.QUERY: ExtraExample(
            value={
                "rows": [{"content": "RENDER_CELL_DEMO"}],
                "render_cell": [{"content": "<strong>Custom rendered HTML</strong>"}],
            },
            note=(
                "The ``render_cell`` array has one item per query result row, in "
                "the same order as the ``rows`` array. Each object is keyed by "
                "column name. Only columns whose rendered value differs from the "
                "default are included."
            ),
        ),
    }
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        table_name = context.table_name
        if context.pks:
            pks_for_display = context.pks
        elif table_name and not context.is_view:
            table_columns = getattr(context, "table_columns", None)
            rowid_col = (
                rowid_column_name(table_columns)
                if table_columns is not None
                else await context.db.rowid_column(table_name)
            )
            pks_for_display = [rowid_col] if rowid_col else []
        else:
            pks_for_display = []
        ct_map = (
            await context.datasette.get_column_types(context.database_name, table_name)
            if table_name
            else {}
        )
        rendered_rows = []
        for row in context.rows:
            rendered_row = {}
            for value, column in zip(row, context.columns):
                ct = ct_map.get(column)
                plugin_display_value = None
                if ct:
                    candidate = await ct.render_cell(
                        value=value,
                        column=column,
                        table=table_name,
                        database=context.database_name,
                        datasette=context.datasette,
                        request=context.request,
                    )
                    if candidate is not None:
                        plugin_display_value = candidate
                if plugin_display_value is None:
                    for candidate in pm.hook.render_cell(
                        row=row,
                        value=value,
                        column=column,
                        table=table_name,
                        pks=pks_for_display,
                        database=context.database_name,
                        datasette=context.datasette,
                        request=context.request,
                        column_type=ct,
                    ):
                        candidate = await await_me_maybe(candidate)
                        if candidate is not None:
                            plugin_display_value = candidate
                            break
                if plugin_display_value:
                    rendered_row[column] = str(plugin_display_value)
            rendered_rows.append(rendered_row)
        return rendered_rows


class QueryExtra(Extra):
    description = "Details of the underlying SQL query as a dictionary with ``sql`` and ``params`` keys."
    example = ExtraExample("/fixtures/facetable.json?_size=1&_extra=query")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/simple_primary_key/1.json?_extra=query"
        ),
        ExtraScope.QUERY: [
            ExtraExample("/fixtures/-/query.json?sql=select+1+as+one&_extra=query"),
            ExtraExample("/fixtures/neighborhood_search.json?text=town&_extra=query"),
        ],
    }
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        return {
            "sql": context.sql,
            "params": context.params,
        }


class ColumnTypesExtra(Extra):
    description = 'Column type assignments for this table. A dictionary mapping column names to ``{"type": type_name, "config": config}`` dictionaries.'
    docs_note = (
        "An empty object if no column types have been assigned. Column types "
        "can be assigned in :ref:`configuration "
        "<table_configuration_column_types>` or using the :ref:`set column "
        "type API <TableSetColumnTypeView>`."
    )
    example = ExtraExample(
        "/fixtures/facetable.json?_size=0&_extra=column_types",
        note=(
            "This example is from an instance where the ``tags`` column has "
            "been assigned the ``json`` column type."
        ),
    )
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/facetable/1.json?_extra=column_types",
            note=(
                "This example is from an instance where the ``tags`` column "
                "has been assigned the ``json`` column type."
            ),
        )
    }
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE, ExtraScope.ROW}

    async def resolve(self, context):
        ct_map = await context.datasette.get_column_types(
            context.database_name, context.table_name
        )
        return {
            col_name: {
                "type": ct.name,
                "config": ct.config,
            }
            for col_name, ct in ct_map.items()
        }


class SetColumnTypeUiExtra(Extra):
    description = "Information needed to build an interface for assigning column types, or ``None`` if unavailable. When present it has ``path`` and ``columns`` keys; ``columns`` maps column names to ``current`` and ``options`` values."
    docs_note = (
        "``null`` unless the current actor is allowed to use the :ref:`set "
        "column type API <TableSetColumnTypeView>` for this table."
    )
    example = ExtraExample(
        value={
            "path": "/fixtures/facetable/-/set-column-type",
            "columns": {
                "created": {
                    "current": None,
                    "options": [
                        {"name": "email", "description": "Email address"},
                        {"name": "json", "description": "JSON data"},
                        {"name": "url", "description": "URL"},
                    ],
                },
                "tags": {
                    "current": {"type": "json", "config": None},
                    "options": [
                        {"name": "email", "description": "Email address"},
                        {"name": "json", "description": "JSON data"},
                        {"name": "url", "description": "URL"},
                    ],
                },
            },
        },
        note=(
            "Shape abbreviated to two columns, as seen by an actor with "
            "``set-column-type`` permission. ``current`` is the column type "
            "currently assigned to each column and ``options`` lists the "
            "types that could be assigned to it."
        ),
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        if context.is_view:
            return None

        if not await context.datasette.allowed(
            action="set-column-type",
            resource=TableResource(
                database=context.database_name, table=context.table_name
            ),
            actor=context.request.actor,
        ):
            return None

        column_details = await context.datasette._get_resource_column_details(
            context.database_name, context.table_name
        )
        ct_map = await context.datasette.get_column_types(
            context.database_name, context.table_name
        )
        columns = {}
        for column_name, column_detail in column_details.items():
            current = ct_map.get(column_name)
            columns[column_name] = {
                "current": (
                    {"type": current.name, "config": current.config}
                    if current is not None
                    else None
                ),
                "options": [
                    {
                        "name": name,
                        "description": ct_cls.description,
                    }
                    for name, ct_cls in sorted(context.datasette._column_types.items())
                    if context.datasette._column_type_is_applicable(
                        ct_cls, column_detail
                    )
                ],
            }
        return {
            "path": f"{context.datasette.urls.table(context.database_name, context.table_name)}/-/set-column-type",
            "columns": columns,
        }


class SetLabelColumnUiExtra(Extra):
    description = "Information needed to build an interface for setting the table's :ref:`label column <table_configuration_label_column>`, or ``None`` if unavailable."
    docs_note = (
        "``null`` unless the current actor is allowed to use the :ref:`set "
        "label column API <TableSetLabelColumnView>` for this table."
    )
    example = ExtraExample(
        value={
            "path": "/fixtures/facetable/-/set-label-column",
            "saved": None,
            "configured": None,
            "detected": "state",
            "default": {
                "label_column": "state",
                "label_template": None,
                "source": "detected",
            },
            "current": {
                "label_column": "state",
                "label_template": None,
                "source": "detected",
            },
            "columns": ["pk", "created", "planet_int", "on_earth", "state"],
        },
        note=(
            "Shape abbreviated to five columns, as seen by an actor with "
            "``set-label-column`` permission. ``saved`` is the label column "
            "or template saved with the API, ``configured`` is the "
            "``label_column`` table configuration, ``detected`` is the label "
            "column Datasette detects. ``default`` is the label the table "
            "uses without a saved one, from its configuration if that can be "
            "used, otherwise the detected label column. ``current`` is the "
            "label in use."
        ),
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        if context.is_view:
            return None
        datasette = context.datasette
        if not await datasette.allowed(
            action="set-label-column",
            resource=TableResource(
                database=context.database_name, table=context.table_name
            ),
            actor=context.request.actor,
        ):
            return None
        db = datasette.get_database(context.database_name)
        table = context.table_name
        configured = (await datasette.table_config(db.name, table)).get("label_column")
        return {
            "path": f"{datasette.urls.table(db.name, table)}/-/set-label-column",
            "saved": await datasette.get_label_column(db.name, table),
            "configured": configured or None,
            "detected": await db.detected_label_column(table),
            "default": label_info(await db.table_label(table, ignore_saved=True)),
            "current": label_info(await db.table_label(table)),
            "columns": [
                column.name
                for column in await db.table_column_details(table)
                if not column.hidden
            ],
        }


class MetadataExtra(Extra):
    description = "Metadata dictionary for the table, database or stored query. Table and row metadata include a ``columns`` dictionary mapping column names to descriptions; stored query metadata returns the stored query configuration."
    docs_note = "See :ref:`metadata` for how to attach metadata to tables."
    example = ExtraExample(
        "/fixtures/facetable.json?_extra=metadata",
        note=(
            "This example is from an instance where the ``facetable`` table "
            "has a metadata ``description`` and a :ref:`column description "
            "<metadata_column_descriptions>` for its ``state`` column. The "
            "``columns`` object is empty for tables with no column "
            "descriptions."
        ),
    )
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/simple_primary_key/1.json?_extra=metadata",
            note=(
                "This table has no metadata, so only an empty ``columns`` "
                "object is returned."
            ),
        ),
        ExtraScope.QUERY: ExtraExample(
            "/fixtures/neighborhood_search.json?text=town&_extra=metadata",
            note=(
                "For stored queries this returns the full configuration of "
                "the query, including the :ref:`stored query options "
                "<queries_options>`. For ``?sql=`` queries it returns an "
                "empty object."
            ),
        ),
    }
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        if context.scope == ExtraScope.QUERY:
            return context.metadata

        tablemetadata = await context.datasette.get_resource_metadata(
            context.database_name, context.table_name
        )

        rows = await context.datasette.get_internal_database().execute(
            """
              SELECT
                column_name,
                value
              FROM metadata_columns
              WHERE database_name = ?
                AND resource_name = ?
                AND key = 'description'
            """,
            [context.database_name, context.table_name],
        )
        tablemetadata["columns"] = dict(rows)
        return tablemetadata


class DatabaseExtra(Extra):
    description = "Database name"
    example = ExtraExample("/fixtures/facetable.json?_extra=database")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/simple_primary_key/1.json?_extra=database"
        ),
        ExtraScope.QUERY: ExtraExample(
            "/fixtures/-/query.json?sql=select+1+as+one&_extra=database"
        ),
    }
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        return context.database_name


class TableExtra(Extra):
    description = "Table name"
    example = ExtraExample("/fixtures/facetable.json?_extra=table")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample("/fixtures/simple_primary_key/1.json?_extra=table")
    }
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE, ExtraScope.ROW}

    async def resolve(self, context):
        return context.table_name


class DatabaseColorExtra(Extra):
    description = "Color assigned to the database"
    docs_note = (
        "A six character hex color, without the leading ``#``, derived from "
        "a hash of the database name and used in the Datasette interface."
    )
    example = ExtraExample("/fixtures/facetable.json?_extra=database_color")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/simple_primary_key/1.json?_extra=database_color"
        ),
        ExtraScope.QUERY: ExtraExample(
            "/fixtures/-/query.json?sql=select+1+as+one&_extra=database_color"
        ),
    }
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        return context.db.color


class FormHiddenArgsExtra(Extra):
    description = "List of ``(name, value)`` pairs for hidden form fields used by the HTML table interface to preserve current query string options."
    example = ExtraExample(
        "/fixtures/facetable.json?_facet=state&_size=1&_extra=form_hidden_args"
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        form_hidden_args = []
        for key in context.request.args:
            # ?_m2m. filters are rows in the filter form, see m2m_filters,
            # unless relationships are not shown: then they are kept as they
            # are
            if key.startswith(M2M_PREFIX):
                if not m2m_display_available():
                    for value in context.request.args.getlist(key):
                        form_hidden_args.append((key, value))
                continue
            # As are ?_ref. filters
            if key.startswith(REF_FILTER_PREFIX):
                continue
            if (
                key.startswith("_")
                and key not in ("_sort", "_sort_desc", "_search", "_next")
                and "__" not in key
            ):
                for value in context.request.args.getlist(key):
                    form_hidden_args.append((key, value))
        return form_hidden_args


class FiltersExtra(Extra):
    description = "``Filters`` object used by the HTML table interface. Useful methods include ``filters.human_description_en()``; this is not JSON serializable."
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    # Returns a Filters instance for the HTML templates - not JSON serializable
    public = False

    async def resolve(self, context):
        return context.filters


class M2MFiltersExtra(Extra):
    name = "m2m_filters"
    description = (
        "Many-to-many relationships for the HTML filter form: ``relations`` "
        "lists the relationships that can be chosen in its column select, "
        "each with ``name``, ``value`` (``_m2m.NAME``), ``label``, "
        "``junction``, ``table`` and ``autocomplete_url`` keys, ``rows`` has "
        "one ``relation``, ``lookup``, ``value`` and ``label`` for each "
        "``?_m2m.`` filter in the URL, and ``lookups`` lists the "
        "``(lookup, display)`` operators. ``incoming`` lists the tables "
        "with a foreign key to this one that can be chosen too, each with "
        "``value`` (``_ref.TABLE.COLUMN``), ``label``, ``table`` and "
        "``column``, ``incoming_rows`` has one ``relation`` and ``value`` "
        "for each ``?_ref.`` filter in the URL and ``incoming_lookups`` "
        "lists their operators."
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    public = False

    async def resolve(self, context):
        # Without SQLite's JSON functions relationships are not shown, so
        # the form has no "Related tables" group: form_hidden_args keeps any
        # ?_m2m. filters in the URL
        if getattr(context, "is_view", False) or not m2m_display_available():
            return {"relations": [], "rows": [], "lookups": []}
        try:
            data = await m2m_filter_ui(
                context.datasette,
                context.request,
                context.database_name,
                context.table_name,
            )
            data.update(
                await ref_filter_ui(
                    context.datasette,
                    context.request,
                    context.datasette.get_database(context.database_name),
                    context.table_name,
                )
            )
            return data
        except BadRequest:
            raise
        except Exception as e:  # noqa: BLE001
            # The page renders without the "Related tables" group
            return {
                "relations": [],
                "rows": [],
                "lookups": [],
                "error": m2m_failed(e),
            }


class CustomTableTemplatesExtra(Extra):
    description = "List of custom template names considered for rendering table rows, in lookup order."
    docs_note = (
        "The first template in this list that exists will be used to render "
        "the table on the HTML version of this page. See "
        ":ref:`customization_custom_templates`."
    )
    example = ExtraExample("/fixtures/facetable.json?_extra=custom_table_templates")
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        return [
            f"_table-{to_css_class(context.database_name)}-{to_css_class(context.table_name)}.html",
            f"_table-table-{to_css_class(context.database_name)}-{to_css_class(context.table_name)}.html",
            "_table.html",
        ]


class SortedFacetResultsExtra(Extra):
    description = "Facet result dictionaries sorted for display. Each item has the same shape as an entry from ``facet_results['results']``."
    docs_note = (
        "The same data as ``facet_results``, as a list in the order used by "
        "the HTML interface: facets from :ref:`facet configuration "
        "<facets_metadata>` first, then other facets ordered by their number "
        "of results."
    )
    example = ExtraExample(
        "/fixtures/facetable.json?_facet=state&_extra=sorted_facet_results"
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context, facet_results):
        facet_configs = context.table_metadata.get("facets", [])
        if facet_configs:
            metadata_facet_names = []
            for fc in facet_configs:
                if isinstance(fc, str):
                    metadata_facet_names.append(fc)
                elif isinstance(fc, dict):
                    facet_type, value = next(iter(fc.items()))
                    if facet_type == "m2m" and isinstance(value, dict):
                        # {"m2m": {"table": ..., "column": ...}}
                        try:
                            value = M2MFacet._config_name(value)
                        except BadRequest:
                            continue
                    metadata_facet_names.append(value)
            metadata_order = {name: i for i, name in enumerate(metadata_facet_names)}
            metadata_facets = []
            request_facets = []
            for f in facet_results["results"].values():
                if f["name"] in metadata_order:
                    metadata_facets.append(f)
                else:
                    request_facets.append(f)
            metadata_facets.sort(key=lambda f: metadata_order[f["name"]])
            request_facets.sort(
                key=lambda f: (len(f["results"]), f["name"]),
                reverse=True,
            )
            return metadata_facets + request_facets
        else:
            return sorted(
                facet_results["results"].values(),
                key=lambda f: (len(f["results"]), f["name"]),
                reverse=True,
            )


class TableDefinitionExtra(Extra):
    description = "SQL definition for this table"
    example = ExtraExample("/fixtures/facetable.json?_extra=table_definition")
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        return await context.db.get_table_definition(context.table_name)


class ViewDefinitionExtra(Extra):
    description = "SQL definition for this view"
    example = ExtraExample("/fixtures/simple_view.json?_extra=view_definition")
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        return await context.db.get_view_definition(context.table_name)


class RenderersExtra(Extra):
    description = "Dictionary mapping output format names such as ``json`` or plugin-provided renderer names to URLs for this data in that format."
    example = ExtraExample(
        "/fixtures/facetable.json?_extra=renderers",
        note=(
            "Each key is the name of an output format, each value the URL "
            "for this data in that format. Plugins can add additional "
            "formats using the :ref:`register_output_renderer() plugin hook "
            "<plugin_register_output_renderer>`."
        ),
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context, expandable_columns, query):
        renderers = {}
        url_labels_extra = {}
        if expandable_columns:
            url_labels_extra = {"_labels": "on"}
        table_name = context.table_name
        view_name = context.scope.value  # "table", "row" or "query"
        for key, (_, can_render) in context.datasette.renderers.items():
            it_can_render = call_with_supported_arguments(
                can_render,
                datasette=context.datasette,
                columns=context.columns or [],
                rows=context.rows or [],
                sql=query.get("sql", None),
                query_name=context.query_name,
                database=context.database_name,
                table=table_name,
                request=context.request,
                path=context.datasette.urls.modify(
                    context.request, format=False
                ).partition("?")[0],
                full_path=context.datasette.urls.modify(context.request, format=False),
                view_name=view_name,
            )
            it_can_render = await await_me_maybe(it_can_render)
            if it_can_render:
                renderers[key] = context.datasette.urls.modify(
                    context.request, format=key, add={**url_labels_extra}
                )
        return renderers


class PrivateExtra(Extra):
    description = "Whether this resource is private to the current actor"
    docs_note = (
        "``true`` if the current actor can see this resource but an "
        "anonymous user could not. See :ref:`authentication_permissions`."
    )
    example = ExtraExample("/fixtures/facetable.json?_extra=private")
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/simple_primary_key/1.json?_extra=private"
        ),
        ExtraScope.QUERY: ExtraExample(
            "/fixtures/-/query.json?sql=select+1+as+one&_extra=private"
        ),
    }
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        return context.private


class ExpandableColumnsExtra(Extra):
    description = "List of foreign key columns that can be expanded with labels. Each item is a ``(foreign_key, label_column)`` pair where ``foreign_key`` is the SQLite foreign key dictionary and ``label_column`` is the label column in the referenced table, its label template if the label combines several columns, or ``None``."
    docs_note = "See :ref:`expand_foreign_keys` for how to expand these labels."
    example = ExtraExample(
        "/fixtures/facetable.json?_extra=expandable_columns",
        note=(
            "Each item is a ``[foreign_key, label_column]`` pair: the "
            "foreign key relationship, then the column in the other table "
            "that would be used as the label for each expanded value."
        ),
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        expandables = []
        db = context.datasette.databases[context.database_name]
        for fk in await db.foreign_keys_for_table(context.table_name):
            label = await db.table_label(fk["other_table"])
            expandables.append((fk, label.spec if label else None))
        return expandables


class ExpandedColumnsExtra(Extra):
    description = 'List of foreign key columns that have been expanded with labels on this page, using ``?_labels=on`` or ``?_label=column``. Values in those columns are returned as ``{"value": ..., "label": ...}`` objects.'
    docs_note = "See :ref:`expand_foreign_keys` for how to expand these labels."
    example = ExtraExample(
        "/fixtures/facetable.json?_labels=on&_extra=expanded_columns"
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}

    async def resolve(self, context):
        return list(context.expanded_columns)


class ForeignKeyTablesExtra(Extra):
    description = "List of tables that link to this row using foreign keys. Each item includes the foreign key fields plus ``count`` for matching rows, ``count_capped`` and ``link`` for the filtered table URL. Each ``count`` stops at 10,000, with ``count_capped`` set to ``true`` if there are more. The counts are subject to the :ref:`setting_facet_time_limit_ms` time limit: if that is exceeded every ``count`` is ``null``."
    example = ExtraExample(
        "/fixtures/simple_primary_key/1.json?_extra=foreign_key_tables",
        note=(
            "``count`` is the number of rows in the other table that "
            "reference this row, and ``link`` is a URL to browse those rows."
        ),
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.ROW}
    expensive = True

    async def resolve(self, context):
        return await context.foreign_key_tables(
            context.database_name,
            context.table_name,
            context.pk_values,
            actor=context.request.actor,
        )


class ForeignKeyDetailsExtra(Extra):
    description = (
        "Details of each foreign key that references this row, one item for "
        "each item in ``foreign_key_tables`` and in the same order, without "
        "the counts. Each item has the foreign key fields, the "
        "``reference`` name to pass to the row delete API's "
        "``clear_references``, such as ``reviews.user_id``, which is not "
        "tilde-encoded and is matched as a whole string, so pass it back "
        "exactly as given, the foreign "
        "key's ``on_delete`` action from the schema (``NO ACTION`` unless "
        "one is declared), ``can_clear`` and ``cannot_clear_reason``: "
        "``not nullable``, ``part of primary key``, ``permission`` (no "
        "``update-row`` on that table) or ``immutable``, or ``null`` if it "
        "can be cleared. ``junction`` is ``true`` if the other table is the "
        "junction table of a many-to-many relationship of this table, through "
        "that foreign key, whose links the row delete API's ``delete_m2m`` "
        "can delete: a junction table whose links can be edited, or a "
        "relationship listed in the ``m2m`` configuration. This does not depend on whether the ``m2m`` "
        "configuration shows the relationship, or on SQLite's JSON functions. "
        "Those items also have the relationship name for ``delete_m2m`` as "
        "``m2m``, the related table as ``m2m_table``, the junction table's "
        "foreign key to it as ``m2m_column``, ``junction_kind`` and "
        "``can_remove``, whether the actor can delete the junction table's "
        "rows. For other items ``junction`` is ``false`` and those keys are "
        "``null``. ``junction_unknown`` is ``true`` for every item if "
        "working out which tables are junction tables failed, in which case "
        "the error is logged and every ``junction`` is ``false``, even for a "
        "junction table, and ``false`` otherwise. Used by the row delete dialog, with ``foreign_key_tables``, "
        "to say what refers to the row."
    )
    example = ExtraExample(
        "/fixtures/simple_primary_key/1.json?_extra=foreign_key_details",
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.ROW}

    async def resolve(self, context):
        # Schema and permission checks only: no queries against the tables
        foreign_keys = await context.incoming_foreign_keys(
            context.database_name,
            context.table_name,
            context.pk_values,
            actor=context.request.actor,
        )
        if not foreign_keys:
            return []
        details = await reference_clear_details(
            context.datasette, context.db, context.table_name, context.request.actor
        )
        junctions = await reference_junction_details(
            context.datasette, context.request, context.db, context.table_name
        )
        junction_unknown = junctions is None
        return [
            {
                **fk,
                **details.get((fk["other_table"], fk["other_column"]), {}),
                **(junctions or {}).get(
                    (fk["other_table"], fk["other_column"]), NOT_A_JUNCTION
                ),
                "junction_unknown": junction_unknown,
            }
            for fk in foreign_keys
        ]


NOT_A_JUNCTION = {
    "junction": False,
    "m2m": None,
    "m2m_table": None,
    "m2m_column": None,
    "junction_kind": None,
    "can_remove": None,
}


async def reference_junction_details(datasette, request, db, table):
    """
    For each junction table foreign key that references ``table``, keyed by
    ``(junction, near_column)``: the many-to-many relationship whose links
    ``delete_m2m`` can delete with a row of ``table``. These are the
    relationships that are shown for the table, plus those that are
    detected but hidden by its ``m2m`` configuration, as long as links can
    be removed through them (configured, or a junction table whose links can be
    edited). The
    schema is enough to find them: SQLite's JSON functions are not needed.
    Returns None, having logged the error, if they could not be worked out.
    """
    try:
        relations = list(
            await displayed_m2m_relations_for_table(datasette, request, db.name, table)
        )
        relations += await detected_m2m_relations_for_table(
            datasette, request, db.name, table
        )
    except Exception as e:  # noqa: BLE001
        # Logged; the references are then listed without junction details,
        # with junction_unknown set
        m2m_failed(e, "find the junction tables that reference " + table)
        return None
    junctions = {}
    for displayed in relations:
        if not displayed.editable:
            continue
        relation = displayed.relation
        key = (relation.junction, relation.near_column)
        if key in junctions:
            # Already found, with its displayed (possibly configured) details
            continue
        junctions[key] = {
            "junction": True,
            "m2m": displayed.name,
            "m2m_table": relation.other_table,
            "m2m_column": relation.far_column,
            "junction_kind": displayed.junction_kind,
            "can_remove": displayed.can_remove,
        }
    return junctions


# Why a referencing column cannot be set to null, for clear_references
CANNOT_CLEAR_PRIMARY_KEY = "part of primary key"
CANNOT_CLEAR_NOT_NULL = "not nullable"
CANNOT_CLEAR_PERMISSION = "permission"
CANNOT_CLEAR_IMMUTABLE = "immutable"


async def reference_clear_details(datasette, db, table, actor):
    """
    For each single-column foreign key that references ``table``, keyed by
    ``(other_table, other_column)``: its ``reference`` name ("reviews.user_id",
    as the row delete API's ``clear_references`` takes it), the referenced
    ``column`` of ``table``, its ``on_delete`` action, and whether ``actor`` could clear
    it, setting it to null, when the row is deleted: ``can_clear``, with
    ``cannot_clear_reason`` saying why not.
    """
    fk_details = await incoming_foreign_key_details(db, table)
    can_update = {}
    details = {}
    for (other_table, other_column), fk in fk_details.items():
        reason = None
        if fk["primary_key"]:
            reason = CANNOT_CLEAR_PRIMARY_KEY
        elif fk["notnull"]:
            reason = CANNOT_CLEAR_NOT_NULL
        elif not db.is_mutable:
            reason = CANNOT_CLEAR_IMMUTABLE
        else:
            if other_table not in can_update:
                can_update[other_table] = await datasette.allowed(
                    action="update-row",
                    resource=TableResource(database=db.name, table=other_table),
                    actor=actor,
                )
            if not can_update[other_table]:
                reason = CANNOT_CLEAR_PERMISSION
        details[(other_table, other_column)] = {
            "reference": f"{other_table}.{other_column}",
            "column": fk["column"],
            "on_delete": fk["on_delete"],
            "can_clear": reason is None,
            "cannot_clear_reason": reason,
        }
    return details


class M2MExtra(Extra):
    name = "m2m"
    description = (
        "Many-to-many relationships for the rows on this page, through "
        "junction tables. Maps each relationship name to a description of "
        "it, such as its ``junction`` table, related ``table``, "
        "``extra_columns`` and the actor's ``can_add`` and "
        "``can_remove`` permissions, plus ``rows`` mapping each row path to its "
        "``total`` and up to ``?_m2m_size=`` related ``items``. Each item has "
        "``links``, one for each junction table row, with its ``path``, "
        "``url`` and the values of its extra columns as ``through``, text "
        "cut to 100 characters unless ``?_m2m_truncate=0``. See the "
        "many-to-many relationships section below."
    )
    example = ExtraExample(
        "/fixtures/roadside_attractions.json?_extra=m2m&_size=1",
    )
    examples: ClassVar[dict[ExtraScope, ExtraExample | list[ExtraExample]]] = {
        ExtraScope.ROW: ExtraExample(
            "/fixtures/roadside_attractions/4.json?_extra=m2m"
        ),
    }
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE, ExtraScope.ROW}
    expensive = True

    async def resolve(self, context):
        if getattr(context, "is_view", False):
            return {}
        default_size = (
            M2M_ROW_DEFAULT_SIZE
            if context.scope == ExtraScope.ROW
            else M2M_TABLE_DEFAULT_SIZE
        )
        size = m2m_size_from_request(context.request, default_size)
        full = m2m_full_from_request(context.request)
        try:
            # ?_col= and ?_nocol= choose the table page's columns
            relationships = selected = None
            if context.scope == ExtraScope.TABLE:
                relationships = await table_relationships(
                    context.datasette,
                    context.request,
                    context.db,
                    context.table_name,
                )
                selected = await relationships.chosen_m2m()
                if selected == []:
                    return {}
            data = await m2m_data_for_rows(
                context.datasette,
                context.request,
                context.db,
                context.table_name,
                context.rows,
                context.pks,
                size,
                displayed_relations=selected,
                full=full,
            )
            return data
        except BadRequest:
            raise
        except Exception as e:  # noqa: BLE001
            # The page renders with no relationship columns, see m2m_error
            return M2MUnavailable(m2m_failed(e))


class M2MThroughExtra(Extra):
    name = "m2m_through"
    description = (
        "When the table is filtered by exactly one ``?_m2m.J=value`` filter, "
        "the junction table rows that link each row to that value, with the "
        "values of the junction table's extra columns, such as a ``role``. "
        "``relationship`` is the name of the relationship, ``J``, and "
        "``rows`` maps the path of each row on the page to its ``links``, "
        "using the same row paths as the ``m2m`` extra. ``links`` is a list "
        "with one entry for each junction table row, with its ``path``, "
        "``url`` and extra column values as ``through``. A junction table "
        "that can link the same pair of rows more than once lists up to 10 "
        "of them, with ``links_truncated`` set to ``true`` if there are more. "
        "This extra is ``null`` without exactly one ``?_m2m.J=value`` filter, "
        "or if the junction table has no extra columns. If reading the links "
        "runs out of the ``relationship_time_limit_ms`` that the request's "
        "relationships share, or fails, or SQLite lacks its JSON functions, "
        "it is ``{}`` and the response has an "
        "``m2m_through_error`` message."
    )
    example = ExtraExample(
        value={
            "relationship": "movie_actors",
            "rows": {
                "177": {
                    "links": [
                        {
                            "path": "1,177",
                            "url": "/m2m/movie_actors/1,177",
                            "through": {"role": "Narrator"},
                        }
                    ],
                    "links_truncated": False,
                }
            },
        },
        note=(
            "Shape abbreviated from "
            "/m2m/people.json?_m2m.movie_actors=1&_extra=m2m_through."
        ),
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    expensive = True

    async def resolve(self, context):
        if context.is_view:
            return None
        return await m2m_through_for_rows(
            context.datasette,
            context.request,
            context.db,
            context.table_name,
            context.rows,
            context.pks,
        )


class TableColumnsExtra(Extra):
    name = "table_columns"
    description = (
        "Every column of the HTML table, in order: the table's own columns, "
        "its many-to-many relationships and the tables with an indexed foreign "
        "key that points at it, mixed in the order ``?_col=`` gives. Each "
        "column has a ``kind`` - ``col``, ``m2m`` or ``ref`` - its ``?_col=`` "
        "``value``, a ``label`` and ``via``, such as ``people`` and ``via "
        "movie_actors``, and its ``header``: the display column, or the "
        "relationship. Each display row gets a matching ``table_cells`` list "
        "of ``kind`` and ``cell``."
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    # Contains markupsafe values - not JSON serializable
    public = False

    async def resolve(self, context, m2m, display_columns_and_rows):
        display_rows = display_columns_and_rows["rows"]
        m2m_headers, m2m_cells = m2m_cells_for_rows(
            m2m,
            display_rows,
            str(
                context.datasette.urls.table(context.database_name, context.table_name)
            ),
        )
        incoming_headers, incoming_cells = [], [[] for _ in display_rows]
        if not context.is_view:
            incoming_headers, incoming_cells = await _or_on_failure(
                incoming_cells_for_rows(
                    context.datasette,
                    context.request,
                    context.db,
                    context.table_name,
                    context.rows,
                ),
                (incoming_headers, incoming_cells),
                "find the tables that point at this one",
            )
        columns = table_columns(
            context.request,
            display_columns_and_rows["columns"],
            display_rows,
            m2m_headers,
            m2m_cells,
            incoming_headers,
            incoming_cells,
        )
        return columns


class RelationshipColumnChoicesExtra(Extra):
    name = "relationship_column_choices"
    description = (
        'For the "Choose columns" dialog: ``choices``, every relationship '
        "column that can be shown with ``?_col=``, the shown ones first, "
        "each with its ``value``, ``label``, ``via`` and whether it is "
        "``checked``, and ``default``, the values of the columns shown "
        "without ``?_col=``."
    )
    scopes: ClassVar[set[ExtraScope]] = {ExtraScope.TABLE}
    public = False

    async def resolve(self, context, table_columns):
        if context.is_view:
            return None
        return await _or_on_failure(
            relationship_column_choices(
                context.datasette,
                context.request,
                context.db,
                context.table_name,
                table_columns,
            ),
            None,
            "list the relationship columns",
        )


async def _or_on_failure(awaitable, default, what):
    """
    The result of ``awaitable``, or ``default`` if it fails, which is logged
    with ``m2m_failed()``: the page renders without what it was for, as it
    does without the m2m columns. ``BadRequest`` is raised again.
    """
    try:
        return await awaitable
    except BadRequest:
        raise
    except Exception as e:  # noqa: BLE001
        m2m_failed(e, what)
        return default


class ExtrasExtra(Extra):
    description = "List of ``?_extra=`` blocks that can be used on this page. Each item has ``name``, ``description``, ``toggle_url`` and ``selected`` keys."
    example = ExtraExample(
        value=[
            {
                "name": "count",
                "description": "Total count of rows matching these filters",
                "toggle_url": "http://localhost/fixtures/facetable.json?_extra=extras&_extra=count",
                "selected": False,
            },
            {
                "name": "extras",
                "description": "List of ?_extra= blocks that can be used on this page",
                "toggle_url": "http://localhost/fixtures/facetable.json",
                "selected": True,
            },
        ],
        note=(
            "Shape abbreviated from /fixtures/facetable.json?_extra=extras - "
            "the full response lists every extra described on this page. "
            "``toggle_url`` is the current URL with that extra added or "
            "removed, and ``selected`` is ``true`` for extras included in "
            "the current request."
        ),
    )
    scopes: ClassVar[set[ExtraScope]] = {
        ExtraScope.TABLE,
        ExtraScope.ROW,
        ExtraScope.QUERY,
    }

    async def resolve(self, context):
        all_extras = [
            (cls.key(), cls.description)
            for cls in context.extra_registry.public_classes_for_scope(context.scope)
        ]
        return [
            {
                "name": name,
                "description": description,
                "toggle_url": context.datasette.absolute_url(
                    context.request,
                    (
                        context.datasette.urls.modify(
                            context.request, add={"_extra": name}
                        )
                        if name not in context.extras
                        else context.datasette.urls.modify(
                            context.request, remove={"_extra": name}
                        )
                    ),
                ),
                "selected": name in context.extras,
            }
            for name, description in all_extras
        ]


TABLE_EXTRA_BUNDLES = {
    "html": [
        "suggested_facets",
        "facet_results",
        "facets_timed_out",
        "count",
        "count_sql",
        "human_description_en",
        "human_description_html",
        "metadata",
        "query",
        "columns",
        "display_columns",
        "display_rows",
        "database",
        "table",
        "database_color",
        "actions",
        "filters",
        "renderers",
        "custom_table_templates",
        "sorted_facet_results",
        "table_definition",
        "view_definition",
        "is_view",
        "private",
        "primary_keys",
        "all_columns",
        "expandable_columns",
        "form_hidden_args",
        "set_column_type_ui",
        "set_label_column_ui",
        "table_columns",
        "relationship_column_choices",
        "m2m_filters",
    ]
}


TABLE_EXTRA_CLASSES = [
    CountExtra,
    CountTruncatedExtra,
    CountSqlExtra,
    FacetResultsExtra,
    FacetsTimedOutExtra,
    SuggestedFacetsExtra,
    FacetInstancesProvider,
    HumanDescriptionEnExtra,
    ColumnsExtra,
    AllColumnsExtra,
    PrimaryKeysExtra,
    RowPathsExtra,
    ColumnDetailsExtra,
    DisplayColumnsAndRowsProvider,
    DisplayColumnsExtra,
    DisplayRowsExtra,
    RenderCellExtra,
    DebugExtra,
    RequestExtra,
    QueryExtra,
    ColumnTypesExtra,
    SetColumnTypeUiExtra,
    SetLabelColumnUiExtra,
    MetadataExtra,
    ExtrasExtra,
    DatabaseExtra,
    TableExtra,
    DatabaseColorExtra,
    ActionsExtra,
    FiltersExtra,
    RenderersExtra,
    CustomTableTemplatesExtra,
    SortedFacetResultsExtra,
    TableDefinitionExtra,
    ViewDefinitionExtra,
    IsViewExtra,
    PrivateExtra,
    ExpandableColumnsExtra,
    ExpandedColumnsExtra,
    ForeignKeyTablesExtra,
    ForeignKeyDetailsExtra,
    FormHiddenArgsExtra,
    HumanDescriptionHtmlExtra,
    M2MExtra,
    M2MThroughExtra,
    TableColumnsExtra,
    RelationshipColumnChoicesExtra,
    M2MFiltersExtra,
]


table_extra_registry = ExtraRegistry(TABLE_EXTRA_CLASSES)


def _with_m2m_error(resolved):
    # A failed m2m extra is {}, with the reason as a top-level m2m_error,
    # and the same for m2m_through as m2m_through_error
    for name in ("m2m", "m2m_through"):
        error = getattr(resolved.get(name), "error", None)
        if error:
            resolved[f"{name}_error"] = error
    return resolved


async def resolve_table_extras(extras, context, include_internal=False):
    return _with_m2m_error(
        await table_extra_registry.resolve(
            extras, context, ExtraScope.TABLE, include_internal=include_internal
        )
    )


async def resolve_row_extras(extras, context):
    return _with_m2m_error(
        await table_extra_registry.resolve(extras, context, ExtraScope.ROW)
    )


async def resolve_query_extras(extras, context):
    return await table_extra_registry.resolve(extras, context, ExtraScope.QUERY)
