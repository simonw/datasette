"""
Extract columns into a separate table: /<database>/<table>/-/extract-columns

POST with "confirm": true moves one or more columns of a table into a lookup
table, one row for each distinct combination of their values, and replaces
them with a foreign key column pointing at it. Without "confirm" it changes
nothing and describes what would happen, like the drop table API. The lookup table is created, or can be a table
that already exists: values it already has are matched to its rows and the
rest are added to it. Built on sqlite-utils table.extract().

GET lists the existing tables that columns could be extracted into.
"""

import json
import logging
import math

import sqlite_utils
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from datasette.database import QueryInterrupted
from datasette.events import AlterTableEvent, CreateTableEvent, InsertRowsEvent
from datasette.resources import DatabaseResource, TableResource
from datasette.utils import confirm_from_json, sqlite_timelimit, table_column_details
from datasette.utils.asgi import NotFound, PayloadTooLarge, Response
from datasette.utils.sqlite import check_structured_write_table, sqlite3

from .base import BaseView
from .table_create_alter import (
    TABLE_NAME_RE,
    _index_foreign_key_columns,
    _pydantic_errors,
    _table_schema_from_conn,
)

logger = logging.getLogger(__name__)

# Each of the preview's queries gets at most this long
PREVIEW_TIME_LIMIT_MS = 1000
PREVIEW_SAMPLE_ROWS = 6
PREVIEW_VALUE_LENGTH = 80

CONFIRM_MESSAGE = 'Pass "confirm": true to confirm'

# The primary key sqlite-utils gives the table it creates, and expects of
# an existing table it extracts into
LOOKUP_PK = "id"


async def can_create_extracted_table(datasette, actor, database):
    # Until the user chooses a name, check insert-row at database scope,
    # just as the Create table dialog does.
    resource = DatabaseResource(database=database)
    return await datasette.allowed(
        action="create-table", resource=resource, actor=actor
    ) and await datasette.allowed(action="insert-row", resource=resource, actor=actor)


class ExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: list[str] = Field(min_length=1)
    table: str | None = None
    expected_table_exists: StrictBool | None = None
    fk_column: str | None = None
    pk: str | None = None
    label_column: str | None = None
    rename: dict[str, str] = Field(default_factory=dict)
    confirm: bool = False


class ExtractProblems(Exception):
    def __init__(self, problems):
        self.problems = problems
        super().__init__(" ".join(problem["message"] for problem in problems))


def _q(identifier):
    return '"{}"'.format(identifier.replace('"', '""'))


def _requested_table(extract_request):
    "The name the request gives the lookup table, defaulting as sqlite-utils does"
    table = extract_request.table
    if table is None:
        table = "_".join(extract_request.columns)
    return table.strip()


def existing_table_name(conn, name):
    """
    The name of the existing table that name refers to, or None.

    SQLite matches table names without regard to case, so this may be
    spelled differently to name.
    """
    row = conn.execute(
        "select name from sqlite_master where type = 'table' "
        "and name = ? collate nocase",
        [name],
    ).fetchone()
    return row[0] if row else None


def _visible_columns(columns):
    return [column for column in columns if not column.hidden and not column.generated]


def _is_lookup_table(conn, table_name):
    "Can columns be extracted into this existing table?"
    try:
        check_structured_write_table(conn, table_name)
    except ValueError:
        return False
    pks = [
        column.name
        for column in table_column_details(conn, table_name)
        if column.pk_position
    ]
    return pks == [LOOKUP_PK]


def unique_keys(conn, table_name):
    """
    The sets of columns that identify one row of a table, other than its
    primary key: a list of lists of column names, one for each unique index
    or UNIQUE constraint.

    Values are matched to rows using SQLite's default comparison, so an
    index only counts if it is on plain columns with the default collation,
    and covers every row.
    """
    keys = []
    for row in conn.execute(f"PRAGMA index_list({_q(table_name)})").fetchall():
        name, unique, origin, partial = row[1], row[2], row[3], row[4]
        if not unique or partial or origin == "pk":
            continue
        columns = []
        for info in conn.execute(f"PRAGMA index_xinfo({_q(name)})").fetchall():
            column_name, collation, is_key = info[2], info[4], info[5]
            if not is_key:
                continue
            if column_name is None or (collation or "BINARY").upper() != "BINARY":
                columns = None
                break
            columns.append(column_name)
        if columns and columns not in keys:
            keys.append(columns)
    return keys


def _column_kinds(conn, table_name):
    "Column name -> the kind of value it holds: str, int, float or bytes"
    return {
        name: getattr(type_, "__name__", str(type_))
        for name, type_ in sqlite_utils.Database(conn)[table_name].columns_dict.items()
    }


