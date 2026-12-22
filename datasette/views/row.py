import asyncio
import json
import textwrap
import time
import urllib.parse
from dataclasses import dataclass, field

import markupsafe
import sqlite_utils

from datasette.database import QueryInterrupted, columns_for_results
from datasette.events import DeleteRowEvent, UpdateRowEvent
from datasette.extras import ExtraScope, extra_names_from_request
from datasette.m2m import (
    JUNCTION_REPEATABLE_DESCRIPTION,
    M2M_ROW_DEFAULT_SIZE,
    delete_rows_returning_pks,
    detected_m2m_relations_for_table,
    displayed_m2m_relations_for_table,
    incoming_foreign_keys_for_table,
    m2m_data_for_rows,
    m2m_failed,
    m2m_full_from_request,
    m2m_size_from_request,
)
from datasette.m2m_html import row_m2m_sections
from datasette.plugins import pm
from datasette.referenced_by import (
    parent_reference_match,
    reference_filter_url,
    related_rows,
    row_reference_filter_url,
)
from datasette.resources import TableResource
from datasette.rows import label_rows
from datasette.utils import (
    CustomJSONEncoder,
    InvalidSql,
    WriteJsonValueError,
    await_me_maybe,
    call_with_supported_arguments,
    decode_write_json_row,
    escape_sqlite,
    key_value_display,
    make_slot_function,
    path_from_row_pks,
    sqlite3,
    tilde_decode,
    to_css_class,
    untyped_columns,
)
from datasette.utils.asgi import (
    Forbidden,
    NotFound,
    PayloadTooLarge,
    Response,
)
from datasette.utils.sqlite import check_structured_write_table, sqlite_identifier_key

from . import Context, from_extra
from .base import (
    BaseView,
    DatasetteError,
    render_with_output_renderer,
    tsv_export_path,
)
from .table import (
    _table_page_data,
    display_columns_and_rows,
    insert_form_columns,
    row_label_from_table_label,
)
from .table_extras import (
    CANNOT_CLEAR_NOT_NULL,
    CANNOT_CLEAR_PRIMARY_KEY,
    RowExtraContext,
    reference_clear_details,
    resolve_row_extras,
    table_extra_registry,
)

# The foreign_key_tables counts stop here
FOREIGN_KEY_TABLES_COUNT_CAP = 10_000


@dataclass
class RowContext(Context):
    "The page showing an individual row, e.g. /fixtures/facetable/1."

    documented_template = "row.html"
    extras_scope = ExtraScope.ROW

    # Fields resolved by registered extras - their documentation comes
    # from the description on each Extra class in table_extras.py
    columns: list = from_extra()
    database: str = from_extra()
    database_color: str = from_extra()
    foreign_key_tables: list = from_extra()
    metadata: dict = from_extra()
    primary_keys: list = from_extra()
    private: bool = from_extra()
    table: str = from_extra()

    # Fields added by the view code
    rows: list = field(
        metadata={
            "help": "A single-item list containing this row as a dictionary mapping column name to raw value."
        }
    )
    primary_key_values: list = field(
        metadata={
            "help": "Values of the primary keys for this row, decoded from the URL. Most are strings. A binary value is ``bytes``, and a number in a primary key column with no declared type is an ``int`` or ``float``. Use the ``key_value_display`` filter to show one."
        }
    )
    query_ms: float = field(
        metadata={
            "help": "Time taken by the SQL queries for this page, in milliseconds"
        }
    )
    display_columns: list = field(
        metadata={
            "help": "Column metadata used by the HTML table display. Each item includes ``name``, ``sortable``, ``is_pk``, ``type``, ``notnull``, ``description``, ``column_type``, ``column_type_config`` and ``has_fks`` keys. ``has_fks`` is true when at least one cell in the column is displayed as a link to a foreign key row."
        }
    )
    display_rows: list = field(
        metadata={
            "help": "Rows formatted for the HTML table display. Each row is iterable and contains cell dictionaries with ``column``, ``value``, ``raw`` and ``value_type`` keys."
        }
    )
    custom_table_templates: list = field(
        metadata={
            "help": "Custom template names that were considered for displaying this row's table, in lookup order."
        }
    )
    related_rows: dict = field(
        metadata={
            "help": 'The "Related rows" section: ``sections``, the many-to-many relationships and then tables that point here through a foreign key and have rows or an insert button, leaving out the junction tables of those relationships, and ``empty_names``, the tables with neither rows that point here nor an insert button, as names for a sentence, with ``(column)`` added for a table that points here through more than one column. Every section has ``kind`` (``m2m`` or ``ref``), ``label``, ``via``, ``via_url``, ``total_text``, ``total_url`` and the rendered pills as ``html``. A many-to-many section also has ``name``, ``junction``, ``table``, ``can_add``, ``can_remove``, ``can_update``, ``write_path_template``, ``row_path`` and ``entry`` (the row\'s entry from the ``m2m`` extra), and a table that points here has ``table``, ``column``, ``can_insert`` and ``insert_path``. For a writable reference ``insert_value`` is the JSON-encoded value of the referenced column.'
        }
    )
    row_actions: list = field(
        metadata={
            "help": 'Row actions made available by core and plugin hooks. Each item is either a link with ``href``, ``label`` and optional ``description`` keys, or a button with ``type: "button"``, ``label``, optional ``description`` and optional ``attrs``. See :ref:`plugin_actions` and :ref:`plugin_hook_row_actions`.'
        }
    )
    row_mutation_ui: bool = field(
        metadata={"help": "True if the row edit/delete JavaScript UI should be enabled"}
    )
    table_page_data: dict = field(
        metadata={
            "help": "JSON data used by JavaScript on the row page. Includes ``database``, ``table`` and ``tableUrl``, plus optional ``foreignKeys`` mapping column names to autocomplete URLs."
        }
    )
    top_row: callable = field(
        metadata={
            "help": "Async callable that renders the ``top_row`` plugin slot for this row and returns HTML."
        }
    )
    renderers: dict = field(
        metadata={
            "help": "Dictionary mapping output format names such as ``json`` to URLs for this row in that format."
        }
    )
    renderer_options: dict = field(
        metadata={
            "help": "Dictionary mapping output format names to the ``label``, ``description``, ``is_binary`` and ``is_webpage`` options their :ref:`plugin_register_output_renderer` plugin hook set, used by the export dialog."
        }
    )
    url_csv: str = field(metadata={"help": "URL for the CSV export of this page"})
    url_csv_path: str = field(metadata={"help": "Path portion of the CSV export URL"})
    url_csv_hidden_args: list = field(
        metadata={
            "help": "List of ``(name, value)`` pairs for hidden form fields used by the CSV export form, preserving current options."
        }
    )
    url_tsv_path: str = field(
        metadata={
            "help": "Path portion of the TSV export URL, which takes the same arguments as CSV, or None if a plugin provides the ``tsv`` format"
        }
    )
    settings: dict = field(
        metadata={
            "help": "Dictionary of Datasette's current settings, keyed by setting name."
        }
    )
    select_templates: list = field(
        metadata={
            "help": "List of template names that were considered for this page, with the selected template prefixed by ``*``."
        }
    )
    alternate_url_json: str = field(
        metadata={"help": "URL for the JSON version of this page"}
    )


