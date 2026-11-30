"""
Creating and removing many-to-many relationships: creating and dropping
junction tables.

A new relationship between ``movies`` and ``tags`` is a junction table named
``movies_tags`` by default (the two table names in alphabetical order, as
sqlite-utils ``.m2m()`` names them), with a compound primary key made of a
foreign key to each table and an index on the second column::

    CREATE TABLE [movies_tags] (
       [movies_id] INTEGER NOT NULL REFERENCES [movies]([id]),
       [tags_id] INTEGER NOT NULL REFERENCES [tags]([id]),
       PRIMARY KEY ([movies_id], [tags_id])
    );
    CREATE INDEX [idx_movies_tags_tags_id] ON [movies_tags] ([tags_id]);

The functions that change the schema take a write connection, so callers
can run them inside ``execute_write_fn()`` with anything else that belongs
in the same transaction.
"""

import re
from dataclasses import dataclass, field

from datasette.utils import escape_sqlite, table_column_details
from datasette.utils.sqlite import normalize_declared_type, sqlite_table_type

# Same rule as the create table API
TABLE_NAME_RE = re.compile(r"^(?!sqlite_)[^\n]+$")
DEFAULT_LABEL_COLUMN = "name"
# Most relationships the create table API will create in one request
MAX_M2M_PER_CREATE_TABLE = 20


class M2MSchemaError(Exception):
    "An error to report to the client, with an HTTP status code"

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class M2MCreateRequest:
    "One relationship to create, as described by the client"

    # The other table, existing or new
    other_table: str
    # True to create other_table, with an id and a label column
    create_other_table: bool = False
    # The name of that label column: the new table's one text column, used
    # as the label for its rows. Only set with create_other_table
    label_column: str | None = None
    # The junction table name, or None for the default
    name: str | None = None


@dataclass
class M2MCreated:
    "What _create_m2m_in_conn() created"

    junction: str
    table: str
    other_table: str
    near_column: str
    far_column: str
    self_referential: bool
    # [(table_name, schema)] for every table created, other table first
    created_tables: list = field(default_factory=list)


def parse_m2m_create_body(data):
    """
    Parse ``{"other_table": "tags", "name": "movies_tags"}`` or
    ``{"new_table": {"table": "tags", "label_column": "name"}}`` into an
    ``M2MCreateRequest``, raising ``M2MSchemaError`` if it is not valid.
    """
    if not isinstance(data, dict):
        raise M2MSchemaError("JSON must be an object")
    invalid = sorted(set(data) - {"other_table", "new_table", "name"})
    if invalid:
        raise M2MSchemaError("Invalid keys: {}".format(", ".join(invalid)))
    has_other = data.get("other_table") is not None
    has_new = data.get("new_table") is not None
    if has_other == has_new:
        raise M2MSchemaError("Provide exactly one of other_table or new_table")
    name = data.get("name")
    if name is not None and (
        not isinstance(name, str) or not TABLE_NAME_RE.match(name)
    ):
        raise M2MSchemaError("name must be a valid table name")
    if has_other:
        other_table = data["other_table"]
        if not isinstance(other_table, str) or not other_table:
            raise M2MSchemaError("other_table must be a table name")
        return M2MCreateRequest(other_table=other_table, name=name)
    new_table = data["new_table"]
    if not isinstance(new_table, dict):
        raise M2MSchemaError(
            'new_table must be an object like {"table": "tags", "label_column": "name"}'
        )
    invalid = sorted(set(new_table) - {"table", "label_column"})
    if invalid:
        raise M2MSchemaError("Invalid keys in new_table: {}".format(", ".join(invalid)))
    table = new_table.get("table")
    if not isinstance(table, str) or not TABLE_NAME_RE.match(table):
        raise M2MSchemaError("new_table.table must be a valid table name")
    label_column = new_table.get("label_column", DEFAULT_LABEL_COLUMN)
    if not isinstance(label_column, str) or not label_column.strip():
        raise M2MSchemaError("new_table.label_column must be a column name")
    if "\n" in label_column:
        raise M2MSchemaError("new_table.label_column must be a column name")
    if label_column.lower() == "id":
        raise M2MSchemaError(
            "new_table.label_column cannot be id, which is the new table's "
            "primary key"
        )
    return M2MCreateRequest(
        other_table=table,
        create_other_table=True,
        label_column=label_column,
        name=name,
    )


