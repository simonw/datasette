"""
The API endpoints that the API explorer at /-/api documents.

A Target is what is being documented: the whole instance, or one database,
table, view or stored query. ENDPOINT_BUILDERS maps each kind of target to
the functions that return its Endpoints, each with a real path and an example
request body built from the target's columns and first row.
"""

import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from datasette.resources import DatabaseResource, QueryResource, TableResource
from datasette.utils import (
    escape_sqlite,
    named_parameters,
    path_from_row_pks,
    rowid_select_expr,
    untyped_columns,
)

ROW_PLACEHOLDER = "<row-pks>"


@dataclass
class Target:
    "What the API explorer is showing the endpoints of"

    datasette: Any
    kind: str  # "instance", "database", "table", "view" or "query"
    database: str | None = None
    name: str | None = None
    # Tables and views
    columns: list[str] = field(default_factory=list)
    pks: list[str] = field(default_factory=list)
    rowid_col: str | None = None
    # Tables: the first row, and the last part of the URL of its page
    row: dict | None = None
    row_path: str | None = None
    # Stored queries
    query: Any = None

    @property
    def db(self):
        return self.datasette.databases[self.database]

    @property
    def is_mutable(self):
        return self.db.is_mutable

    @property
    def label(self):
        if self.kind == "instance":
            return None
        if self.kind == "database":
            return self.database
        return f"{self.database} / {self.name}"

    @property
    def url(self):
        "The page for this database, table, view or query"
        urls = self.datasette.urls
        if self.kind == "instance":
            return urls.instance()
        if self.kind == "database":
            return urls.database(self.database)
        if self.kind == "query":
            return urls.query(self.database, self.name)
        return urls.table(self.database, self.name)

    @property
    def params(self):
        "The /-/api query string arguments that select this target"
        if self.kind == "instance":
            return {}
        if self.kind == "database":
            return {"database": self.database}
        key = "query" if self.kind == "query" else "table"
        return {"database": self.database, key: self.name}

    @property
    def value_columns(self):
        "Columns that are not part of the primary key"
        return [column for column in self.columns if column not in self.pks]

    def as_dict(self):
        return {
            "kind": self.kind,
            "database": self.database,
            "name": self.name,
            "label": self.label,
            "url": self.url,
        }


@dataclass
class Endpoint:
    group: str
    method: str
    path: str
    title: str
    description: str
    # Names of the actions the actor needs permission for
    actions: tuple[str, ...] = ()
    # Page and anchor in the documentation, such as json_api.html#rowupdateview
    docs: str | None = None
    # Example request body
    json: dict | None = None
    # Filled in for the actor looking at the page
    allowed: bool = True
    # Actions checked on another table, such as the destination of an extract
    action_tables: dict[str, str] = field(default_factory=dict)

    def as_dict(self):
        data = {
            "group": self.group,
            "method": self.method,
            "path": self.path,
            "title": self.title,
            "description": self.description,
            "actions": list(self.actions),
            "allowed": self.allowed,
            "docs": self.docs,
        }
        if self.action_tables:
            data["action_tables"] = self.action_tables
        if self.json is not None:
            data["json"] = self.json
        return data


async def table_target(datasette, database, table, is_view=False):
    db = datasette.databases[database]
    target = Target(
        datasette,
        "view" if is_view else "table",
        database=database,
        name=table,
        columns=list(await db.table_columns(table)),
    )
    if is_view:
        return target
    target.pks = list(await db.primary_keys(table))
    rowid_col = None if target.pks else await db.rowid_column(table)
    target.rowid_col = rowid_col
    use_rowid = not target.pks and rowid_col is not None
    if target.pks or use_rowid:
        order_by = ", ".join(escape_sqlite(pk) for pk in target.pks) or escape_sqlite(
            rowid_col
        )
        select_prefix = f"{rowid_select_expr(rowid_col)}, " if use_rowid else ""
        result = await db.execute(
            f"select {select_prefix}* from {escape_sqlite(table)} order by {order_by} limit 1"
        )
        row = result.first()
        if row is not None and not any(row[pk] is None for pk in target.pks):
            target.row = {key: row[key] for key in row.keys()}  # noqa: SIM118
            target.row_path = path_from_row_pks(
                row,
                target.pks,
                use_rowid,
                typed_columns=untyped_columns(await db.table_column_details(table)),
                rowid_column=rowid_col or "rowid",
            )
    return target