async def _database_and_table_resource_from_request(datasette, request):
    db = await datasette.resolve_database(request)
    table = tilde_decode(request.url_vars["table"])
    return db, table, TableResource(database=db.name, table=table)


class RowView(BaseView):
    name = "row"

    def redirect(self, request, path, forward_querystring=True):
        if request.query_string and "?" not in path and forward_querystring:
            path = f"{path}?{request.query_string}"
        response = Response.redirect(path)
        response.headers["Link"] = f"<{path}>; rel=preload"
        self.ds.add_cors_headers(request, response.headers)
        return response

    async def get(self, request):
        db = await self.ds.resolve_database(request)
        database = db.name
        format_ = request.url_vars.get("format") or "html"
        data_kwargs = {}

        if format_ == "html":
            # HTML views default to expanding all foreign key labels
            data_kwargs["default_labels"] = True
        elif self.ds._renderer_extras.get(format_):
            # Extras declared by the output renderer for this format
            data_kwargs["renderer_extras"] = self.ds._renderer_extras[format_]

        extra_template_data = {}
        start = time.perf_counter()
        status_code = None
        templates = ()
        try:
            response_or_template_contexts = await self.data(request, **data_kwargs)
            if isinstance(response_or_template_contexts, Response):
                return response_or_template_contexts
            # If it has four items, it includes an HTTP status code
            if len(response_or_template_contexts) == 4:
                (
                    data,
                    extra_template_data,
                    templates,
                    status_code,
                ) = response_or_template_contexts
            else:
                data, extra_template_data, templates = response_or_template_contexts
        except QueryInterrupted as ex:
            raise DatasetteError(
                textwrap.dedent(f"""
                <p>SQL query took too long. The time limit is controlled by the
                <a href="https://docs.datasette.io/en/stable/settings.html#sql-time-limit-ms">sql_time_limit_ms</a>
                configuration option.</p>
                <textarea style="width: 90%">{markupsafe.escape(ex.sql)}</textarea>
                <script>
                let ta = document.querySelector("textarea");
                ta.style.height = ta.scrollHeight + "px";
                </script>
            """).strip(),
                title="SQL Interrupted",
                status=400,
                message_is_html=True,
                plain_message=(
                    "SQL query took too long. The time limit is"
                    " controlled by the sql_time_limit_ms setting."
                ),
            )
        except (sqlite3.OperationalError, InvalidSql) as e:
            raise DatasetteError(str(e), title="Invalid SQL", status=400)
        except DatasetteError:
            raise

        end = time.perf_counter()
        data["query_ms"] = (end - start) * 1000

        if format_ in self.ds.renderers:
            response = await render_with_output_renderer(
                self.ds,
                request,
                format_,
                data=data,
                columns=data.get("columns") or [],
                rows=data.get("rows") or [],
                sql=data.get("query", {}).get("sql", None),
                query_name=data.get("query_name"),
                database=database,
                table=data.get("table"),
                view_name=self.name,
                truncated=False,  # TODO: support this
                error=data.get("error"),
            )
            if status_code is not None:
                # Over-ride the status code
                response.status = status_code
        elif format_ == "html":
            response = await self.html(request, data, extra_template_data, templates)
            if status_code is not None:
                response.status = status_code
        else:
            raise NotFound(f"Invalid format: {format_}")

        ttl = request.args.get("_ttl", None)
        if ttl is None or not ttl.isdigit():
            ttl = self.ds.setting("default_cache_ttl")

        return self.set_response_headers(response, ttl, request)

    async def html(self, request, data, extra_template_data, templates):
        extras = {}
        if callable(extra_template_data):
            extras = extra_template_data()
            if asyncio.iscoroutine(extras):
                extras = await extras
        else:
            extras = extra_template_data

        url_labels_extra = {}
        if data.get("expandable_columns"):
            url_labels_extra = {"_labels": "on"}

        renderers = {}
        for key, (_, can_render) in self.ds.renderers.items():
            it_can_render = call_with_supported_arguments(
                can_render,
                datasette=self.ds,
                columns=data.get("columns") or [],
                rows=data.get("rows") or [],
                sql=data.get("query", {}).get("sql", None),
                query_name=data.get("query_name"),
                database=data.get("database"),
                table=data.get("table"),
                request=request,
                path=self.ds.urls.modify(request, format=False).partition("?")[0],
                full_path=self.ds.urls.modify(request, format=False),
                view_name=self.name,
            )
            it_can_render = await await_me_maybe(it_can_render)
            if it_can_render:
                renderers[key] = self.ds.urls.modify(
                    request, format=key, add={**url_labels_extra}
                )

        # No _size=max: a row page exports just that row
        url_csv = self.ds.urls.modify(request, format="csv", add={**url_labels_extra})
        url_csv_path = url_csv.split("?")[0]
        context = {**data, **extras}
        if "metadata" not in context:
            context["metadata"] = await self.ds.get_instance_metadata()

        environment = self.ds.get_jinja_environment(request)
        template = environment.select_template(templates)
        alternate_url_json = self.ds.absolute_url(
            request,
            self.ds.urls.modify(request, format="json"),
        )
        return Response.html(
            await self.ds.render_template(
                template,
                RowContext(
                    columns=context["columns"],
                    database=context["database"],
                    database_color=context["database_color"],
                    foreign_key_tables=context["foreign_key_tables"],
                    related_rows=await related_rows(
                        self.ds,
                        request,
                        context["database"],
                        context["table"],
                        (context["primary_keys"] or ["rowid"])[0],
                        context["rows"][0],
                        context["m2m_sections"],
                        context["foreign_key_tables"],
                    ),
                    metadata=context["metadata"],
                    primary_keys=context["primary_keys"],
                    private=context["private"],
                    table=context["table"],
                    rows=context["rows"],
                    primary_key_values=context["primary_key_values"],
                    query_ms=context["query_ms"],
                    display_columns=context["display_columns"],
                    display_rows=context["display_rows"],
                    custom_table_templates=context["custom_table_templates"],
                    row_actions=context["row_actions"],
                    row_mutation_ui=context["row_mutation_ui"],
                    table_page_data=context["table_page_data"],
                    top_row=context["top_row"],
                    renderers=renderers,
                    renderer_options=self.ds._renderer_options,
                    url_csv=url_csv,
                    url_csv_path=url_csv_path,
                    url_csv_hidden_args=[
                        (key, value)
                        for key, value in urllib.parse.parse_qsl(request.query_string)
                        if key not in ("_labels", "_facet", "_size")
                    ],
                    url_tsv_path=tsv_export_path(self.ds, request),
                    settings=self.ds.settings_dict(),
                    select_templates=[
                        f"{'*' if template_name == template.name else ''}{template_name}"
                        for template_name in templates
                    ],
                    alternate_url_json=alternate_url_json,
                ),
                request=request,
                view_name=self.name,
            ),
            headers={
                "Link": f'<{alternate_url_json}>; rel="alternate"; type="application/json+datasette"'
            },
        )

    def set_response_headers(self, response, ttl, request=None):
        private = getattr(request, "_datasette_private_response", False)
        # Set far-future cache expiry
        if self.ds.cache_headers and response.status == 200:
            if private:
                # This response is only visible to the current actor (denied
                # to anonymous requests), so it must never be stored by a
                # shared cache/CDN - and ?_ttl= must not override that.
                response.headers["Cache-Control"] = "private, no-store"
                response.headers["Vary"] = "Cookie"
            else:
                ttl = int(ttl)
                if ttl == 0:
                    ttl_header = "no-cache"
                else:
                    ttl_header = f"max-age={ttl}"
                response.headers["Cache-Control"] = ttl_header
        response.headers["Referrer-Policy"] = "same-origin"
        self.ds.add_cors_headers(request, response.headers)
        return response

    async def data(self, request, default_labels=False, renderer_extras=None):
        db, table, resource = await _database_and_table_resource_from_request(
            self.ds, request
        )
        database = db.name

        # Check the URL resource before resolving the row, so a denied request
        # cannot distinguish an existing primary key from a missing one.
        visible, private = await self.ds.check_visibility(
            request.actor,
            action="view-table",
            resource=resource,
        )
        if not visible:
            raise Forbidden("You do not have permission to view this table")
        # Record whether this response is private (visible to this actor
        # only) so set_response_headers() can set appropriate Cache-Control
        # headers, regardless of which output format ends up being rendered.
        request._datasette_private_response = private

        resolved = await self.ds.resolve_row(request)
        pk_values = resolved.pk_values
        results = await resolved.db.execute(
            resolved.sql, resolved.params, truncate=True
        )
        # Describe the columns of the results using the details of the table
        results = results.with_columns(
            columns_for_results(
                await resolved.db.table_column_details(resolved.table),
                results.columns.names,
            )
        )
        columns = list(results.columns.names)
        rows = list(results.rows)
        if not rows:
            raise NotFound(f"Record not found: {pk_values}")

        pks = resolved.pks

        async def template_data():
            is_table = await db.table_exists(table)
            # Primary keys are displayed first. The rows themselves keep the
            # order their values came back from the database in.
            pk_set = set(pks)
            pk_cols = [d for d in results.description if d[0] in pk_set]
            non_pk_cols = [d for d in results.description if d[0] not in pk_set]
            display_description = pk_cols + non_pk_cols

            # Look up labels for foreign key columns, so that
            # display_columns_and_rows renders them as hyperlinks
            labels = {}
            foreign_key_links = {}
            for fk in await db.foreign_keys_for_table(table):
                column = fk["column"]
                if column not in columns:
                    continue
                expanded = await self.ds.foreign_key_labels(
                    request.actor,
                    database,
                    table,
                    column,
                    [row[column] for row in rows],
                )
                if expanded is None:
                    continue
                other_table, column_labels = expanded
                if column_labels is None:
                    foreign_key_links[column] = other_table
                else:
                    labels[column] = column_labels
            labeled_rows = label_rows(rows, labels)

            display_columns, display_rows = await display_columns_and_rows(
                self.ds,
                database,
                table,
                display_description,
                labeled_rows,
                link_column=False,
                truncate_cells=0,
                request=request,
                foreign_key_links=foreign_key_links,
            )
            for column in display_columns:
                column["sortable"] = False

            # Bold primary key cell values
            for row in display_rows:
                for cell in row:
                    if cell["column"] in pk_set:
                        cell["value"] = markupsafe.Markup("<strong>{}</strong>").format(
                            cell["value"]
                        )

            table_label = await db.table_label(table) if is_table else None
            row_path = path_from_row_pks(
                rows[0],
                pks,
                False,
                typed_columns=untyped_columns(await db.table_column_details(table)),
            )
            pk_path = path_from_row_pks(rows[0], pks, False, False)
            row_label = row_label_from_table_label(labeled_rows[0], table_label)
            for display_row in display_rows:
                display_row.pk_path = pk_path
                display_row.row_path = row_path
                display_row.row_label = row_label

            row_action_label = pk_path
            if row_label and row_label != pk_path:
                row_action_label = f"{pk_path} {row_label}"

            row_action_permissions = {}
            if is_table and db.is_mutable:
                row_action_permissions = await self.ds.allowed_check_many(
                    actions=["update-row", "delete-row"],
                    resource=TableResource(database=database, table=table),
                    actor=request.actor,
                )

            row_actions = []
            if row_action_permissions.get("update-row"):
                attrs = {
                    "aria-label": f"Edit row {row_action_label}",
                    "data-row": row_path,
                    "data-row-action": "edit",
                }
                if row_label:
                    attrs["data-row-label"] = row_label
                row_actions.append(
                    {
                        "type": "button",
                        "label": "Edit row",
                        "description": "Open a dialog to edit this row.",
                        "attrs": attrs,
                    }
                )
            if row_action_permissions.get("delete-row"):
                attrs = {
                    "aria-label": f"Delete row {row_action_label}",
                    "data-row": row_path,
                    "data-row-action": "delete",
                }
                if row_label:
                    attrs["data-row-label"] = row_label
                row_actions.append(
                    {
                        "type": "button",
                        "label": "Delete row",
                        "description": "Open a confirmation dialog to delete this row.",
                        "attrs": attrs,
                    }
                )
            for hook in pm.hook.row_actions(
                datasette=self.ds,
                actor=request.actor,
                request=request,
                database=database,
                table=table,
                row=labeled_rows[0],
            ):
                extra_links = await await_me_maybe(hook)
                if extra_links:
                    row_actions.extend(extra_links)

            m2m = {}
            if is_table:
                size = m2m_size_from_request(request, M2M_ROW_DEFAULT_SIZE)
                full = m2m_full_from_request(request)
                try:
                    m2m = await m2m_data_for_rows(
                        self.ds,
                        request,
                        db,
                        table,
                        rows,
                        pks,
                        size,
                        row_paths=[row_path],
                        full=full,
                    )
                except Exception as e:  # noqa: BLE001
                    # The page renders without its related tables sections
                    m2m_failed(e)
                    m2m = {}

            return {
                "private": private,
                "m2m": m2m,
                "m2m_sections": row_m2m_sections(
                    m2m, row_path, str(self.ds.urls.table(database, table))
                ),
                "columns": [d[0] for d in display_description],
                "foreign_key_tables": await self.foreign_key_tables(
                    database,
                    table,
                    pk_values,
                    rows[0],
                    actor=request.actor,
                    include_value=True,
                ),
                "database_color": db.color,
                "display_columns": display_columns,
                "display_rows": display_rows,
                "custom_table_templates": [
                    f"_table-{to_css_class(database)}-{to_css_class(table)}.html",
                    f"_table-row-{to_css_class(database)}-{to_css_class(table)}.html",
                    "_row_fields.html",
                ],
                "row_mutation_ui": any(row_action_permissions.values()),
                "table_page_data": await _table_page_data(
                    datasette=self.ds,
                    request=request,
                    db=db,
                    database_name=database,
                    table_name=table,
                    is_view=not is_table,
                    table_insert_ui=None,
                    table_alter_ui=None,
                ),
                "row_actions": row_actions,
                "top_row": make_slot_function(
                    "top_row",
                    self.ds,
                    request,
                    database=resolved.db.name,
                    table=resolved.table,
                    row=labeled_rows[0],
                ),
                "metadata": {},
            }

        data = {
            "ok": True,
            "database": database,
            "table": table,
            "rows": rows,
            "columns": columns,
            "primary_keys": resolved.pks,
            "primary_key_values": pk_values,
        }

        extras = extra_names_from_request(request)
        if request.url_vars.get("format"):
            # Data formats reject unknown extras; HTML ignores them
            table_extra_registry.validate_requested(extras, ExtraScope.ROW)
        if renderer_extras:
            # Any that are not available for rows are skipped when resolved
            extras.update(renderer_extras)

        # Process extras
        incoming = _shared_within_request(self.incoming_foreign_keys)
        row_extra_context = RowExtraContext(
            datasette=self.ds,
            request=request,
            db=db,
            database_name=database,
            table_name=table,
            private=private,
            rows=rows,
            columns=columns,
            pks=pks,
            pk_values=pk_values,
            sql=resolved.sql,
            params=resolved.params,
            extras=extras,
            extra_registry=table_extra_registry,
            # Both extras of the row delete dialog need the incoming foreign
            # keys and their permission checks: they are worked out once
            foreign_key_tables=lambda *args, **kwargs: self.foreign_key_tables(
                *args, incoming_foreign_keys=incoming, **kwargs
            ),
            incoming_foreign_keys=incoming,
        )
        data.update(await resolve_row_extras(extras, row_extra_context))

        return (
            data,
            template_data,
            (
                f"row-{to_css_class(database)}-{to_css_class(table)}.html",
                "row.html",
            ),
        )

    async def incoming_foreign_keys(
        self, database, table, pk_values, *, actor, include_insert_permissions=False
    ):
        """
        The foreign keys that reference this row, from tables ``actor`` can
        view. Empty unless the table has a single-column primary key. Reads
        the schema and checks permissions, without querying the tables.
        """
        if len(pk_values) != 1:
            return []
        db = self.ds.databases[database]
        foreign_keys = []
        table_permissions = {}
        insertable_columns = {}
        # The same as db.get_all_foreign_keys()[table]["incoming"], from the
        # cached foreign keys rather than a PRAGMA for every table
        for fk in await incoming_foreign_keys_for_table(db, table):
            other_table = fk["other_table"]
            if other_table not in table_permissions:
                resource = TableResource(database=database, table=other_table)
                if include_insert_permissions and db.is_mutable:
                    permissions = await self.ds.allowed_check_many(
                        actions=["view-table", "insert-row"],
                        resource=resource,
                        actor=actor,
                    )
                    permissions["view-table"].used()
                    table_permissions[other_table] = permissions
                else:
                    table_permissions[other_table] = {
                        "view-table": await self.ds.allowed(
                            action="view-table", resource=resource, actor=actor
                        )
                    }
                permissions = table_permissions[other_table]
                if permissions["view-table"] and permissions.get("insert-row"):
                    insertable_columns[other_table] = {
                        column.name
                        for column in insert_form_columns(
                            await db.table_column_details(other_table)
                        )
                    }
            permissions = table_permissions[other_table]
            if permissions["view-table"]:
                if include_insert_permissions:
                    fk = {
                        **fk,
                        "can_insert": fk["other_column"]
                        in insertable_columns.get(other_table, ()),
                    }
                foreign_keys.append(fk)
        return foreign_keys

    async def foreign_key_tables(
        self,
        database,
        table,
        pk_values,
        row,
        *,
        actor,
        incoming_foreign_keys=None,
        include_value=False,
    ):
        """
        Tables with foreign keys that reference this row, with a ``count``
        of the referencing rows and a ``link`` to them.

        Each count stops at FOREIGN_KEY_TABLES_COUNT_CAP, with
        ``count_capped`` set if there are more, and the counts run under the
        facet_time_limit_ms time limit. A timeout gives ``count: None`` for
        every item.
        """
        if include_value:
            foreign_keys = await self.incoming_foreign_keys(
                database, table, pk_values, actor=actor, include_insert_permissions=True
            )
        else:
            foreign_keys = await (incoming_foreign_keys or self.incoming_foreign_keys)(
                database, table, pk_values, actor=actor
            )
        if len(foreign_keys) == 0:
            return []
        db = self.ds.databases[database]
        count_cap = FOREIGN_KEY_TABLES_COUNT_CAP
        # A foreign key can reference a UNIQUE column instead of the primary key.
        row_values = {
            sqlite_identifier_key(key): value for key, value in dict(row).items()
        }
        pk = (await db.primary_keys(table) or ["rowid"])[0]
        referenced_columns = [
            sqlite_identifier_key(fk["column"] or pk) for fk in foreign_keys
        ]
        values = [row_values.get(column) for column in referenced_columns]
        params = {"count_limit": count_cap + 1}
        source = ""
        if include_value:
            # Use the parent column for the row page's counts and pills. An
            # otherwise valid child value can differ in case or storage type.
            source = f" from {escape_sqlite(table)} p where p.{escape_sqlite(pk)} = :id"
            params["id"] = row[pk]
            conditions = [
                await parent_reference_match(db, table, fk, pk) for fk in foreign_keys
            ]
        else:
            # Preserve the comparison used by the row delete dialog, which
            # can clear the rows matching these column/value pairs.
            keys = {
                name: f"id{i}"
                for i, name in enumerate(dict.fromkeys(referenced_columns))
            }
            params.update({keys[name]: row_values.get(name) for name in keys})
            conditions = [
                f"t.{escape_sqlite(fk['other_column'])} = :{keys[name]}"
                for fk, name in zip(foreign_keys, referenced_columns)
            ]
        counts_sql = [
            (
                (
                    "(select count(*) from (select 1 "
                    f"from {escape_sqlite(fk['other_table'])} t where {condition} "
                    "limit :count_limit))"
                )
                if value is not None
                else "0"
            )
            for fk, condition, value in zip(foreign_keys, conditions, values)
        ]
        sql = "select " + ", ".join(counts_sql) + source
        try:
            result = (
                await db.execute(
                    sql,
                    params,
                    custom_time_limit=self.ds.capped_time_limit_ms(
                        self.ds.setting("facet_time_limit_ms")
                    ),
                )
            ).first()
            counts = list(result) if result is not None else [0] * len(foreign_keys)
        except QueryInterrupted:
            # Almost certainly hit the timeout
            counts = [None] * len(foreign_keys)

        foreign_key_tables = []
        for fk, count, value in zip(foreign_keys, counts, values):
            count_capped = count is not None and count > count_cap
            if count_capped:
                count = count_cap
            item = {
                **fk,
                "count": count,
                "count_capped": count_capped,
                "link": (
                    row_reference_filter_url(self.ds, database, table, fk, row[pk])
                    if include_value
                    else reference_filter_url(self.ds, database, fk, value)
                ),
            }
            if include_value:
                item["value"] = value
            foreign_key_tables.append(item)
        return foreign_key_tables


