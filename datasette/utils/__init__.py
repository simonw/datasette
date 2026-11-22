import asyncio
import base64
import binascii
import copy
import dataclasses
import hashlib
import importlib.machinery
import importlib.util
import inspect
import json
import math
import os
import re
import secrets
import shlex
import shutil
import tempfile
import time
import types
import typing
import urllib
from collections import Counter
from collections.abc import Iterable
from contextlib import contextmanager
from shutil import copytree

import click
import markupsafe
import mergedeep
import yaml

from ..rows import Column, Columns, Row
from ..version import __version__
from .sqlite import _fts_external_content_table, sqlite3, supports_table_xinfo

if typing.TYPE_CHECKING:
    from datasette.database import Database
    from datasette.permissions import Resource


functions_marked_as_documented = []


def documented(fn=None, *, label=None):
    def decorate(fn):
        fn._datasette_docs_label = label or f"internals_utils_{fn.__name__}"
        functions_marked_as_documented.append(fn)
        return fn

    if fn is None:
        return decorate
    return decorate(fn)


@documented
@dataclasses.dataclass
class PaginatedResources:
    """
    A page of results returned by :ref:`datasette.allowed_resources() <datasette_allowed_resources>`.

    - ``.resources`` - list of ``Resource`` objects for the current page
    - ``.next`` - keyset token for the next page, or ``None`` if there are no more results
    - ``async for resource in page.all()`` - iterate over every resource across all pages
    """

    resources: list["Resource"]
    next: str | None  # Keyset token for next page (None if no more results)
    _datasette: typing.Any = dataclasses.field(default=None, repr=False)
    _action: str = dataclasses.field(default=None, repr=False)
    _actor: typing.Any = dataclasses.field(default=None, repr=False)
    _parent: str | None = dataclasses.field(default=None, repr=False)
    _include_is_private: bool = dataclasses.field(default=False, repr=False)
    _include_reasons: bool = dataclasses.field(default=False, repr=False)
    _limit: int = dataclasses.field(default=100, repr=False)

    async def all(self):
        """
        Async generator that yields all resources across all pages.

        Automatically handles pagination under the hood. This is useful when you need
        to iterate through all results without manually managing pagination tokens.

        Yields:
            Resource objects one at a time

        Example:
            page = await datasette.allowed_resources("view-table", actor)
            async for table in page.all():
                print(f"{table.parent}/{table.child}")
        """
        # Yield all resources from current page
        for resource in self.resources:
            yield resource

        # Continue fetching subsequent pages if there are more
        next_token = self.next
        while next_token:
            page = await self._datasette.allowed_resources(
                self._action,
                self._actor,
                parent=self._parent,
                include_is_private=self._include_is_private,
                include_reasons=self._include_reasons,
                limit=self._limit,
                next=next_token,
            )
            for resource in page.resources:
                yield resource
            next_token = page.next


# From https://www.sqlite.org/lang_keywords.html
reserved_words = {
    "abort",
    "action",
    "add",
    "after",
    "all",
    "alter",
    "analyze",
    "and",
    "as",
    "asc",
    "attach",
    "autoincrement",
    "before",
    "begin",
    "between",
    "by",
    "cascade",
    "case",
    "cast",
    "check",
    "collate",
    "column",
    "commit",
    "conflict",
    "constraint",
    "create",
    "cross",
    "current_date",
    "current_time",
    "current_timestamp",
    "database",
    "default",
    "deferrable",
    "deferred",
    "delete",
    "desc",
    "detach",
    "distinct",
    "drop",
    "each",
    "else",
    "end",
    "escape",
    "except",
    "exclusive",
    "exists",
    "explain",
    "fail",
    "for",
    "foreign",
    "from",
    "full",
    "glob",
    "group",
    "having",
    "if",
    "ignore",
    "immediate",
    "in",
    "index",
    "indexed",
    "initially",
    "inner",
    "insert",
    "instead",
    "intersect",
    "into",
    "is",
    "isnull",
    "join",
    "key",
    "left",
    "like",
    "limit",
    "match",
    "natural",
    "no",
    "not",
    "notnull",
    "null",
    "of",
    "offset",
    "on",
    "or",
    "order",
    "outer",
    "plan",
    "pragma",
    "primary",
    "query",
    "raise",
    "recursive",
    "references",
    "regexp",
    "reindex",
    "release",
    "rename",
    "replace",
    "restrict",
    "right",
    "rollback",
    "row",
    "savepoint",
    "select",
    "set",
    "table",
    "temp",
    "temporary",
    "then",
    "to",
    "transaction",
    "trigger",
    "union",
    "unique",
    "update",
    "using",
    "vacuum",
    "values",
    "view",
    "virtual",
    "when",
    "where",
    "with",
    "without",
}

APT_GET_DOCKERFILE_EXTRAS = r"""
RUN apt-get update && \
    apt-get install -y {} && \
    rm -rf /var/lib/apt/lists/*
"""

# Can replace with sqlite-utils when I add that dependency
SPATIALITE_PATHS = (
    "/usr/lib/x86_64-linux-gnu/mod_spatialite.so",
    "/usr/local/lib/mod_spatialite.dylib",
    "/usr/local/lib/mod_spatialite.so",
    "/opt/homebrew/lib/mod_spatialite.dylib",
)
# Used to display /-/versions.json SpatiaLite information
SPATIALITE_FUNCTIONS = (
    "spatialite_version",
    "spatialite_target_cpu",
    "check_strict_sql_quoting",
    "freexl_version",
    "proj_version",
    "geos_version",
    "rttopo_version",
    "libxml2_version",
    "HasIconv",
    "HasMathSQL",
    "HasGeoCallbacks",
    "HasProj",
    "HasProj6",
    "HasGeos",
    "HasGeosAdvanced",
    "HasGeosTrunk",
    "HasGeosReentrant",
    "HasGeosOnlyReentrant",
    "HasMiniZip",
    "HasRtTopo",
    "HasLibXML2",
    "HasEpsg",
    "HasFreeXL",
    "HasGeoPackage",
    "HasGCP",
    "HasTopology",
    "HasKNN",
    "HasRouting",
)
# Length of hash subset used in hashed URLs:
HASH_LENGTH = 7


@documented
async def await_me_maybe(value: typing.Any) -> typing.Any:
    "If value is callable, call it. If awaitable, await it. Otherwise return it."
    if callable(value):
        value = value()
    if asyncio.iscoroutine(value):
        value = await value
    return value


CONFIRM_MUST_BE_BOOLEAN = "confirm must be true or false"


def confirm_from_json(data):
    """
    For the drop APIs: ``True`` if ``data["confirm"]`` is the JSON boolean
    ``true``, ``False`` if it is ``false`` or missing (or ``data`` is not a
    dictionary). Any other value raises ``ValueError`` with
    ``CONFIRM_MUST_BE_BOOLEAN``, so that a value such as ``"false"`` cannot
    confirm a drop by being truthy.
    """
    if not isinstance(data, dict) or "confirm" not in data:
        return False
    confirm = data["confirm"]
    if confirm is True or confirm is False:
        return confirm
    raise ValueError(CONFIRM_MUST_BE_BOOLEAN)


def urlsafe_components(token):
    """Splits token on commas and tilde-decodes each component"""
    return [tilde_decode(b) for b in token.split(",")]


# Markers used by encode_key_value(). Tilde-encoding never emits a raw "$" or
# ":" - they become ~24 and ~3A - so none of these can be mistaken for text.
_KEY_NULL = "$null"
_KEY_EMPTY = "$empty"


