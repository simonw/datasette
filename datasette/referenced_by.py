"""
Incoming many-to-one foreign key references on the table page.

A table T is referenced by another table R when R has a single-column
foreign key to a column of T, such as ``pets.user_id`` referencing
``users.id``. These are shown on the table page as one compact
"Referenced by" column of counts, and individual references can be
promoted by configuration to their own column of pills, like the
many-to-many columns in datasette/m2m.py - the prefetch, JSON shapes and
cell rendering here follow the same patterns as that module.

The ``referenced_by_sections`` helper at the end of this module covers
the row page: it splits a row's incoming foreign keys into the sections
shown in its "Related rows" section after the many-to-many
relationships, one block per referencing table, with a pill for each of
the first rows that point at this row.
"""

import json
import sqlite3
import urllib.parse
from dataclasses import dataclass, field

from datasette.database import QueryInterrupted
from datasette.m2m import (
    M2M_COUNT_CAP,
    M2M_ROW_DEFAULT_SIZE,
    _column_is_indexed,
    _exact_filter_key,
    _json_key,
    _linking_values_for_rows,
    _row_has_column,
    _row_key_value,
    displayed_m2m_relations_for_table,
    incoming_foreign_keys_for_table,
    m2m_display_available,
    row_paths_for_rows,
    warn_m2m_config_once,
)
from datasette.resources import TableResource
from datasette.utils import (
    encode_key_value,
    escape_sqlite,
    path_from_row_pks,
    untyped_columns,
)

# Counts listed in one "Referenced by" cell before "and N more" takes over
REFERENCED_BY_CELL_LIMIT = 8


@dataclass
class IncomingReference:
    "An incoming foreign key reference shown on a table page"

    # The table holding the foreign key, such as "pets"
    table: str
    # Its foreign key column, such as "user_id"
    column: str
    # The column of this table that the foreign key references, such as "id"
    referenced_column: str
    # Column header / section label: the label from configuration, or the
    # referencing table's name
    label: str
    # True if configuration promotes this reference to its own column
    promoted: bool = False
    # Label column of the referencing table, or None to show key values
    label_column: str | None = None
    # Primary key columns of the referencing table
    ref_pks: list = field(default_factory=list)
    # True if the referencing table's single primary key needs typed key
    # encoding in row URLs, see untyped_columns()
    ref_pk_typed: bool = False

    @property
    def key(self):
        "The reference's name, such as ``pets.user_id``"
        return f"{self.table}.{self.column}"


def _parse_related_config(database, table, related_config, incoming):
    """
    Work out the ``related`` table configuration: ``{key: label}`` for the
    references it promotes, where ``key`` is ``"table.column"`` and
    ``label`` is the configured label or None. ``incoming`` is the list
    from ``incoming_foreign_keys_for_table()``. Configuration mistakes are
    logged once, like many-to-many configuration mistakes.
    """
    promoted = {}
    if related_config is None:
        return promoted
    if not isinstance(related_config, list):
        warn_m2m_config_once(
            database,
            table,
            ("related", "value"),
            f"Ignoring the related configuration of table {table} in "
            f"database {database}: expected false or a list of reference "
            f"names, got {related_config!r}",
        )
        return promoted
    by_key = {
        f"{fk['other_table']}.{fk['other_column']}": fk for fk in incoming
    }
    by_table = {}
    for fk in incoming:
        by_table.setdefault(fk["other_table"], []).append(fk)
    for entry in related_config:
        label = None
        if isinstance(entry, dict):
            name = entry.get("name")
            label = entry.get("label")
        else:
            name = entry
        if not isinstance(name, str) or not name:
            warn_m2m_config_once(
                database,
                table,
                ("related", "item", repr(entry)),
                f"Ignoring {entry!r} in the related configuration of "
                f"table {table} in database {database}: expected a "
                'reference name or an object with a "name"',
            )
            continue
        if name in by_key:
            promoted[name] = label
        elif name in by_table and len(by_table[name]) == 1:
            # A table with exactly one reference to this table can be
            # named without its column
            fk = by_table[name][0]
            promoted[f"{fk['other_table']}.{fk['other_column']}"] = label
        else:
            warn_m2m_config_once(
                database,
                table,
                ("related", "name", name),
                f"Ignoring {name!r} in the related configuration of "
                f"table {table} in database {database}: it is not an "
                f"incoming foreign key reference to {table}",
            )
    return promoted