def _shared_within_request(fn):
    """
    ``fn``, an ``incoming_foreign_keys()`` method, for the extras of one
    request: calls with the same arguments share one result, even while
    they run at the same time. Each caller gets its own list.
    """
    results = {}

    async def shared(database, table, pk_values, *, actor):
        key = (database, table, tuple(pk_values))
        if key not in results or results[key][0] is not actor:
            results[key] = (
                actor,
                asyncio.ensure_future(fn(database, table, pk_values, actor=actor)),
            )
        return list(await asyncio.shield(results[key][1]))

    return shared


class RowError(Exception):
    def __init__(self, error):
        self.error = error


ROW_FLASH_LABEL_MAX_LENGTH = 80


def _truncated_row_flash_label(label):
    label = " ".join(str(label).split())
    if len(label) <= ROW_FLASH_LABEL_MAX_LENGTH:
        return label
    return label[: ROW_FLASH_LABEL_MAX_LENGTH - 1] + "\u2026"


async def _row_flash_message(
    datasette, request, action, resolved, row=None, *, refresh_row=False
):
    pk_label = ", ".join(key_value_display(value) for value in resolved.pk_values)
    # Mutation permission does not grant access to stored row labels.
    if not await datasette.allowed(
        action="view-table",
        resource=TableResource(database=resolved.db.name, table=resolved.table),
        actor=request.actor,
    ):
        return f"{action} row {pk_label}"

    if refresh_row and row is None:
        results = await resolved.db.execute(
            resolved.sql, resolved.params, truncate=True
        )
        row = results.first()
    table_label = await resolved.db.table_label(resolved.table)
    label = row_label_from_table_label(row or resolved.row, table_label)
    if label:
        label = _truncated_row_flash_label(label)
    if label and label != pk_label:
        return f"{action} row {pk_label} ({label})"
    return f"{action} row {pk_label}"