def _names_in_use(conn):
    "Lower-cased names of every table, view, index and trigger"
    return {
        row[0].lower()
        for row in conn.execute("select name from sqlite_master").fetchall()
        if row[0]
    }


def _schema_object(conn, name):
    "``(type, name)`` of the schema object called ``name``, ignoring case"
    row = conn.execute(
        "select type, name from sqlite_master where lower(name) = lower(?)",
        [name],
    ).fetchone()
    return tuple(row) if row else None


def suggest_junction_name(table, other_table, names_in_use):
    """
    The two table names joined by ``_`` in alphabetical order, as
    sqlite-utils ``.m2m()`` names junction tables, with ``_2``, ``_3`` and
    so on added if that name is taken. ``names_in_use`` is a set of
    lower-cased names.
    """
    base = "_".join(sorted([table, other_table]))
    return _free_name(base, names_in_use)


def _free_name(base, names_in_use):
    name = base
    suffix = 2
    while name.lower() in names_in_use:
        name = f"{base}_{suffix}"
        suffix += 1
    return name


def junction_column_names(table, other_table):
    """
    ``(near_column, far_column)`` for a new junction table: ``<table>_id``
    for each table, as sqlite-utils names them. A table linked to itself
    gets ``<table>_id`` and ``related_<table>_id``.
    """
    near = f"{table}_id"
    if table.lower() == other_table.lower():
        return near, f"related_{table}_id"
    return near, f"{other_table}_id"


def single_primary_key(conn, table):
    """
    ``(column, declared_type)`` of the single-column primary key of
    ``table``, raising ``M2MSchemaError`` if it is a view, has no primary
    key (a ``rowid`` table) or has a compound primary key.
    """
    obj = _schema_object(conn, table)
    if obj is None or obj[0] not in ("table", "view"):
        raise M2MSchemaError(f"Table not found: {table}", 404)
    if obj[0] == "view":
        raise M2MSchemaError(
            f"Cannot create a many-to-many relationship with {table}: it is a view"
        )
    if sqlite_table_type(conn, obj[1]) != "table":
        raise M2MSchemaError(
            f"Cannot create a many-to-many relationship with {table}: it is not "
            "an ordinary table"
        )
    # table_column_details() uses the PRAGMA statement, not the
    # pragma_table_info() table-valued function, which a table or view of
    # that name would shadow
    pks = sorted(
        (column for column in table_column_details(conn, table) if column.pk_position),
        key=lambda column: column.pk_position,
    )
    if not pks:
        raise M2MSchemaError(
            f"Cannot create a many-to-many relationship with {table}: it has no "
            "primary key. Junction tables need a table with a single-column "
            "primary key"
        )
    if len(pks) > 1:
        raise M2MSchemaError(
            "Cannot create a many-to-many relationship with {}: it has a compound "
            "primary key ({}). Junction tables need a table with a single-column "
            "primary key".format(table, ", ".join(column.name for column in pks))
        )
    # The same spelling on every version of SQLite, so the junction table's
    # schema says INTEGER for an "integer" primary key everywhere
    pk = pks[0]
    return pk.name, normalize_declared_type((pk.type or "").strip())


# A type name that can be put into a CREATE TABLE as it is: words, with an
# optional size such as (255) or (10, 2)
_SAFE_TYPE_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9_ ]*(\(\s*[+-]?\d+\s*(,\s*[+-]?\d+\s*)?\))?$"
)


def _column_sql(column, declared_type, table, table_column):
    parts = [escape_sqlite(column)]
    # The declared type of a column comes from the schema, and a quoted
    # type name such as "int, evil text" could say anything: anything that
    # is not a plain type name is left out, so the column has no type
    if declared_type and _SAFE_TYPE_RE.match(declared_type.strip()):
        parts.append(declared_type.strip())
    parts.append("NOT NULL")
    parts.append(f"REFERENCES {escape_sqlite(table)}({escape_sqlite(table_column)})")
    return " ".join(parts)