def extract_targets(conn, source_table):
    """
    The existing tables that columns of source_table could be extracted
    into, each with its columns and the unique_keys that values can be
    matched against. A table without a unique key is left out: extracting
    never adds an index to a table that exists already.
    """
    targets = []
    for (name,) in conn.execute(
        "select name from sqlite_master where type = 'table' "
        "and name not like 'sqlite_%' order by name"
    ).fetchall():
        if name == source_table or not _is_lookup_table(conn, name):
            continue
        keys = [key for key in unique_keys(conn, name) if LOOKUP_PK not in key]
        if not keys:
            continue
        kinds = _column_kinds(conn, name)
        targets.append(
            {
                "name": name,
                "columns": [
                    {
                        "name": column.name,
                        "type": column.type or "",
                        "kind": kinds.get(column.name),
                    }
                    for column in _visible_columns(table_column_details(conn, name))
                    if column.name != LOOKUP_PK
                ],
                "unique_keys": keys,
            }
        )
    return targets


# The empty dialog only needs plausible suggestions. Keep this independent
# of table size and leave the full check to the existing extraction path.
GROUP_SAMPLE_ROWS = 2000
GROUP_MAX_COLUMNS = 24
GROUP_TIME_LIMIT_MS = 50


def _group_candidates(columns, foreign_keys):
    """Find ID columns with nearby attributes before reading any rows."""
    names = []
    for column in columns:
        skip = (
            column.pk_position
            or column.hidden
            or column.name.lower() in foreign_keys
            or (column.type or "").upper() == "BLOB"
        )
        names.append(None if skip else column.name)
    for i, pk in enumerate(names):
        if not pk or not pk.lower().endswith("_id") or len(pk) <= 3:
            continue
        stem = pk.lower()[:-3]
        attributes = {}
        for name in names[max(0, i - 4) : i + 5]:
            if not name or name.lower().endswith("_id"):
                continue
            # A shared word is stronger evidence than proximity alone.
            related = f"_{stem}_" in f"_{name.lower()}_"
            if related or name.lower().split("_")[-1] in ("name", "title", "label"):
                attributes[name] = related
        if attributes:
            yield pk, attributes


def _matching_attributes(values, pk, attributes):
    """Compare each repeated ID with its first occurrence, using exact values."""
    ids = values[pk]
    first = {}
    repeats = []
    missing = []
    for i, key in enumerate(ids):
        if key is None:
            missing.append(i)
        elif type(key) not in (int, str) or key == "":
            return []
        else:
            original = first.setdefault(key, i)
            if original != i:
                repeats.append((original, i))
    # High-cardinality IDs may repeat just a handful of times in a sample.
    # Require three repeated rows, or 10% of the populated rows for tiny tables.
    minimum = min(3, math.ceil((len(ids) - len(missing)) / 10))
    if len(first) < 2 or len(repeats) < minimum:
        return []

    keep = []
    varying = False
    for name, related in attributes.items():
        cells = values[name]
        if any(isinstance(v, bytes) for v in cells):
            continue
        if any(cells[i] is not None for i in missing):
            continue
        if any(
            type(cells[i]) is not type(cells[j]) or cells[i] != cells[j]
            for i, j in repeats
        ):
            continue
        distinct = {cells[i] for i in first.values()} - {None, ""}
        # Unrelated names need stronger evidence: one distinct label per ID.
        if not distinct or (not related and len(distinct) != len(first)):
            continue
        varying |= len(distinct) > 1
        keep.append(name)
    # A related constant may accompany a useful label, never suggest it alone.
    return keep if varying else []


def suggest_extract_groups(conn, table, time_limit_ms=GROUP_TIME_LIMIT_MS):
    """Read one bounded projection, returning column names and no sample values."""
    try:
        with sqlite_timelimit(conn, time_limit_ms):
            check_structured_write_table(conn, table)
            columns = table_column_details(conn, table)
            if (
                any(c.generated for c in columns)
                or conn.execute(
                    "select 1 from sqlite_master where type = 'trigger' "
                    "and tbl_name = ? collate nocase limit 1",
                    [table],
                ).fetchone()
            ):
                return [], 0
            foreign_keys = {
                row[3].lower()
                for row in conn.execute(f"pragma foreign_key_list({_q(table)})")
            }
            candidates = []
            selected = set()
            for pk, attributes in _group_candidates(columns, foreign_keys):
                names = selected | {pk, *attributes}
                if len(names) > GROUP_MAX_COLUMNS:
                    break
                selected = names
                candidates.append((pk, attributes))
            if not candidates:
                return [], 0
            projection = [c.name for c in columns if c.name in selected]
            used = {c.name.lower() for c in columns}
            rowid = next(
                (r for r in ("rowid", "_rowid_", "oid") if r not in used), None
            )
            if not rowid:
                return [], 0
            # Pass an unusable BLOB sentinel in place of long values. Truncation
            # could otherwise turn two different labels into a false match.
            sql_columns = ", ".join(
                f"case when length(cast({q} as blob)) > 512 then x'' else {q} end"
                for q in map(_q, projection)
            )
            rows = conn.execute(
                f"select {sql_columns} from {_q(table)} as src order by src.{rowid} limit ?",
                [GROUP_SAMPLE_ROWS],
            ).fetchall()
    except (ValueError, sqlite3.OperationalError):
        # A timeout or an unsupported table should not break the dialog.
        return [], 0
    if not rows:
        return [], 0

    values = dict(zip(projection, zip(*rows)))
    groups = []
    for pk, attributes in candidates:
        matches = _matching_attributes(values, pk, attributes)
        if matches:
            groups.append(
                {
                    "pk": pk,
                    "columns": [n for n in projection if n == pk or n in matches],
                }
            )
            if len(groups) == 3:
                break
    return groups, len(rows)