async def _resolve_row_and_check_permission(datasette, request, permission):
    from datasette.app import DatabaseNotFound, RowNotFound, TableNotFound

    try:
        _, _, resource = await _database_and_table_resource_from_request(
            datasette, request
        )
    except DatabaseNotFound as e:
        return False, Response.error([f"Database not found: {e.database_name}"], 404)

    # Check the URL resource before resolving the row, so a denied request
    # cannot distinguish an existing primary key from a missing one.
    if not await datasette.allowed(
        action=permission,
        resource=resource,
        actor=request.actor,
    ):
        return False, Response.error(["Permission denied"], 403)

    try:
        resolved = await datasette.resolve_row(request)
    except TableNotFound as e:
        return False, Response.error([f"Table not found: {e.table}"], 404)
    except RowNotFound as e:
        return False, Response.error([f"Record not found: {e.pk_values}"], 404)

    return True, resolved


class RowDeleteView(BaseView):
    name = "row-delete"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        ok, resolved = await _resolve_row_and_check_permission(
            self.ds, request, "delete-row"
        )
        if not ok:
            return resolved

        # An optional JSON body:
        # {"delete_m2m": [relationship names], "clear_references": [names]}
        try:
            data = await _optional_json_body(request)
        except _BodyError as e:
            return Response.error([e.message], e.status)
        if data is not None:
            if not isinstance(data, dict):
                return Response.error(["JSON must be a dictionary"])
            invalid_keys = set(data.keys()) - {"delete_m2m", "clear_references"}
            if invalid_keys:
                return Response.error(
                    ["Invalid keys: {}".format(", ".join(sorted(invalid_keys)))]
                )
        has_delete_m2m = data is not None and "delete_m2m" in data
        has_clear_references = data is not None and "clear_references" in data
        links = []
        references = []
        try:
            if has_delete_m2m:
                links = await _m2m_to_delete(
                    self.ds, request, resolved, data["delete_m2m"]
                )
            if has_clear_references:
                references = await _references_to_clear(
                    self.ds, request, resolved, data["clear_references"], links
                )
        except _BodyError as e:
            return Response.error([e.message], e.status)

        if not resolved.db.is_mutable:
            return Response.error(["Database is immutable"], 403)

        def delete_row(conn):
            check_structured_write_table(conn, resolved.table)
            # The links and references first, in the same transaction, so a
            # failure to delete the row leaves them in place
            for _, relation, near_value in links:
                check_structured_write_table(conn, relation.junction)
            for reference in references:
                check_structured_write_table(conn, reference.table)
            # The primary key values of each junction row deleted, for
            # their delete-row events
            m2m_deleted = {}
            for name, relation, near_value in links:
                near = escape_sqlite(relation.near_column)
                m2m_deleted[name] = delete_rows_returning_pks(
                    conn, relation.junction, f"{near} = :near", {"near": near_value}
                )
            references_cleared = {}
            updated_pks = {}
            for reference in references:
                other_table = escape_sqlite(reference.table)
                column = escape_sqlite(reference.column)
                # The primary keys of the rows that change, for their
                # update-row events
                pks = sqlite_utils.Database(conn)[reference.table].pks
                updated_pks[reference.name] = [
                    list(row)
                    for row in conn.execute(
                        "select {} from {} where {} = :value".format(
                            ", ".join(escape_sqlite(pk) for pk in pks),
                            other_table,
                            column,
                        ),
                        {"value": reference.value},
                    )
                ]
                cursor = conn.execute(
                    f"update {other_table} set {column} = null "
                    f"where {column} = :value",
                    {"value": reference.value},
                )
                references_cleared[reference.name] = cursor.rowcount
            sqlite_utils.Database(conn)[resolved.table].delete(resolved.pk_values)
            return m2m_deleted, references_cleared, updated_pks

        try:
            (
                m2m_deleted,
                references_cleared,
                updated_pks,
            ) = await resolved.db.execute_write_fn(delete_row, request=request)
        except Exception as e:  # noqa: BLE001
            # TODO: narrow to expected write errors so Datasette bugs surface as 500s
            return Response.error([str(e)], 400)

        # One event for each junction row deleted, with its own primary key,
        # as the many-to-many write API does for removed links. Thousands of
        # links means thousands of events:
        # https://github.com/simonw/datasette/issues/3141
        for name, relation, near_value in links:
            for pks in m2m_deleted.get(name, []):
                await self.ds.track_event(
                    DeleteRowEvent(
                        actor=request.actor,
                        database=resolved.db.name,
                        table=relation.junction,
                        pks=pks,
                    )
                )

        # One update-row event for each row whose reference was cleared
        for reference in references:
            for pks in updated_pks.get(reference.name, []):
                await self.ds.track_event(
                    UpdateRowEvent(
                        actor=request.actor,
                        database=resolved.db.name,
                        table=reference.table,
                        pks=pks,
                    )
                )

        await self.ds.track_event(
            DeleteRowEvent(
                actor=request.actor,
                database=resolved.db.name,
                table=resolved.table,
                pks=resolved.row_pk_values,
            )
        )

        result = {"ok": True}
        if has_delete_m2m:
            result["m2m_deleted"] = {
                name: len(deleted) for name, deleted in m2m_deleted.items()
            }
        if has_clear_references:
            result["references_cleared"] = references_cleared

        if request.args.get("_redirect_to_table"):
            table_url = self.ds.urls.table(resolved.db.name, resolved.table)
            message = await _row_flash_message(self.ds, request, "Deleted", resolved)
            num_links = sum(len(deleted) for deleted in m2m_deleted.values())
            if num_links:
                message += " and {:,} link{}".format(
                    num_links, "" if num_links == 1 else "s"
                )
            num_cleared = sum(references_cleared.values())
            if num_cleared:
                message += ", cleared {:,} reference{}".format(
                    num_cleared, "" if num_cleared == 1 else "s"
                )
            self.ds.add_message(request, message, self.ds.INFO)
            result["redirect"] = str(table_url)

        return Response.json(result, status=200)


