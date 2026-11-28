"""
HTML rendering for many-to-many relationships on table and row pages.
"""

import json

import markupsafe

from datasette.utils import to_css_class


def _json_attr(value):
    return markupsafe.escape(json.dumps(value))


def total_text(entry):
    "'315 total', or '10,000+ total' when the count was capped"
    total = "{:,}".format(entry["total"])
    if entry["total_capped"]:
        total += "+"
    return f"{total} total"


def m2m_items_html(entry, include_total=True):
    "Links to the related rows, followed by a 'N total' link when truncated"
    bits = []
    for item in entry["items"]:
        bits.append(
            '<a class="m2m-item" href="{url}" data-value="{value}">{label}</a>'.format(
                url=markupsafe.escape(item["url"]),
                value=_json_attr(item["value"]),
                label=markupsafe.escape(item["label"]),
            )
        )
    html = ""
    if bits:
        html = '<span class="m2m-items">{}</span>'.format("".join(bits))
    if include_total and entry["truncated"]:
        html += ' <a class="m2m-total" href="{url}">{text}</a>'.format(
            url=markupsafe.escape(entry["url"]),
            text=markupsafe.escape(total_text(entry)),
        )
    return markupsafe.Markup(html)


def m2m_column_header(name, info, table_url):
    return {
        "name": name,
        "column": info["column"],
        "near_column": info["near_column"],
        "other_column": info["other_column"],
        "label_column": info["label_column"],
        # The write endpoint for one row, see M2MWriteView
        "write_path_template": f"{table_url}/{{row_path}}/-/m2m/{name}",
        "css_class": "col-m2m-" + to_css_class(name),
        "label": info["label"],
        "junction": info["junction"],
        "table": info["table"],
        "can_add": info["can_add"],
        "can_remove": info["can_remove"],
        "other_column_is_pk": info.get("other_column_is_pk", False),
        "autocomplete_url": info.get("autocomplete_url"),
        "timed_out": info["timed_out"] or bool(info["error"]),
        "title": (
            "Related {} rows, through the {} junction table. This is not a column of this table."
        ).format(info["table"], info["junction"]),
    }


def attach_m2m_cells(m2m, display_rows, table_url):
    """
    Attach an ``m2m_cells`` list to each display row, one cell per
    relationship in ``m2m`` (the ``m2m`` extra), and return the list of
    column headers.
    """
    headers = [m2m_column_header(name, info, table_url) for name, info in m2m.items()]
    for row in display_rows:
        cells = []
        for header in headers:
            info = m2m[header["name"]]
            entry = info["rows"].get(row.row_path) if row.row_path else None
            if header["timed_out"]:
                html = markupsafe.Markup(
                    '<span class="m2m-timed-out" title="{}">timed out</span>'
                ).format(info["error"] or "Fetching related rows took too long")
            elif entry is None:
                html = markupsafe.Markup("")
            else:
                html = m2m_items_html(entry)
            cells.append(
                {
                    "name": header["name"],
                    "label": header["label"],
                    "css_class": header["css_class"],
                    # Show a button that opens the link editor for this cell
                    "editable": bool(
                        row.row_path
                        and entry is not None
                        and not header["timed_out"]
                        and (header["can_add"] or header["can_remove"])
                    ),
                    "value": html,
                    "total": entry["total"] if entry else None,
                    "total_capped": entry["total_capped"] if entry else False,
                    "row_path": row.row_path,
                }
            )
        row.m2m_cells = cells
    return headers


def row_m2m_sections(m2m, row_path, table_url):
    "One section per relationship for the row page"
    sections = []
    for name, info in m2m.items():
        header = m2m_column_header(name, info, table_url)
        entry = info["rows"].get(row_path)
        if header["timed_out"]:
            html = markupsafe.Markup(
                '<span class="m2m-timed-out" title="{}">timed out</span>'
            ).format(info["error"] or "Fetching related rows took too long")
        elif entry is None or not entry["items"]:
            html = markupsafe.Markup('<span class="m2m-none">None</span>')
        else:
            html = m2m_items_html(entry, include_total=False)
        sections.append(
            {
                **header,
                "editable": bool(
                    entry is not None
                    and not header["timed_out"]
                    and (header["can_add"] or header["can_remove"])
                ),
                "row_path": row_path,
                "entry": entry,
                "html": html,
                "total_text": total_text(entry) if entry else None,
            }
        )
    return sections