def extract_plan(conn, table_name, extract_request):
    """
    Works out what extracting the requested columns would do, without doing it.

    Returns a dictionary with the name of the lookup table and whether it
    exists already, the name of the foreign key column, the columns of both
    tables as they would end up and a list of problems, each a
    {"field", "message"} dictionary. The extract can only go ahead if that
    list is empty.
    """
    problems = []

    def problem(field, message):
        problems.append({"field": field, "message": message})

    try:
        check_structured_write_table(conn, table_name)
    except ValueError:
        problem("columns", "Columns can only be extracted from an ordinary table")

    # Both extraction paths rebuild the source table. sqlite-utils would
    # silently drop its triggers and generated columns, even unrelated ones.
    all_columns = table_column_details(conn, table_name)
    if any(column.generated for column in all_columns):
        problem(
            "columns",
            f"Cannot extract from {table_name} because it has generated columns",
        )
    if conn.execute(
        "select 1 from sqlite_master where type = 'trigger' "
        "and tbl_name = ? collate nocase limit 1",
        [table_name],
    ).fetchone():
        problem("columns", f"Cannot extract from {table_name} because it has triggers")
    details = _visible_columns(all_columns)
    by_name = {column.name: column for column in details}

    columns = []
    for name in extract_request.columns:
        if name not in by_name:
            problem("columns", f"Column {name} does not exist")
        elif name in columns:
            problem("columns", f"Column {name} is listed more than once")
        elif by_name[name].pk_position:
            problem("columns", f"{name} is a primary key and cannot be extracted")
        else:
            columns.append(name)

    for name in extract_request.rename:
        if name not in extract_request.columns:
            problem("rename", f"{name} is renamed but is not being extracted")

    table = extract_request.table
    if table is None:
        table = "_".join(columns)
    table = table.strip()
    existing = existing_table_name(conn, table) if table else None
    if existing:
        table = existing
    # The dialog chooses between creating a table and inserting into one.
    # Recheck that choice on the write connection, even if both are allowed.
    expected = extract_request.expected_table_exists
    if expected is not None and expected != bool(existing):
        reason = "already exists" if existing else "no longer exists"
        problem("table", f"{table} {reason}. Choose the destination again.")

    pk = extract_request.pk
    if pk is not None:
        if existing:
            problem("pk", "A primary key can only be chosen for a new table")
            pk = None
        elif pk not in columns:
            problem("pk", "Choose a primary key from the columns being extracted")
            pk = None

    new_names = {}
    seen = {}
    for name in columns:
        new_name = extract_request.rename.get(name, name).strip()
        new_names[name] = new_name
        if not new_name:
            problem("rename", f"The new name for {name} cannot be blank")
        elif pk is None and new_name.lower() == LOOKUP_PK:
            problem(
                "rename",
                (
                    f"{name} cannot go in the {LOOKUP_PK} column of {table}"
                    if existing
                    else f"The new table has its own {LOOKUP_PK} column: "
                    f"pick a different name for {name}"
                ),
            )
        elif new_name.lower() in seen:
            problem("rename", f"Two columns would both be called {new_name}")
        seen[new_name.lower()] = name

    if existing:
        target_columns = _existing_target_columns(
            conn, table_name, existing, columns, new_names, problem
        )
    else:
        if not table:
            problem("table", "The new table needs a name")
        elif not TABLE_NAME_RE.match(table):
            problem("table", "Invalid table name")
        elif (
            conn.execute(
                "select 1 from sqlite_master where name = ? collate nocase", [table]
            ).fetchone()
            is not None
        ):
            problem("table", f"{table} already exists and is not a table")
        target_columns = [
            {"name": new_names[name], "is_pk": name == pk, "source": name}
            for name in columns
        ]
        if pk is None:
            target_columns.insert(0, {"name": LOOKUP_PK, "is_pk": True, "source": None})

    # Check the final column names after renaming. Braces are reserved for
    # templates by set_label_column(), so only offer plain column names here.
    label = extract_request.label_column
    if label is not None and (
        not label.strip()
        or "{" in label
        or "}" in label
        or not any(c["name"] == label and not c["is_pk"] for c in target_columns)
    ):
        problem(
            "label_column", f"Choose a column other than the primary key in {table}"
        )

    fk_column = extract_request.fk_column
    if fk_column is None:
        fk_column = pk if pk is not None else (f"{table}_id" if table else "")
    fk_column = fk_column.strip()
    remaining = {name.lower() for name in by_name if name not in columns}
    if not fk_column:
        problem("fk_column", "The foreign key column needs a name")
    elif fk_column.lower() in remaining:
        problem(
            "fk_column",
            f"This table already has a column called {fk_column}",
        )

    # Keep a chosen key in place. A generated key replaces the first column.
    source_columns = []
    placed = False
    for column in details:
        if column.name in columns:
            if not placed and (pk is None or column.name == pk):
                placed = True
                source_columns.append(
                    {
                        "name": fk_column,
                        "type": "INTEGER" if pk is None else (column.type or ""),
                        "is_pk": False,
                        "is_fk": True,
                    }
                )
            continue
        source_columns.append(
            {
                "name": column.name,
                "type": column.type or "",
                "is_pk": bool(column.pk_position),
                "is_fk": False,
            }
        )

    return {
        "table": table,
        "table_exists": bool(existing),
        "fk_column": fk_column,
        **({"extracted_pk": new_names[pk]} if pk is not None else {}),
        "columns": [
            {
                "name": name,
                "new_name": new_names[name],
                "type": by_name[name].type or "",
            }
            for name in columns
        ],
        "source_columns": source_columns,
        "target_columns": target_columns,
        "problems": problems,
    }