class _BodyError(Exception):
    def __init__(self, message, status=400):
        self.message = message
        self.status = status


async def _optional_json_body(request):
    """
    The JSON body of a request, or None if it has none.

    The row delete API ignored its body before it took options, so a body
    that is not JSON is still ignored: a form post, an empty body, or one
    with no content type (or another one) that does not parse as a JSON
    object. A body sent as ``application/json`` (or ``+json``) must be
    valid JSON.
    """
    content_type = request.headers.get("content-type", "").split(";")[0].strip()
    if content_type in ("application/x-www-form-urlencoded", "multipart/form-data"):
        return None
    says_json = content_type == "application/json" or content_type.endswith("+json")
    try:
        body = await request.post_body()
    except PayloadTooLarge as e:
        raise _BodyError(str(e), 413)
    if not body.strip():
        return None
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        if not says_json:
            return None
        raise _BodyError(f"Invalid JSON: {e}")
    if not says_json and not isinstance(data, dict):
        return None
    return data


async def _m2m_to_delete(datasette, request, resolved, delete_m2m):
    """
    The junction rows to delete along with a row, for ``delete_m2m``: a list
    of relationship names, as for ``?_m2m.NAME=`` and the ``m2m`` key of row
    update. Each one must be a relationship whose links the actor can
    remove, whether or not the ``m2m`` configuration shows it for the table.

    Returns ``[(name, relation, near_value)]``.
    """
    from datasette.views.m2m_write import M2MWriteError, find_editable_relation

    db = resolved.db
    table = resolved.table
    if not isinstance(delete_m2m, list) or not all(
        isinstance(name, str) for name in delete_m2m
    ):
        raise _BodyError("delete_m2m must be a list of relationship names")
    names = list(dict.fromkeys(delete_m2m))
    if not names:
        return []
    if not db.is_mutable:
        raise _BodyError("Database is immutable", 403)
    found = []
    unknown = []
    not_editable = []
    for name in names:
        try:
            found.append(
                await find_editable_relation(datasette, request, db, table, name)
            )
        except M2MWriteError as e:
            (unknown if e.status == 404 else not_editable).append(name)
    if unknown:
        # What GET /<db>/<table>/-/m2m lists: detected and configured
        available = await detected_m2m_relations_for_table(
            datasette, request, db.name, table
        )
        available += [
            d
            for d in await displayed_m2m_relations_for_table(
                datasette, request, db.name, table
            )
            if d.name not in {a.name for a in available}
        ]
        raise _BodyError(
            "Not a many-to-many relationship of {}: {}. Use one of: {}".format(
                table,
                ", ".join(unknown),
                ", ".join(d.name for d in available if d.editable) or "(none)",
            )
        )
    if not_editable:
        raise _BodyError(
            "Cannot delete links through {}: it is {}. Delete those rows on the "
            "junction table, or list the relationship in the m2m configuration "
            "for {}".format(
                ", ".join(not_editable), JUNCTION_REPEATABLE_DESCRIPTION, table
            )
        )
    denied = [d for d in found if not d.can_remove]
    if denied:
        raise _BodyError(
            "Permission denied: need delete-row on {}".format(
                ", ".join(dict.fromkeys(d.relation.junction for d in denied))
            ),
            403,
        )
    links = []
    for item in found:
        relation = item.relation
        try:
            near_value = resolved.row[relation.table_column]
        except (KeyError, IndexError):
            raise _BodyError(f"Row has no {relation.table_column} column to link with")
        item.junction_checks["delete-row"].used()
        links.append((item.name, relation, near_value))
    return links


