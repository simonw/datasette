"""
Columns on the table page for tables with a foreign key that points at
this table: one column per referencing table, after the many-to-many
columns, with pills for the most recent rows that point at each row.
"""

import json
import urllib.parse

import markupsafe

from datasette.database import QueryInterrupted
from datasette.m2m import (
    M2M_COUNT_CAP,
    M2M_TABLE_DEFAULT_SIZE,
    _column_is_indexed,
    incoming_foreign_keys_for_table,
    m2m_display_available,
)
from datasette.m2m_html import m2m_items_html
from datasette.referenced_by import pill_for_row, pill_query
from datasette.resources import TableResource
from datasette.utils import escape_sqlite, to_css_class

# Pills in each cell, the same as a many-to-many column
INCOMING_TABLE_SIZE = M2M_TABLE_DEFAULT_SIZE
# Columns shown at most, the first in table name order
INCOMING_COLUMNS_LIMIT = 10


async def incoming_relations(ds, request, db, table, m2m):
    """
    The foreign keys from other tables to ``table`` that get a column: each
    on a single column that points at the table's single-column primary key,
    from a table the actor can view, with an index on the referencing
    column, so each page reads only the rows it shows. The junction tables
    of the many-to-many columns in ``m2m`` are left out.
    """
    pks = await db.primary_keys(table)
    if len(pks) != 1 or not m2m_display_available():
        return []
    junctions = {info.get("junction") for info in (m2m or {}).values()}
    relations = []
    allowed = {}
    for fk in await incoming_foreign_keys_for_table(db, table):
        other_table = fk["other_table"]
        if other_table in junctions:
            continue
        if (fk["column"] or pks[0]) != pks[0]:
            continue
        if not await _column_is_indexed(db, other_table, fk["other_column"]):
            continue
        if other_table not in allowed:
            allowed[other_table] = await ds.allowed(
                action="view-table",
                resource=TableResource(database=db.name, table=other_table),
                actor=request.actor,
            )
        if allowed[other_table]:
            relations.append(fk)
        if len(relations) == INCOMING_COLUMNS_LIMIT:
            break
    return relations


def _filter_url(ds, database, fk, value):
    key = fk["other_column"]
    if key.startswith("_"):
        key += "__exact"
    return "{}?{}".format(
        ds.urls.table(database, fk["other_table"]),
        urllib.parse.urlencode({key: value}),
    )


async def _cells_for_relation(ds, db, fk, values):
    """
    ``{value: entry}`` for the rows of ``fk["other_table"]`` that point at
    each of ``values``, with one query for the whole page. Each entry has
    the shape ``m2m_items_html()`` expects. Raises ``QueryInterrupted`` if
    the query takes longer than the facet time limit.
    """
    query = await pill_query(db, fk["other_table"], fk["other_column"])
    column = escape_sqlite(fk["other_column"])
    table = escape_sqlite(fk["other_table"])
    item = "json_array({})".format(
        ", ".join(
            [f"shown.{escape_sqlite(c)}" for c in query.key_columns]
            + (["shown._label"] if len(query.select) > len(query.key_columns) else [])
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
            "ids": json.dumps(values),
            "count_cap": M2M_COUNT_CAP + 1,
            "size": INCOMING_TABLE_SIZE,
        },
        custom_time_limit=ds.capped_time_limit_ms(ds.setting("facet_time_limit_ms")),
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


async def attach_incoming_cells(ds, request, db, table, rows, display_rows, m2m):
    """
    Attach an ``incoming_cells`` list to each of ``display_rows`` (which
    match ``rows``), one cell per column, and return the column headers.
    """
    relations = await incoming_relations(ds, request, db, table, m2m)
    if not relations:
        return []
    pk = (await db.primary_keys(table))[0]
    values = [row[pk] for row in rows]
    headers = []
    for fk in relations:
        name = "{}.{}".format(fk["other_table"], fk["other_column"])
        header = {
            "name": name,
            "table": fk["other_table"],
            "column": fk["other_column"],
            "css_class": "incoming-col-" + to_css_class(name),
            "title": "{} rows whose {} is this row".format(
                fk["other_table"], fk["other_column"]
            ),
            "timed_out": False,
        }
        try:
            entries = await _cells_for_relation(ds, db, fk, values)
        except QueryInterrupted:
            header["timed_out"] = True
            entries = {}
        headers.append(header)
        for value, display_row in zip(values, display_rows):
            entry = entries.get(value)
            if header["timed_out"]:
                html = markupsafe.Markup(
                    '<span class="m2m-timed-out" title="Fetching the rows that '
                    'point here took too long">timed out</span>'
                )
            elif not entry or not entry["items"]:
                html = markupsafe.Markup("")
            else:
                html = m2m_items_html(entry)
            display_row.incoming_cells.append(
                {
                    "name": name,
                    "css_class": header["css_class"],
                    "value": html,
                    "total": entry["total"] if entry else None,
                }
            )
    return headers