def encode_key_value(value, typed=False):
    """Encode one primary key or sort value for use in a row URL or a
    ``?_next=`` pagination cursor. decode_key_value() reverses it.

    - ``None`` is ``$null`` and the empty string is ``$empty``
    - bytes are ``b:`` followed by hex
    - text is tilde-encoded
    - integers and floats are tilde-encoded as text, unless ``typed`` is true
      in which case they are ``i:345`` and ``f:`` followed by float.hex()

    A number encoded as text only finds its row if SQLite converts the text
    back to a number, which it does for a column with a declared type of
    integer, real, numeric or text. Pass ``typed=True`` for a column SQLite
    will not convert for - see untyped_columns().
    """
    if value is None:
        return _KEY_NULL
    if isinstance(value, bytes):
        return f"b:{value.hex()}"
    if typed and isinstance(value, int):
        return f"i:{value}"
    if typed and isinstance(value, float):
        # float.hex() writes positive exponents as "p+1". A raw "+" in a query
        # string decodes to a space, so drop it - float.fromhex() accepts "p1".
        # The "." is tilde-encoded so a row URL does not read it as the start
        # of a .json style format extension.
        return "f:" + tilde_encode(value.hex().replace("+", ""))
    value = str(value)
    if value == "":
        return _KEY_EMPTY
    return tilde_encode(value)


def decode_key_value(component):
    """Decode a value encoded by encode_key_value(). Text comes back as a
    string, typed values as None, int, float or bytes.

    Raises ValueError if a typed value is malformed."""
    if component == _KEY_NULL:
        return None
    if component == _KEY_EMPTY:
        return ""
    # Typed values are not tilde-encoded, so check for them before tilde_decode()
    try:
        if component.startswith("i:"):
            number = int(component[2:])
            if not -(2**63) <= number < 2**63:
                raise ValueError
            return number
        if component.startswith("f:"):
            # Not tilde_decode(), which would turn the "+" of "p+1" into a space
            number = float.fromhex(component[2:].replace("~2E", "."))
            if math.isnan(number):
                raise ValueError
            return number
        if component.startswith("b:"):
            return bytes.fromhex(component[2:])
    except OverflowError:
        raise ValueError(component)
    return tilde_decode(component)


def key_value_display(value):
    """A primary key value as text for people to read, in a link or a
    message. Binary values are shown as hex, labelled as binary."""
    if isinstance(value, bytes):
        return f"binary {value.hex()}"
    return str(value)


def decode_key_path(path):
    "Split a row path on commas and decode_key_value() each component"
    return [decode_key_value(component) for component in path.split(",")]


def untyped_columns(columns):
    """Names of the columns SQLite will not convert a text value for: those
    declared with no type, or as a blob. ``columns`` is the result of
    ``await db.table_column_details(table)``."""
    from datasette.column_types import SQLiteType

    return frozenset(
        column.name
        for column in columns
        if SQLiteType.from_declared_type(column.type) is SQLiteType.BLOB
    )


ROWID_COLUMN_NAMES = ("rowid", "_rowid_", "oid")


def rowid_column_name(columns) -> str | None:
    """Return the first SQLite rowid alias not shadowed by a real column of the
    table, or None if all three (rowid, _rowid_, oid) are already real columns."""
    lower = {column.lower() for column in columns}
    for name in ROWID_COLUMN_NAMES:
        if name not in lower:
            return name
    return None


def rowid_select_expr(rowid_col: str) -> str:
    """SQL SELECT expression for a table's rowid alias.

    SQLite reports ``_rowid_`` and ``oid`` as ``rowid`` in cursor.description
    unless aliased, which would collide with a real ``rowid`` column.
    """
    return rowid_col if rowid_col == "rowid" else f"{rowid_col} as {rowid_col}"


def path_from_row_pks(
    row, pks, use_rowid, quote=True, typed_columns=(), rowid_column="rowid"
):
    """Generate a unique identifier for a row from its primary keys, encoded
    for use in a URL unless ``quote`` is false.

    ``typed_columns`` are the primary key columns that need their integers and
    floats encoded with a type - see untyped_columns()."""
    if use_rowid:
        pks = [rowid_column]
    values = [
        (pk, row[pk]["value"] if isinstance(row[pk], dict) else row[pk]) for pk in pks
    ]
    if quote:
        bits = [encode_key_value(value, pk in typed_columns) for pk, value in values]
    else:
        bits = [key_value_display(value) for _, value in values]

    return ",".join(bits)


def row_has_null_primary_key(row, pks):
    """True if any of the row's primary key values are null.

    SQLite allows null primary keys in rowid tables, and allows several rows
    to share one, so such a row has no identifier that can be used to link to
    it, edit it or delete it."""
    for pk in pks:
        value = row[pk]
        if isinstance(value, dict):
            value = value["value"]
        if value is None:
            return True
    return False


def compound_keys_at_or_before_sql(pks, start_index=0):
    # The inverse of compound_keys_after_sql(): rows up to and including the
    # cursor. Written out directly, rather than as "not (...after...)", so
    # SQLite can answer it with a range search on the primary key index.
    # For pk1/pk2/pk3 returns:
    #
    # ([pk1] < :p0)
    #   or
    # ([pk1] = :p0 and [pk2] < :p1)
    #   or
    # ([pk1] = :p0 and [pk2] = :p1 and [pk3] <= :p2)
    or_clauses = []
    for i, pk in enumerate(pks):
        and_clauses = [
            f"{escape_sqlite(earlier)} = :p{j + start_index}"
            for j, earlier in enumerate(pks[:i])
        ]
        op = "<=" if i == len(pks) - 1 else "<"
        and_clauses.append(f"{escape_sqlite(pk)} {op} :p{i + start_index}")
        or_clauses.append(f"({' and '.join(and_clauses)})")
    return "({})".format("\n  or\n".join(or_clauses))


def compound_keys_after_sql(pks, start_index=0):
    # Implementation of keyset pagination
    # See https://github.com/simonw/datasette/issues/190
    # For pk1/pk2/pk3 returns:
    #
    # ([pk1] > :p0)
    #   or
    # ([pk1] = :p0 and [pk2] > :p1)
    #   or
    # ([pk1] = :p0 and [pk2] = :p1 and [pk3] > :p2)
    or_clauses = []
    pks_left = pks[:]
    while pks_left:
        and_clauses = []
        last = pks_left[-1]
        rest = pks_left[:-1]
        and_clauses = [
            f"{escape_sqlite(pk)} = :p{i + start_index}" for i, pk in enumerate(rest)
        ]
        and_clauses.append(f"{escape_sqlite(last)} > :p{len(rest) + start_index}")
        or_clauses.append(f"({' and '.join(and_clauses)})")
        pks_left.pop()
    or_clauses.reverse()
    return "({})".format("\n  or\n".join(or_clauses))


@documented
class CustomJSONEncoder(json.JSONEncoder):
    """
    The CustomJSONEncoder class handles serialization for objects commonly used by Datasette,
    including SQLite cursors and binary blobs. Datasette uses it internally to serve .json endpoints,
    and plugins that return JSON can use it to match Datasette's own handling.

    Built-in types (text, numbers, lists, etc) are encoded the same as Python's built-in ``json`` module.

    - ``datasette.Row`` and ``sqlite3.Row`` become a tuple
    - ``sqlite3.Cursor`` becomes a list

    Binary blobs are encoded as an object, with the actual data base64-encoded,
    like so: ::

        {
            "$base64": True,
            "encoded": ...,
        }

    Example: https://latest.datasette.io/fixtures/binary_data.json
    """

    def default(self, obj):
        if isinstance(obj, (Row, sqlite3.Row)):
            return tuple(obj)
        if isinstance(obj, sqlite3.Cursor):
            return list(obj)
        if isinstance(obj, bytes):
            return {
                "$base64": True,
                "encoded": base64.b64encode(obj).decode("latin1"),
            }
        return json.JSONEncoder.default(self, obj)


class WriteJsonValueError(ValueError):
    pass


def decode_write_json_cell(value):
    if not isinstance(value, dict):
        return value
    keys = set(value.keys())
    if keys == {"$raw"}:
        return value["$raw"]
    if keys == {"$base64", "encoded"} and value.get("$base64") is True:
        encoded = value["encoded"]
        if not isinstance(encoded, str):
            raise WriteJsonValueError("$base64 encoded value must be a string")
        try:
            return base64.b64decode(encoded, validate=True)
        except binascii.Error as ex:
            raise WriteJsonValueError("Invalid $base64 encoded value") from ex
    return value