@dataclass
class _ReferenceToClear:
    name: str
    table: str
    column: str
    value: object


async def _references_to_clear(datasette, request, resolved, clear_references, links):
    """
    The foreign key columns to set to null along with deleting a row, for
    ``clear_references``: a list of ``table.column`` names. ``links`` are
    the links that ``delete_m2m`` deletes: their junction rows cannot also
    be cleared.

    Returns ``[_ReferenceToClear]``.
    """
    db = resolved.db
    table = resolved.table
    if not isinstance(clear_references, list) or not all(
        isinstance(name, str) for name in clear_references
    ):
        raise _BodyError("clear_references must be a list of table.column names")
    names = list(dict.fromkeys(clear_references))
    if not names:
        return []
    if not db.is_mutable:
        raise _BodyError("Database is immutable", 403)
    # The same references as the foreign_key_details extra: single-column foreign
    # keys from tables the actor can view
    details, can_update = await reference_clear_details(
        datasette, db, table, request.actor
    )
    can_view = {}
    available = {}
    for (other_table, other_column), detail in details.items():
        if other_table not in can_view:
            can_view[other_table] = await datasette.allowed_check(
                action="view-table",
                resource=TableResource(database=db.name, table=other_table),
                actor=request.actor,
            )
        if can_view[other_table]:
            available[detail["reference"]] = (other_table, other_column, detail)
    deleted = {
        (relation.junction, relation.near_column): name for name, relation, _ in links
    }
    pk_value = resolved.pk_values[0] if len(resolved.pk_values) == 1 else None

    unknown = [name for name in names if name not in available]
    if unknown:
        raise _BodyError(
            "Not a foreign key that references {}: {}. Use one of: {}".format(
                table,
                ", ".join(unknown),
                ", ".join(available) or "(none)",
            )
        )
    both = [name for name in names if available[name][:2] in deleted]
    if both:
        raise _BodyError(
            "Cannot both delete and clear {}: delete_m2m deletes {}".format(
                ", ".join(both),
                ", ".join(dict.fromkeys(deleted[available[name][:2]] for name in both)),
            )
        )
    # "Cannot clear reviews.movie_id: it is NOT NULL"
    blocked = []
    for name in names:
        other_table, other_column, detail = available[name]
        reason = detail["cannot_clear_reason"]
        if reason == CANNOT_CLEAR_PRIMARY_KEY:
            blocked.append(
                f"Cannot clear {name}: it is part of the primary key of "
                f"{other_table}"
            )
        elif reason == CANNOT_CLEAR_NOT_NULL:
            blocked.append(f"Cannot clear {name}: it is NOT NULL")
    if blocked:
        raise _BodyError("; ".join(blocked))
    denied = [name for name in names if not available[name][2]["can_clear"]]
    if denied:
        raise _BodyError(
            "Permission denied: need update-row on {}".format(
                ", ".join(dict.fromkeys(available[name][0] for name in denied))
            ),
            403,
        )
    references = []
    for name in names:
        other_table, other_column, _ = available[name]
        can_view[other_table].used()
        can_update[other_table].used()
        referenced_column = details[(other_table, other_column)]["column"]
        if referenced_column is None:
            value = pk_value
        else:
            try:
                value = resolved.row[referenced_column]
            except (KeyError, IndexError):
                raise _BodyError(f"Row has no {referenced_column} column")
        references.append(_ReferenceToClear(name, other_table, other_column, value))
    return references


