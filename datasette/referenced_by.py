"""
Rows of other tables that point at a row through a foreign key: the pills
in the table page's columns for them and in the row page's "Related rows"
section, which this also builds, see ``related_rows()``.
"""

import json
import math
import urllib.parse
from dataclasses import dataclass

from datasette.column_types import SQLiteType
from datasette.database import QueryInterrupted
from datasette.m2m import (
    M2M_COUNT_CAP,
    M2M_ROW_DEFAULT_SIZE,
    _json_key,
    relationship_time_left_ms,
)
from datasette.m2m_html import m2m_items_html
from datasette.resources import TableResource
from datasette.utils import (
    CustomJSONEncoder,
    encode_key_value,
    escape_sqlite,
    path_from_row_pks,
)
from datasette.utils.sqlite import sqlite3, sqlite_identifier_key

# Pills shown for each referencing table on the row page, the most recent by
# primary key: the same number as each many-to-many section there
REFERENCED_BY_PILLS = M2M_ROW_DEFAULT_SIZE

NUMERIC_AFFINITIES = (SQLiteType.INTEGER, SQLiteType.REAL, SQLiteType.NUMERIC)


async def related_rows(
    ds,
    request,
    database,
    parent_table,
    parent_pk,
    parent_row,
    m2m_sections,
    foreign_key_tables,
):
    """
    The row page's "Related rows" section: ``{"sections", "empty_names"}``.

    ``sections`` has the many-to-many relationships, then the tables that
    point at the row, each with the same keys: ``kind`` (``m2m`` or
    ``ref``), ``label``, ``via``, ``via_url`` (where ``via`` links to, or
    None), ``total_text`` and ``total_url`` (the "N total" link, or None) and
    the rendered pills as ``html``. A many-to-many section also has the keys
    of its entry in ``m2m_sections``, and a table that points here has its
    ``table``, ``column``, ``can_insert``, ``insert_path``, and ``insert_value``.

    The junction table of a many-to-many relationship is not repeated as a
    table that points here: its heading links to its rows. ``empty_names``
    lists tables with no rows that point here and no insert button, as names
    for a sentence. It includes ``(column)`` if a table points here through
    more than one column, including one whose other column has rows.
    """
    db = ds.databases[database]
    sections = []
    for section in m2m_sections or []:
        entry = section["entry"]
        sections.append(
            {
                **section,
                "kind": "m2m",
                "via": "through {}".format(section["junction"]),
                "via_url": entry.get("junction_rows_url") if entry else None,
                "total_text": (
                    section["total_text"] if entry and entry["total"] else None
                ),
                "total_url": entry["url"] if entry and entry["total"] else None,
            }
        )
    junctions = {section["junction"] for section in m2m_sections or []}
    pointing = [fk for fk in foreign_key_tables if fk["other_table"] not in junctions]
    empty = []
    for fk in pointing:
        table = fk["other_table"]
        value = fk["value"]
        # NULL cannot be referenced, and the insert form cannot send non-finite
        # floats as JSON values.
        can_insert = (
            fk["can_insert"]
            and value is not None
            and (not isinstance(value, float) or math.isfinite(value))
        )
        if fk["count"] == 0 and not can_insert:
            empty.append(fk)
            continue
        if fk["count"] is None:
            total_text = "all rows"
        else:
            total_text = "{:,}{} total".format(
                fk["count"], "+" if fk["count_capped"] else ""
            )
        items = []
        if _json_key(value) and fk["count"] != 0:
            try:
                items = await row_reference_pills(
                    ds, request, db, fk, parent_table, parent_pk, parent_row[parent_pk]
                )
            except (QueryInterrupted, sqlite3.Error):
                # The heading and its link to the rows are still shown
                pass
        sections.append(
            {
                "kind": "ref",
                "label": fk["other_table"],
                "via": "where {} = this".format(fk["other_column"]),
                "via_url": None,
                "total_text": total_text,
                "total_url": fk["link"],
                "html": (
                    m2m_items_html({"items": items}, include_total=False)
                    if items
                    else ""
                ),
                "table": table,
                "column": fk["other_column"],
                "can_insert": can_insert,
                "insert_path": (
                    f"{ds.urls.table(database, table)}/-/insert.json"
                    if can_insert
                    else None
                ),
                "insert_value": (
                    json.dumps(value, cls=CustomJSONEncoder) if can_insert else None
                ),
            }
        )
    tables = [fk["other_table"] for fk in pointing]
    empty_names = [
        (
            "{} ({})".format(fk["other_table"], fk["other_column"])
            if tables.count(fk["other_table"]) > 1
            else fk["other_table"]
        )
        for fk in empty
    ]
    return {"sections": sections, "empty_names": empty_names}