def decode_write_json_row(row):
    return {key: decode_write_json_cell(value) for key, value in row.items()}


def decode_write_json_rows(rows):
    return [decode_write_json_row(row) for row in rows]


@contextmanager
def sqlite_timelimit(conn, ms):
    deadline = time.perf_counter() + (ms / 1000)
    # n is the number of SQLite virtual machine instructions that will be
    # executed between each check. It takes about 0.08ms to execute 1000.
    # https://github.com/simonw/datasette/issues/1679
    n = 1000
    if ms <= 20:
        # This mainly happens while executing our test suite
        n = 1

    def handler():
        if time.perf_counter() >= deadline:
            # Returning 1 terminates the query with an error
            return 1

    conn.set_progress_handler(handler, n)
    try:
        yield
    finally:
        conn.set_progress_handler(None, n)


class InvalidSql(Exception):
    pass


# Allow SQL to start with a /* */ or -- comment
comment_re = (
    # Start of string, then any amount of whitespace
    r"^\s*("
    +
    # Comment that starts with -- and ends at a newline
    r"(?:\-\-.*?\n\s*)"
    +
    # Comment that starts with /* and ends with */ - but does not have */ in it
    r"|(?:\/\*((?!\*\/)[\s\S])*\*\/)"
    +
    # Whitespace
    r"\s*)*\s*"
)

allowed_sql_res = [
    re.compile(comment_re + r"select\b"),
    re.compile(comment_re + r"explain\s+select\b"),
    re.compile(comment_re + r"explain\s+query\s+plan\s+select\b"),
    re.compile(comment_re + r"with\b"),
    re.compile(comment_re + r"explain\s+with\b"),
    re.compile(comment_re + r"explain\s+query\s+plan\s+with\b"),
    # EXPLAIN compiles a write statement without running it, so these are
    # read-only. Queries still run on a read-only connection regardless.
    re.compile(
        comment_re + r"explain\s+(?:query\s+plan\s+)?(?:insert|update|delete|replace)\b"
    ),
]

allowed_pragmas = (
    "database_list",
    "foreign_key_list",
    "function_list",
    "index_info",
    "index_list",
    "index_xinfo",
    "page_count",
    "max_page_count",
    "page_size",
    "schema_version",
    "table_info",
    "table_xinfo",
    "table_list",
)
disallawed_sql_res = [
    (
        re.compile(f"pragma(?!_({'|'.join(allowed_pragmas)}))"),
        "Statement contained a disallowed PRAGMA. Allowed pragma functions are {}".format(
            ", ".join(f"pragma_{pragma}()" for pragma in allowed_pragmas)
        ),
    )
]


def validate_sql_select(sql):
    sql = "\n".join(
        line for line in sql.split("\n") if not line.strip().startswith("--")
    )
    sql = sql.strip().lower()
    if not any(r.match(sql) for r in allowed_sql_res):
        raise InvalidSql("Statement must be a SELECT")
    for r, msg in disallawed_sql_res:
        if r.search(sql):
            raise InvalidSql(msg)


def request_route_path(request):
    """
    The request path with any ``base_url`` prefix removed by the router.

    Use this for paths that will go through ``datasette.urls.path()``, so
    ``base_url`` is applied exactly once whether or not a proxy stripped it
    from the request. ``datasette.urls.modify(request)`` does this for you.
    """
    return request.scope.get("route_path") or request.path


def _expand_pairs(args):
    # Accepts a dictionary or an iterable of (key, value) pairs. A list or
    # tuple value stands for several values of the same key.
    if args is None:
        return []
    if isinstance(args, dict):
        args = args.items()
    pairs = []
    for key, value in args:
        if isinstance(value, (list, tuple)):
            pairs.extend((key, item) for item in value)
        else:
            pairs.append((key, value))
    return pairs


@documented
def modify_query_string(
    query_string: str, *, add=None, replace=None, remove=None
) -> str:
    """
    Return ``query_string`` with the given changes applied, in this order:

    - ``remove`` - a key, or an iterable of keys and ``(key, value)`` pairs,
      or a dictionary of ``{key: value}``. A key removes every value for that
      key, a pair removes only that exact value.
    - ``replace`` - dictionary or pairs. Existing values for each key are
      dropped and the new value is used instead. ``None`` removes the key.
    - ``add`` - dictionary or pairs, appended without touching existing values.

    Blank values such as ``?name=`` are preserved. Existing arguments are only
    re-encoded if something is removed or replaced. This is the implementation
    behind :ref:`datasette.urls.modify() <internals_datasette_urls>`.
    """
    remove_keys = set()
    remove_pairs = set()
    if isinstance(remove, str):
        remove_keys.add(remove)
    elif isinstance(remove, dict):
        remove_pairs.update((k, str(v)) for k, v in _expand_pairs(remove))
    elif remove is not None:
        for item in remove:
            if isinstance(item, str):
                remove_keys.add(item)
            else:
                key, value = item
                remove_pairs.add((key, str(value)))
    replace = _expand_pairs(replace)
    remove_keys.update(key for key, _ in replace)
    new_pairs = [
        (key, value) for key, value in replace + _expand_pairs(add) if value is not None
    ]
    if remove_keys or remove_pairs:
        pairs = [
            (key, value)
            for key, value in urllib.parse.parse_qsl(
                query_string, keep_blank_values=True
            )
            if key not in remove_keys and (key, value) not in remove_pairs
        ]
        return urllib.parse.urlencode(pairs + new_pairs)
    # Nothing to take out, so leave the existing query string exactly as it is
    return "&".join(
        bit for bit in (query_string, urllib.parse.urlencode(new_pairs)) if bit
    )


_css_re = re.compile(r"""['"\n\\]""")
_boring_keyword_re = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def escape_css_string(s):
    return _css_re.sub(
        lambda m: "\\" + (f"{ord(m.group()):X}".zfill(6)),
        s.replace("\r\n", "\n"),
    )


@documented
def escape_sqlite(s: str) -> str:
    """
    Escape a table or column name so it can be safely included in a SQL query.

    Returns the identifier unchanged if it is a plain word that is not a
    SQLite reserved word, otherwise wraps it in double quotes with any
    embedded double quotes doubled up.

    e.g. ``escape_sqlite("my table")`` returns ``'"my table"'``
    """
    if _boring_keyword_re.fullmatch(s) and (s.lower() not in reserved_words):
        return s
    return '"{}"'.format(s.replace('"', '""'))


_datasette_requirement_re = re.compile(
    # A requirement named datasette, or a path or URL to a datasette wheel or sdist
    r"^datasette(\[[^\]]*\])?\s*($|[=<>!~;@])"
    r"|(^|/)datasette-\d[^/]*\.(whl|tar\.gz|zip)$",
    re.IGNORECASE,
)


def datasette_install_requirements(install, branch=None):
    """
    Requirements to pip install for a published Datasette: Datasette itself
    followed by any extras from --install. Datasette defaults to the version
    that is running this command, unless --branch was used or one of the
    --install values is itself a requirement for Datasette.
    """
    install = list(install)
    if branch:
        return [f"https://github.com/simonw/datasette/archive/{branch}.zip"] + install
    if any(_datasette_requirement_re.search(item.strip()) for item in install):
        return install
    return [f"datasette=={__version__}"] + install


