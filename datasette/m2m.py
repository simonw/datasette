"""
Many-to-many relationships between tables, used by the ``?_m2m.`` filters
and the ``?_facet_m2m=`` facet.

A table T has a many-to-many relationship with another table O through a
junction table J when J has a foreign key to T and a foreign key to O. The
relationship is named after the junction table, because two different
junction tables can connect the same pair of tables (for example
``movie_actors`` and ``movie_directors``).

The foreign key in J that points at O is the "far" column. It can be left out
when J has exactly one foreign key that does not point at T. When it is
given, the "near" column is the one remaining foreign key in J that points
at T, which also covers junction tables that connect a table to itself.
"""

import asyncio
import itertools
import json
import logging
import math
import re
import sqlite3
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import sqlite_utils

from datasette.database import QueryInterrupted
from datasette.permissions import PermissionDecision
from datasette.resources import TableResource
from datasette.utils import (
    encode_key_value,
    escape_sqlite,
    path_from_row_pks,
    refresh_schema,
    tilde_decode,
    tilde_encode,
    untyped_columns,
)
from datasette.utils import sqlite as _sqlite
from datasette.utils.asgi import BadRequest
from datasette.utils.sqlite import normalize_declared_type

M2M_PREFIX = "_m2m."
M2M_LOOKUPS = ("exact", "not", "in", "notin")

# A strict test for values that SQLite would compare as numbers, used for
# junction columns declared without a type, which have no affinity
_NUMERIC_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def delete_rows_returning_pks(conn, table, where, params):
    """
    Delete the rows of ``table`` that match ``where``, using ``conn``, which
    must already be in a transaction, and return the primary key values of
    each deleted row as a list, in primary key order: ``[id]`` for an
    integer primary key, both values for a compound key, ``[rowid]`` for a
    table without a primary key.

    The keys are read by a select just before the delete, inside the same
    transaction, rather than with ``DELETE ... RETURNING``, which needs
    SQLite 3.35. They are ordered by primary key, so the events that report
    them come out in a stable order.
    """
    pks = sqlite_utils.Database(conn)[table].pks
    table_sql = escape_sqlite(table)
    pk_sql = ", ".join(escape_sqlite(pk) for pk in pks)
    deleted = [
        list(row)
        for row in conn.execute(
            f"select {pk_sql} from {table_sql} where {where} order by {pk_sql}",
            params,
        )
    ]
    if deleted:
        conn.execute(f"delete from {table_sql} where {where}", params)
    return deleted


@dataclass
class M2MRelation:
    # The table being filtered or faceted
    table: str
    # Column in ``table`` referenced by the junction table
    table_column: str
    junction: str
    # Column in the junction table that references ``table``
    near_column: str
    # Column in the junction table that references ``other_table``
    far_column: str
    other_table: str
    other_column: str
    # True if far_column was declared without a type (no affinity)
    far_column_untyped: bool
    # True if far_column was needed to identify the relationship
    far_column_explicit: bool

    @property
    def name(self):
        "The relationship's name, as used in query string keys"
        return m2m_relation_name(
            self.junction, self.far_column if self.far_column_explicit else None
        )

    def subquery(self, far_sql):
        """
        SQL for the values of ``table_column`` whose rows are related to
        values of ``far_column`` that match ``far_sql``, for example
        ``= :m2m_0``. Nulls are excluded so ``not in`` stays correct.
        """
        return (
            "select {near} from {junction} where {near} is not null and {far} {far_sql}"
        ).format(
            near=escape_sqlite(self.near_column),
            junction=escape_sqlite(self.junction),
            far=escape_sqlite(self.far_column),
            far_sql=far_sql,
        )

    def value_placeholders(self, param, value):
        """
        Placeholders for comparing ``far_column`` to one string value from the
        query string. Typed columns convert the string themselves; for an
        untyped column a numeric-looking value is also compared as a number.
        """
        if self.far_column_untyped and _NUMERIC_RE.match(value.strip()):
            return [f":{param}", f"cast(:{param} as numeric)"]
        return [f":{param}"]


def parse_m2m_key(key):
    """
    Parse a query string key such as ``_m2m.junction``,
    ``_m2m.junction.column`` or ``_m2m.junction__not`` into
    ``(junction, far_column_or_None, lookup)``. Returns None if the key is
    not an ``_m2m.`` key.
    """
    if not key.startswith(M2M_PREFIX):
        return None
    rest = key[len(M2M_PREFIX) :]
    lookup = "exact"
    if "__" in rest:
        name, possible_lookup = rest.rsplit("__", 1)
        if possible_lookup in M2M_LOOKUPS:
            rest, lookup = name, possible_lookup
    junction, far_column = parse_m2m_name(rest)
    return junction, far_column, lookup


def m2m_filter_key(name, lookup="exact"):
    """
    The query string key for filtering by the relationship ``name`` (its
    tilde-encoded ``junction`` or ``junction.column``) with ``lookup``:
    ``_m2m.NAME`` or ``_m2m.NAME__lookup``. Every ``?_m2m.`` URL that
    Datasette builds uses this. Tilde-encoding leaves underscores alone, so
    a name ending in a lookup suffix, such as a junction table called
    ``tags__in``, gets an explicit ``__exact`` that ``parse_m2m_key()``
    strips again.
    """
    key = f"{M2M_PREFIX}{name}"
    if lookup != "exact":
        return f"{key}__{lookup}"
    if parse_m2m_key(key)[2] != "exact" or name.rsplit("__", 1)[-1] == "exact":
        key += "__exact"
    return key


def m2m_relation_name(junction, far_column):
    """
    The name of the relationship through ``junction``, with ``far_column``
    if it is needed to identify it: the reverse of ``parse_m2m_name()``.
    ``resolve_m2m_relation()`` with the same arguments gives a relationship
    with this name.
    """
    name = tilde_encode(junction)
    if far_column is not None:
        name += "." + tilde_encode(far_column)
    return name


def parse_m2m_name(name):
    """
    Parse a relationship name, ``junction`` or ``junction.column``, with each
    part tilde-encoded, into ``(junction, far_column_or_None)``.
    """
    bits = name.split(".")
    if len(bits) > 2 or not all(bits):
        raise BadRequest(
            f"Invalid _m2m relationship {name!r}: use <table> or <table>.<column>, "
            "with any full stops in names tilde-encoded as ~2E"
        )
    junction = tilde_decode(bits[0])
    far_column = tilde_decode(bits[1]) if len(bits) == 2 else None
    return junction, far_column


THROUGH_REPLACEMENT = "?_through= has been replaced by ?_m2m.<table>.<column>=<value>"


def _through_error(raw, reason):
    return BadRequest(f"Invalid ?_through={raw}: {reason}. {THROUGH_REPLACEMENT}")