async def incoming_references_for_table(datasette, request, database, table):
    """
    The incoming references to show for ``table``, as a list of
    ``IncomingReference`` in referencing table then column order.

    A reference is shown when it is a single-column foreign key to a
    single column of ``table``, the actor can view the referencing table,
    and either the referencing column is the leftmost column of an index
    or the reference is listed in the table's ``related`` configuration.
    A referencing table that is already displayed on this table as a
    many-to-many junction is not shown again. Tables with a compound
    primary key, and views, have no incoming references, as with
    many-to-many relationships. The ``related`` configuration key can be
    ``false`` to show none, or a list of reference names (``"pets"`` or
    ``"pets.user_id"``), or dictionaries with ``name`` and an optional
    ``label``, to promote those references to their own columns.
    """
    if not m2m_display_available():
        return []
    db = datasette.get_database(database)
    if not await db.table_exists(table):
        return []
    if table in await db.view_names():
        return []
    pks = await db.primary_keys(table)
    if len(pks) != 1:
        return []
    config = (await datasette.table_config(database, table)) or {}
    related_config = config.get("related")
    if related_config is False:
        return []
    incoming = await incoming_foreign_keys_for_table(db, table)
    if not incoming:
        return []
    promoted = _parse_related_config(database, table, related_config, incoming)
    # Junction tables already displayed as many-to-many columns are shown
    # once, as their many-to-many column
    junction_tables = {
        displayed.relation.junction
        for displayed in await displayed_m2m_relations_for_table(
            datasette, request, database, table
        )
    }
    actor = request.actor if request is not None else None
    references = []
    for fk in incoming:
        ref_table = fk["other_table"]
        ref_column = fk["other_column"]
        key = f"{ref_table}.{ref_column}"
        is_promoted = key in promoted
        if ref_table in junction_tables and not is_promoted:
            continue
        if not await datasette.allowed(
            action="view-table",
            resource=TableResource(database=db.name, table=ref_table),
            actor=actor,
        ):
            continue
        if not is_promoted and not await _column_is_indexed(
            db, ref_table, ref_column
        ):
            continue
        ref_pks = await db.primary_keys(ref_table)
        ref_pk_typed = False
        if len(ref_pks) == 1:
            column_types = {
                c.name: c.type
                for c in await db.table_column_details(ref_table)
            }
            ref_pk_typed = (
                column_types.get(ref_pks[0]) or ""
            ).strip().upper() in ("", "BLOB")
        references.append(
            IncomingReference(
                table=ref_table,
                column=ref_column,
                referenced_column=fk["column"] or pks[0],
                label=promoted.get(key) or ref_table,
                promoted=is_promoted,
                label_column=await db.label_column_for_table(ref_table),
                ref_pks=ref_pks,
                ref_pk_typed=ref_pk_typed,
            )
        )
    return references


def referenced_by_filtered_url(datasette, db, reference, key):
    "The referencing table filtered to the rows that reference ``key``"
    table_url = datasette.urls.table(db.name, reference.table)
    query = urllib.parse.urlencode(
        {_exact_filter_key(reference.column): str(key)}
    )
    return f"{table_url}?{query}"


def referenced_by_item(datasette, db, reference, value, label):
    "One referencing row, in the shape many-to-many items use"
    if len(reference.ref_pks) == 1:
        url = datasette.urls.row(
            db.name,
            reference.table,
            encode_key_value(value, reference.ref_pk_typed),
        )
    else:
        # No single primary key: link to the row by its rowid
        url = datasette.urls.row(db.name, reference.table, str(value))
    return {
        "value": value,
        "label": label if label not in (None, "") else str(value),
        "url": str(url),
    }


async def fetch_reference_data(
    datasette, db, reference, keys, size, time_limit_ms=None
):
    """
    Fetch a capped count for each value in ``keys`` (values of the
    reference's referenced column), plus - for a promoted reference - the
    first ``size`` referencing rows per key, using one query.

    Returns ``{key: {"total", "total_capped", "truncated", "url"}}``, with
    an ``items`` list for promoted references. Raises ``QueryInterrupted``
    or ``sqlite3.Error`` on a timeout or error.
    """
    keys = [key for key in dict.fromkeys(keys) if _json_key(key)]
    if not keys:
        return {}
    ref_table = escape_sqlite(reference.table)
    fk_column = escape_sqlite(reference.column)
    items_select = "null"
    if reference.promoted:
        order_column = reference.ref_pks[0] if len(reference.ref_pks) == 1 else "rowid"
        label_select = (
            f"R.{escape_sqlite(reference.label_column)}"
            if reference.label_column
            else "null"
        )
        items_select = f"""(select json_group_array(json_array(value, label)) from (
          select R.{escape_sqlite(order_column)} as value,
            {label_select} as label
          from {ref_table} R
          where R.{fk_column} = page.id
          order by R.{escape_sqlite(order_column)} desc limit :ref_size
        ))"""
    sql = f"""
    with page(id) as (select value from json_each(:ref_ids))
    select page.id as id,
      (select count(*) from (
          select 1 from {ref_table}
          where {ref_table}.{fk_column} = page.id
          limit :ref_count_cap
      )) as total,
      {items_select} as items
    from page
    """
    results = await db.execute(
        sql,
        {
            "ref_ids": json.dumps(keys),
            "ref_count_cap": M2M_COUNT_CAP + 1,
            "ref_size": size,
        },
        custom_time_limit=time_limit_ms,
    )
    fetched = {}
    for row in results.rows:
        total = row["total"]
        total_capped = total > M2M_COUNT_CAP
        if total_capped:
            total = M2M_COUNT_CAP
        entry = {
            "total": total,
            "total_capped": total_capped,
            "truncated": total_capped,
            "url": referenced_by_filtered_url(
                datasette, db, reference, row["id"]
            ),
        }
        if reference.promoted:
            raw_items = json.loads(row["items"]) if row["items"] else []
            entry["items"] = [
                referenced_by_item(datasette, db, reference, raw[0], raw[1])
                for raw in raw_items
            ]
            entry["truncated"] = total_capped or total > len(entry["items"])
        fetched[row["id"]] = entry
    return fetched


