"""
Tables with foreign keys that point at a row, shown in the row page's
"Related rows" section after its many-to-many relationships: one block per
referencing table, with a pill for each of the first rows that point at
this row.
"""

from datasette.database import QueryInterrupted
from datasette.m2m import M2M_ROW_DEFAULT_SIZE
from datasette.utils import escape_sqlite, path_from_row_pks

# Pills shown for each referencing table, the most recent by primary key:
# the same number as each many-to-many section on the row page
REFERENCED_BY_PILLS = M2M_ROW_DEFAULT_SIZE


async def referenced_by_sections(
    ds, database, pk_value, foreign_key_tables, m2m_sections
):
    """
    Split ``foreign_key_tables`` into:

    - ``sections``: tables with referencing rows, each with ``pills``, a list
      of ``{"label", "url"}`` for the first REFERENCED_BY_PILLS of them,
      newest first. ``pills`` is None if they could not be read in time.
    - ``empty``: tables with no rows referencing this one
    - ``empty_names``: those tables as names to list in a sentence, with the
      column added, as ``table (column)``, for a table that points at this
      one through more than one column - including one whose other column
      has rows in ``sections``

    The junction table of a many-to-many relationship in ``m2m_sections`` is
    left out, since that relationship's heading links to its rows. A table
    whose count timed out (``count`` is None) goes in ``sections``.
    """
    db = ds.databases[database]
    junctions = {section["junction"] for section in m2m_sections or []}
    sections, empty = [], []
    for fk in foreign_key_tables:
        if fk["other_table"] in junctions:
            continue
        if fk["count"] == 0:
            empty.append(fk)
            continue
        sections.append({**fk, "pills": await _pills(ds, db, database, fk, pk_value)})
    tables = [fk["other_table"] for fk in sections + empty]
    empty_names = [
        (
            "{} ({})".format(fk["other_table"], fk["other_column"])
            if tables.count(fk["other_table"]) > 1
            else fk["other_table"]
        )
        for fk in empty
    ]
    return {"sections": sections, "empty": empty, "empty_names": empty_names}


async def _borrowed_label(db, table, filter_column):
    """
    For a table with no label column, such as a junction table: the first
    of its other foreign keys whose table has one, as
    ``(column, other_table, other_column, label_sql)``, or None, where
    ``label_sql`` is that table's label with the alias ``j``. Its rows are
    then labelled by the row that foreign key points to.
    """
    for fk in await db.foreign_keys_for_table(table):
        if fk["column"] == filter_column:
            continue
        label_sql = await db.label_sql_for_table(fk["other_table"], alias="j")
        if label_sql:
            return fk["column"], fk["other_table"], fk["other_column"], label_sql
    return None


async def _pills(ds, db, database, fk, pk_value):
    other_table = fk["other_table"]
    pks = await db.primary_keys(other_table)
    use_rowid = not pks
    key_columns = pks or ["rowid"]
    select = [f"t.{escape_sqlite(c)} as {escape_sqlite(c)}" for c in key_columns]
    join = ""
    label_sql = await db.label_sql_for_table(other_table, alias="t")
    if label_sql:
        select.append(f"{label_sql} as _label")
    else:
        borrowed = await _borrowed_label(db, other_table, fk["other_column"])
        if borrowed:
            column, joined_table, joined_column, joined_label_sql = borrowed
            select.append(f"{joined_label_sql} as _label")
            joined = escape_sqlite(joined_table)
            on = f"j.{escape_sqlite(joined_column)} = t.{escape_sqlite(column)}"
            join = f" left join {joined} j on {on}"
    sql = "select {} from {} t{} where t.{} = :id order by {} limit {}".format(
        ", ".join(select),
        escape_sqlite(other_table),
        join,
        escape_sqlite(fk["other_column"]),
        ", ".join(f"t.{escape_sqlite(c)} desc" for c in key_columns),
        REFERENCED_BY_PILLS,
    )
    try:
        results = await db.execute(
            sql,
            {"id": pk_value},
            custom_time_limit=ds.capped_time_limit_ms(
                ds.setting("facet_time_limit_ms")
            ),
        )
    except QueryInterrupted:
        return None
    pills = []
    for row in results.rows:
        row = dict(row)
        path = path_from_row_pks(row, pks, use_rowid)
        label = row.get("_label")
        if label is None or str(label).strip() == "":
            label = path_from_row_pks(row, pks, use_rowid, quote=False)
        pills.append(
            {"label": str(label), "url": ds.urls.row(database, other_table, path)}
        )
    return pills