def _check_incoming_foreign_keys(conn, table_name, plan, pk):
    # PRAGMA foreign_keys may be off. Replacing a referenced column, even
    # with a generated ID of the same name, would break the relationship.
    removed = {
        column["name"].lower()
        for column in plan["columns"]
        if column["name"] != pk or pk != plan["fk_column"]
    }
    if not removed:
        return
    for (table,) in conn.execute("select name from sqlite_master where type = 'table'"):
        # Check every part of a compound key. REFERENCES without a column
        # list refers to the source primary key, which cannot be extracted.
        for fk in conn.execute(f"pragma main.foreign_key_list({_q(table)})"):
            parent, column = fk[2], fk[4]
            if (
                parent.lower() == table_name.lower()
                and column is not None
                and column.lower() in removed
            ):
                raise ValueError(
                    f"Extracting {column} would break a foreign key referencing "
                    f"{table_name}. No changes were made."
                )


def _working_views(conn):
    # Let SQLite resolve nested views without reading their rows. A view
    # that was already invalid should not prevent an unrelated extraction.
    views = set()
    for (name,) in conn.execute("select name from sqlite_master where type = 'view'"):
        try:
            conn.execute(f"select * from main.{_q(name)} limit 0").fetchone()
        except sqlite3.OperationalError:
            continue
        views.add(name)
    return views