class RowUpdateView(BaseView):
    name = "row-update"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        from datasette.views.m2m_write import (
            M2MWriteError,
            check_row_m2m_update,
            prepare_row_m2m,
            reread_row,
            row_m2m_events_and_response,
            write_row_m2m,
        )

        data = None
        ok, resolved = await _resolve_row_and_check_permission(
            self.ds, request, "update-row"
        )
        if not ok:
            if resolved.status != 403:
                return resolved
            # A request that only changes links, with m2m and no column
            # changes, needs view-table and the junction table permissions,
            # as the link API does - not update-row
            denied = resolved
            try:
                data = await request.json()
            except (json.JSONDecodeError, PayloadTooLarge):
                return denied
            if not (
                isinstance(data, dict)
                and "m2m" in data
                and not data.get("update")
                and isinstance(data.get("update", {}), dict)
            ):
                return denied
            ok, resolved = await _resolve_row_and_check_permission(
                self.ds, request, "view-table"
            )
            if not ok:
                return resolved

        if data is None:
            try:
                data = await request.json()
            except json.JSONDecodeError as e:
                return Response.error([f"Invalid JSON: {e}"])
            except PayloadTooLarge as e:
                return Response.error([str(e)], 413)

        if not isinstance(data, dict):
            return Response.error(["JSON must be a dictionary"])
        has_m2m = "m2m" in data
        # update can be left out of a request that only changes links
        if not has_m2m and (
            "update" not in data or not isinstance(data["update"], dict)
        ):
            return Response.error(["JSON must contain an update dictionary"])
        if has_m2m and not isinstance(data.get("update", {}), dict):
            return Response.error(["update must be a dictionary"])

        invalid_keys = set(data.keys()) - {"update", "return", "alter", "m2m"}
        if invalid_keys:
            return Response.error(["Invalid keys: {}".format(", ".join(invalid_keys))])

        update = data.get("update") or {}
        # With m2m, an empty or missing update changes no columns
        update_columns = bool(update) or not has_m2m
        try:
            update = decode_write_json_row(update)
        except WriteJsonValueError as e:
            return Response.error([str(e)], 400)

        # Validate column types
        from datasette.views.table import _validate_column_types

        ct_errors = await _validate_column_types(
            self.ds, resolved.db.name, resolved.table, [update]
        )
        if ct_errors:
            return Response.error(ct_errors, 400)

        alter = data.get("alter")
        if alter and not await self.ds.allowed(
            action="alter-table",
            resource=TableResource(database=resolved.db.name, table=resolved.table),
            actor=request.actor,
        ):
            return Response.error(["Permission denied for alter-table"], 403)

        plans = []
        if has_m2m:
            try:
                plans = await prepare_row_m2m(
                    self.ds, request, resolved.db, resolved.table, data["m2m"]
                )
                check_row_m2m_update(plans, update, resolved.row)
            except M2MWriteError as e:
                return Response.error(e.errors, e.status)

        if not resolved.db.is_mutable:
            return Response.error(["Database is immutable"], 403)

        def update_row(conn):
            check_structured_write_table(conn, resolved.table)
            if update_columns:
                sqlite_utils.Database(conn)[resolved.table].update(
                    resolved.pk_values, update, alter=alter
                )
            if not plans:
                return []
            # In the same transaction, so a failure here undoes the update.
            # The row is read again: it may have been deleted since it was
            # read, which the update alone would not notice if only links
            # change
            return write_row_m2m(conn, plans, reread_row(conn, resolved))

        try:
            m2m_done = await resolved.db.execute_write_fn(update_row, request=request)
        except M2MWriteError as e:
            return Response.error(e.errors, e.status)
        except Exception as e:  # noqa: BLE001
            # TODO: narrow to expected write errors so Datasette bugs surface as 500s
            return Response.error([str(e)], 400)

        result = {"ok": True}
        returned_row = None
        # Only read back and disclose the stored row if the actor is also
        # allowed to view this table - update-row alone must not be usable
        # to read data the actor cannot otherwise see.
        if data.get("return") and await self.ds.allowed(
            action="view-table",
            resource=TableResource(database=resolved.db.name, table=resolved.table),
            actor=request.actor,
        ):
            results = await resolved.db.execute(
                resolved.sql, resolved.params, truncate=True
            )
            returned_row = results.dicts()[0]
            result["rows"] = [returned_row]

        if update_columns:
            await self.ds.track_event(
                UpdateRowEvent(
                    actor=request.actor,
                    database=resolved.db.name,
                    table=resolved.table,
                    pks=resolved.row_pk_values,
                )
            )
        if has_m2m:
            result["m2m"] = await row_m2m_events_and_response(
                self.ds, request, m2m_done, resolved.row, resolved.pks
            )

        if request.args.get("_message"):
            self.ds.add_message(
                request,
                await _row_flash_message(
                    self.ds,
                    request,
                    "Updated",
                    resolved,
                    row=returned_row,
                    refresh_row=True,
                ),
                self.ds.INFO,
            )

        return Response.json(result, status=200, default=CustomJSONEncoder().default)