def instance_endpoints(target):
    path = target.datasette.urls.path
    read = "About this instance"
    return [
        Endpoint(
            read,
            "GET",
            path("/-/databases.json"),
            "Databases",
            "The databases that are attached to this instance.",
            ("view-instance",),
            "introspection.html#jsondataview-databases",
        ),
        Endpoint(
            read,
            "GET",
            path("/-/actor.json"),
            "Actor",
            "Who the request was made by. Use it to check an API token.",
            (),
            "introspection.html#jsondataview-actor",
        ),
        Endpoint(
            read,
            "GET",
            path("/-/versions.json"),
            "Versions",
            "Versions of Datasette, Python and SQLite.",
            ("view-instance",),
            "introspection.html#jsondataview-versions",
        ),
        Endpoint(
            read,
            "GET",
            path("/-/plugins.json"),
            "Plugins",
            "The plugins that are installed.",
            ("view-instance",),
            "introspection.html#jsondataview-plugins",
        ),
        Endpoint(
            read,
            "GET",
            path("/-/settings.json"),
            "Settings",
            "The settings this instance is running with.",
            ("view-instance",),
            "introspection.html#jsondataview-settings",
        ),
        Endpoint(
            read,
            "GET",
            path("/-/config.json"),
            "Configuration",
            "The configuration of this instance, with secrets left out.",
            ("permissions-debug",),
            "introspection.html#jsondataview-config",
        ),
        Endpoint(
            read,
            "GET",
            path("/-/schema.json"),
            "Schema",
            "The SQL schema of every database.",
            ("view-instance",),
            "pages.html#instanceschemaview",
        ),
        Endpoint(
            read,
            "GET",
            path("/-/jump.json") + "?q=",
            "Search",
            "Find databases, tables, views and queries by name, with ?q=.",
            ("view-instance",),
            "introspection.html#jumpview",
        ),
    ]


def database_endpoints(target):
    urls = target.datasette.urls
    name = target.database
    base = urls.database(name)
    endpoints = [
        Endpoint(
            "Reading",
            "GET",
            urls.database(name, format="json"),
            "Database",
            "The tables, views and stored queries in this database.",
            ("view-database",),
            "pages.html#databaseview",
        ),
        Endpoint(
            "Reading",
            "GET",
            "{}/-/query.json?{}".format(
                base, urllib.parse.urlencode({"sql": "select sqlite_version()"})
            ),
            "SQL query",
            "Run a read-only SQL query.",
            ("execute-sql",),
            "json_api.html#json-api-custom-sql",
        ),
        Endpoint(
            "Reading",
            "GET",
            f"{base}/-/schema.json",
            "Schema",
            "The SQL schema of this database.",
            ("view-database",),
            "pages.html#databaseschemaview",
        ),
    ]
    # The write APIs can never work for an immutable database
    if not target.is_mutable:
        return endpoints
    endpoints.extend(
        [
            Endpoint(
                "Writing",
                "POST",
                f"{base}/-/create",
                "Create table",
                "Create a table from a list of columns, or from example rows.",
                ("create-table",),
                "json_api.html#tablecreateview",
                {
                    "table": "new_table",
                    "columns": [
                        {"name": "id", "type": "integer"},
                        {"name": "name", "type": "text"},
                    ],
                    "pk": "id",
                },
            ),
            Endpoint(
                "Writing",
                "POST",
                f"{base}/-/execute-write",
                "Write SQL",
                "Run SQL that changes the database.",
                ("execute-write-sql",),
                "json_api.html#executewriteview",
                {
                    "sql": "create table if not exists new_table (id integer primary key, name text)",
                    "params": {},
                },
            ),
            Endpoint(
                "Writing",
                "GET",
                f"{base}/-/foreign-key-targets",
                "Foreign key targets",
                "The tables that a foreign key column in a new table could point to.",
                ("create-table",),
                "json_api.html#databaseforeignkeytargetsview",
            ),
        ]
    )
    return endpoints