async def _borrowed_label(ds, db, table, filter_column, actor):
    """
    For a table with no label column, such as a junction table: the first
    of its other foreign keys whose table has one, as
    ``(column, other_table, other_column, label_sql)``, or None, where
    ``label_sql`` is that table's label with the alias ``j``. Its rows are
    then labelled by the row that foreign key points to.

    Only a table that ``actor`` can view is used, as its labels are shown
    on pages of other tables.
    """
    for fk in await db.foreign_keys_for_table(table):
        if fk["column"] == filter_column:
            continue
        label_sql = await db.label_sql_for_table(fk["other_table"], alias="j")
        if label_sql and await ds.allowed(
            action="view-table",
            resource=TableResource(database=db.name, table=fk["other_table"]),
            actor=actor,
        ):
            other_column = fk["other_column"]
            if other_column is None:
                pks = await db.primary_keys(fk["other_table"])
                if len(pks) != 1:
                    continue
                other_column = pks[0]
            return fk["column"], fk["other_table"], other_column, label_sql
    return None


@dataclass
class PillQuery:
    """
    How to select the rows of ``table`` that point at a row through
    ``filter_column``, for pills: ``select`` is the list of select
    expressions (the key columns, then the label as ``_label``) and ``join``
    the join that a borrowed label needs, both for ``table`` aliased as
    ``t``. ``order`` lists the most recent rows first, by primary key.
    """

    table: str
    pks: list
    use_rowid: bool
    key_columns: list
    select: list
    join: str
    order: str


async def pill_query(ds, db, table, filter_column, actor):
    pks = await db.primary_keys(table)
    use_rowid = not pks
    key_columns = pks or ["rowid"]
    select = [f"t.{escape_sqlite(c)} as {escape_sqlite(c)}" for c in key_columns]
    join = ""
    label_sql = await db.label_sql_for_table(table, alias="t")
    if label_sql:
        select.append(f"{label_sql} as _label")
    else:
        borrowed = await _borrowed_label(ds, db, table, filter_column, actor)
        if borrowed:
            column, joined_table, joined_column, joined_label_sql = borrowed
            select.append(f"{joined_label_sql} as _label")
            joined = escape_sqlite(joined_table)
            on = f"j.{escape_sqlite(joined_column)} = t.{escape_sqlite(column)}"
            join = f" left join {joined} j on {on}"
    order = ", ".join(f"t.{escape_sqlite(c)} desc" for c in key_columns)
    return PillQuery(table, pks, use_rowid, key_columns, select, join, order)


def pill_for_row(ds, database, query, row):
    """
    ``{"label", "url", "value"}`` for one row selected with ``query``, as a
    dictionary of its key columns and ``_label``. Without a label, the label
    is the row's primary key.
    """
    path = path_from_row_pks(row, query.pks, query.use_rowid)
    label = row.get("_label")
    if label is None or str(label).strip() == "":
        label = path_from_row_pks(row, query.pks, query.use_rowid, quote=False)
    return {
        "label": str(label),
        "url": ds.urls.row(database, query.table, path),
        "value": path,
    }


async def _column_affinity(db, table, name):
    columns = await db.table_column_details(table)
    key = sqlite_identifier_key(name)
    column = next(
        (col for col in columns if sqlite_identifier_key(col.name) == key), None
    )
    if column is None or (column.type or "").strip().upper() == "ANY":
        # ANY has different affinity in strict and non-strict tables.
        return None
    return SQLiteType.from_declared_type(column.type)


async def parent_reference_match(
    db, parent_table, fk, parent_pk, *, parent_alias="p", child_alias="t"
):
    # SQLite applies the parent column's affinity and collation when it
    # compares a foreign key. Putting the parent on the left supplies its
    # collation. Preserve a plain child column when normal comparison also
    # uses the parent's affinity, so SQLite can search an index on it.
    referenced = fk["column"] or parent_pk
    parent_affinity = await _column_affinity(db, parent_table, referenced)
    use_child = parent_affinity in NUMERIC_AFFINITIES
    if parent_affinity in (SQLiteType.TEXT, SQLiteType.BLOB):
        child_affinity = await _column_affinity(
            db, fk["other_table"], fk["other_column"]
        )
        use_child = child_affinity in (parent_affinity, SQLiteType.BLOB)
    # Otherwise unary + removes the child's affinity without converting its value.
    child = f"{escape_sqlite(child_alias)}.{escape_sqlite(fk['other_column'])}"
    if not use_child:
        child = "+" + child
    return f"{escape_sqlite(parent_alias)}.{escape_sqlite(referenced)} = {child}"