def make_dockerfile(
    files,
    metadata_file,
    extra_options,
    branch,
    template_dir,
    plugins_dir,
    static,
    install,
    spatialite,
    version_note,
    secret,
    environment_variables=None,
    port=8001,
    apt_get_extras=None,
):
    cmd = ["datasette", "serve", "--host", "0.0.0.0"]
    environment_variables = environment_variables or {}
    environment_variables["DATASETTE_SECRET"] = secret
    apt_get_extras = apt_get_extras or []
    for filename in files:
        cmd.extend(["-i", filename])
    cmd.extend(["--cors", "--inspect-file", "inspect-data.json"])
    if metadata_file:
        cmd.extend(["--metadata", f"{metadata_file}"])
    if template_dir:
        cmd.extend(["--template-dir", "templates/"])
    if plugins_dir:
        cmd.extend(["--plugins-dir", "plugins/"])
    if version_note:
        cmd.extend(["--version-note", f"{version_note}"])
    if static:
        for mount_point, _ in static:
            cmd.extend(["--static", f"{mount_point}:{mount_point}"])
    if extra_options:
        for opt in extra_options.split():
            cmd.append(f"{opt}")
    cmd = [shlex.quote(part) for part in cmd]
    # port attribute is a (fixed) env variable and should not be quoted
    cmd.extend(["--port", "$PORT"])
    cmd = " ".join(cmd)
    install = datasette_install_requirements(install, branch)

    apt_get_extras_ = []
    apt_get_extras_.extend(apt_get_extras)
    apt_get_extras = apt_get_extras_
    if spatialite:
        apt_get_extras.extend(["python3-dev", "gcc", "libsqlite3-mod-spatialite"])
        environment_variables["SQLITE_EXTENSIONS"] = (
            "/usr/lib/x86_64-linux-gnu/mod_spatialite.so"
        )
    return """
FROM python:3.11.0-slim-bullseye
COPY . /app
WORKDIR /app
{apt_get_extras}
{environment_variables}
RUN pip install -U {install_from}
RUN datasette inspect {files} --inspect-file inspect-data.json
ENV PORT {port}
EXPOSE {port}
CMD {cmd}""".format(
        apt_get_extras=(
            APT_GET_DOCKERFILE_EXTRAS.format(" ".join(apt_get_extras))
            if apt_get_extras
            else ""
        ),
        environment_variables="\n".join(
            [f"ENV {key} '{value}'" for key, value in environment_variables.items()]
        ),
        install_from=" ".join(install),
        files=" ".join(files),
        port=port,
        cmd=cmd,
    ).strip()


@contextmanager
def temporary_docker_directory(
    files,
    name,
    metadata,
    extra_options,
    branch,
    template_dir,
    plugins_dir,
    static,
    install,
    spatialite,
    version_note,
    secret,
    extra_metadata=None,
    environment_variables=None,
    port=8001,
    apt_get_extras=None,
):
    extra_metadata = extra_metadata or {}
    tmp = tempfile.TemporaryDirectory()
    # We create a datasette folder in there to get a nicer now deploy name
    datasette_dir = os.path.join(tmp.name, name)
    os.mkdir(datasette_dir)
    saved_cwd = os.getcwd()
    file_paths = [os.path.join(saved_cwd, file_path) for file_path in files]
    file_names = [os.path.split(f)[-1] for f in files]
    if metadata:
        metadata_content = parse_metadata(metadata.read())
    else:
        metadata_content = {}
    # Merge in the non-null values in extra_metadata
    mergedeep.merge(
        metadata_content,
        {key: value for key, value in extra_metadata.items() if value is not None},
    )
    try:
        dockerfile = make_dockerfile(
            file_names,
            metadata_content and "metadata.json",
            extra_options,
            branch,
            template_dir,
            plugins_dir,
            static,
            install,
            spatialite,
            version_note,
            secret,
            environment_variables,
            port=port,
            apt_get_extras=apt_get_extras,
        )
        os.chdir(datasette_dir)
        if metadata_content:
            with open("metadata.json", "w") as fp:
                fp.write(json.dumps(metadata_content, indent=2))
        with open("Dockerfile", "w") as fp:
            fp.write(dockerfile)
        for path, filename in zip(file_paths, file_names):
            link_or_copy(path, os.path.join(datasette_dir, filename))
        if template_dir:
            link_or_copy_directory(
                os.path.join(saved_cwd, template_dir),
                os.path.join(datasette_dir, "templates"),
            )
        if plugins_dir:
            link_or_copy_directory(
                os.path.join(saved_cwd, plugins_dir),
                os.path.join(datasette_dir, "plugins"),
            )
        for mount_point, path in static:
            link_or_copy_directory(
                os.path.join(saved_cwd, path), os.path.join(datasette_dir, mount_point)
            )
        yield datasette_dir
    finally:
        # Windows cannot delete the current working directory, so leave it first
        os.chdir(saved_cwd)
        tmp.cleanup()


def detect_primary_keys(conn, table):
    """Figure out primary keys for a table."""
    # Sorted by position in the primary key, which starts at 1
    pks = sorted(
        (pk_position, name)
        for _cid, name, _type, _notnull, _default, pk_position, _hidden in _table_xinfo(
            conn, table
        )
        if pk_position
    )
    return [name for _, name in pks]


def refresh_schema(conn):
    """
    Make sure this connection has noticed schema changes made by other connections.

    SQLite answers several PRAGMAs from the connection's cached copy of the
    schema without first checking that the cache is current. If another
    connection has just created the table, they return no rows at all:

    - ``PRAGMA table_info()`` and ``table_xinfo()`` in SQLite before 3.33.0
    - ``PRAGMA foreign_key_list()`` and ``index_list()`` in every version
      tested, up to 3.53

    Running any ordinary query first makes SQLite compare schema versions and
    reload the schema if needed. This was the cause of intermittent test
    failures in https://github.com/simonw/datasette/issues/2356,
    https://github.com/simonw/datasette/issues/1919 and
    https://github.com/simonw/datasette/issues/2632
    """
    conn.execute("select 1 from sqlite_master limit 1").fetchall()


def get_outbound_foreign_keys(conn, table):
    refresh_schema(conn)
    infos = conn.execute(f"PRAGMA foreign_key_list({escape_sqlite(table)})").fetchall()
    fks = []
    for info in infos:
        if info is not None:
            id, seq, table_name, from_, to_, _on_update, _on_delete, _match = info
            fks.append(
                {
                    "column": from_,
                    "other_table": table_name,
                    "other_column": to_,
                    "id": id,
                    "seq": seq,
                }
            )
    # Filter out compound foreign keys by removing any where "id" is not unique
    id_counts = Counter(fk["id"] for fk in fks)
    return [
        {
            "column": fk["column"],
            "other_table": fk["other_table"],
            "other_column": fk["other_column"],
        }
        for fk in fks
        if id_counts[fk["id"]] == 1
    ]


def get_all_foreign_keys(conn):
    tables = [
        r[0]
        for r in conn.execute(
            'select name from sqlite_master where type="table" order by name'
        )
    ]
    table_to_foreign_keys = {}
    for table in tables:
        table_to_foreign_keys[table] = {"incoming": [], "outgoing": []}
    for table in tables:
        fks = get_outbound_foreign_keys(conn, table)
        for fk in fks:
            table_name = fk["other_table"]
            from_ = fk["column"]
            to_ = fk["other_column"]
            if table_name not in table_to_foreign_keys:
                # Weird edge case where something refers to a table that does
                # not actually exist
                continue
            table_to_foreign_keys[table_name]["incoming"].append(
                {"other_table": table, "column": to_, "other_column": from_}
            )
            table_to_foreign_keys[table]["outgoing"].append(
                {"other_table": table_name, "column": from_, "other_column": to_}
            )

    # Sort foreign keys for deterministic ordering
    for table in table_to_foreign_keys:
        table_to_foreign_keys[table]["incoming"].sort(
            key=lambda fk: (fk["other_table"], fk["column"], fk["other_column"])
        )
        table_to_foreign_keys[table]["outgoing"].sort(
            key=lambda fk: (fk["other_table"], fk["column"], fk["other_column"])
        )

    return table_to_foreign_keys


def detect_spatialite(conn):
    rows = conn.execute(
        'select 1 from sqlite_master where tbl_name = "geometry_columns"'
    ).fetchall()
    return len(rows) > 0