async def referenced_by_data_for_rows(
    datasette,
    request,
    db,
    table,
    rows,
    pks,
    size,
    row_paths=None,
    references=None,
):
    """
    Per-row incoming reference data for the table page:
    ``{row_path: {reference_key: entry}}`` for the incoming references of
    ``table``, for the given rows. Each entry is as returned by
    ``fetch_reference_data()``, or ``{"timed_out": True}`` (with an
    ``error`` message if the query failed) when fetching that reference
    did not complete.
    """
    if not m2m_display_available():
        return {}
    if references is None:
        references = await incoming_references_for_table(
            datasette, request, db.name, table
        )
    if not references:
        return {}
    if row_paths is None:
        typed_pks = untyped_columns(await db.table_column_details(table))
        row_paths = row_paths_for_rows(rows, pks, typed_pks)
    # The value each reference matches on, per row: usually the primary
    # key, which the rows always include, but a foreign key can reference
    # another column, which ?_nocol= may have hidden - read those by
    # primary key, as m2m_data_for_rows() does for its linking columns
    referenced_columns = {r.referenced_column for r in references}
    hidden_columns = await _linking_values_for_rows(
        db,
        table,
        rows,
        pks,
        {
            column
            for column in referenced_columns
            if rows and not _row_has_column(rows[0], column)
        },
    )
    values_by_column = {}
    for column in referenced_columns:
        if column in hidden_columns:
            values_by_column[column] = hidden_columns[column]
        else:
            values_by_column[column] = [
                _row_key_value(row, column) for row in rows
            ]
    data = {row_path: {} for row_path in row_paths}
    for reference in references:
        values = values_by_column[reference.referenced_column]
        keys_by_path = {
            row_path: value
            for row_path, value in zip(row_paths, values)
            if value is not None and _json_key(value)
        }
        if not keys_by_path:
            continue
        try:
            fetched = await fetch_reference_data(
                datasette,
                db,
                reference,
                list(keys_by_path.values()),
                size,
                time_limit_ms=datasette.setting("facet_time_limit_ms"),
            )
        except QueryInterrupted:
            fetched = None
            error_entry = {"timed_out": True}
        except sqlite3.Error as e:
            fetched = None
            error_entry = {"timed_out": True, "error": str(e)}
        for row_path, key in keys_by_path.items():
            if fetched is None:
                data[row_path][reference.key] = dict(error_entry)
                continue
            entry = fetched.get(key)
            if entry is None:
                entry = {
                    "total": 0,
                    "total_capped": False,
                    "truncated": False,
                    "url": referenced_by_filtered_url(
                        datasette, db, reference, key
                    ),
                }
                if reference.promoted:
                    entry["items"] = []
            data[row_path][reference.key] = entry
    return data


def referenced_by_metadata(datasette, db, references):
    """
    The data for the ``referenced_by`` extra: one dictionary per incoming
    reference of a table, with the URL of the referencing table filtered
    to one row of this table as a template with a ``{value}`` placeholder.
    """
    metadata = []
    for reference in references:
        table_url = datasette.urls.table(db.name, reference.table)
        filter_key = urllib.parse.quote_plus(
            _exact_filter_key(reference.column)
        )
        metadata.append(
            {
                "name": reference.key,
                "table": reference.table,
                "column": reference.column,
                "referenced_column": reference.referenced_column,
                "label": reference.label,
                "promoted": reference.promoted,
                "label_column": reference.label_column,
                "url_template": f"{table_url}?{filter_key}={{value}}",
            }
        )
    return metadata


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
    ``(column, other_table, other_column, label_column)``, or None. Its rows
    are then labelled by the row that foreign key points to.
    """
    for fk in await db.foreign_keys_for_table(table):
        if fk["column"] == filter_column:
            continue
        label_column = await db.label_column_for_table(fk["other_table"])
        if label_column:
            return fk["column"], fk["other_table"], fk["other_column"], label_column
    return None


async def _pills(ds, db, database, fk, pk_value):
    other_table = fk["other_table"]
    pks = await db.primary_keys(other_table)
    use_rowid = not pks
    key_columns = pks or ["rowid"]
    select = [f"t.{escape_sqlite(c)} as {escape_sqlite(c)}" for c in key_columns]
    join = ""
    label_column = await db.label_column_for_table(other_table)
    if label_column:
        select.append(f"t.{escape_sqlite(label_column)} as _label")
    else:
        borrowed = await _borrowed_label(db, other_table, fk["other_column"])
        if borrowed:
            column, joined_table, joined_column, joined_label = borrowed
            select.append(f"j.{escape_sqlite(joined_label)} as _label")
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