async def _reference_child_key(db, table):
    columns = await db.table_column_details(table)
    column_names = {sqlite_identifier_key(column.name) for column in columns}
    rowid = next(
        (alias for alias in ("rowid", "_rowid_", "oid") if alias not in column_names),
        None,
    )
    if rowid is not None:

        def has_rowid(conn):
            # A qualified identifier cannot fall back to a string literal.
            try:
                conn.execute(f"select t.{rowid} from {escape_sqlite(table)} t limit 0")
            except sqlite3.OperationalError as ex:
                if str(ex) != f"no such column: t.{rowid}":
                    raise
                return False
            return True

        if await db._cached_schema_lookup(
            ("reference_has_rowid", table), has_rowid, table
        ):
            return ((rowid, None),)

    # WITHOUT ROWID tables have non-null primary keys. Declared keys on an
    # ordinary table may contain NULLs and are then not an identity.
    pks = await db.primary_keys(table)
    nonnull = {column.name for column in columns if column.notnull}
    if not pks or not nonnull.issuperset(pks):
        return ()

    def pk_collations(conn):
        # A PRIMARY KEY term can override the column's declared collation.
        for index in conn.execute(f"PRAGMA index_list({escape_sqlite(table)})"):
            if index[3] == "pk":
                return {
                    term[2]: term[4]
                    for term in conn.execute(
                        f"PRAGMA index_xinfo({escape_sqlite(index[1])})"
                    )
                    if term[5]
                }
        return {}

    collations = await db._cached_schema_lookup(
        ("reference_pk_collations", table), pk_collations, table
    )
    return tuple((pk, collations.get(pk)) for pk in pks)


async def row_reference_filter(db, parent, fk, parent_pk, parent_id, param):
    child = fk["other_table"]
    column = fk["other_column"]
    # Qualify both columns so the same clause works for self-references.
    parent_alias = child + "_fk_parent"
    qualifier = escape_sqlite(parent_alias)
    parent_key = f"{qualifier}.{escape_sqlite(parent_pk)}"
    source = f"from {escape_sqlite(parent)} {qualifier} where {parent_key} = :{param}"
    referenced = fk["column"] or parent_pk
    if (
        isinstance(parent_id, (int, float))
        and sqlite_identifier_key(referenced) == sqlite_identifier_key(parent_pk)
        and await _column_affinity(db, parent, parent_pk) in NUMERIC_AFFINITIES
        and await _column_affinity(db, child, column) in NUMERIC_AFFINITIES
    ):
        # A numeric parent key and numeric affinity on both sides make this
        # equality equivalent, while letting SQLite search an index on the child.
        return f"{escape_sqlite(child)}.{escape_sqlite(column)} = (select {parent_key} {source})"

    key_columns = await _reference_child_key(db, child)
    if key_columns:
        # Find referencing rows with the same parent-to-child join as the
        # pills, which can seek through an index on the child foreign key.
        # Match the resulting identities in the outer table query.
        match = await parent_reference_match(
            db, parent, fk, parent_pk, parent_alias=parent_alias
        )
        keys = ", ".join(
            (
                f"{escape_sqlite(key)} collate {escape_sqlite(collation)}"
                if collation is not None
                else escape_sqlite(key)
            )
            for key, collation in key_columns
        )
        inner_keys = ", ".join(f"t.{escape_sqlite(key)}" for key, _ in key_columns)
        from_tables = (
            f"from {escape_sqlite(parent)} {qualifier} "
            f"join {escape_sqlite(child)} t on {match} "
            f"where {parent_key} = :{param}"
        )
        if len(key_columns) > 1:
            keys = f"({keys})"
        return f"{keys} in (select {inner_keys} {from_tables})"

    # All rowid aliases can be shadowed by real columns. Use the comparison
    # directly when there is no other non-null key to identify a child row.
    match = await parent_reference_match(
        db, parent, fk, parent_pk, parent_alias=parent_alias, child_alias=child
    )
    return f"exists (select 1 {source} and {match})"