def detect_fts(conn, table):
    """Detect if table has a corresponding FTS virtual table and return it"""
    sql, params = detect_fts_sql(table)
    rows = conn.execute(sql, params).fetchall()
    if rows:
        return rows[0][0]
    # detect_fts_sql() only matches content="table" and content=[table], but
    # SQLite also accepts content=table, content='table' and content=`table`
    candidates = conn.execute(
        "select name, sql from sqlite_master where rootpage = 0"
        " and sql like '%VIRTUAL TABLE%USING FTS%'"
        " and instr(lower(sql), lower(?))",
        [table],
    ).fetchall()
    for name, fts_sql in candidates:
        content_table = _fts_external_content_table(fts_sql)
        if content_table and content_table.lower() == table.lower():
            return name
    return None


def detect_fts_sql(table):
    escaped_table = table.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return (
        r"""
            select name from sqlite_master
                where rootpage = 0
                and (
                    sql like :fts_double_quoted escape char(92)
                    or sql like :fts_bracket_quoted escape char(92)
                    or (
                        tbl_name = :table
                        and sql like '%VIRTUAL TABLE%USING FTS%'
                    )
                )
        """,
        {
            "fts_double_quoted": f'%VIRTUAL TABLE%USING FTS%content="{escaped_table}"%',
            "fts_bracket_quoted": f"%VIRTUAL TABLE%USING FTS%content=[{escaped_table}]%",
            "table": table,
        },
    )


def detect_json1(conn=None):
    close_conn = False
    if conn is None:
        conn = sqlite3.connect(":memory:")
        close_conn = True
    try:
        conn.execute("SELECT json('{}')")
        return True
    except sqlite3.Error:
        return False
    finally:
        if close_conn:
            conn.close()


def table_columns(conn, table):
    return [row[1] for row in _table_xinfo(conn, table)]


def _table_xinfo(conn, table):
    """
    Returns a row for each column of a table or view, as
    (cid, name, type, notnull, default_value, pk_position, hidden)
    """
    refresh_schema(conn)
    if supports_table_xinfo():
        # table_xinfo was added in 3.26.0
        return conn.execute(f"PRAGMA table_xinfo({escape_sqlite(table)});").fetchall()
    # table_info does not report hidden, so treat it as 0 for all columns
    return [
        (*row, 0)
        for row in conn.execute(
            f"PRAGMA table_info({escape_sqlite(table)});"
        ).fetchall()
    ]


# The values PRAGMA table_xinfo reports as "hidden" for generated columns
_XINFO_GENERATED = {2: "virtual", 3: "stored"}
_XINFO_HIDDEN_FOR_GENERATED = {"virtual": 2, "stored": 3}


def table_xinfo_hidden(column):
    """
    The integer PRAGMA table_xinfo reports as "hidden" for this column: 1 for
    a hidden column of a virtual table, 2 for a virtual generated column, 3
    for a stored generated column, otherwise 0.
    """
    if column.hidden:
        return 1
    return _XINFO_HIDDEN_FOR_GENERATED.get(column.generated, 0)


def table_column_details(conn, table):
    """
    Returns a ``Columns`` object describing every column of a table or view.
    """
    return Columns(
        Column(
            name=name,
            # SQLite reports a column declared without a type as ""
            type=type_ or None,
            notnull=notnull,
            default_value=default_value,
            pk_position=pk_position,
            hidden=hidden == 1,
            generated=_XINFO_GENERATED.get(hidden),
        )
        for _cid, name, type_, notnull, default_value, pk_position, hidden in _table_xinfo(
            conn, table
        )
    )


filter_column_re = re.compile(r"^_filter_column_\d+$")


# Operators the filter form can submit for a many-to-many relationship,
# whose column select value is "_m2m.NAME"
_M2M_FILTER_REDIRECT_LOOKUPS = ("not", "in", "notin")


def _filter_redirect_key(column, op):
    if column.startswith("_m2m."):
        from datasette.m2m import M2M_PREFIX, m2m_filter_key

        # ?_m2m.NAME=value for "has", ?_m2m.NAME__not=value and so on
        name = column[len(M2M_PREFIX) :]
        if op in ("", "exact"):
            return m2m_filter_key(name)
        if op in _M2M_FILTER_REDIRECT_LOOKUPS:
            return m2m_filter_key(name, op)
        from datasette.utils.asgi import BadRequest

        raise BadRequest(
            f"Invalid _m2m: the {op} operator cannot be used with a related "
            "table, use has (exact), does not have (not), has any of (in) or "
            "has none of (notin)"
        )
    if column.startswith("_ref."):
        # ?_ref.TABLE.COLUMN=1 for "has any", =0 for "has none"
        if op in ("", "exact"):
            return column
        from datasette.utils.asgi import BadRequest

        raise BadRequest(
            f"Invalid _ref: the {op} operator cannot be used with a table "
            "that links here, use has any or has none"
        )
    return f"{column}__{op}"


def filters_should_redirect(special_args):
    redirect_params = []
    # Handle _filter_column=foo&_filter_op=exact&_filter_value=...
    filter_column = special_args.get("_filter_column")
    filter_op = special_args.get("_filter_op") or ""
    filter_value = special_args.get("_filter_value") or ""
    if "__" in filter_op:
        filter_op, filter_value = filter_op.split("__", 1)
    if filter_column:
        redirect_params.append(
            (_filter_redirect_key(filter_column, filter_op), filter_value)
        )
    for key in ("_filter_column", "_filter_op", "_filter_value"):
        if key in special_args:
            redirect_params.append((key, None))
    # Now handle _filter_column_1=name&_filter_op_1=contains&_filter_value_1=hello
    column_keys = [k for k in special_args if filter_column_re.match(k)]
    for column_key in column_keys:
        number = column_key.split("_")[-1]
        column = special_args[column_key]
        op = special_args.get(f"_filter_op_{number}") or "exact"
        value = special_args.get(f"_filter_value_{number}") or ""
        if "__" in op:
            op, value = op.split("__", 1)
        if column:
            redirect_params.append((_filter_redirect_key(column, op), value))
        redirect_params.extend(
            [
                (f"_filter_column_{number}", None),
                (f"_filter_op_{number}", None),
                (f"_filter_value_{number}", None),
            ]
        )
    return redirect_params


whitespace_re = re.compile(r"\s")


def is_url(value):
    """Must start with http:// or https:// and contain JUST a URL"""
    if not isinstance(value, str):
        return False
    if not value.startswith("http://") and not value.startswith("https://"):
        return False
    # Any whitespace at all is invalid
    return not whitespace_re.search(value)


css_class_re = re.compile(r"^[a-zA-Z]+[_a-zA-Z0-9-]*$")
css_invalid_chars_re = re.compile(r"[^a-zA-Z0-9_\-]")


@documented
def to_css_class(s: str) -> str:
    """
    Given a string (e.g. a table name) returns a valid unique CSS class.

    For simple cases, just returns the string again. If the string is not a
    valid CSS class (we disallow ``-`` and ``_`` prefixes even though they are valid
    as they may be confused with browser prefixes) we strip invalid characters
    and add a 6 char md5 sum suffix, to make sure two tables with identical
    names after stripping characters don't end up with the same CSS class.

    e.g. ``to_css_class("my table")`` returns ``"my-table-9f0572"``
    """
    if css_class_re.match(s):
        return s
    md5_suffix = hashlib.md5(s.encode("utf8"), usedforsecurity=False).hexdigest()[:6]
    # Strip leading _, -
    s = s.lstrip("_").lstrip("-")
    # Replace any whitespace with hyphens
    s = "-".join(s.split())
    # Remove any remaining invalid characters
    s = css_invalid_chars_re.sub("", s)
    # Attach the md5 suffix
    bits = [b for b in (s, md5_suffix) if b]
    return "-".join(bits)


def link_or_copy(src, dst):
    # Intended for use in populating a temp directory. We link if possible,
    # but fall back to copying if the temp directory is on a different device
    # https://github.com/simonw/datasette/issues/141
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def link_or_copy_directory(src, dst):
    try:
        copytree(src, dst, copy_function=os.link, dirs_exist_ok=True)
    except OSError:
        copytree(src, dst, dirs_exist_ok=True)