def _rows_endpoints(target):
    urls = target.datasette.urls
    rows = urls.table(target.database, target.name, format="json")
    return [
        Endpoint(
            "Reading rows",
            "GET",
            rows,
            "Rows",
            "The first page of rows.",
            ("view-table",),
            "json_api.html#json-api-table-arguments",
        ),
        Endpoint(
            "Reading rows",
            "GET",
            f"{rows}?_size=5&_shape=array",
            "Rows as an array",
            "Five rows, as a plain array.",
            ("view-table",),
            "json_api.html#json-api-shapes",
        ),
        Endpoint(
            "Reading rows",
            "GET",
            f"{rows}?_size=0&_extra=count&_extra=columns",
            "Extras",
            "_extra asks for more about the table, here its row count and columns.",
            ("view-table",),
            "json_api.html#json-api-extras-table",
        ),
    ]


def table_endpoints(target):
    urls = target.datasette.urls
    database, table = target.database, target.name
    base = urls.table(database, table)
    pks = target.pks
    example_column = (target.value_columns or target.columns or ["column"])[0]
    lookup_table = "new_lookup"
    has_row_id = bool(pks or target.rowid_col)
    pk_columns = pks or ([target.rowid_col] if target.rowid_col else [])
    if target.row_path is not None:
        row_base = urls.row(database, table, target.row_path)
        row_values = {
            column: value
            for column, value in target.row.items()
            if column not in pk_columns and not isinstance(value, bytes)
        }
    else:
        row_base = f"{base}/{ROW_PLACEHOLDER}"
        row_values = dict.fromkeys(target.value_columns)
    # Deleting is never pointed at a real row
    delete_base = f"{base}/{ROW_PLACEHOLDER}"

    endpoints = _rows_endpoints(target)
    if has_row_id:
        endpoints.append(
            Endpoint(
                "Reading rows",
                "GET",
                f"{row_base}.json",
                "One row",
                "A single row, by primary key.",
                ("view-table",),
                "json_api.html#json-api-row",
            )
        )
    endpoints.extend(
        [
            Endpoint(
                "Reading rows",
                "POST",
                f"{base}/-/count",
                "Count",
                "An exact count of the rows. Filters in the query string are applied.",
                ("view-table",),
                "json_api.html#tablecountview",
                {},
            ),
            Endpoint(
                "Reading rows",
                "GET",
                "{}/-/column-values?{}".format(
                    base, urllib.parse.urlencode({"column": example_column})
                ),
                "Column values",
                "The distinct values of one column, with how many rows have each.",
                ("view-table",),
                "json_api.html#tablecolumnvaluesview",
            ),
        ]
    )
    if has_row_id:
        endpoints.append(
            Endpoint(
                "Reading rows",
                "GET",
                f"{base}/-/autocomplete?q=",
                "Autocomplete",
                "Rows whose primary key or label matches ?q=.",
                ("view-table",),
                "json_api.html#tableautocompleteview",
            )
        )
    endpoints.append(
        Endpoint(
            "Reading rows",
            "GET",
            f"{base}/-/schema.json",
            "Schema",
            "The SQL that creates this table.",
            ("view-table",),
            "pages.html#tableschemaview",
        )
    )
    if target.is_mutable:
        endpoints.append(
            Endpoint(
                "Writing rows",
                "POST",
                f"{base}/-/insert",
                "Insert",
                "Insert one or more rows.",
                ("insert-row",),
                "json_api.html#tableinsertview",
                {"rows": [dict.fromkeys(target.value_columns)]},
            )
        )
        if has_row_id:
            endpoints.extend(
                [
                    Endpoint(
                        "Writing rows",
                        "POST",
                        f"{base}/-/upsert",
                        "Upsert",
                        "Insert rows, or update those with the same primary key.",
                        ("insert-row", "update-row"),
                        "json_api.html#tableupsertview",
                        {
                            "rows": [
                                {
                                    column: "<{}{}>".format(
                                        column,
                                        (
                                            " (primary key)"
                                            if column in pk_columns
                                            else ""
                                        ),
                                    )
                                    for column in (
                                        ([target.rowid_col] if not pks else [])
                                        + target.columns
                                    )
                                }
                            ]
                        },
                    ),
                    Endpoint(
                        "Writing rows",
                        "POST",
                        f"{row_base}/-/update",
                        "Update",
                        "Update values of a row.",
                        ("update-row",),
                        "json_api.html#rowupdateview",
                        {"update": row_values},
                    ),
                    Endpoint(
                        "Writing rows",
                        "POST",
                        f"{delete_base}/-/delete",
                        "Delete",
                        f"Delete a row. Replace {ROW_PLACEHOLDER} with its primary key.",
                        ("delete-row",),
                        "json_api.html#rowdeleteview",
                        {},
                    ),
                ]
            )
    change = "Changing the table"
    if target.is_mutable:
        endpoints.extend(
            [
                Endpoint(
                    change,
                    "POST",
                    f"{base}/-/alter",
                    "Alter",
                    "Add, rename, retype and drop columns.",
                    ("alter-table",),
                    "json_api.html#tablealterview",
                    {
                        "operations": [
                            {
                                "op": "add_column",
                                "args": {"name": "new_column", "type": "text"},
                            }
                        ]
                    },
                ),
                Endpoint(
                    change,
                    "GET",
                    f"{base}/-/foreign-key-suggestions",
                    "Foreign key suggestions",
                    "Columns of this table that could be foreign keys to other tables.",
                    ("alter-table",),
                    "json_api.html#tableforeignkeysuggestionsview",
                ),
                Endpoint(
                    change,
                    "GET",
                    f"{base}/-/extract-columns",
                    "Extraction targets",
                    "Existing tables that can receive extracted columns.",
                    ("view-table", "alter-table"),
                    "json_api.html#tableextractview",
                ),
                Endpoint(
                    change,
                    "POST",
                    f"{base}/-/extract-columns",
                    "Extract columns",
                    "Preview moving columns into a new table and leaving a foreign key. "
                    "Set confirm to true to apply the change. For an existing destination, "
                    "view-table replaces create-table. In both cases insert-row is "
                    "checked on the destination.",
                    ("view-table", "alter-table", "create-table", "insert-row"),
                    "json_api.html#tableextractview",
                    {
                        "columns": [example_column],
                        "table": lookup_table,
                        "expected_table_exists": False,
                        "confirm": False,
                    },
                    action_tables={"insert-row": lookup_table},
                ),
            ]
        )
    # These two are stored by Datasette, not in the database file
    endpoints.extend(
        [
            Endpoint(
                change,
                "POST",
                f"{base}/-/set-column-type",
                "Set column type",
                "Say what a column holds, such as a URL or an email address.",
                ("set-column-type",),
                "json_api.html#tablesetcolumntypeview",
                {"column": example_column, "column_type": {"type": "url"}},
            ),
            Endpoint(
                change,
                "POST",
                f"{base}/-/set-label-column",
                "Set label column",
                "Choose the column that names each row where other tables link to it.",
                ("set-label-column",),
                "json_api.html#tablesetlabelcolumnview",
                {"label_column": example_column},
            ),
        ]
    )
    if target.is_mutable:
        endpoints.append(
            Endpoint(
                change,
                "POST",
                f"{base}/-/drop",
                "Drop",
                "Delete the table. Nothing is deleted until confirm is true.",
                ("drop-table",),
                "json_api.html#tabledropview",
                {"confirm": False},
            )
        )
    return endpoints


