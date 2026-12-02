"""
Columns on the table page for tables with a foreign key that points at
this table: one column per referencing table, after the many-to-many
columns, with pills for the most recent rows that point at each row.
"""

import json
import urllib.parse

import markupsafe

from datasette.database import QueryInterrupted
from datasette.m2m import M2M_COUNT_CAP, M2M_TABLE_DEFAULT_SIZE
from datasette.m2m_html import m2m_items_html
from datasette.referenced_by import pill_for_row, pill_query
from datasette.relationship_columns import incoming_name, table_relationships
from datasette.utils import escape_sqlite, to_css_class

# Pills in each cell, the same as a many-to-many column
INCOMING_TABLE_SIZE = M2M_TABLE_DEFAULT_SIZE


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
        custom_time_limit=ds.setting("relationship_time_limit_ms"),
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


async def incoming_cells_for_rows(ds, request, db, table, rows):
    """
    ``(headers, cells)`` for the foreign keys from other tables to show as
    columns: a column header for each, and for each of ``rows`` a list with
    a cell for each.
    """
    relations = await (
        await table_relationships(ds, request, db, table)
    ).chosen_incoming()
    rows_cells = [[] for _ in rows]
    if not relations:
        return [], rows_cells
    pk = (await db.primary_keys(table))[0]
    values = [row[pk] for row in rows]
    headers = []
    for fk in relations:
        name = incoming_name(fk)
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
        for value, cells in zip(values, rows_cells):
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
            cells.append(
                {
                    "name": name,
                    "css_class": header["css_class"],
                    "value": html,
                    "total": entry["total"] if entry else None,
                }
            )
    return headers, rows_cells