def module_from_path(path, name):
    # Adapted from http://sayspy.blogspot.com/2011/07/how-to-import-module-from-just-file.html
    mod = types.ModuleType(name)
    mod.__file__ = path
    # Give the module a loader, so tracebacks through it can show source
    # lines. Python 3.15 warns about module globals with no __spec__.loader
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    mod.__loader__ = loader
    mod.__spec__ = importlib.util.spec_from_loader(name, loader, origin=str(path))
    with open(path, "r") as file:
        code = compile(file.read(), path, "exec", dont_inherit=True)
    # Executing the file is the whole point - this is how --plugins-dir loads
    # plugins and how metadata/config .py files are evaluated
    exec(code, mod.__dict__)  # noqa: S102
    return mod


def value_as_boolean(value):
    if value.lower() not in ("on", "off", "true", "false", "1", "0"):
        raise ValueAsBooleanError
    return value.lower() in ("on", "true", "1")


class ValueAsBooleanError(ValueError):
    pass


_infinities = {float("inf"), float("-inf")}


def remove_infinites(row):
    """
    Replace float('inf') and float('-inf') with None in a row.

    Returns the original row object unchanged if no infinities are found.
    """
    if isinstance(row, dict):
        for v in row.values():
            if isinstance(v, float) and v in _infinities:
                return {
                    k: (None if isinstance(v2, float) and v2 in _infinities else v2)
                    for k, v2 in row.items()
                }
    else:
        for v in row:
            if isinstance(v, float) and v in _infinities:
                return [
                    None if isinstance(v2, float) and v2 in _infinities else v2
                    for v2 in row
                ]
    return row


class StaticMount(click.ParamType):
    name = "mount:directory"

    def convert(self, value, param, ctx):
        if ":" not in value:
            self.fail(
                f'"{value}" should be of format mountpoint:directory',
                param,
                ctx,
            )
        path, dirpath = value.split(":", 1)
        dirpath = os.path.abspath(dirpath)
        if not os.path.exists(dirpath) or not os.path.isdir(dirpath):
            self.fail(f"{value} is not a valid directory path", param, ctx)
        return path, dirpath


# The --load-extension parameter can optionally include a specific entrypoint.
# This is done by appending ":entrypoint_name" after supplying the path to the extension
class LoadExtension(click.ParamType):
    name = "path:entrypoint?"

    def convert(self, value, param, ctx):
        if ":" not in value:
            return value
        path, entrypoint = value.split(":", 1)
        return path, entrypoint


_escape_fts_re = re.compile(r'\s+|(".*?")')


@documented
def escape_fts(query: str) -> str:
    """
    Escape a user-provided search string so it can be safely used with a SQLite
    full-text search ``MATCH`` operator, by wrapping each term in double quotes.

    e.g. ``escape_fts("hello world")`` returns ``'"hello" "world"'``

    This prevents FTS operators such as ``AND``, ``NOT``, ``*`` and ``:`` in
    user input from being interpreted as query syntax or causing errors.
    """
    # If query has unbalanced ", add one at end
    if query.count('"') % 2:
        query += '"'
    bits = _escape_fts_re.split(query)
    bits = [b for b in bits if b and b != '""']
    return " ".join(f'"{bit}"' if not bit.startswith('"') else bit for bit in bits)


@documented(label="internals_multiparams")
class MultiParams:
    """
    Dictionary-like object for parameters that can have multiple values.
    ``request.args`` is an instance of this class.

    Construct with a dictionary of ``{"key": ["list", "of", "values"]}``
    or a list of ``[key, value]`` pairs.
    """

    def __init__(self, data):
        # data is a dictionary of key => [list, of, values] or a list of [["key", "value"]] pairs
        if isinstance(data, dict):
            for key in data:
                assert isinstance(
                    data[key], (list, tuple)
                ), "dictionary data should be a dictionary of key => [list]"
            self._data = data
        elif isinstance(data, (list, tuple)):
            new_data = {}
            for item in data:
                assert (
                    isinstance(item, (list, tuple)) and len(item) == 2
                ), "list data should be a list of [key, value] pairs"
                key, value = item
                new_data.setdefault(key, []).append(value)
            self._data = new_data

    def __repr__(self):
        return f"<MultiParams: {self._data}>"

    def __contains__(self, key):
        return key in self._data

    def __getitem__(self, key):
        return self._data[key][0]

    def keys(self):
        return self._data.keys()

    def __iter__(self):
        yield from self._data.keys()

    def __len__(self):
        return len(self._data)

    def get(self, name, default=None):
        """Return first value in the list, if available"""
        try:
            return self._data.get(name)[0]
        except (KeyError, TypeError):
            return default

    def getlist(self, name):
        """Return full list"""
        return self._data.get(name) or []


class ConnectionProblem(Exception):
    pass


class SpatialiteConnectionProblem(ConnectionProblem):
    pass


def check_connection(conn):
    tables = [
        r[0]
        for r in conn.execute(
            "select name from sqlite_master where type='table'"
        ).fetchall()
    ]
    for table in tables:
        try:
            conn.execute(
                f"PRAGMA table_info({escape_sqlite(table)});",
            )
        except sqlite3.OperationalError as e:
            if e.args[0] == "no such module: VirtualSpatialIndex":
                raise SpatialiteConnectionProblem(e)
            else:
                raise ConnectionProblem(e)


@documented
class BadMetadataError(Exception):
    "Raised by :ref:`parse_metadata() <internals_utils_parse_metadata>` if content is not valid JSON or YAML."


@documented
def parse_metadata(content: str) -> dict:
    "Detects if content is JSON or YAML and parses it appropriately."
    # content can be JSON or YAML
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        try:
            return yaml.safe_load(content)
        except yaml.YAMLError:
            raise BadMetadataError("Metadata is not valid JSON or YAML")


def _gather_arguments(fn, kwargs):
    parameters = inspect.signature(fn).parameters.keys()
    call_with = []
    for parameter in parameters:
        if parameter not in kwargs:
            raise TypeError(
                f"{fn} requires parameters {tuple(parameters)}, missing: {set(parameters) - set(kwargs.keys())}"
            )
        call_with.append(kwargs[parameter])
    return call_with


@documented
def call_with_supported_arguments(fn, **kwargs):
    """
    Call ``fn`` with the subset of ``**kwargs`` matching its signature.

    This implements dependency injection: the caller provides all available
    keyword arguments and the function receives only the ones it declares
    as parameters.

    :param fn: A callable (sync function)
    :param kwargs: All available keyword arguments
    :returns: The return value of ``fn``
    """
    call_with = _gather_arguments(fn, kwargs)
    return fn(*call_with)


@documented
async def async_call_with_supported_arguments(fn, **kwargs):
    """
    Async version of :func:`call_with_supported_arguments`.

    Calls ``await fn(...)`` with the subset of ``**kwargs`` matching its
    signature.

    :param fn: An async callable
    :param kwargs: All available keyword arguments
    :returns: The return value of ``await fn(...)``
    """
    call_with = _gather_arguments(fn, kwargs)
    return await fn(*call_with)


@documented
def actor_matches_allow(actor: dict | None, allow: dict | bool | None) -> bool:
    """
    Returns ``True`` if the actor matches the ``allow`` block, using the rules
    described in :ref:`authentication_permissions_allow`.

    ``allow=None`` matches every actor, including ``None`` for an unauthenticated user.
    """
    if allow is True:
        return True
    if allow is False:
        return False
    if actor is None and allow and allow.get("unauthenticated") is True:
        return True
    if allow is None:
        return True
    actor = actor or {}
    for key, values in allow.items():
        if values == "*" and key in actor:
            return True
        if not isinstance(values, list):
            values = [values]
        actor_values = actor.get(key)
        if actor_values is None:
            continue
        if not isinstance(actor_values, list):
            actor_values = [actor_values]
        actor_values = set(actor_values)
        if actor_values.intersection(values):
            return True
    return False


