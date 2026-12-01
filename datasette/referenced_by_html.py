"""
HTML rendering for incoming foreign key references on the table page,
following datasette/m2m_html.py.
"""

import markupsafe

from datasette.m2m_html import m2m_items_html
from datasette.referenced_by import REFERENCED_BY_CELL_LIMIT
from datasette.utils import to_css_class

escape = markupsafe.escape


def _timed_out_html(entry):
    return markupsafe.Markup(
        '<span class="m2m-timed-out" title="{}">timed out</span>'
    ).format(
        entry.get("error") or "Fetching referencing rows took too long"
    )


def _count_text(reference, entry):
    "``5 pets rows``, or ``1 messages row (sender_id)`` if disambiguated"
    total = "{:,}".format(entry["total"])
    if entry["total_capped"]:
        total += "+"
    text = "{} {} row{}".format(
        total,
        reference["table"],
        "" if entry["total"] == 1 and not entry["total_capped"] else "s",
    )
    if reference.get("disambiguate"):
        text += f" ({reference['column']})"
    return text


def referenced_by_counts_html(entries, references, row_url):
    """
    The "Referenced by" counts cell for one row: a link per reference
    with a non-zero count, ``5 pets rows · 2 reviews rows``, at most
    ``REFERENCED_BY_CELL_LIMIT`` of them, then "and N more" linking to
    the row page. ``references`` is the ``referenced_by`` extra's
    metadata for the counts (not promoted) references.
    """
    parts = []
    listed = 0
    unlisted = 0
    for reference in references:
        entry = entries.get(reference["name"])
        if entry is None:
            continue
        if entry.get("timed_out"):
            parts.append(_timed_out_html(entry))
            continue
        if not entry["total"]:
            continue
        if listed >= REFERENCED_BY_CELL_LIMIT:
            unlisted += 1
            continue
        listed += 1
        parts.append(
            '<a href="{}">{}</a>'.format(
                escape(entry["url"]), escape(_count_text(reference, entry))
            )
        )
    if unlisted:
        parts.append(
            '<a href="{}">and {} more</a>'.format(escape(row_url), unlisted)
        )
    return markupsafe.Markup(" · ".join(parts))


def referenced_by_column_headers(references):
    """
    Column headers for the counts column and each promoted reference,
    from the ``referenced_by`` extra's metadata. The counts column comes
    first, then the promoted references in metadata order.
    """
    headers = []
    counts = [r for r in references if not r["promoted"]]
    if counts:
        headers.append(
            {
                "name": "referenced_by",
                "label": "Referenced by",
                "table": None,
                "column": None,
                "css_class": "referenced-by-col-counts",
                "title": (
                    "Rows in other tables that reference each row of "
                    "this table. This is not a column of this table."
                ),
            }
        )
    for reference in references:
        if not reference["promoted"]:
            continue
        headers.append(
            {
                "name": reference["name"],
                "label": reference["label"],
                "table": reference["table"],
                "column": reference["column"],
                "css_class": "referenced-by-col-"
                + to_css_class(reference["name"]),
                "title": (
                    "Rows of {} that reference each row of this table "
                    "through {}. This is not a column of this table."
                ).format(reference["table"], reference["column"]),
            }
        )
    return headers


def attach_referenced_by_cells(references, rows_data, display_rows, table_url):
    """
    Attach a ``referenced_by_cells`` list to each display row - one cell
    for the counts column, if any reference is not promoted, and one per
    promoted reference - and return the list of column headers.
    ``references`` is the ``referenced_by`` extra's metadata and
    ``rows_data`` the per-row data from ``referenced_by_data_for_rows()``.
    """
    headers = referenced_by_column_headers(references)
    if not headers:
        return headers
    counts_references = [r for r in references if not r["promoted"]]
    # A table that contributes two counts references names the column of
    # each, such as "3 messages rows (sender_id)"
    tables = [r["table"] for r in counts_references]
    for reference in counts_references:
        reference["disambiguate"] = tables.count(reference["table"]) > 1
    promoted = [r for r in references if r["promoted"]]
    for row in display_rows:
        entries = rows_data.get(row.row_path) if row.row_path else None
        entries = entries or {}
        cells = []
        for header in headers:
            if header["name"] == "referenced_by":
                html = referenced_by_counts_html(
                    entries,
                    counts_references,
                    f"{table_url}/{row.row_path}",
                )
            else:
                entry = entries.get(header["name"])
                if entry is not None and entry.get("timed_out"):
                    html = _timed_out_html(entry)
                elif entry is None:
                    html = markupsafe.Markup("")
                else:
                    html = m2m_items_html(entry, info={})
            cells.append(
                {
                    "name": header["name"],
                    "css_class": header["css_class"],
                    "value": html,
                    "row_path": row.row_path,
                }
            )
        row.referenced_by_cells = cells
    return headers