def m2m_key_for_through(raw):
    """
    The ``(key, value)`` ``?_m2m.`` pair for one value of the removed
    ``?_through={"table": ..., "column": ..., "value": ...}`` argument.

    Purely syntactic: it never looks at the schema or permissions, so the
    ``?_m2m.`` filter it redirects to makes the usual checks. Raises
    ``BadRequest`` for a value that cannot be translated.
    """
    try:
        through = json.loads(raw)
    except ValueError:
        raise _through_error(raw, "it is not valid JSON")
    if not isinstance(through, dict):
        raise _through_error(raw, "it is not a JSON object")
    if not {"table", "column", "value"} <= set(through):
        raise _through_error(raw, "it needs table, column and value keys")
    for name in ("table", "column"):
        if not isinstance(through[name], str) or not through[name]:
            raise _through_error(raw, f"{name} must be a string")
    value = through["value"]
    # Numbers are written as they would be in a URL. ?_through= compared
    # null and booleans as SQL values, which ?_m2m. cannot express.
    if (
        isinstance(value, bool)
        or not isinstance(value, (str, int, float))
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        raise _through_error(raw, "value must be a string or a number")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    table, column = through["table"], through["column"]
    key = m2m_filter_key(f"{tilde_encode(table)}.{tilde_encode(column)}")
    if parse_m2m_key(key) != (table, column, "exact"):
        raise _through_error(raw, "?_m2m. cannot name that table and column")
    return key, str(value)


def through_redirect_query_string(query_string):
    """
    ``query_string`` with each ``_through`` argument replaced, in place, by
    the equivalent ``?_m2m.`` argument, or None if it has no ``_through``.
    """
    pairs = urllib.parse.parse_qsl(query_string, keep_blank_values=True)
    if not any(key == "_through" for key, _ in pairs):
        return None
    return urllib.parse.urlencode(
        [
            m2m_key_for_through(value) if key == "_through" else (key, value)
            for key, value in pairs
        ]
    )


logger = logging.getLogger("datasette.m2m")

# Why relationships are not shown on a build of SQLite without its JSON
# functions, reported as m2m_error
M2M_NEEDS_JSON = (
    "Many-to-many relationships are not shown: displaying them needs "
    "SQLite's JSON functions, which this build of SQLite does not have"
)


def m2m_display_available():
    """
    True if related rows can be fetched for display. The queries for the
    ``m2m`` and ``m2m_through`` extras, and so the relationship columns and
    sections of the table and row pages, use SQLite's JSON functions. The
    ``?_m2m.`` filters, ``?_facet_m2m=`` and the write APIs do not.
    """
    return _sqlite.supports_json()


# Where a request keeps the deadline for its relationship queries
_RELATIONSHIP_DEADLINE = "datasette.relationship_deadline"


def relationship_time_left_ms(datasette, request):
    """
    The time limit for a query that fetches related rows for ``request``.

    ``relationship_time_limit_ms`` is one budget shared by every such query
    for a request - the many-to-many columns and sections, ``m2m_through``
    and the rows that point here - starting with the first of them, so a
    page with many relationship columns takes no longer than that in all.
    This returns the milliseconds left, or raises ``QueryInterrupted`` if
    none are, which callers report as that relationship having timed out.
    Without a request each query gets the whole budget.
    """
    limit = datasette.setting("relationship_time_limit_ms")
    if request is None:
        return limit
    now = time.monotonic()
    deadline = request.scope.setdefault(_RELATIONSHIP_DEADLINE, now + limit / 1000)
    left = int((deadline - now) * 1000)
    if left <= 0:
        raise QueryInterrupted(
            "relationship_time_limit_ms used up by earlier queries", None, None
        )
    return left


class M2MUnavailable(dict):
    """
    The value of the ``m2m`` extra when relationship detection failed: no
    relationships, with the reason as ``error``. Responses report it as a
    top-level ``m2m_error`` key.
    """

    def __init__(self, error):
        super().__init__()
        self.error = error


def m2m_failed(exc, what="detect many-to-many relationships"):
    """
    Log ``exc``, raised while finding relationships for a page that should
    still render without them, and return the message to report. Call this
    from an ``except`` block.
    """
    logger.exception("Could not %s", what)
    return f"Could not {what}: {exc}" if str(exc) else f"Could not {what}"


# (database, table, problem) for each many-to-many configuration mistake
# that has been logged. The configuration is read on every request, so each
# mistake is logged once for the life of the process.
_config_warnings = set()


def reset_m2m_config_warnings():
    "Forget which configuration mistakes have been logged, for tests"
    _config_warnings.clear()


def warn_m2m_config_once(database, table, problem, message):
    """
    Log ``message`` as a warning, unless a warning for ``problem`` in the
    configuration of ``table`` in ``database`` has already been logged.
    """
    key = (database, table, problem)
    if key in _config_warnings:
        return
    _config_warnings.add(key)
    logger.warning("%s", message)


async def warn_unresolved_m2m_name(datasette, request, database, table, name, where):
    """
    Log a warning, once, that the relationship ``name`` from the ``where``
    configuration of ``table``, such as ``"m2m"``, does not resolve: it is
    not a valid name, its junction table does not exist, or it is not a
    relationship of ``table``. Nothing is logged if the actor cannot view
    the junction table, which is normal and depends on the request.
    """
    problem = (where, name)
    if (database, table, problem) in _config_warnings:
        return
    try:
        junction, far_column = parse_m2m_name(name)
    except BadRequest:
        reason = (
            "it is not a valid relationship name: use <table> or "
            "<table>.<column>, with any full stops in names tilde-encoded as ~2E"
        )
    else:
        db = datasette.get_database(database)
        if not await db.table_exists(junction):
            reason = f"there is no table {junction} in database {database}"
        else:
            if not await datasette.allowed_check(
                action="view-table",
                resource=TableResource(database=database, table=junction),
                actor=request.actor if request is not None else None,
            ):
                return
            try:
                await resolve_m2m_relation(
                    datasette, request, database, table, junction, far_column
                )
            except BadRequest as e:
                reason = str(e).removeprefix("Invalid _m2m: ")
            else:
                return
    warn_m2m_config_once(
        database,
        table,
        problem,
        f"Ignoring {name!r} in the {where} configuration of table {table} in "
        f"database {database}: expected the name of a many-to-many "
        f"relationship of {table}, but {reason}",
    )


def _same_table(a, b):
    # SQLite table names are case-insensitive, and foreign key declarations
    # can spell the target with different casing
    return a is not None and b is not None and a.lower() == b.lower()


def _pragma_rows(conn, pragma, name):
    """
    Rows from the ``PRAGMA pragma("name")`` statement. Datasette never uses
    the ``pragma_foreign_key_list(...)`` style table-valued functions here:
    those are resolved like ordinary relation names, so a table or view
    called ``pragma_foreign_key_list`` would shadow them. The statement form
    always runs SQLite's own pragma. Statements cannot take parameters, so
    the name is quoted as an identifier.
    """
    return [
        tuple(row)
        for row in conn.execute(f"PRAGMA {pragma}({_quote_identifier(name)})")
    ]


def _quote_identifier(name):
    return '"{}"'.format(name.replace('"', '""'))


class ForeignKey(NamedTuple):
    "One foreign key constraint of a table"

    table: str
    # The table's columns in the constraint: more than one for a compound key
    columns: tuple
    other_table: str
    # The referenced columns of other_table, in the same order as columns,
    # each None if the constraint does not name them (its primary key)
    other_columns: tuple = ()
    # The ON DELETE action as SQLite reports it, such as "NO ACTION"
    on_delete: str | None = None

    @property
    def column(self):
        "The column of a single-column foreign key"
        (column,) = self.columns
        return column


class _ForeignKeys(tuple):
    """
    Every ``ForeignKey`` in the database, in table name order, with two
    indexes built once when the schema is read:

    - ``by_table``: ``{table.lower(): (ForeignKey, ...)}``, the foreign keys
      of each table
    - ``by_other_table``: ``{other_table.lower(): (ForeignKey, ...)}``, the
      foreign keys that reference each table

    Both are keyed on the lower-cased name, matching ``_same_table()``, and
    keep the order of the full list.
    """

    def __new__(cls, foreign_keys):
        self = super().__new__(cls, foreign_keys)
        by_table = {}
        by_other_table = {}
        for fk in self:
            by_table.setdefault(fk.table.lower(), []).append(fk)
            by_other_table.setdefault(fk.other_table.lower(), []).append(fk)
        self.by_table = {key: tuple(fks) for key, fks in by_table.items()}
        self.by_other_table = {key: tuple(fks) for key, fks in by_other_table.items()}
        return self

    def of_table(self, table):
        "The foreign keys of ``table``, matched ignoring case"
        if table is None:
            return ()
        return self.by_table.get(table.lower(), ())

    def referencing(self, table):
        """
        ``{junction: (ForeignKey, ...)}``, all the foreign keys of each table
        with at least one foreign key that references ``table``, matched
        ignoring case, in the order of the full list
        """
        if table is None:
            return {}
        tables = {}
        for fk in self.by_other_table.get(table.lower(), ()):
            if fk.table not in tables:
                tables[fk.table] = self.of_table(fk.table)
        return tables


def _all_foreign_keys_fn(conn):
    tables = [
        row[0]
        for row in conn.execute(
            "select name from sqlite_master where type = 'table' order by name"
        )
    ]
    result = []
    for table in tables:
        # (id, seq, table, from, to, on_update, on_delete, match)
        rows = sorted(
            _pragma_rows(conn, "foreign_key_list", table), key=lambda r: r[:2]
        )
        for _fk_id, group in itertools.groupby(rows, key=lambda r: r[0]):
            group = list(group)
            result.append(
                ForeignKey(
                    table=table,
                    columns=tuple(row[3] for row in group),
                    other_table=group[0][2],
                    other_columns=tuple(row[4] for row in group),
                    on_delete=group[0][6],
                )
            )
    return _ForeignKeys(result)


async def foreign_key_index(db):
    """
    A ``ForeignKey`` for every foreign key constraint in the database, as
    ``_ForeignKeys``, which also indexes them by table. Cached until the
    schema changes. Used for the row page's incoming foreign keys as well
    as for many-to-many relationships.
    """
    return await db._cached_schema_lookup(("m2m_foreign_keys",), _all_foreign_keys_fn)


async def _all_foreign_keys(db):
    """
    ``foreign_key_index()``, for finding many-to-many relationships. Tests
    replace this to make that fail without breaking anything else.
    """
    return await foreign_key_index(db)


async def incoming_foreign_keys_for_table(db, table):
    """
    The single-column foreign keys in any table that reference ``table``,
    spelled exactly as it is, as
    ``[{"other_table", "column", "other_column"}]``: the same list, in the
    same order, as ``get_all_foreign_keys()[table]["incoming"]``, without
    reading every table's foreign keys again. ``column`` is the referenced
    column of ``table``, or None if the foreign key does not name one, and
    ``other_column`` the referencing column of ``other_table``.
    """
    index = await foreign_key_index(db)
    incoming = [
        {
            "other_table": fk.table,
            "column": fk.other_columns[0],
            "other_column": fk.column,
        }
        for fk in index.by_other_table.get(table.lower(), ())
        if fk.other_table == table and len(fk.columns) == 1
    ]
    incoming.sort(key=lambda fk: (fk["other_table"], fk["column"], fk["other_column"]))
    return incoming


async def incoming_foreign_key_details(db, table):
    """
    The single-column foreign keys in any table that reference ``table``,
    spelled exactly as it is, as ``{(other_table, other_column): details}``,
    sorted by key. Each ``details`` has the referenced ``column`` of
    ``table`` (None if the foreign key does not name one), the foreign
    key's ``on_delete`` action ("NO ACTION" unless the schema declares
    one), and whether the referencing column is ``notnull`` or part of its
    table's ``primary_key``. If a table has more than one such foreign key
    on the same column, the last one SQLite lists is used.
    """
    index = await foreign_key_index(db)
    details = {}
    for fk in index.by_other_table.get(table.lower(), ()):
        if fk.other_table != table or len(fk.columns) != 1:
            continue
        # The columns PRAGMA table_info lists: not hidden or generated ones
        column_info = next(
            (
                column
                for column in await db.table_column_details(fk.table)
                if column.name == fk.column
                and not column.hidden
                and not column.generated
            ),
            None,
        )
        details[(fk.table, fk.column)] = {
            "column": fk.other_columns[0],
            "on_delete": (fk.on_delete or "NO ACTION").upper(),
            "notnull": bool(column_info and column_info.notnull),
            "primary_key": bool(column_info and column_info.pk_position),
        }
    return dict(sorted(details.items()))


async def _foreign_keys_of(db, table):
    "The ``ForeignKey`` constraints of ``table``, matched ignoring case"
    return list((await _all_foreign_keys(db)).of_table(table))


async def resolve_m2m_relation(
    datasette, request, database, table, junction, far_column
):
    """
    See ``_resolve_m2m_relation()``: the same, worked out once per request.
    """
    return await _memoized(
        datasette,
        request,
        database,
        ("resolve", table, junction, far_column),
        lambda: _resolve_m2m_relation(
            datasette, request, database, table, junction, far_column
        ),
    )


async def _memoized(datasette, request, database, key, fn):
    """
    The result of ``await fn()``, worked out once per request for ``key``
    and the database's schema version: the table page asks for the same
    relationships for the m2m extra, the filter form and facet
    suggestions, and each one takes several permission checks. An
    exception such as ``BadRequest`` is raised again. Without a request,
    ``fn`` is called every time.
    """
    scope = getattr(request, "scope", None)
    if not isinstance(scope, dict):
        return await fn()
    memo = scope.setdefault("datasette_m2m_memo", {})
    db = datasette.get_database(database)
    full_key = (database, await db._schema_version(), key)
    if full_key not in memo:
        # A task, so that callers running at the same time, such as the
        # extras of one page, share one result
        memo[full_key] = asyncio.ensure_future(fn())
    result = await asyncio.shield(memo[full_key])
    # Callers get their own list, so one cannot change another's
    return list(result) if isinstance(result, list) else result


async def _resolve_m2m_relation(
    datasette, request, database, table, junction, far_column
):
    """
    Return the ``M2MRelation`` for ``table`` through ``junction``, or raise
    ``BadRequest`` explaining why there is no such relationship.

    The actor must be able to view the junction table. A table that does not
    exist and a table the actor cannot view give the same error, so this
    cannot be used to find out which tables exist.
    """
    db = datasette.get_database(database)
    not_found = BadRequest(
        f"Invalid _m2m: {junction} is not a many-to-many table for {table}"
    )
    if not await db.table_exists(junction):
        raise not_found
    if not await datasette.allowed(
        action="view-table",
        resource=TableResource(database=database, table=junction),
        actor=request.actor,
    ):
        raise not_found

    foreign_keys = await db.foreign_keys_for_table(junction)
    if far_column is not None:
        far = [fk for fk in foreign_keys if fk["column"] == far_column]
        if not far:
            raise BadRequest(
                f"Invalid _m2m: {junction}.{far_column} is not a foreign key"
            )
        far_fk = far[0]
        near = [
            fk
            for fk in foreign_keys
            if fk["column"] != far_column and _same_table(fk["other_table"], table)
        ]
    else:
        near = [fk for fk in foreign_keys if _same_table(fk["other_table"], table)]
        far = [fk for fk in foreign_keys if not _same_table(fk["other_table"], table)]
        if len(far) != 1:
            if not near:
                raise not_found
            options = ", ".join(
                f"_m2m.{tilde_encode(junction)}.{tilde_encode(fk['column'])}"
                for fk in far
            )
            raise BadRequest(
                f"Invalid _m2m: {junction} has {len(far)} foreign keys to other "
                f"tables, specify which one to use: {options}"
            )
        far_fk = far[0]
    if len(near) != 1:
        if not near:
            raise not_found
        raise BadRequest(
            f"Invalid _m2m: {junction} has {len(near)} foreign keys to {table}"
        )
    near_fk = near[0]

    table_column = near_fk["other_column"]
    if table_column is None:
        pks = await db.primary_keys(table)
        if len(pks) != 1:
            raise not_found
        table_column = pks[0]

    other_table = far_fk["other_table"]
    other_column = far_fk["other_column"]
    if other_column is None:
        other_pks = (
            await db.primary_keys(other_table)
            if await db.table_exists(other_table)
            else []
        )
        other_column = other_pks[0] if len(other_pks) == 1 else None

    far_column_type = next(
        (
            column.type
            for column in await db.table_column_details(junction)
            if column.name == far_fk["column"]
        ),
        "",
    )
    return M2MRelation(
        table=table,
        table_column=table_column,
        junction=junction,
        near_column=near_fk["column"],
        far_column=far_fk["column"],
        other_table=other_table,
        other_column=other_column,
        far_column_untyped=(far_column_type or "").strip().upper() in ("", "BLOB"),
        far_column_explicit=far_column is not None,
    )


async def m2m_relations_for_table(datasette, request, database, table):
    "See ``_m2m_relations_for_table()``, worked out once per request"
    return await _memoized(
        datasette,
        request,
        database,
        ("relations", table),
        lambda: _m2m_relations_for_table(datasette, request, database, table),
    )


async def _m2m_relations_for_table(datasette, request, database, table):
    """
    All the many-to-many relationships for ``table`` that the actor can see,
    used for suggesting facets. Junction tables that need a far column to be
    specified are listed once for each foreign key to another table.
    """
    db = datasette.get_database(database)
    if not await db.table_exists(table):
        return []
    # The foreign keys of every table that references this one, from the
    # cached list of every foreign key in the database rather than a PRAGMA
    # per table. Compound foreign keys are skipped, as they are by
    # get_outbound_foreign_keys()
    relations = []
    referencing = (await _all_foreign_keys(db)).referencing(table)
    for junction, junction_fks in referencing.items():
        foreign_keys = [fk for fk in junction_fks if len(fk.columns) == 1]
        if not any(_same_table(fk.other_table, table) for fk in foreign_keys):
            continue
        far = [
            fk.column for fk in foreign_keys if not _same_table(fk.other_table, table)
        ]
        if not far:
            continue
        far_columns = [None] if len(far) == 1 else far
        for far_column in far_columns:
            try:
                relations.append(
                    await resolve_m2m_relation(
                        datasette, request, database, table, junction, far_column
                    )
                )
            except BadRequest:
                continue
    return relations


# ---------------------------------------------------------------------------
# Displaying many-to-many relationships on table and row pages
# ---------------------------------------------------------------------------

# Related items shown per row on the table page, and on the row page
M2M_TABLE_DEFAULT_SIZE = 5
M2M_ROW_DEFAULT_SIZE = 20
# Largest ?_m2m_size= accepted
M2M_MAX_SIZE = 100
# Related items are counted up to this many, then reported as "10,000+"
M2M_COUNT_CAP = 10_000
# Relationships shown for a table without an m2m configuration list: the
# first this many that are detected, see detected_m2m_relations_for_table()
M2M_DETECTED_DISPLAY_LIMIT = 10


@dataclass
class DisplayedM2M:
    "A many-to-many relationship shown automatically on table and row pages"

    relation: M2MRelation
    # Text for the column header / section heading
    label: str
    # Label column of the other table, or None if it has no label or its
    # label is a template that combines several columns
    label_column: str | None
    # Relationship name from the other table's point of view, used for the
    # /db/other?_m2m.<reverse_name>=<value> "see all" link
    reverse_name: str
    # True if other_column is the other table's single primary key, so each
    # related item can link to its row page
    other_column_is_pk: bool
    # True if other_column needs typed key encoding in row URLs
    other_column_typed: bool
    can_add: bool = False
    can_remove: bool = False
    # update-row on the junction table, to change extra column values
    can_update: bool = False
    # The junction's extra columns, see junction_extra_columns()
    extra_columns: list = field(default_factory=list)
    # True if each pair of rows can be linked by at least one junction row,
    # see junction_pair_is_unique()
    unique_pair: bool = True
    # Columns to order a pair's junction rows by: the junction's primary
    # key, or its rowid if it has none
    junction_order: list = field(default_factory=list)
    # The junction's primary key columns, or [] for a rowid table without
    # one, used to build the path and URL of each junction row
    junction_pks: list = field(default_factory=list)
    # Junction primary key columns that need typed key encoding in row URLs,
    # see untyped_columns()
    junction_untyped: frozenset = frozenset()
    # extra_column_info() for each of extra_columns
    extra_column_infos: list = field(default_factory=list)
    # JUNCTION_PLAIN, JUNCTION_EXTRA_COLUMNS or JUNCTION_REPEATABLE, see
    # junction_kind()
    junction_kind: str = "plain"
    # True if the relationship is listed in the table's m2m configuration
    configured: bool = False
    # How the other table's rows are labelled, or None to show the key
    # values, see Database.table_label()
    table_label: Any = None
    # The other table's label column, when a new row of the other table can
    # be created from just a label and linked, see other_table_create_rule()
    create_label_column: str | None = None
    # Why a new row of the other table cannot be created from a label, when
    # create_label_column is None
    create_reason: str | None = None
    # create_label_column is set, and the actor can insert rows into the
    # other table as well as the junction table
    can_create: bool = False
    # Names of the extra columns whose values are shown inside each related
    # row's pill, after its label, see pill_columns_for()
    pill_columns: list = field(default_factory=list)
    # How many of the junction's extra columns are not in pill_columns,
    # shown as "+N" at the end of each pill's values, see pill_columns_for()
    pill_columns_more: int = 0
    # Why the pill_columns configuration for this relationship was not used
    pill_columns_error: str | None = None
    # Keep the request's checks for writes. Only the boolean flags above
    # matter when comparing two displayed relationships.
    junction_checks: dict[str, PermissionDecision] = field(
        default_factory=dict, repr=False, compare=False
    )
    create_check: PermissionDecision | None = field(
        default=None, repr=False, compare=False
    )

    @property
    def name(self):
        return self.relation.name

    @property
    def editable(self):
        """
        Links can only be added, removed or changed through relationships
        that are configured, or whose junction table is a plain junction
        table or a junction table with extra columns. The links of a
        repeatable junction table can otherwise only be changed by editing
        its rows.
        """
        return self.configured or links_editable_by_default(self.junction_kind)


async def junction_extra_columns(db, relation):
    """
    The junction table's extra columns for ``relation``, such as a ``role``:
    every column other than the two foreign keys, a single-column
    ``INTEGER`` primary key (the rowid), hidden columns and generated columns.
    A column of a compound primary key that is not one of the two foreign
    keys, such as the ``role`` of ``primary key (movie_id, person_id,
    role)``, is an extra column. Returns ``Column`` objects, in table order.
    """
    pks = await db.primary_keys(relation.junction)
    return [
        column
        for column in await db.table_column_details(relation.junction)
        if column.name not in (relation.near_column, relation.far_column)
        and not column.hidden
        and not column.generated
        and not (
            pks == [column.name] and (column.type or "").strip().upper() == "INTEGER"
        )
    ]


# Most extra columns shown in pills, when they are chosen with pill_columns
M2M_MAX_PILL_COLUMNS = 3
# Without configuration, pills show the first this many extra columns that
# hold text or numbers
M2M_DEFAULT_PILL_COLUMNS = 2
# Sentinel for "no pill_columns key in the configuration"
_NOT_CONFIGURED = object()


def _can_show_in_pill(column):
    """
    Columns that hold text or numbers: declared with text, integer, real or
    numeric affinity, or with no type at all. Never ``BLOB``.
    """
    from datasette.column_types import SQLiteType

    declared = (column.type or "").strip()
    if not declared:
        return True
    return SQLiteType.from_declared_type(declared) != SQLiteType.BLOB


def pill_columns_for(relation, extra_columns, configured):
    """
    The extra columns to show in each pill for a relationship, how many
    others there are, and an error message if the ``pill_columns``
    configuration could not be used.

    Without configuration (``configured`` is ``_NOT_CONFIGURED``), pills
    show the first ``M2M_DEFAULT_PILL_COLUMNS`` extra columns, in table
    order, that hold text or numbers. ``configured`` is the value of ``pill_columns``
    in the relationship's ``m2m`` configuration entry: ``false`` or ``[]``
    shows none, and no "+N" either. A list shows those columns, which must
    be extra columns that hold text or numbers, at most three.

    Returns ``(names, more, error)``, where ``more`` is the number of the
    other extra columns, which pills show as "+N". On an error no columns
    are shown, and ``more`` is 0.
    """
    by_name = {column.name: column for column in extra_columns}

    def shown(names):
        return names, len([c for c in extra_columns if c.name not in names]), None

    if configured is _NOT_CONFIGURED or configured is None:
        return shown(
            [c.name for c in extra_columns if _can_show_in_pill(c)][
                :M2M_DEFAULT_PILL_COLUMNS
            ]
        )
    where = f"pill_columns for {relation.name} on {relation.table}"
    if configured is False:
        return [], 0, None
    if not isinstance(configured, list) or not all(
        isinstance(name, str) for name in configured
    ):
        return [], 0, f"{where} must be a list of column names, or false"
    names = list(dict.fromkeys(configured))
    if not names:
        return [], 0, None
    if len(names) > M2M_MAX_PILL_COLUMNS:
        return [], 0, f"{where} can list at most {M2M_MAX_PILL_COLUMNS} columns"
    unknown = [name for name in names if name not in by_name]
    if unknown:
        if by_name:
            choices = "Its extra columns are: {}".format(", ".join(by_name))
        else:
            choices = f"{relation.junction} has no extra columns"
        return (
            [],
            0,
            "Unknown {} in {}: {}. {}".format(
                "column" if len(unknown) == 1 else "columns",
                where,
                ", ".join(unknown),
                choices,
            ),
        )
    blobs = [name for name in names if not _can_show_in_pill(by_name[name])]
    if blobs:
        return (
            [],
            0,
            "{} cannot show {}: only text and number columns can be shown".format(
                where, ", ".join(blobs)
            ),
        )
    return shown(names)


def extra_column_info(column, column_type=None, autocomplete_url=None):
    """
    The description of an extra column used in the JSON API. The editing UI
    uses ``default``, ``sqlite_type``, ``column_type`` and
    ``autocomplete_url`` to build a form field for it, as the row edit
    dialog does for the table's own columns.
    """
    from datasette.column_types import SQLiteType

    return {
        "name": column.name,
        # As SQLite 3.37.0 and later report it, so it is the same everywhere
        "type": normalize_declared_type(column.type) or "",
        "notnull": bool(column.notnull),
        "has_default": column.default_value is not None,
        "default": column.default_value,
        "sqlite_type": SQLiteType.from_declared_type(column.type).value,
        "column_type": column_type,
        "autocomplete_url": autocomplete_url,
    }


async def _extra_column_infos(datasette, request, db, relation, extra_columns):
    "``extra_column_info()`` for each extra column, with column types and links"
    if not extra_columns:
        return []
    column_types = await datasette.get_column_types(db.name, relation.junction)
    autocomplete_urls = {}
    for fk in await db.foreign_keys_for_table(relation.junction):
        if fk["column"] not in {c.name for c in extra_columns}:
            continue
        if not await db.table_exists(fk["other_table"]):
            continue
        other_pks = await db.primary_keys(fk["other_table"])
        if len(other_pks) != 1 or fk["other_column"] not in (None, other_pks[0]):
            continue
        if not await datasette.allowed_check(
            action="view-table",
            resource=TableResource(database=db.name, table=fk["other_table"]),
            actor=request.actor if request is not None else None,
        ):
            continue
        autocomplete_urls[fk["column"]] = "{}/-/autocomplete".format(
            datasette.urls.table(db.name, fk["other_table"])
        )
    infos = []
    for column in extra_columns:
        column_type = column_types.get(column.name)
        infos.append(
            extra_column_info(
                column,
                (
                    {"type": column_type.name, "config": column_type.config}
                    if column_type
                    else None
                ),
                autocomplete_urls.get(column.name),
            )
        )
    return infos


def _without_rowid_fn(table):
    def fn(conn):
        row = conn.execute(
            "select sql from sqlite_master where type = 'table' and name = :t",
            {"t": table},
        ).fetchone()
        return bool(
            row and row[0] and re.search(r"without\s+rowid", row[0], re.IGNORECASE)
        )

    return fn


def _is_rowid_alias(column, without_rowid):
    return (column.type or "").strip().upper() == "INTEGER" and not without_rowid


async def other_table_create_rule(db, relation, table_label):
    """
    ``(label_column, None)`` if a new row of the relationship's other table
    can be created from nothing but a value for its label column, otherwise
    ``(None, reason)``. ``table_label`` is the other table's
    ``Database.table_label()``. That needs:

    - a label column, not a label template that combines several columns
    - a single-column primary key, which is the column the junction table
      points at, and which is either an ``INTEGER`` primary key that SQLite
      assigns, or the label column itself (a text key such as
      ``genres.slug``)
    - every other column to be nullable, have a default, or be generated
    """
    other = relation.other_table
    if table_label and table_label.column is None:
        return None, f"the label of {other} combines several columns"
    label_column = table_label.column if table_label else None
    columns = [c for c in await db.table_column_details(other) if not c.hidden]
    by_name = {c.name: c for c in columns}
    if not label_column or label_column not in by_name:
        return None, f"{other} has no label column"
    if by_name[label_column].generated:
        return None, f"its label column {label_column} is a generated column"
    pks = await db.primary_keys(other)
    if len(pks) != 1:
        return None, f"{other} does not have a single-column primary key"
    if pks[0] != relation.other_column:
        return None, (
            f"{relation.junction}.{relation.far_column} does not point at the "
            f"primary key of {other}"
        )
    without_rowid = await db._cached_schema_lookup(
        ("m2m_without_rowid", other), _without_rowid_fn(other), table=other
    )
    pk = by_name[pks[0]]
    auto_pk = _is_rowid_alias(pk, without_rowid)
    if pk.name == label_column:
        if auto_pk:
            return None, f"its label column {label_column} is an integer primary key"
    elif not auto_pk:
        return None, (
            f"its primary key {pk.name} is neither an INTEGER primary key nor "
            f"its label column, {label_column}"
        )
    required = [
        c.name
        for c in columns
        if c.name != label_column
        and not (c.name == pk.name and auto_pk)
        and not c.generated
        and c.notnull
        and c.default_value is None
    ]
    if required:
        return None, "column{} {} {} required".format(
            "s" if len(required) > 1 else "",
            ", ".join(required),
            "are" if len(required) > 1 else "is",
        )
    return label_column, None


async def column_is_unique(db, table, column):
    "True if ``column`` is the table's primary key or has a unique index"
    if await db.primary_keys(table) == [column]:
        return True
    rows = await db._cached_schema_lookup(
        ("m2m_unique_indexes", table), _unique_indexes_fn(table), table=table
    )
    indexes = {}
    for index_name, index_column in rows:
        indexes.setdefault(index_name, []).append(index_column)
    return any(columns == [column] for columns in indexes.values())


def extra_column_required(column):
    "True if a new junction row cannot be inserted without a value for this"
    return bool(column.notnull) and column.default_value is None


def _index_list(conn, table):
    """
    ``[(index_name, unique, partial)]`` for the indexes on ``table``, sorted
    by name, using the ``PRAGMA`` statement (see ``_pragma_rows()``)
    """
    refresh_schema(conn)
    cursor = conn.execute(f"PRAGMA index_list({_quote_identifier(table)})")
    names = [d[0] for d in cursor.description or ()]
    indexes = []
    for row in cursor.fetchall():
        record = dict(zip(names, tuple(row)))
        # "partial" was added to the pragma in SQLite 3.8.9
        indexes.append(
            (record["name"], bool(record["unique"]), bool(record.get("partial")))
        )
    return sorted(indexes)


def _index_columns(conn, index_name):
    """
    The columns of an index in order, ``None`` for an expression. An index
    is named with its own quoted name, so the index belongs to the table it
    was listed for: index names are unique across a database.
    """
    # (seqno, cid, name)
    rows = sorted(_pragma_rows(conn, "index_info", index_name), key=lambda r: r[0])
    return [row[2] for row in rows]


def _unique_indexes_fn(junction):
    def fn(conn):
        return tuple(
            (index_name, column)
            for index_name, unique, partial in _index_list(conn, junction)
            if unique and not partial
            for column in _index_columns(conn, index_name)
        )

    return fn


async def _pair_is_unique(db, junction, fk_columns):
    """
    True if ``junction`` can hold at most one row for each pair of values of
    its two foreign key columns ``fk_columns``: its primary key, or a unique
    index without a ``where`` clause, is exactly those two columns, in either
    order.
    """
    pair = set(fk_columns)
    if len(pair) != 2:
        return False
    pks = await db.primary_keys(junction)
    if len(pks) == 2 and set(pks) == pair:
        return True
    rows = await db._cached_schema_lookup(
        ("m2m_unique_indexes", junction),
        _unique_indexes_fn(junction),
        table=junction,
    )
    indexes = {}
    for index_name, column in rows:
        indexes.setdefault(index_name, []).append(column)
    return any(
        len(columns) == 2 and set(columns) == pair for columns in indexes.values()
    )


async def junction_pair_is_unique(db, relation):
    """
    True if the junction table can hold at most one row for each pair of
    linked rows, see ``_pair_is_unique()``
    """
    return await _pair_is_unique(
        db, relation.junction, [relation.near_column, relation.far_column]
    )


async def _junction_order(db, relation):
    "Columns to list one pair's junction rows by, in a stable order"
    pks = await db.primary_keys(relation.junction)
    return pks or ["rowid"]


# The three kinds of junction table, see junction_kind(): their
# "junction_kind" values in JSON
JUNCTION_PLAIN = "plain"
JUNCTION_EXTRA_COLUMNS = "extra_columns"
JUNCTION_REPEATABLE = "repeatable"
# What messages say about a repeatable junction table, after "it is", such
# as "Cannot edit links through reviews: it is ..."
JUNCTION_REPEATABLE_DESCRIPTION = "a repeatable junction table"


def links_editable_by_default(kind):
    """
    Links can be added, removed and changed through plain junction tables and
    junction tables with extra columns without any configuration. For a
    repeatable junction table the relationship has to be listed in the
    ``m2m`` configuration.
    """
    return kind in (JUNCTION_PLAIN, JUNCTION_EXTRA_COLUMNS)


def _junction_kind_for_shape(columns, pks, fk_columns, pair_is_unique):
    """
    The kind of a table with the two single-column foreign keys
    ``fk_columns``, from its ``columns``, its primary key ``pks`` and
    whether each pair of linked rows can appear only once (see
    ``_pair_is_unique()``). Hidden columns of virtual tables and generated
    columns are not counted, as for ``junction_extra_columns()``.

    - ``JUNCTION_PLAIN``: no columns other than the two foreign keys, apart
      from an optional single-column ``INTEGER`` primary key
    - ``JUNCTION_EXTRA_COLUMNS``: other columns, such as a ``role``, and each
      pair can appear only once
    - ``JUNCTION_REPEATABLE``: other columns, and the same pair can appear
      more than once, such as a ``reviews`` table
    """
    fk_columns = set(fk_columns)
    if len(fk_columns) != 2:
        return JUNCTION_REPEATABLE
    others = [
        c
        for c in columns
        if c.name not in fk_columns and not c.hidden and not c.generated
    ]
    if not others:
        return JUNCTION_PLAIN
    if (
        len(others) == 1
        and pks == [others[0].name]
        and (others[0].type or "").strip().upper() == "INTEGER"
    ):
        return JUNCTION_PLAIN
    if pair_is_unique:
        return JUNCTION_EXTRA_COLUMNS
    return JUNCTION_REPEATABLE


def _two_foreign_keys(foreign_keys):
    """
    ``foreign_keys``, the ``ForeignKey`` constraints of one table, as a list
    if there are exactly two of them, each on a single column, and on
    different columns. Otherwise None.
    """
    if len(foreign_keys) != 2:
        return None
    if any(len(fk.columns) != 1 for fk in foreign_keys):
        return None
    first, second = foreign_keys
    if first.column == second.column:
        return None
    return list(foreign_keys)


async def junction_kind(db, junction):
    """
    ``JUNCTION_PLAIN``, ``JUNCTION_EXTRA_COLUMNS`` or ``JUNCTION_REPEATABLE`` for
    ``junction``, see ``_junction_kind_for_shape()``. A table that does not
    have exactly two single-column foreign keys, such as one with three
    that is listed in the ``m2m`` configuration, counts as
    ``JUNCTION_REPEATABLE``.
    """
    fks = _two_foreign_keys(await _foreign_keys_of(db, junction))
    if fks is None:
        return JUNCTION_REPEATABLE
    fk_columns = [fk.column for fk in fks]
    columns = await db.table_column_details(junction)
    pks = await db.primary_keys(junction)
    return _junction_kind_for_shape(
        columns, pks, fk_columns, await _pair_is_unique(db, junction, fk_columns)
    )


def _index_first_columns_fn(table):
    def fn(conn):
        return tuple(
            columns[0]
            for index_name, _unique, partial in _index_list(conn, table)
            if not partial
            for columns in [_index_columns(conn, index_name)]
            if columns
        )

    return fn


async def _column_is_indexed(db, table, column):
    """
    True if lookups on ``column`` of ``table`` can use an index: it is the
    first column of an index without a ``where`` clause (including the index
    for a primary key or unique constraint), or the ``INTEGER PRIMARY KEY``.
    """
    pks = await db.primary_keys(table)
    if pks == [column]:
        return True
    first_columns = await db._cached_schema_lookup(
        ("m2m_index_first_columns", table),
        _index_first_columns_fn(table),
        table=table,
    )
    return column in first_columns


# A table with two foreign keys and this many extra columns or more is a
# table of things in its own right, such as an assets table with an
# uploader and a release, not a junction table: it is not detected as one
M2M_DETECTED_MAX_EXTRA_COLUMNS = 3


async def _extra_column_count(db, junction, fk_columns):
    """
    The number of extra columns ``junction`` has besides the foreign keys
    ``fk_columns``, counted as for ``junction_extra_columns()``.
    """
    pks = await db.primary_keys(junction)
    return len(
        [
            column
            for column in await db.table_column_details(junction)
            if column.name not in fk_columns
            and not column.hidden
            and not column.generated
            and not (
                pks == [column.name]
                and (column.type or "").strip().upper() == "INTEGER"
            )
        ]
    )


async def _junction_candidates(db, table):
    """
    ``[(junction, [ForeignKey, ForeignKey])]`` for every table with exactly
    two single-column foreign keys, at least one of them to ``table``, and
    no more than ``M2M_DETECTED_MAX_EXTRA_COLUMNS`` extra columns.
    Repeatable junction tables (see ``junction_kind()``) are included too,
    but are skipped if one of their foreign keys points at the table itself
    (a tree, not a junction).
    """

    referencing = (await _all_foreign_keys(db)).referencing(table)
    candidates = []
    for junction, junction_fks in referencing.items():
        if _same_table(junction, table):
            continue
        fks = _two_foreign_keys(junction_fks)
        if fks is None:
            continue
        if not any(_same_table(fk.other_table, table) for fk in fks):
            continue
        if (
            await _extra_column_count(db, junction, {fk.column for fk in fks})
            > M2M_DETECTED_MAX_EXTRA_COLUMNS
        ):
            continue
        points_at_itself = any(_same_table(fk.other_table, junction) for fk in fks)
        if points_at_itself and not links_editable_by_default(
            await junction_kind(db, junction)
        ):
            continue
        candidates.append((junction, fks))
    return candidates


async def _displayed_from_relation(
    datasette,
    request,
    db,
    relation,
    label=None,
    configured=False,
    pill_config=_NOT_CONFIGURED,
):
    """
    Return a DisplayedM2M for relation, or None if it cannot be displayed.

    ``configured`` is True for relationships listed in the table's ``m2m``
    configuration. Unless it is, a relationship through a repeatable
    junction table (see ``junction_kind()``) cannot have its links changed through it:
    ``can_add``, ``can_remove`` and ``can_update`` are all False.

    ``pill_config`` is the ``pill_columns`` key of the relationship's
    configuration entry, if it has one, see ``pill_columns_for()``.
    """
    if relation.other_column is None:
        return None
    if not await db.table_exists(relation.other_table):
        return None
    if not await datasette.allowed(
        action="view-table",
        resource=TableResource(database=db.name, table=relation.other_table),
        actor=request.actor if request is not None else None,
    ):
        return None
    other_pks = await db.primary_keys(relation.other_table)
    other_columns = await db.table_column_details(relation.other_table)
    other_column_type = next(
        (c.type for c in other_columns if c.name == relation.other_column), ""
    )
    junction_fks = await db.foreign_keys_for_table(relation.junction)
    # From the other table's side, is the junction's far column needed to
    # identify the relationship?
    other_side_far = [
        fk
        for fk in junction_fks
        if not _same_table(fk["other_table"], relation.other_table)
    ]
    reverse_name = tilde_encode(relation.junction)
    if len(other_side_far) != 1 or _same_table(relation.table, relation.other_table):
        reverse_name += "." + tilde_encode(relation.near_column)
    actor = request.actor if request is not None else None
    extra_columns = await junction_extra_columns(db, relation)
    unique_pair = await junction_pair_is_unique(db, relation)
    kind = await junction_kind(db, relation.junction)
    permissions = {}
    if db.is_mutable and (configured or links_editable_by_default(kind)):
        permissions = await datasette.allowed_check_many(
            actions=["insert-row", "delete-row", "update-row"],
            resource=TableResource(database=db.name, table=relation.junction),
            actor=actor,
        )
    table_label = await db.table_label(relation.other_table)
    pill_columns, pill_columns_more, pill_columns_error = pill_columns_for(
        relation, extra_columns, pill_config
    )
    create_label_column, create_reason = await other_table_create_rule(
        db, relation, table_label
    )
    create_check = None
    if permissions.get("insert-row") and create_label_column:
        create_check = await datasette.allowed_check(
            action="insert-row",
            resource=TableResource(database=db.name, table=relation.other_table),
            actor=actor,
        )
    return DisplayedM2M(
        relation=relation,
        label=label or relation.other_table,
        label_column=table_label.column if table_label else None,
        table_label=table_label,
        reverse_name=reverse_name,
        other_column_is_pk=other_pks == [relation.other_column],
        other_column_typed=(other_column_type or "").strip().upper() in ("", "BLOB"),
        junction_checks=permissions,
        can_add=bool(permissions.get("insert-row")),
        can_remove=bool(permissions.get("delete-row")),
        can_update=bool(permissions.get("update-row")),
        extra_columns=extra_columns,
        extra_column_infos=await _extra_column_infos(
            datasette, request, db, relation, extra_columns
        ),
        unique_pair=unique_pair,
        junction_kind=kind,
        configured=configured,
        create_label_column=create_label_column,
        create_reason=create_reason,
        create_check=create_check,
        can_create=bool(create_check),
        pill_columns=pill_columns,
        pill_columns_more=pill_columns_more,
        pill_columns_error=pill_columns_error,
        junction_order=await _junction_order(db, relation),
        junction_pks=await db.primary_keys(relation.junction),
        junction_untyped=untyped_columns(
            await db.table_column_details(relation.junction)
        ),
    )


async def displayed_m2m_relations_for_table(
    datasette, request, database, table, only_name=None
):
    "See ``_displayed_m2m_relations_for_table()``, worked out once per request"
    if only_name is not None:
        return await _memoized(
            datasette,
            request,
            database,
            ("displayed", table, only_name),
            lambda: _displayed_m2m_relations_for_table(
                datasette, request, database, table, only_name
            ),
        )
    return await _memoized(
        datasette,
        request,
        database,
        ("displayed", table),
        lambda: _displayed_m2m_relations_for_table(datasette, request, database, table),
    )


async def _displayed_m2m_relations_for_table(
    datasette, request, database, table, only_name=None
):
    """
    The many-to-many relationships to show automatically on the table and
    row pages for ``table``.

    Without configuration these are the tables with exactly two
    single-column foreign keys and at most ``M2M_DETECTED_MAX_EXTRA_COLUMNS``
    other columns, see ``_junction_candidates()``, up to the
    first ``M2M_DETECTED_DISPLAY_LIMIT`` of them.
    Repeatable junction tables (``junction_kind()``) are only shown
    if the foreign key column pointing at ``table`` is indexed, and their
    links cannot be changed through them. The ``m2m`` table configuration key
    can be ``false`` to show none, or a list of relationship names
    (``"junction"`` or ``"junction.far_column"``), or dictionaries with
    ``name`` and an optional ``label``, to show exactly those. Mistakes in
    it are logged once, see ``warn_m2m_config_once()``.

    The actor must be able to view the junction table and the other table.
    Only tables with a single-column primary key are supported.

    With ``only_name``, just the relationships of the list that are named
    ``only_name``, in the same order: the others are not resolved, which
    saves their permission checks when only one is wanted.
    """
    db = datasette.get_database(database)
    if not await db.table_exists(table):
        return []
    pks = await db.primary_keys(table)
    if len(pks) != 1:
        return []
    config = (await datasette.table_config(database, table)) or {}
    m2m_config = config.get("m2m")
    if m2m_config is False:
        return []
    if m2m_config is not None and not isinstance(m2m_config, list):
        warn_m2m_config_once(
            database,
            table,
            ("m2m", "value"),
            f"Ignoring the m2m configuration of table {table} in database "
            f"{database}: expected false or a list of relationship names, "
            f"got {m2m_config!r}",
        )
    displayed = []
    if isinstance(m2m_config, list):
        for entry in m2m_config:
            label = None
            pill_config = _NOT_CONFIGURED
            if isinstance(entry, dict):
                name = entry.get("name")
                label = entry.get("label")
                pill_config = entry.get("pill_columns", _NOT_CONFIGURED)
            else:
                name = entry
            if not isinstance(name, str) or not name:
                warn_m2m_config_once(
                    database,
                    table,
                    ("m2m", "item", repr(entry)),
                    f"Ignoring {entry!r} in the m2m configuration of table "
                    f"{table} in database {database}: expected a relationship "
                    'name or an object with a "name"',
                )
                continue
            try:
                junction, far_column = parse_m2m_name(name)
                if (
                    only_name is not None
                    and m2m_relation_name(junction, far_column) != only_name
                ):
                    continue
                relation = await resolve_m2m_relation(
                    datasette, request, database, table, junction, far_column
                )
            except BadRequest:
                await warn_unresolved_m2m_name(
                    datasette, request, database, table, name, "m2m"
                )
                continue
            item = await _displayed_from_relation(
                datasette,
                request,
                db,
                relation,
                label=label,
                configured=True,
                pill_config=pill_config,
            )
            if item is not None:
                displayed.append(item)
        return displayed

    return await detected_m2m_relations_for_table(
        datasette, request, database, table, only_name, limit=M2M_DETECTED_DISPLAY_LIMIT
    )


async def _candidate_relationships(db, table):
    """
    ``[(junction, far_column, self_referential)]``, one for each relationship
    that ``_junction_candidates()`` finds for ``table``, in junction table
    name order: two for a self-referential junction table, one for each
    direction. Worked out from the cached foreign key index alone.
    """
    candidates = []
    for junction, fks in await _junction_candidates(db, table):
        self_referential = all(_same_table(fk.other_table, table) for fk in fks)
        if self_referential:
            # One relationship for each direction, named junction.far_column
            for fk in fks:
                candidates.append((junction, fk.column, True))
        else:
            candidates.append((junction, None, False))
    return candidates


async def detected_m2m_relations_for_table(
    datasette, request, database, table, only_name=None, limit=None
):
    """
    The relationships that ``displayed_m2m_relations_for_table()`` shows for
    ``table`` when it has no ``m2m`` configuration: the heuristic alone.
    With ``only_name``, just those named ``only_name``.

    With ``limit``, only the first ``limit`` relationships that the
    heuristic finds, in junction table name order, are considered, before
    any of them is resolved or has its permissions checked, so the rest
    cost nothing. Fewer than ``limit`` are returned if some of those cannot
    be shown.
    """
    db = datasette.get_database(database)
    if not await db.table_exists(table):
        return []
    if len(await db.primary_keys(table)) != 1:
        return []
    candidates = await _candidate_relationships(db, table)
    if limit is not None:
        candidates = candidates[:limit]
    displayed = []
    for junction, far_column, self_referential in candidates:
        if (
            only_name is not None
            and m2m_relation_name(junction, far_column) != only_name
        ):
            continue
        try:
            relation = await resolve_m2m_relation(
                datasette, request, database, table, junction, far_column
            )
        except BadRequest:
            continue
        # Repeatable junction tables are often large tables of data with
        # no index on their foreign keys, where the prefetch query would scan the
        # table for every row on the page
        if not links_editable_by_default(
            await junction_kind(db, junction)
        ) and not await _column_is_indexed(db, junction, relation.near_column):
            continue
        label = None
        if self_referential:
            label = f"{relation.other_table} ({relation.far_column})"
        item = await _displayed_from_relation(
            datasette, request, db, relation, label=label
        )
        if item is not None:
            displayed.append(item)
    return displayed


def _row_key_value(row, column):
    try:
        value = row[column]
    except (KeyError, IndexError):
        return None
    if isinstance(value, dict):
        value = value.get("value")
    return value


def _row_has_column(row, column):
    try:
        row[column]
    except (KeyError, IndexError):
        return False
    return True


async def _linking_values_for_rows(db, table, rows, pks, columns):
    """
    ``{column: [value for each row]}`` for linking columns that ``rows``
    does not include, read from ``table`` by primary key. Relationships are
    only shown for tables with a single-column primary key, which the rows
    always include.
    """
    if not columns or len(pks) != 1:
        return {}
    pk = pks[0]
    pk_values = [_row_key_value(row, pk) for row in rows]
    columns = sorted(columns)
    sql = (
        "select {pk} as m2m_pk, {columns} from {table} where {pk} in ({params})".format(
            pk=escape_sqlite(pk),
            columns=", ".join(escape_sqlite(column) for column in columns),
            table=escape_sqlite(table),
            params=", ".join(f":p{i}" for i in range(len(pk_values))),
        )
    )
    results = await db.execute(
        sql, {f"p{i}": value for i, value in enumerate(pk_values)}
    )
    by_pk = {row["m2m_pk"]: row for row in results.rows}
    return {
        column: [
            by_pk[value][column] if value in by_pk else None for value in pk_values
        ]
        for column in columns
    }


def _json_key(value):
    # Values that can be passed through json_each() and compared with the
    # junction table's near column
    return isinstance(value, (int, float, str)) and not isinstance(value, bool)


def m2m_size_from_request(request, default):
    "The number of related items to show per row, from ?_m2m_size="
    size = request.args.get("_m2m_size") if request is not None else None
    if not size:
        return default
    try:
        size = int(size)
    except ValueError:
        raise BadRequest("_m2m_size must be an integer")
    if size < 0:
        raise BadRequest("_m2m_size must be a positive integer")
    return min(size, M2M_MAX_SIZE)


# Most links (junction rows) listed for one related row, when the pair can
# be linked more than once. One more is fetched, to tell if there are more
M2M_LINKS_LIMIT = 10
# Text values of extra columns longer than this many characters are cut to
# this length on the table and row pages and in the JSON extras, unless
# ?_m2m_truncate=0 asks for them in full
M2M_VALUE_DISPLAY_LENGTH = 100


def m2m_full_from_request(request):
    """
    True if ?_m2m_truncate=0 asks for the values of extra columns in full.
    0 is the only value it takes.
    """
    value = request.args.get("_m2m_truncate") if request is not None else None
    if not value:
        return False
    if value != "0":
        raise BadRequest("_m2m_truncate must be 0")
    return True


def _extra_value_sql(alias, column, truncate=True):
    """
    SQL for one extra column value. JSON cannot hold binary values, so they
    are described instead, and unless ``truncate`` is false text longer than
    ``M2M_VALUE_DISPLAY_LENGTH`` characters is cut to that length.
    """
    sql = f"{alias}.{escape_sqlite(column)}"
    cut = (
        f"when typeof({sql}) = 'text' and length({sql}) > "
        f"{M2M_VALUE_DISPLAY_LENGTH} "
        f"then substr({sql}, 1, {M2M_VALUE_DISPLAY_LENGTH}) "
        if truncate
        else ""
    )
    return (
        f"case when typeof({sql}) = 'blob' "
        f"then '<Binary: ' || length({sql}) || ' bytes>' {cut}else {sql} end"
    )


def _value_cut_sql(alias, column):
    "SQL that is 1 if ``_extra_value_sql()`` cuts this value, otherwise 0"
    sql = f"{alias}.{escape_sqlite(column)}"
    return f"(typeof({sql}) = 'text' and length({sql}) > {M2M_VALUE_DISPLAY_LENGTH})"


def _through_object_sql(alias, columns, truncate=True):
    return "json_object({})".format(
        ", ".join(
            "{}, {}".format(
                "'" + column.name.replace("'", "''") + "'",
                _extra_value_sql(alias, column.name, truncate),
            )
            for column in columns
        )
    )


def _key_values_sql(alias, columns):
    """
    SQL for a JSON array of the type and value of each of ``columns``, the
    junction row's primary key, so that its row path can be built. Blobs are
    sent as hex and floats as text, so they come back exactly.
    """
    bits = []
    for column in columns:
        sql = f"{alias}.{escape_sqlite(column)}"
        bits.append(
            f"typeof({sql}), case typeof({sql}) when 'blob' then hex({sql}) "
            f"when 'real' then printf('%!.17g', {sql}) else {sql} end"
        )
    return "json_array({})".format(", ".join(bits))


def _decode_key_values(raw, columns):
    "``{column: value}`` from the result of ``_key_values_sql()``"
    values = {}
    for i, column in enumerate(columns):
        kind, value = raw[2 * i], raw[2 * i + 1]
        if kind == "blob":
            value = bytes.fromhex(value)
        elif kind == "real":
            value = float(value)
        values[column] = value
    return values


def m2m_link(datasette, db, displayed, raw):
    """
    One entry of an item's ``links``: the ``path`` and ``url`` of a junction
    row, its extra column values as ``through`` and, if any of them were
    cut, the names of those columns as ``truncated_columns``.
    """
    key_raw, through, cut = raw
    relation = displayed.relation
    pks = displayed.junction_pks
    path = path_from_row_pks(
        _decode_key_values(key_raw, pks or ["rowid"]),
        pks,
        not pks,
        typed_columns=displayed.junction_untyped,
    )
    link = {
        "path": path,
        "url": str(datasette.urls.row(db.name, relation.junction, path)),
    }
    if through is not None:
        link["through"] = through
        truncated_columns = [
            column.name
            for column, was_cut in zip(displayed.extra_columns, cut or [])
            if was_cut
        ]
        if truncated_columns:
            link["truncated_columns"] = truncated_columns
    return link


async def fetch_m2m_items(
    datasette, db, displayed, keys, size, time_limit_ms=None, full=False
):
    """
    Fetch up to ``size`` related items, and a capped count, for each value in
    ``keys`` (values of the relation's ``table_column``), using one query.

    Returns ``{key: {"total", "total_capped", "truncated", "items"}}``. Raises
    ``QueryInterrupted`` or ``sqlite3.Error`` on a timeout or error.

    Each item has ``links``, one for each junction row that links the pair,
    up to ``M2M_LINKS_LIMIT`` of them with ``"links_truncated": true`` if
    there are more, see ``m2m_link()``. If the junction table has extra
    columns each link has their values as ``through``, with long text cut to
    ``M2M_VALUE_DISPLAY_LENGTH`` characters unless ``full`` is true.
    """
    relation = displayed.relation
    keys = [key for key in dict.fromkeys(keys) if _json_key(key)]
    if not keys:
        return {}
    label_select = displayed.table_label.sql("O") if displayed.table_label else "null"
    far = escape_sqlite(relation.far_column)
    near = escape_sqlite(relation.near_column)
    junction = escape_sqlite(relation.junction)
    other = escape_sqlite(relation.other_table)
    other_column = escape_sqlite(relation.other_column)
    extra_columns = displayed.extra_columns
    # Still one query: the junction rows for each of the (at most size)
    # items shown, found through the junction's primary key or the index on
    # the pair. A unique pair has at most one junction row, so it needs no
    # order. The others are listed by the junction's primary key, or its
    # rowid if it has none: a WITHOUT ROWID table has no rowid, but always
    # has a primary key
    order = (
        ""
        if displayed.unique_pair
        else "order by "
        + ", ".join(f"J2.{escape_sqlite(c)}" for c in displayed.junction_order)
    )
    through_sql = cut_sql = "null"
    if extra_columns:
        through_sql = _through_object_sql("J2", extra_columns, truncate=not full)
        if not full:
            # Which values were cut, from the same row: no second query
            cut_sql = "json_array({})".format(
                ", ".join(_value_cut_sql("J2", c.name) for c in extra_columns)
            )
    key_sql = _key_values_sql("J2", displayed.junction_pks or ["rowid"])
    links_select = f"""(select json_group_array(json(link)) from (
              select json_array({key_sql}, {through_sql}, {cut_sql}) as link
              from {junction} J2
              where J2.{near} = page.id and J2.{far} = shown.far
              {order} limit {M2M_LINKS_LIMIT + 1}
            ))"""
    items_select = f"""(select json_group_array(
          json_array(far, label, json(links))) from (
        select shown.far as far, shown.label as label,
          {links_select} as links
        from (
          select distinct J.{far} as far, {label_select} as label
          from {junction} J left join {other} O on O.{other_column} = J.{far}
          where J.{near} = page.id and J.{far} is not null
          order by J.{far} desc limit :m2m_size
        ) shown
        order by shown.far desc
      ))"""
    sql = f"""
    with page(id) as (select value from json_each(:m2m_ids))
    select page.id as id,
      (select count(*) from (
          select distinct J.{far} from {junction} J
          where J.{near} = page.id and J.{far} is not null
          limit :m2m_count_cap
      )) as total,
      {items_select} as items
    from page
    """
    results = await db.execute(
        sql,
        {
            "m2m_ids": json.dumps(keys),
            "m2m_count_cap": M2M_COUNT_CAP + 1,
            "m2m_size": size,
        },
        custom_time_limit=time_limit_ms,
    )
    fetched = {}
    for row in results.rows:
        raw_items = json.loads(row["items"]) if row["items"] else []
        total = row["total"]
        total_capped = total > M2M_COUNT_CAP
        if total_capped:
            total = M2M_COUNT_CAP
        items = []
        for raw in raw_items:
            item = m2m_item(datasette, db, displayed, raw[0], raw[1])
            raw_links = raw[2] or []
            item["links"] = [
                m2m_link(datasette, db, displayed, raw_link)
                for raw_link in raw_links[:M2M_LINKS_LIMIT]
            ]
            if len(raw_links) > M2M_LINKS_LIMIT:
                item["links_truncated"] = True
                # Every junction row for this pair
                item["links_url"] = "{}?{}".format(
                    datasette.urls.table(db.name, relation.junction),
                    urllib.parse.urlencode(
                        {
                            f"{relation.near_column}__exact": str(row["id"]),
                            f"{relation.far_column}__exact": str(raw[0]),
                        }
                    ),
                )
            items.append(item)
        fetched[row["id"]] = {
            "total": total,
            "total_capped": total_capped,
            "truncated": total_capped or total > len(items),
            "items": items,
        }
    return fetched


def m2m_item(datasette, db, displayed, value, label):
    relation = displayed.relation
    if displayed.other_column_is_pk:
        url = datasette.urls.row(
            db.name,
            relation.other_table,
            encode_key_value(value, displayed.other_column_typed),
        )
    else:
        column = relation.other_column
        if column.startswith("_"):
            column += "__exact"
        url = f"{datasette.urls.table(db.name, relation.other_table)}?{urllib.parse.urlencode({column: str(value)})}"
    return {
        "value": value,
        "label": label if label not in (None, "") else str(value),
        "url": str(url),
    }


def _exact_filter_key(column):
    """
    The query string key that filters a table to rows where ``column``
    equals a value: the column name, or ``column__exact`` if the name alone
    would be read as something else, a special argument or a lookup
    """
    if column.startswith("_") or "__" in column:
        return f"{column}__exact"
    return column


def m2m_junction_rows_url(datasette, db, displayed, key):
    """
    The junction table filtered to the links of one row: those whose near
    column holds ``key``, that row's value of the linking column
    """
    relation = displayed.relation
    table_url = datasette.urls.table(db.name, relation.junction)
    query = urllib.parse.urlencode({_exact_filter_key(relation.near_column): str(key)})
    return f"{table_url}?{query}"


def m2m_see_all_url(datasette, db, displayed, key):
    return f"{datasette.urls.table(db.name, displayed.relation.other_table)}?{urllib.parse.urlencode({m2m_filter_key(displayed.reverse_name): str(key)})}"


def m2m_relation_info(datasette, db, displayed):
    relation = displayed.relation
    return {
        "name": displayed.name,
        "label": displayed.label,
        "junction": relation.junction,
        # The whole junction table. Relationships are only shown to actors
        # who can view it, so this is always a page they can see
        "junction_url": str(datasette.urls.table(db.name, relation.junction)),
        "table": relation.other_table,
        "column": relation.far_column,
        "other_column": relation.other_column,
        "near_column": relation.near_column,
        "label_column": displayed.label_column,
        # The other table's label template, if its label combines several
        # columns, in which case label_column is null
        "label_template": (
            displayed.table_label.template if displayed.table_label else None
        ),
        "can_add": displayed.can_add,
        "can_remove": displayed.can_remove,
        "can_update": displayed.can_update,
        # A new row of the other table can be created from its label and
        # linked, by an add item like {"create": {create_label_column: ...}}
        "can_create": displayed.can_create,
        "create_label_column": (
            displayed.create_label_column if displayed.can_create else None
        ),
        "extra_columns": displayed.extra_column_infos,
        "unique_pair": displayed.unique_pair,
        "junction_kind": displayed.junction_kind,
        # The extra columns whose values are shown in each related row's
        # pill
        "pill_columns": displayed.pill_columns,
        # How many other extra columns there are, shown as "+N" in pills
        "pill_columns_more": displayed.pill_columns_more,
        "pill_columns_error": displayed.pill_columns_error,
    }


def m2m_relation_metadata(datasette, db, displayed):
    """
    ``m2m_relation_info()`` plus ``other_column_is_pk`` and
    ``autocomplete_url``: what the ``m2m`` extra says about a relationship,
    apart from its ``rows``.
    """
    info = m2m_relation_info(datasette, db, displayed)
    other_table_url = datasette.urls.table(db.name, displayed.relation.other_table)
    info["other_column_is_pk"] = displayed.other_column_is_pk
    # Searches the other table for rows to link, see the editing UI
    info["autocomplete_url"] = (
        f"{other_table_url}/-/autocomplete" if displayed.other_column_is_pk else None
    )
    return info


async def m2m_data_for_rows(
    datasette,
    request,
    db,
    table,
    rows,
    pks,
    size,
    row_paths=None,
    displayed_relations=None,
    full=False,
):
    """
    The data for the ``m2m`` extra: ``{name: {...relation info, "timed_out",
    "rows": {row_path: {...}}}}`` for the displayed relationships of
    ``table``, for the given rows. ``row_paths`` is a list of the row path
    for each row - computed from ``pks`` if not provided. Long text values
    of extra columns are cut unless ``full`` is true, see
    ``fetch_m2m_items()``.
    """
    if not m2m_display_available():
        return M2MUnavailable(M2M_NEEDS_JSON)
    if displayed_relations is None:
        displayed_relations = await displayed_m2m_relations_for_table(
            datasette, request, db.name, table
        )
    if not displayed_relations:
        return {}
    if row_paths is None:
        typed_pks = untyped_columns(await db.table_column_details(table))
        rowid_col = "rowid" if pks else await db.rowid_column(table)
        row_paths = row_paths_for_rows(rows, pks, typed_pks, rowid_column=rowid_col)
    data = {}
    # Linking columns that the rows do not include, such as a slug hidden
    # by ?_nocol=, read by primary key: {column: [value for each row]}
    hidden_columns = await _linking_values_for_rows(
        db,
        table,
        rows,
        pks,
        {
            displayed.relation.table_column
            for displayed in displayed_relations
            if rows and not _row_has_column(rows[0], displayed.relation.table_column)
        },
    )
    for displayed in displayed_relations:
        relation = displayed.relation
        info = m2m_relation_metadata(datasette, db, displayed)
        info["timed_out"] = False
        info["error"] = None
        info["rows"] = {}
        keys_by_path = {}
        hidden_values = hidden_columns.get(relation.table_column)
        for i, (row, row_path) in enumerate(zip(rows, row_paths)):
            if hidden_values is not None:
                key = hidden_values[i]
            else:
                key = _row_key_value(row, relation.table_column)
            if key is not None and _json_key(key):
                keys_by_path[row_path] = key
        fetched = {}
        try:
            fetched = await fetch_m2m_items(
                datasette,
                db,
                displayed,
                list(keys_by_path.values()),
                size,
                time_limit_ms=relationship_time_left_ms(datasette, request),
                full=full,
            )
        except QueryInterrupted:
            info["timed_out"] = True
        except sqlite3.Error as e:
            info["error"] = str(e)
        if not info["timed_out"] and not info["error"]:
            for row_path, key in keys_by_path.items():
                entry = fetched.get(key) or {
                    "total": 0,
                    "total_capped": False,
                    "truncated": False,
                    "items": [],
                }
                entry["url"] = m2m_see_all_url(datasette, db, displayed, key)
                # The junction table rows that link this row
                entry["junction_rows_url"] = m2m_junction_rows_url(
                    datasette, db, displayed, key
                )
                info["rows"][row_path] = entry
        data[displayed.name] = info
    return data


def row_paths_for_rows(rows, pks, typed_pks, rowid_column="rowid"):
    return [
        (
            None
            if not pks and rowid_column is None
            else path_from_row_pks(
                row, pks, not pks, typed_columns=typed_pks, rowid_column=rowid_column
            )
        )
        for row in rows
    ]


def _single_exact_m2m_filter(request):
    "``(name, value)`` if the request has exactly one ``_m2m.NAME=value`` filter"
    found = []
    for key in request.args:
        parsed = parse_m2m_key(key)
        if parsed is None:
            continue
        found.append((key, parsed))
    if len(found) != 1:
        return None
    key, (junction, far_column, lookup) = found[0]
    values = request.args.getlist(key)
    if lookup != "exact" or len(values) != 1:
        return None
    return junction, far_column, values[0]


async def m2m_through_for_rows(datasette, request, db, table, rows, pks):
    """
    The ``m2m_through`` extra. When the table is filtered by exactly one
    ``?_m2m.J=value`` filter each row matches junction rows with that value.
    Returns ``{"relationship": J, "rows": {row_path: {"links": [...],
    "links_truncated": bool}}}``, with one link for each of those junction
    rows - at most ``M2M_LINKS_LIMIT`` of them - holding its ``path``,
    ``url`` and payload columns as ``through``: the junction's columns other
    than its two foreign keys and an integer primary key. ``rows`` has the
    same row paths as the ``m2m`` extra. Returns None if there is no such
    filter or no payload columns.
    """
    found = _single_exact_m2m_filter(request)
    if found is None:
        return None
    if not m2m_display_available():
        return M2MThroughUnavailable(
            "Could not read the junction rows for m2m_through: it needs "
            "SQLite's JSON functions, which this build of SQLite does not have"
        )
    junction, far_column, value = found
    relation = await resolve_m2m_relation(
        datasette, request, db.name, table, junction, far_column
    )
    payload = [c.name for c in await junction_extra_columns(db, relation)]
    if not payload:
        return None
    unique_pair = await junction_pair_is_unique(db, relation)
    junction_pks = await db.primary_keys(junction)
    junction_untyped = untyped_columns(await db.table_column_details(junction))
    key_columns = junction_pks or ["rowid"]
    # The linking column is read by primary key if ?_col= or ?_nocol= left
    # it out of the rows, as for the m2m extra
    hidden = await _linking_values_for_rows(
        db,
        table,
        rows,
        pks,
        (
            {relation.table_column}
            if rows and not _row_has_column(rows[0], relation.table_column)
            else set()
        ),
    )
    keys = hidden.get(relation.table_column) or [
        _row_key_value(row, relation.table_column) for row in rows
    ]
    typed_pks = untyped_columns(await db.table_column_details(table))
    rowid_col = "rowid" if pks else await db.rowid_column(table)
    keys_by_path = {
        row_path: key
        for row_path, key in zip(
            row_paths_for_rows(rows, pks, typed_pks, rowid_column=rowid_col), keys
        )
        if key is not None and _json_key(key)
    }
    json_keys = list(dict.fromkeys(keys_by_path.values()))
    far_sql = " or ".join(
        f"{escape_sqlite(relation.far_column)} = {placeholder}"
        for placeholder in relation.value_placeholders("m2m_value", value)
    )
    order = ", ".join(escape_sqlite(c) for c in await _junction_order(db, relation))
    near = escape_sqlite(relation.near_column)
    # For a pair that can be linked more than once, at most M2M_LINKS_LIMIT
    # junction rows per row (plus one, to tell that there are more), as
    # for the links of the m2m extra
    sql = (
        "select * from (select {near} as m2m_near, {key_columns}, {payload}, "
        "row_number() over (partition by {near} order by {order}) as m2m_n "
        "from {junction} where {near} in (select value from "
        "json_each(:m2m_ids)) and ({far_sql})) "
        "where m2m_n <= :m2m_limit order by m2m_near, m2m_n"
    ).format(
        order=order,
        near=near,
        key_columns=", ".join(
            f"{escape_sqlite(c)} as m2m_key_{i}" for i, c in enumerate(key_columns)
        ),
        # Aliased, so no column of the junction can clash with the others
        payload=", ".join(
            f"{escape_sqlite(c)} as m2m_payload_{i}" for i, c in enumerate(payload)
        ),
        junction=escape_sqlite(junction),
        far_sql=far_sql,
    )
    links_by_key = {}
    truncated = set()
    if json_keys:
        try:
            results = await db.execute(
                sql,
                {
                    "m2m_ids": json.dumps(json_keys),
                    "m2m_value": value,
                    "m2m_limit": 1 if unique_pair else M2M_LINKS_LIMIT + 1,
                },
                custom_time_limit=relationship_time_left_ms(datasette, request),
            )
        except QueryInterrupted:
            return M2MThroughUnavailable(
                "Could not read the junction rows for m2m_through: it took too long"
            )
        except sqlite3.Error as e:
            return M2MThroughUnavailable(
                f"Could not read the junction rows for m2m_through: {e}"
            )
        for row in results.rows:
            if row["m2m_n"] > M2M_LINKS_LIMIT:
                truncated.add(row["m2m_near"])
                continue
            path = path_from_row_pks(
                {c: row[f"m2m_key_{i}"] for i, c in enumerate(key_columns)},
                junction_pks,
                not junction_pks,
                typed_columns=junction_untyped,
            )
            # Every junction row for the pair, in primary key order
            links_by_key.setdefault(row["m2m_near"], []).append(
                {
                    "path": path,
                    "url": str(datasette.urls.row(db.name, junction, path)),
                    "through": {
                        c: row[f"m2m_payload_{i}"] for i, c in enumerate(payload)
                    },
                }
            )
    return {
        "relationship": relation.name,
        "rows": {
            row_path: {
                "links": links_by_key.get(key, []),
                "links_truncated": key in truncated,
            }
            for row_path, key in keys_by_path.items()
        },
    }


class M2MThroughUnavailable(dict):
    """
    The value of the ``m2m_through`` extra when reading the junction rows
    timed out or failed: ``{}``, like the ``m2m`` extra when it fails, with
    ``error`` reported as a top-level ``m2m_through_error`` key.
    """

    def __init__(self, error):
        super().__init__()
        self.error = error


# ---------------------------------------------------------------------------
# Many-to-many filters in the table page filter form
# ---------------------------------------------------------------------------

# Operators offered for a related table in the filter form, matching the
# lookups accepted by ?_m2m.NAME__lookup=
M2M_FILTER_LOOKUPS = (
    ("exact", "has"),
    ("not", "does not have"),
    ("in", "has any of"),
    ("notin", "has none of"),
)


async def m2m_value_labels(datasette, request, database, relation, values):
    """
    ``{str(value): label}`` for values of the junction's far column, from
    the other table's label column, if the actor can see that table
    """
    expanded = await datasette.expand_foreign_keys(
        request.actor if request is not None else None,
        database,
        relation.junction,
        relation.far_column,
        values,
    )
    return {str(value): str(label) for (_, value), label in expanded.items()}


def _relation_identity(relation):
    return (relation.junction, relation.near_column, relation.far_column)


async def _m2m_filter_relation_entry(datasette, request, db, relation, label=None):
    if label is None:
        label = relation.other_table
        if _same_table(relation.table, relation.other_table):
            label = f"{relation.other_table} ({relation.far_column})"
    autocomplete_url = None
    if (
        relation.other_column is not None
        and await db.table_exists(relation.other_table)
        and await db.primary_keys(relation.other_table) == [relation.other_column]
        and await datasette.allowed_check(
            action="view-table",
            resource=TableResource(database=db.name, table=relation.other_table),
            actor=request.actor if request is not None else None,
        )
    ):
        autocomplete_url = (
            f"{datasette.urls.table(db.name, relation.other_table)}/-/autocomplete"
        )
    return {
        "name": relation.name,
        "value": M2M_PREFIX + relation.name,
        "label": f"{label} (via {relation.junction})",
        "junction": relation.junction,
        "table": relation.other_table,
        "autocomplete_url": autocomplete_url,
    }


async def m2m_filter_ui(datasette, request, database, table):
    """
    Data for the many-to-many rows in the table page filter form:

    - ``relations``: the relationships that can be chosen in the column
      select, the automatically displayed ones first, then every other
      relationship ``m2m_relations_for_table()`` finds for this actor
    - ``rows``: one per ``?_m2m.NAME[__lookup]=value`` pair in the request,
      with ``relation``, ``lookup``, ``value`` and, for ``exact`` and ``not``,
      the other row's ``label`` (or None)
    - ``lookups``: ``(lookup, display)`` pairs for the operator select

    Raises ``BadRequest`` for an ``_m2m.`` filter the actor cannot use, just
    as the filter itself does.
    """
    db = datasette.get_database(database)
    empty = {"relations": [], "rows": [], "lookups": list(M2M_FILTER_LOOKUPS)}
    if not await db.table_exists(table):
        return empty
    entries = {}
    for displayed in await displayed_m2m_relations_for_table(
        datasette, request, database, table
    ):
        identity = _relation_identity(displayed.relation)
        if identity not in entries:
            entries[identity] = await _m2m_filter_relation_entry(
                datasette, request, db, displayed.relation, label=displayed.label
            )
    for relation in await m2m_relations_for_table(datasette, request, database, table):
        identity = _relation_identity(relation)
        if identity not in entries:
            entries[identity] = await _m2m_filter_relation_entry(
                datasette, request, db, relation
            )

    rows = []
    for key in request.args:
        parsed = parse_m2m_key(key)
        if parsed is None:
            continue
        junction, far_column, lookup = parsed
        relation = await resolve_m2m_relation(
            datasette, request, database, table, junction, far_column
        )
        identity = _relation_identity(relation)
        if identity not in entries:
            # For example a self-referential junction table that is not
            # displayed because of the m2m table configuration
            entries[identity] = await _m2m_filter_relation_entry(
                datasette, request, db, relation
            )
        values = request.args.getlist(key)
        for value in values:
            # The keys in the value: several for has any of and has none of
            keys = [value]
            if lookup in ("in", "notin"):
                if value.startswith("["):
                    try:
                        keys = [str(v) for v in json.loads(value)]
                    except (ValueError, TypeError):
                        keys = []
                else:
                    keys = [v.strip() for v in value.split(",")]
            labels = await m2m_value_labels(
                datasette, request, database, relation, keys
            )
            label = labels.get(value)
            rows.append(
                {
                    "relation": entries[identity],
                    "lookup": lookup,
                    "value": value,
                    "label": label if label not in (None, "", value) else None,
                    "labels": labels,
                }
            )
    return {
        "relations": list(entries.values()),
        "rows": rows,
        "lookups": list(M2M_FILTER_LOOKUPS),
    }