def resolve_env_secrets(config, environ):
    """Create copy that recursively replaces {"$env": "NAME"} with values from environ"""
    if isinstance(config, dict):
        if list(config.keys()) == ["$env"]:
            return environ.get(next(iter(config.values())))
        elif list(config.keys()) == ["$file"]:
            with open(next(iter(config.values()))) as fp:
                return fp.read()
        else:
            return {
                key: resolve_env_secrets(value, environ)
                for key, value in config.items()
            }
    elif isinstance(config, list):
        return [resolve_env_secrets(value, environ) for value in config]
    else:
        return config


def display_actor(actor):
    for key in ("display", "name", "username", "login", "id"):
        if actor.get(key):
            return actor[key]
    return str(actor)


class SpatialiteNotFound(Exception):
    pass


# Can replace with sqlite-utils when I add that dependency
def find_spatialite():
    for path in SPATIALITE_PATHS:
        if os.path.exists(path):
            return path
    raise SpatialiteNotFound


async def initial_path_for_datasette(datasette):
    """Return suggested path for opening this Datasette, based on number of DBs and tables"""
    databases = dict([p for p in datasette.databases.items() if p[0] != "_internal"])
    if len(databases) == 1:
        db_name = next(iter(databases.keys()))
        path = datasette.urls.database(db_name)
        # Does this DB only have one table?
        db = next(iter(databases.values()))
        tables = await db.table_names()
        if len(tables) == 1:
            path = datasette.urls.table(db_name, tables[0])
    else:
        path = datasette.urls.instance()
    return path


@documented
class PrefixedUrlString(str):
    """
    A ``str`` subclass returned by the :ref:`datasette.urls <internals_datasette_urls>` methods,
    marking a path that has already had the :ref:`setting_base_url` prefix applied.

    String methods such as ``.replace()`` and concatenation with ``+`` return
    a ``PrefixedUrlString``, so the marker survives further manipulation.
    """

    def __add__(self, other):
        return type(self)(super().__add__(other))

    def __str__(self):
        return super().__str__()

    def __getattribute__(self, name):
        if not name.startswith("__") and name in dir(str):

            def method(self, *args, **kwargs):
                value = getattr(super(), name)(*args, **kwargs)
                if isinstance(value, str):
                    return type(self)(value)
                elif isinstance(value, list):
                    return [type(self)(i) for i in value]
                elif isinstance(value, tuple):
                    return tuple(type(self)(i) for i in value)
                else:
                    return value

            return method.__get__(self)
        else:
            return super().__getattribute__(name)


@documented
class StartupError(Exception):
    """
    Raise this from a :ref:`startup() <plugin_hook_startup>` plugin hook to prevent Datasette
    from starting. The message is shown to the user without a traceback.
    """


# Comments and string literals, matched in a single pass so that whichever
# construct starts first "wins" - this ensures a comment marker inside a string
# literal (or a quote inside a comment) does not confuse the parameter scan.
_comments_and_strings_re = re.compile(
    r"""
    --[^\n]*            # single line comment
    | /\*.*?(?:\*/|\Z)  # multi line comment, possibly to end-of-input
    | '(?:''|[^'])*'    # single quoted string ('' escapes a quote)
    | "(?:""|[^"])*"    # double quoted identifier ("" escapes a quote)
    | \[(?:[^\]])*\]    # square-bracket quoted identifier
    | `(?:``|[^`])*`    # backtick quoted identifier
    """,
    re.DOTALL | re.VERBOSE,
)
_named_param_re = re.compile(r":(\w+)")


@documented
def named_parameters(sql: str) -> list[str]:
    """
    Given a SQL statement, return a list of named parameters that are used in the statement

    e.g. for ``select * from foo where id=:id`` this would return ``["id"]``
    """
    # Strip comments and string literals first so that any ":name" sequences
    # inside them are not mistaken for named parameters
    sql = _comments_and_strings_re.sub("", sql)
    # Extract parameters from what is left
    return _named_param_re.findall(sql)


async def derive_named_parameters(db: "Database", sql: str) -> list[str]:
    """
    This undocumented but stable method exists for backwards compatibility
    with plugins that were using it before it switched to named_parameters()
    """
    return named_parameters(sql)


def parse_size_limit(value, default, maximum, name="_size"):
    """
    Parse a page-size parameter using the same semantics as the table
    view's ?_size=: blank means default, "max" means maximum, integers
    must be 0 or greater and no larger than maximum. Raises ValueError
    with a message suitable for a 400 response.
    """
    if value in (None, ""):
        return default
    if value == "max":
        return maximum
    try:
        size = int(value)
        if size < 0:
            raise ValueError
    except ValueError:
        raise ValueError(f"{name} must be a positive integer")
    if size > maximum:
        raise ValueError(f"{name} must be <= {maximum}")
    return size


UNSTABLE_API_MESSAGE = (
    "This API is not part of Datasette's stable interface and may change at any time"
)


def request_wants_json(request):
    """
    True if errors for this request should use the JSON error format: the
    path ends in .json, or the Accept header mentions application/json, or
    the request body was sent as application/json (with or without a
    charset parameter).
    """
    path = request.path.split("?")[0]
    if path.endswith(".json"):
        return True
    if "application/json" in (request.headers.get("accept") or ""):
        return True
    content_type = (request.headers.get("content-type") or "").split(";")[0]
    return content_type.strip().lower() == "application/json"


def error_body(messages, status):
    """
    The canonical JSON error body used by every Datasette JSON error response:

        {"ok": False, "error": "...", "errors": ["...", ...], "status": 400}

    "error" is all of the messages joined with "; ", "errors" is the full
    list, "status" matches the HTTP status code. Callers may add extra
    context keys to the returned dictionary but must not remove these four.
    """
    if isinstance(messages, str):
        messages = [messages]
    messages = [str(message) for message in messages]
    return {
        "ok": False,
        "error": "; ".join(messages),
        "errors": messages,
        "status": status,
    }


@documented
def add_cors_headers(headers: dict) -> None:
    """
    Add the CORS headers that Datasette sends when run with ``--cors``
    to the provided ``headers`` dictionary, modifying it in place.
    """
    headers["Access-Control-Allow-Origin"] = "*"
    headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    headers["Access-Control-Expose-Headers"] = (
        "Link, Datasette-Truncated, Datasette-Max-Returned-Rows"
    )
    headers["Access-Control-Allow-Methods"] = "GET, POST, HEAD, OPTIONS"
    headers["Access-Control-Max-Age"] = "3600"


_TILDE_ENCODING_SAFE = frozenset(
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    b"abcdefghijklmnopqrstuvwxyz"
    b"0123456789_-"
    # This is the same as Python percent-encoding but I removed
    # '.' and '~'
)

_space = ord(" ")


class TildeEncoder(dict):
    # Keeps a cache internally, via __missing__
    def __missing__(self, b):
        # Handle a cache miss, store encoded string in cache and return.
        if b in _TILDE_ENCODING_SAFE:
            res = chr(b)
        elif b == _space:
            res = "+"
        else:
            res = f"~{b:02X}"
        self[b] = res
        return res


_tilde_encoder = TildeEncoder().__getitem__


@documented
def tilde_encode(s: str) -> str:
    "Returns tilde-encoded string - for example ``/foo/bar`` -> ``~2Ffoo~2Fbar``"
    return "".join(_tilde_encoder(char) for char in s.encode("utf-8"))


@documented
def tilde_decode(s: str) -> str:
    "Decodes a tilde-encoded string, so ``~2Ffoo~2Fbar`` -> ``/foo/bar``"
    # Avoid accidentally decoding a %2f style sequence
    temp = secrets.token_hex(16)
    s = s.replace("%", temp)
    decoded = urllib.parse.unquote_plus(s.replace("~", "%"))
    return decoded.replace(temp, "%")