def _name_taken_error(what, name, existing, visible_names):
    """
    The error for a name that is taken. It only says what has the name if
    the actor can see it: see ``visible_schema_names()``.
    """
    kind, existing_name = existing
    if visible_names is not None and existing_name.lower() not in visible_names:
        return M2MSchemaError(
            f"Cannot create {what} {name}: that name is not available"
        )
    return M2MSchemaError(
        f"Cannot create {what} {name}: a {kind} named {existing_name} already exists"
    )


def create_m2m_in_conn(conn, table, create, visible_names=None):
    """
    Create the junction table (and the other table, if asked) for a new
    relationship between ``table`` and ``create.other_table``, using the
    write connection ``conn``. Raises ``M2MSchemaError`` before changing
    anything if the request cannot be met. Returns ``M2MCreated``.

    ``visible_names`` is the set of lower-cased names in the schema that the
    actor can see, or ``None`` for all of them: a name that is taken by
    something else is "not available", without saying what has it. Names
    this creates are added to it.
    """
    table_pk, table_pk_type = single_primary_key(conn, table)
    names_in_use = _names_in_use(conn)
    other_table = create.other_table
    created_tables = []
    if create.create_other_table:
        existing = _schema_object(conn, other_table)
        if existing is not None:
            error = _name_taken_error("table", other_table, existing, visible_names)
            if "already exists" in error.message:
                error.message += ". Use other_table to link to an existing table"
            raise error
        if visible_names is not None:
            # This request creates it, so a clash with it can be named
            visible_names.add(other_table.lower())
    else:
        obj = _schema_object(conn, other_table)
        if obj is not None:
            # Use the table's own spelling
            other_table = obj[1]
    if create.name is not None:
        junction = create.name
        existing = _schema_object(conn, junction)
        if existing is not None or (
            create.create_other_table and junction.lower() == other_table.lower()
        ):
            raise _name_taken_error(
                "junction table",
                junction,
                existing or ("table", other_table),
                visible_names,
            )
    else:
        # Only the names the actor can see are skipped: choosing
        # posts_tags_2 because of a posts_tags they cannot see would tell
        # them it exists. A clash with a name they cannot see is the same
        # "not available" error as for a name they gave, so the client asks
        # for another name.
        reserved = set(names_in_use if visible_names is None else visible_names)
        if create.create_other_table:
            reserved.add(other_table.lower())
        junction = suggest_junction_name(table, other_table, reserved)
        existing = _schema_object(conn, junction)
        if existing is not None:
            raise _name_taken_error("junction table", junction, existing, visible_names)
    if create.create_other_table:
        label_column = create.label_column or DEFAULT_LABEL_COLUMN
        other_schema = f"CREATE TABLE {escape_sqlite(other_table)} (\n   [id] INTEGER PRIMARY KEY,\n   {escape_sqlite(label_column)} TEXT\n)"
        conn.execute(other_schema)
        created_tables.append((other_table, other_schema))
        other_pk, other_pk_type = "id", "INTEGER"
    else:
        other_pk, other_pk_type = single_primary_key(conn, other_table)
    near, far = junction_column_names(table, other_table)
    junction_schema = (
        f"CREATE TABLE {escape_sqlite(junction)} (\n   {_column_sql(near, table_pk_type, table, table_pk)},\n   {_column_sql(far, other_pk_type, other_table, other_pk)},\n"
        f"   PRIMARY KEY ({escape_sqlite(near)}, {escape_sqlite(far)})\n)"
    )
    conn.execute(junction_schema)
    names_in_use.add(junction.lower())
    # The primary key covers lookups on the first column; this index is for
    # the reverse lookup, from the other table
    index_name = _free_name(f"idx_{junction}_{far}", names_in_use)
    conn.execute(
        f"CREATE INDEX {escape_sqlite(index_name)} ON {escape_sqlite(junction)} ({escape_sqlite(far)})"
    )
    created_tables.append((junction, junction_schema))
    if visible_names is not None:
        visible_names.update(
            name.lower() for name in (junction, index_name, other_table)
        )
    return M2MCreated(
        junction=junction,
        table=table,
        other_table=other_table,
        near_column=near,
        far_column=far,
        self_referential=table.lower() == other_table.lower(),
        created_tables=created_tables,
    )
