"""
Columns on the table page for tables with a foreign key that points at
this table: one column per referencing table, after the many-to-many
columns, with pills for the most recent rows that point at each row.
"""

import sqlite3

import markupsafe

from datasette.database import QueryInterrupted
from datasette.m2m import M2M_TABLE_DEFAULT_SIZE
from datasette.m2m_html import m2m_items_html
from datasette.referenced_by import rows_pointing_at
from datasette.relationship_columns import incoming_name, table_relationships
from datasette.utils import to_css_class

# Pills in each cell, the same as a many-to-many column
INCOMING_TABLE_SIZE = M2M_TABLE_DEFAULT_SIZE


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
            entries = await rows_pointing_at(
                ds, request, db, fk, values, INCOMING_TABLE_SIZE
            )
        except QueryInterrupted:
            header["timed_out"] = True
            entries = {}
        except sqlite3.Error:
            # Such as rows with a binary primary key, which JSON cannot hold:
            # the column is shown without pills, and the others are unaffected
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
