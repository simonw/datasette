"""
Rows of other tables that point at a row through a foreign key: the pills
in the table page's columns for them and in the row page's "Related rows"
section, which this also builds, see ``related_rows()``.
"""

import json
import sqlite3
import urllib.parse
from dataclasses import dataclass

from datasette.database import QueryInterrupted
from datasette.m2m import (
    M2M_COUNT_CAP,
    M2M_ROW_DEFAULT_SIZE,
    _json_key,
    relationship_time_left_ms,
)
from datasette.m2m_html import m2m_items_html
from datasette.resources import TableResource
from datasette.utils import escape_sqlite, path_from_row_pks

# Pills shown for each referencing table on the row page, the most recent by
# primary key: the same number as each many-to-many section there
REFERENCED_BY_PILLS = M2M_ROW_DEFAULT_SIZE


async def related_rows(
    ds, request, database, pk_value, m2m_sections, foreign_key_tables
):
    """
    The row page's "Related rows" section: ``{"sections", "empty_names"}``.

    ``sections`` has the many-to-many relationships, then the tables that
    point at the row, each with the same keys: ``kind`` (``m2m`` or
    ``ref``), ``label``, ``via``, ``via_url`` (where ``via`` links to, or
    None), ``total_text`` and ``total_url`` (the "N total" link, or None) and
    the rendered pills as ``html``. A many-to-many section also has the keys
    of its entry in ``m2m_sections``, and a table that points here has its
    ``table`` and ``column``.

    The junction table of a many-to-many relationship is not repeated as a
    table that points here: its heading links to its rows. ``empty_names``
    lists the tables with no rows that point here, as names for a sentence,
    with ``(column)`` added for a table that points here through more than
    one column - including one whose other column has rows.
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
    empty = [fk for fk in pointing if fk["count"] == 0]
    for fk in pointing:
        if fk["count"] == 0:
            continue
        if fk["count"] is None:
            total_text = "all rows"
        else:
            total_text = "{:,}{} total".format(
                fk["count"], "+" if fk["count_capped"] else ""
            )
        try:
            entry = (
                await rows_pointing_at(
                    ds, request, db, fk, [pk_value], REFERENCED_BY_PILLS
                )
            ).get(pk_value)
        except (QueryInterrupted, sqlite3.Error):
            # The heading and its link to the rows are still shown
            entry = None
        sections.append(
            {
                "kind": "ref",
                "label": fk["other_table"],
                "via": "where {} = this".format(fk["other_column"]),
                "via_url": None,
                "total_text": total_text,
                "total_url": fk["link"],
                "html": (
                    m2m_items_html(entry, include_total=False)
                    if entry and entry["items"]
                    else ""
                ),
                "table": fk["other_table"],
                "column": fk["other_column"],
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
            return fk["column"], fk["other_table"], fk["other_column"], label_sql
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


def _filter_url(ds, database, fk, value):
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
            "url": _filter_url(ds, db.name, fk, row["id"]),
        }
    return entries