async def row_reference_pills(ds, request, db, fk, parent_table, parent_pk, parent_id):
    query = await pill_query(
        ds, db, fk["other_table"], fk["other_column"], request.actor
    )
    match = await parent_reference_match(db, parent_table, fk, parent_pk)
    sql = f"""
        select {", ".join(query.select)}
        from {escape_sqlite(parent_table)} p
        join {escape_sqlite(query.table)} t on {match}
        {query.join}
        where p.{escape_sqlite(parent_pk)} = :id
        order by {query.order}
        limit :size
    """
    results = await db.execute(
        sql,
        {"id": parent_id, "size": REFERENCED_BY_PILLS},
        custom_time_limit=relationship_time_left_ms(ds, request),
    )
    items = []
    for row in results.dicts():
        # As with the table page's pills, skip a section when its row keys
        # cannot be represented by the JSON relationship data.
        if any(isinstance(row[key], bytes) for key in query.key_columns):
            return []
        if isinstance(row.get("_label"), bytes):
            row["_label"] = None
        items.append(pill_for_row(ds, db.name, query, row))
    return items


def row_reference_filter_url(ds, database, parent_table, fk, parent_id):
    # A column filter compares using the child column. Use the parent
    # row and actual relationship so the link uses the same comparison
    # as the count and pills, including the parent's collation.
    reference = [
        parent_table,
        fk["column"],
        fk["other_column"],
        encode_key_value(parent_id, typed=True),
    ]
    return ds.urls.modify(
        ds.urls.table(database, fk["other_table"]),
        add={"_fk": json.dumps(reference, separators=(",", ":"))},
    )


def reference_filter_url(ds, database, fk, value):
    key = fk["other_column"]
    if key.startswith("_"):
        key += "__exact"
    return "{}?{}".format(
        ds.urls.table(database, fk["other_table"]),
        urllib.parse.urlencode({key: value}),
    )


async def rows_pointing_at(ds, request, db, fk, values, size):
    """
    ``{value: entry}`` for the rows of ``fk["other_table"]`` that point at
    each of ``values``, with one query however many there are: the total,
    counted up to ``M2M_COUNT_CAP``, and pills for the ``size`` most recent.
    Each entry has the shape ``m2m_items_html()`` expects. Raises
    ``QueryInterrupted`` if the query runs past what is left of the
    request's ``relationship_time_limit_ms``, see
    ``relationship_time_left_ms()``, and ``sqlite3.Error`` if it fails, as
    it does for rows with a binary primary key, which JSON cannot hold.
    ``values`` that cannot be passed as JSON, such as binary ones, get no
    entry.
    """
    query = await pill_query(
        ds,
        db,
        fk["other_table"],
        fk["other_column"],
        request.actor if request is not None else None,
    )
    column = escape_sqlite(fk["other_column"])
    table = escape_sqlite(fk["other_table"])
    item = "json_array({})".format(
        ", ".join(
            [f"shown.{escape_sqlite(c)}" for c in query.key_columns]
            # JSON cannot hold a binary label: such a row is labelled by its key
            + (
                [
                    "case typeof(shown._label) when 'blob' then null else shown._label end"
                ]
                if len(query.select) > len(query.key_columns)
                else []
            )
        )
    )
    sql = f"""
    with page(id) as (select value from json_each(:ids))
    select page.id as id,
      (select count(*) from (
          select 1 from {table} t where t.{column} = page.id limit :count_cap
      )) as total,
      (select json_group_array({item}) from (
          select {", ".join(query.select)} from {table} t{query.join}
          where t.{column} = page.id order by {query.order} limit :size
      ) shown) as items
    from page
    """
    results = await db.execute(
        sql,
        {
            "ids": json.dumps([value for value in values if _json_key(value)]),
            "count_cap": M2M_COUNT_CAP + 1,
            "size": size,
        },
        custom_time_limit=relationship_time_left_ms(ds, request),
    )
    entries = {}
    for row in results.rows:
        total = row["total"]
        total_capped = total > M2M_COUNT_CAP
        if total_capped:
            total = M2M_COUNT_CAP
        items = []
        for raw in json.loads(row["items"] or "[]"):
            fields = dict(zip(query.key_columns, raw))
            if len(raw) > len(query.key_columns):
                fields["_label"] = raw[-1]
            items.append(pill_for_row(ds, db.name, query, fields))
        entries[row["id"]] = {
            "items": items,
            "total": total,
            "total_capped": total_capped,
            "truncated": total > len(items),
            "url": reference_filter_url(ds, db.name, fk, row["id"]),
        }
    return entries