def view_endpoints(target):
    base = target.datasette.urls.table(target.database, target.name)
    endpoints = _rows_endpoints(target)
    if target.columns:
        endpoints.append(
            Endpoint(
                "Reading rows",
                "GET",
                "{}/-/column-values?{}".format(
                    base, urllib.parse.urlencode({"column": target.columns[0]})
                ),
                "Column values",
                "The distinct values of one column, with how many rows have each.",
                ("view-table",),
                "json_api.html#tablecolumnvaluesview",
            )
        )
    return endpoints


def query_endpoints(target):
    query = target.query
    urls = target.datasette.urls
    # Parameters that were listed for the query, or the ones in its SQL. Magic
    # parameters such as :_actor_id are filled in by Datasette
    parameters = [
        name
        for name in (list(query.parameters) or named_parameters(query.sql))
        if not name.startswith("_")
    ]
    if query.is_write:
        return [
            Endpoint(
                "Running the query",
                "POST",
                urls.query(target.database, target.name),
                "Run",
                "Run this query, with its parameters as JSON.",
                ("view-query",),
                "sql_queries.html#queries-json-api",
                {**dict.fromkeys(parameters, ""), "_json": 1},
            )
        ]
    path = urls.query(target.database, target.name, format="json")
    if parameters:
        path += "?" + urllib.parse.urlencode(dict.fromkeys(parameters, ""))
    return [
        Endpoint(
            "Running the query",
            "GET",
            path,
            "Run",
            (
                "The rows this query returns. Its parameters go in the query string."
                if parameters
                else "The rows this query returns."
            ),
            ("view-query",),
            "json_api.html#json-api-custom-sql",
        )
    ]