def _extraction_verifier(conn, table_name, plan):
    """Prepare a before_swap callback while we can still check the source rowid."""
    fk = plan["fk_column"]
    pk = plan.get("extracted_pk", LOOKUP_PK)
    extracted = {c["name"]: c["new_name"] for c in plan["columns"]}
    retained = [c["name"] for c in plan["source_columns"] if not c["is_fk"]]
    names = [*extracted, *retained]

    # sqlite-utils copies the rowid during the rebuild. Use it even for
    # tables without a declared key, and avoid aliases shadowed by columns.
    used = {name.lower() for name in [*names, fk]}
    rowid = next((r for r in ("rowid", "_rowid_", "oid") if r not in used), None)
    if rowid is None:
        raise ValueError(
            "Cannot verify extraction because all rowid aliases are in use"
        )
    try:
        conn.execute(f"select src.{rowid} from {_q(table_name)} as src limit 0")
    except sqlite3.OperationalError as e:
        if "no such column" not in str(e):
            raise
        raise ValueError("Cannot extract columns from a WITHOUT ROWID table") from e

    # INSERT OR IGNORE can silently discard values. Even if every foreign
    # key resolves, a collation or a change of affinity can lose information.
    # Compare retained columns too, since they go through the same rebuild.
    original = [f"old.{_q(name)}" for name in names]
    actual = [f"dest.{_q(name)}" for name in extracted.values()]
    actual.extend(f"src.{_q(name)}" for name in retained)
    if "extracted_pk" in plan:
        key = next(name for name, new_name in extracted.items() if new_name == pk)
        original.append(f"old.{_q(key)}")
        actual.append(f"src.{_q(fk)}")
    all_null = " and ".join(f"old.{_q(name)} is null" for name in extracted)

    def values(columns):
        # Unary + removes affinity and BINARY compares text exactly.
        return ", ".join(f"+{column} collate binary" for column in columns)

    def types(columns):
        # SQLite considers an integer and an equal-valued real identical.
        return ", ".join(f"typeof({column})" for column in columns)

    def before_swap(source, replacement):
        # Both tables still exist. Join the replacement to the lookup
        # table and compare the result directly with the original rows.
        mismatch = conn.execute(
            f"select 1 from {_q(source)} as old "
            f"left join {_q(replacement)} as src on src.{rowid} = old.{rowid} "
            f"left join {_q(plan['table'])} as dest on dest.{_q(pk)} = +src.{_q(fk)} "
            f"where src.{rowid} is null "
            f"or (src.{_q(fk)} is null) != ({all_null}) "
            f"or ({values(original)}) is not ({values(actual)}) "
            f"or ({types(original)}) is not ({types(actual)}) limit 1"
        ).fetchone()
        if (
            mismatch
            or conn.execute(
                f"select (select count(*) from {_q(source)}) != "
                f"(select count(*) from {_q(replacement)})"
            ).fetchone()[0]
        ):
            raise ValueError(
                f"Extraction would lose or change values in {source}. "
                "Check the column types, collations and destination constraints. "
                "No changes were made."
            )

    return before_swap


def _extract_with_pk(conn, table_name, plan, pk, before_swap):
    """Keep the original key values. Runs inside execute_write_fn's transaction."""
    db = sqlite_utils.Database(conn)
    source = db[table_name]
    table = plan["table"]
    destination_pk = plan["extracted_pk"]
    names = {c["name"]: c["new_name"] for c in plan["columns"]}
    # A completely empty tuple stays NULL in the source. Never insert a NULL
    # key for a populated tuple: INTEGER PRIMARY KEY would allocate a new ID.
    populated = " or ".join(f"{_q(c)} is not null" for c in names)
    if conn.execute(
        f"select 1 from {_q(table_name)} where {_q(pk)} is null and ({populated}) limit 1"
    ).fetchone():
        raise ValueError(
            f"Cannot use {pk} as the primary key. A row has a null {pk} and "
            "other values to extract. No changes were made."
        )

    types = source.columns_dict
    db[table].create(
        {new_name: types[name] for name, new_name in names.items()},
        pk=destination_pk,
        not_null={destination_pk},
        strict=source.strict,
    )
    # Only identical tuples may collapse. A repeated key with conflicting
    # values must fail the INSERT, rolling back the new table as well.
    values = ", ".join(f"{_q(c)} collate binary" for c in names)
    targets = ", ".join(_q(c) for c in names.values())
    try:
        conn.execute(
            f"insert into {_q(table)} ({targets}) "
            f"select distinct {values} from {_q(table_name)} where {_q(pk)} is not null"
        )
    except sqlite3.IntegrityError as e:
        if "UNIQUE constraint failed" not in str(e):
            raise
        raise ValueError(
            f"Cannot use {pk} as the primary key. Rows with the same {pk} "
            "have conflicting values in the other selected columns. No changes were made."
        ) from e

    fk = plan["fk_column"]
    source.transform(
        drop=set(names) - {pk},
        rename={pk: fk} if fk != pk else None,
        add_foreign_keys=[(pk, table, destination_pk)],
        before_swap=before_swap,
    )
    _index_foreign_key_columns(conn, table_name, [fk])


def _existing_target_columns(conn, table_name, target, columns, new_names, problem):
    """
    Checks that columns can be extracted into the existing table target,
    reporting anything in the way to problem(field, message).

    Returns the columns of target, each with the "source" column whose
    values it would take.
    """
    sources = {new_names[name]: name for name in columns}
    target_details = _visible_columns(table_column_details(conn, target))
    target_columns = [
        {
            "name": column.name,
            "is_pk": bool(column.pk_position),
            "source": (None if column.name == LOOKUP_PK else sources.get(column.name)),
        }
        for column in target_details
    ]
    if target == table_name:
        problem("table", "Columns cannot be extracted into their own table")
        return target_columns
    if not _is_lookup_table(conn, target):
        problem(
            "table",
            f"{target} cannot be used: it needs to be an ordinary table "
            f"with a single primary key called {LOOKUP_PK}",
        )
        return target_columns

    db = sqlite_utils.Database(conn)
    source_types = db[table_name].columns_dict
    target_types = db[target].columns_dict
    matched = []
    for name in columns:
        new_name = new_names[name]
        if not new_name or new_name.lower() == LOOKUP_PK:
            continue
        if new_name not in target_types:
            problem("rename", f"{target} has no column called {new_name}")
        elif target_types[new_name] != source_types.get(name):
            problem(
                "rename",
                f"{name} and {target}.{new_name} are different types of column",
            )
        else:
            matched.append(new_name)

    # Each value has to match at most one row. A unique index on exactly
    # these columns guarantees that, and extracting never adds an index to
    # a table that exists already
    if (
        matched
        and len(matched) == len(columns)
        and not any(sorted(key) == sorted(matched) for key in unique_keys(conn, target))
    ):
        problem(
            "table",
            f"{target} needs a unique index on {' and '.join(matched)} "
            "before values can be extracted into it",
        )
    return target_columns