def resolve_routes(routes, path):
    for regex, view in routes:
        match = regex.match(path)
        if match is not None:
            return match, view
    return None, None


def truncate_url(url, length):
    if (not length) or (len(url) <= length):
        return url
    bits = url.rsplit(".", 1)
    if len(bits) == 2 and 1 <= len(bits[1]) <= 4 and "/" not in bits[1]:
        rest, ext = bits
        return rest[: length - 1 - len(ext)] + "…." + ext
    return url[: length - 1] + "…"


async def row_sql_params_pks(db, table, pk_values):
    pks = await db.primary_keys(table)
    use_rowid = not pks
    select = "*"
    if use_rowid:
        rowid_col = await db.rowid_column(table)
        if rowid_col is None:
            return None, {}, []
        select = f"{rowid_select_expr(rowid_col)}, *"
        pks = [rowid_col]
    wheres = []
    for i, pk in enumerate(pks):
        escaped_pk = escape_sqlite(pk)
        # Preserve the historic always-quoted SQL exposed by _extra=query
        if escaped_pk == pk:
            escaped_pk = f'"{pk}"'
        wheres.append(f"{escaped_pk}=:p{i}")
    sql = f"select {select} from {escape_sqlite(table)} where {' AND '.join(wheres)}"
    params = {}
    for i, pk_value in enumerate(pk_values):
        params[f"p{i}"] = pk_value
    return sql, params, pks


def _handle_pair(key: str, value: str) -> dict:
    """
    Turn a key-value pair into a nested dictionary.
    foo, bar => {'foo': 'bar'}
    foo.bar, baz => {'foo': {'bar': 'baz'}}
    foo.bar, [1, 2, 3] => {'foo': {'bar': [1, 2, 3]}}
    foo.bar, "baz" => {'foo': {'bar': 'baz'}}
    foo.bar, '{"baz": "qux"}' => {'foo': {'bar': "{'baz': 'qux'}"}}
    """
    try:
        value = json.loads(value)
    except json.JSONDecodeError:
        # If it doesn't parse as JSON, treat it as a string
        pass

    keys = key.split(".")
    result = current_dict = {}

    for k in keys[:-1]:
        current_dict[k] = {}
        current_dict = current_dict[k]

    current_dict[keys[-1]] = value
    return result


def _combine(base: dict, update: dict) -> dict:
    """
    Recursively merge two dictionaries.
    """
    for key, value in update.items():
        if isinstance(value, dict) and key in base and isinstance(base[key], dict):
            base[key] = _combine(base[key], value)
        else:
            base[key] = value
    return base


def pairs_to_nested_config(pairs: list[tuple[str, typing.Any]]) -> dict:
    """
    Parse a list of key-value pairs into a nested dictionary.
    """
    result = {}
    for key, value in pairs:
        parsed_pair = _handle_pair(key, value)
        result = _combine(result, parsed_pair)
    return result


def make_slot_function(name, datasette, request, **kwargs):
    from datasette.plugins import pm

    method = getattr(pm.hook, name, None)
    assert method is not None, f"No hook found for {name}"

    async def inner():
        html_bits = []
        for hook in method(datasette=datasette, request=request, **kwargs):
            html = await await_me_maybe(hook)
            if html is not None:
                html_bits.append(html)
        return markupsafe.Markup("".join(html_bits))

    return inner


def prune_empty_dicts(d: dict):
    """
    Recursively prune all empty dictionaries from a given dictionary.
    """
    for key, value in list(d.items()):
        if isinstance(value, dict):
            prune_empty_dicts(value)
            if value == {}:
                d.pop(key, None)


def move_plugins_and_allow(source: dict, destination: dict) -> tuple[dict, dict]:
    """
    Move 'plugins' and 'allow' keys from source to destination dictionary. Creates
    hierarchy in destination if needed. A 'plugins' block is merged by plugin name
    with one already in the destination, the source winning for a name in both.
    After moving, recursively remove any keys in the source that are left empty.
    """
    source = copy.deepcopy(source)
    destination = copy.deepcopy(destination)

    def recursive_move(src, dest, path=None):
        if path is None:
            path = []
        for key, value in list(src.items()):
            new_path = path + [key]
            if key in ("plugins", "allow"):
                # Navigate and create the hierarchy in destination if needed
                d = dest
                for step in path:
                    d = d.setdefault(step, {})
                # Move the plugins, keeping any the destination already has
                # for other plugin names
                if (
                    key == "plugins"
                    and isinstance(value, dict)
                    and isinstance(d.get(key), dict)
                ):
                    d[key] = {**d[key], **value}
                else:
                    d[key] = value
                # Remove the plugins from source
                src.pop(key, None)
            elif isinstance(value, dict):
                recursive_move(value, dest, new_path)
                # After moving, check if the current dictionary is empty and remove it if so
                if not value:
                    src.pop(key, None)

    recursive_move(source, destination)
    prune_empty_dicts(source)
    return source, destination


_table_config_keys = (
    "hidden",
    "sort",
    "sort_desc",
    "size",
    "sortable_columns",
    "label_column",
    "facets",
    "fts_table",
    "fts_pk",
    "searchmode",
)


def move_table_config(metadata: dict, config: dict):
    """
    Move all known table configuration keys from metadata to config.
    """
    if "databases" not in metadata:
        return metadata, config
    metadata = copy.deepcopy(metadata)
    config = copy.deepcopy(config)
    for database_name, database in metadata["databases"].items():
        if "tables" not in database:
            continue
        for table_name, table in database["tables"].items():
            for key in _table_config_keys:
                if key in table:
                    config.setdefault("databases", {}).setdefault(
                        database_name, {}
                    ).setdefault("tables", {}).setdefault(table_name, {})[
                        key
                    ] = table.pop(
                        key
                    )
    prune_empty_dicts(metadata)
    return metadata, config


def redact_keys(original: dict, key_patterns: Iterable) -> dict:
    """
    Recursively redact sensitive keys in a dictionary based on given patterns

    :param original: The original dictionary
    :param key_patterns: A list of substring patterns to redact
    :return: A copy of the original dictionary with sensitive values redacted
    """

    def redact(data):
        if isinstance(data, dict):
            return {
                k: (
                    redact(v)
                    if not any(pattern in k.casefold() for pattern in key_patterns)
                    else "***"
                )
                for k, v in data.items()
            }
        elif isinstance(data, list):
            return [redact(item) for item in data]
        else:
            return data

    return redact(original)


# Maps a file path to ((mtime_ns, size, inode, device), sha256 hexdigest)
_file_hash_cache = {}


def sha256_file(filepath, chunk_size=4096):
    hasher = hashlib.sha256()
    with open(filepath, "rb") as fp:
        while True:
            chunk = fp.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _file_stat_key(path):
    st = os.stat(path)
    return (st.st_mtime_ns, st.st_size, st.st_ino, st.st_dev)


def sha256_file_cached(filepath, chunk_size=4096):
    """
    SHA-256 hex digest of a file, cached until the file changes.

    Each call stats the file and only reads it again if its modification
    time, size or inode differ from when the cached hash was calculated.
    Raises FileNotFoundError if the file does not exist.
    """
    path = os.fspath(filepath)
    key = _file_stat_key(path)
    cached = _file_hash_cache.get(path)
    if cached is not None and cached[0] == key:
        return cached[1]
    digest = sha256_file(path, chunk_size=chunk_size)
    # Don't cache a hash of a file that changed while it was being read
    if _file_stat_key(path) == key:
        _file_hash_cache[path] = (key, digest)
    return digest


async def calculate_etag(filepath, chunk_size=4096):
    return f'"{sha256_file_cached(filepath, chunk_size=chunk_size)}"'


def deep_dict_update(dict1, dict2):
    for key, value in dict2.items():
        if isinstance(value, dict):
            dict1[key] = deep_dict_update(dict1.get(key, type(value)()), value)
        else:
            dict1[key] = value
    return dict1