# Plugins and tests can add functions to these lists. Each takes a Target and
# returns a list of Endpoints
ENDPOINT_BUILDERS = {
    "instance": [instance_endpoints],
    "database": [database_endpoints],
    "table": [table_endpoints],
    "view": [view_endpoints],
    "query": [query_endpoints],
}


async def allowed_actions(datasette, actor, action_names, database, table, query):
    """
    {action: allowed} for the actor, against the database, table or query that
    is named. Nothing is looked up, so this says nothing about what exists.
    """
    allowed = {}
    for name in action_names:
        action = datasette.actions.get(name)
        if action is None:
            allowed[name] = False
            continue
        resource_class = action.resource_class
        resource = None
        if resource_class is DatabaseResource and database:
            resource = DatabaseResource(database=database)
        elif resource_class is QueryResource and database and query:
            resource = QueryResource(database=database, query=query)
        elif resource_class is TableResource and database and table:
            resource = TableResource(database=database, table=table)
        if resource_class is not None and resource is None:
            # The action needs something that was not named
            allowed[name] = False
            continue
        allowed[name] = bool(
            await datasette.allowed_check(action=name, resource=resource, actor=actor)
        )
    return allowed


def _resource_for(datasette, target, action_name):
    action = datasette.actions.get(action_name)
    resource_class = action.resource_class if action else None
    if resource_class is None or target.database is None:
        return None
    if resource_class is DatabaseResource or target.name is None:
        return DatabaseResource(database=target.database)
    if resource_class is QueryResource:
        return QueryResource(database=target.database, query=target.name)
    return TableResource(database=target.database, table=target.name)


async def endpoints_for(datasette, target, actor):
    "Every endpoint for the target, with allowed set for the actor"
    endpoints = []
    for builder in ENDPOINT_BUILDERS[target.kind]:
        endpoints.extend(builder(target))
    allowed_cache = {}
    for endpoint in endpoints:
        endpoint.allowed = True
        for action in endpoint.actions:
            table = endpoint.action_tables.get(action)
            key = (action, table)
            if key not in allowed_cache:
                resource = (
                    TableResource(database=target.database, table=table)
                    if table
                    else _resource_for(datasette, target, action)
                )
                allowed_cache[key] = await datasette.allowed_check(
                    action=action, resource=resource, actor=actor
                )
            if not allowed_cache[key]:
                endpoint.allowed = False
                break
    return endpoints


def grouped(endpoints):
    "A list of groups with title and endpoints, in the order they first appear"
    groups = {}
    for endpoint in endpoints:
        groups.setdefault(endpoint.group, []).append(endpoint)
    return [
        {"title": title, "endpoints": group_endpoints}
        for title, group_endpoints in groups.items()
    ]