def _preview_value(value):
    if isinstance(value, bytes):
        return {"blob": True, "length": len(value)}
    if isinstance(value, str) and len(value) > PREVIEW_VALUE_LENGTH:
        return value[:PREVIEW_VALUE_LENGTH] + "…"
    return value


class TableExtractView(BaseView):
    name = "table-extract-columns"

    def __init__(self, datasette):
        self.ds = datasette

    async def _check_source(self, request):
        """
        Resolves the table and checks that the actor can view and alter it:
        every response describes the values in the extracted columns.

        Returns (resolved, None) or (None, an error response).
        """
        try:
            resolved = await self.ds.resolve_table(request)
        except NotFound as e:
            return None, Response.error([e.args[0]], 404)
        for action in ("view-table", "alter-table"):
            if not await self.ds.allowed(
                action=action,
                resource=TableResource(database=resolved.db.name, table=resolved.table),
                actor=request.actor,
            ):
                return None, Response.error([f"Permission denied: need {action}"], 403)
        if not resolved.db.is_mutable:
            return None, Response.error(["Database is immutable"], 403)
        return resolved, None

    async def _can_extract_into(self, request, database_name, table_name):
        """
        Extracting into an existing table adds rows to it, and shows which
        values it already has. Returns the action the actor is missing, or
        None if they have both.
        """
        allowed = await self.ds.allowed_many(
            actions=["view-table", "insert-row"],
            resource=TableResource(database=database_name, table=table_name),
            actor=request.actor,
        )
        for action in ("view-table", "insert-row"):
            if not allowed.get(action):
                return action
        return None

    async def get(self, request):
        resolved, error = await self._check_source(request)
        if error:
            return error
        db = resolved.db
        hidden = set(await db.hidden_table_names())
        tables = []
        for target in await db.execute_fn(
            lambda conn: extract_targets(conn, resolved.table)
        ):
            if target["name"] in hidden:
                continue
            if await self._can_extract_into(request, db.name, target["name"]) is None:
                tables.append(target)
        source_kinds = await db.execute_fn(
            lambda conn: _column_kinds(conn, resolved.table)
        )
        can_create = await can_create_extracted_table(self.ds, request.actor, db.name)
        data = {
            "ok": True,
            "column_kinds": source_kinds,
            "can_create_table": can_create,
            "tables": tables,
        }
        if request.args.get("suggest") == "1" and can_create:
            groups, sampled_rows = await db.execute_fn(
                lambda conn: suggest_extract_groups(
                    conn,
                    resolved.table,
                    self.ds.capped_time_limit_ms(GROUP_TIME_LIMIT_MS),
                )
            )
            data.update(suggested_groups=groups, sampled_rows=sampled_rows)
        return Response.json(data)

    async def post(self, request):
        # The body is read first so that an oversized one is reported as such
        try:
            data = await request.json()
        except json.JSONDecodeError as e:
            data = e
        except PayloadTooLarge as e:
            return Response.error([str(e)], 413)

        resolved, error = await self._check_source(request)
        if error:
            return error
        db = resolved.db
        database_name = db.name
        table_name = resolved.table

        if isinstance(data, json.JSONDecodeError):
            return Response.error([f"Invalid JSON: {data}"], 400)
        if not isinstance(data, dict):
            return Response.error(["JSON must be a dictionary"], 400)

        try:
            # Only the JSON booleans, so that "false" cannot confirm
            confirm_from_json(data)
        except ValueError as e:
            return Response.error([str(e)], 400)

        try:
            extract_request = ExtractRequest.model_validate(data)
        except ValidationError as e:
            return Response.error(_pydantic_errors(e), 400)

        # Both destinations need insert-row. Check the actual table name
        # even for a new table, since grants can be specific to that name.
        requested_table = _requested_table(extract_request)
        existing = await db.execute_fn(
            lambda conn: existing_table_name(conn, requested_table)
        )
        if existing:
            missing = await self._can_extract_into(request, database_name, existing)
            if missing:
                return Response.error(
                    [f"Permission denied: need {missing} for {existing}"], 403
                )
        elif not await self.ds.allowed(
            action="create-table",
            resource=DatabaseResource(database=database_name),
            actor=request.actor,
        ):
            return Response.error(["Permission denied: need create-table"], 403)
        elif not await self.ds.allowed(
            action="insert-row",
            resource=TableResource(database=database_name, table=requested_table),
            actor=request.actor,
        ):
            return Response.error(
                [f"Permission denied: need insert-row for {requested_table}"], 403
            )

        # A table-specific grant may cover the new name, even before it exists.
        # Check the destination again on confirmation, independently of preview.
        label_column = extract_request.label_column
        if not extract_request.confirm or label_column is not None:
            target = existing or requested_table
            can_set_label_column = await self.ds.allowed(
                action="set-label-column",
                resource=TableResource(database=database_name, table=target),
                actor=request.actor,
            )
            if label_column is not None and not can_set_label_column:
                return Response.error(
                    [f"Permission denied: need set-label-column for {target}"], 403
                )
            if not extract_request.confirm:
                return await self._preview(
                    db, table_name, extract_request, can_set_label_column
                )

        def extract(conn):
            plan = extract_plan(conn, table_name, extract_request)
            if plan["table_exists"] != bool(existing):
                # The table was created or dropped since the permission check
                raise ExtractProblems(
                    [{"field": "table", "message": "The database changed: try again"}]
                )
            if plan["problems"]:
                raise ExtractProblems(plan["problems"])
            _check_incoming_foreign_keys(conn, table_name, plan, extract_request.pk)
            views = _working_views(conn)
            before_schema = _table_schema_from_conn(conn, table_name)
            count_sql = f"select count(*) from {_q(plan['table'])}"
            rows_before = (
                conn.execute(count_sql).fetchone()[0] if plan["table_exists"] else 0
            )
            lookup = sqlite_utils.Database(conn)[plan["table"]]
            indexes_before = (
                {index.name for index in lookup.indexes}
                if plan["table_exists"]
                else None
            )
            before_swap = _extraction_verifier(conn, table_name, plan)
            if extract_request.pk is not None:
                _extract_with_pk(
                    conn, table_name, plan, extract_request.pk, before_swap
                )
            else:
                sqlite_utils.Database(conn)[table_name].extract(
                    [column["name"] for column in plan["columns"]],
                    table=plan["table"],
                    fk_column=plan["fk_column"],
                    rename={
                        column["name"]: column["new_name"]
                        for column in plan["columns"]
                        if column["new_name"] != column["name"]
                    },
                    before_swap=before_swap,
                )
            if indexes_before is not None:
                # sqlite-utils adds a unique index named for the columns,
                # unless one of that name is there. The table already has
                # an index that does the job, so take any new one away
                for index in lookup.indexes:
                    if index.name not in indexes_before:
                        conn.execute(f"drop index {_q(index.name)}")
            if views and views - _working_views(conn):
                raise ValueError(
                    "Extracting these columns would break a view that depends "
                    "on this table. No changes were made."
                )
            row_count = conn.execute(count_sql).fetchone()[0]
            return (
                plan,
                before_schema,
                _table_schema_from_conn(conn, table_name),
                _table_schema_from_conn(conn, plan["table"]),
                row_count,
                row_count - rows_before,
            )

        try:
            (
                plan,
                before_schema,
                after_schema,
                extracted_schema,
                row_count,
                rows_added,
            ) = await db.execute_write_fn(extract, request=request)
        except ExtractProblems as e:
            return Response.error([problem["message"] for problem in e.problems], 400)
        except Exception as e:  # noqa: BLE001
            # TODO: narrow to expected write errors so Datasette bugs surface as 500s
            return Response.error([str(e)], 400)

        lookup_table = plan["table"]
        label_result = {}
        if label_column is not None:
            # Labels live in the internal database. The extraction has already
            # committed, so a failed label write must not invite a retry.
            try:
                await self.ds.set_label_column(
                    database_name, lookup_table, label_column
                )
            except Exception:
                logger.exception(
                    "Could not save label column for %s in %s",
                    lookup_table,
                    database_name,
                )
                label_result["label_column_warning"] = (
                    "The columns were extracted, but the label could not be saved. "
                    f"Use Set label column on {lookup_table} to try again."
                )
            else:
                label_result["label_column"] = label_column
        if not plan["table_exists"]:
            await self.ds.track_event(
                CreateTableEvent(
                    request.actor,
                    database=database_name,
                    table=lookup_table,
                    schema=extracted_schema,
                )
            )
        elif rows_added:
            await self.ds.track_event(
                InsertRowsEvent(
                    request.actor,
                    database=database_name,
                    table=lookup_table,
                    num_rows=rows_added,
                    ignore=False,
                    replace=False,
                )
            )
        await self.ds.track_event(
            AlterTableEvent(
                request.actor,
                database=database_name,
                table=table_name,
                before_schema=before_schema,
                after_schema=after_schema,
            )
        )

        def absolute(path):
            return self.ds.absolute_url(request, path)

        return Response.json(
            {
                "ok": True,
                "database": database_name,
                "table": table_name,
                "table_url": absolute(self.ds.urls.table(database_name, table_name)),
                "table_api_url": absolute(
                    self.ds.urls.table(database_name, table_name, format="json")
                ),
                "schema": after_schema,
                "before_schema": before_schema,
                "fk_column": plan["fk_column"],
                **(
                    {"extracted_pk": plan["extracted_pk"]}
                    if "extracted_pk" in plan
                    else {}
                ),
                "extracted_table": lookup_table,
                "extracted_table_created": not plan["table_exists"],
                "extracted_table_url": absolute(
                    self.ds.urls.table(database_name, lookup_table)
                ),
                "extracted_table_api_url": absolute(
                    self.ds.urls.table(database_name, lookup_table, format="json")
                ),
                "extracted_schema": extracted_schema,
                "extracted_rows": row_count,
                "extracted_rows_added": rows_added,
                **label_result,
            },
            status=200,
        )

    async def _preview(self, db, table_name, extract_request, can_set_label_column):
        plan = await db.execute_fn(
            lambda conn: extract_plan(conn, table_name, extract_request)
        )
        preview = {
            "ok": True,
            "message": CONFIRM_MESSAGE,
            "can_extract": not plan["problems"],
            "can_set_label_column": can_set_label_column,
            "row_count": None,
            "distinct_count": None,
            "new_row_count": None,
            "null_row_count": None,
            "sample_rows": None,
            **plan,
        }
        columns = [column["name"] for column in plan["columns"]]
        if not columns:
            return Response.json(preview)

        time_limit = min(PREVIEW_TIME_LIMIT_MS, self.ds.sql_time_limit_ms)

        async def query(sql):
            try:
                return (await db.execute(sql, custom_time_limit=time_limit)).rows
            except QueryInterrupted:
                return None

        table = _q(table_name)
        # Use the same comparison as the INSERT for a chosen primary key,
        # even if the source has a NOCASE or custom collation.
        column_list = ", ".join(
            _q(column) + (" collate binary" if "extracted_pk" in plan else "")
            for column in columns
        )
        # sqlite-utils leaves rows where every extracted column is null
        # alone: they get a null foreign key and no row in the lookup table
        all_null = " and ".join(f"{_q(column)} is null" for column in columns)

        # For an existing lookup table, is this combination of values in it
        # already? Only asked once the columns are known to line up
        in_lookup = None
        if plan["table_exists"] and not plan["problems"]:
            in_lookup = "exists (select 1 from {lookup} where {matches})".format(
                lookup=_q(plan["table"]),
                matches=" and ".join(
                    "{}.{} is {}.{}".format(
                        _q(plan["table"]),
                        _q(column["new_name"]),
                        table,
                        _q(column["name"]),
                    )
                    for column in plan["columns"]
                ),
            )

        rows = await query(f"select count(*) from {table}")
        if rows is not None:
            preview["row_count"] = rows[0][0]
        rows = await query(
            f"select count(*) from (select distinct {column_list} from {table} "
            f"where not ({all_null}))"
        )
        if rows is not None:
            preview["distinct_count"] = rows[0][0]
            if not plan["table_exists"]:
                preview["new_row_count"] = rows[0][0]
        if in_lookup:
            rows = await query(
                f"select count(*) from (select distinct {column_list} from {table} "
                f"where not ({all_null}) and not {in_lookup})"
            )
            if rows is not None:
                preview["new_row_count"] = rows[0][0]
        rows = await query(f"select count(*) from {table} where {all_null}")
        if rows is not None:
            preview["null_row_count"] = rows[0][0]
        # The most widely used combinations, with how many rows use each
        rows = await query(
            f"select {column_list}, count(*), {in_lookup or 0} from {table} "
            f"where not ({all_null}) "
            f"group by {column_list} order by count(*) desc, {column_list} "
            f"limit {PREVIEW_SAMPLE_ROWS}"
        )
        if rows is not None:
            preview["sample_rows"] = [
                {
                    "values": [_preview_value(value) for value in row[:-2]],
                    "row_count": row[-2],
                    "exists": bool(row[-1]),
                }
                for row in rows
            ]
        return Response.json(preview)
