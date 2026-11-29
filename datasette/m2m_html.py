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


def _pill_text(value):
    "Text for one extra column value in a pill, or None for an empty value"
    if value is None or isinstance(value, (dict, list)):
        return None
    if isinstance(value, bool):
        value = int(value)
    text = str(value)
    return text if text.strip() else None


def pill_extra_values(item, pill_columns, unique_pair=True):
    """
    ``[(column, [values...])]`` for the extra column values shown in an item's
    pill. Empty values (null or blank) are left out, and so are columns with
    no values. When the pair is linked by more than one junction row each
    column has its distinct values, in order.
    """
    through = item.get("through")
    if not pill_columns or through is None:
        return []
    rows = [through] if unique_pair else list(through)
    shown = []
    for column in pill_columns:
        values = []
        for row in rows:
            text = _pill_text((row or {}).get(column))
            if text is not None and text not in values:
                values.append(text)
        if values:
            shown.append((column, values))
    return shown


def _pill_html(item, pill_columns, unique_pair):
    """
    The HTML for one related row's pill: its label, then the values of the
    pill columns, each after a middle dot, in a lighter colour. Labels and
    values are user data, so everything is escaped.
    """
    escape = markupsafe.escape
    label = item["label"]
    extras = pill_extra_values(item, pill_columns, unique_pair)
    url = escape(item["url"])
    value = _json_attr(item["value"])
    if not extras:
        return (
            f'<a class="m2m-item" href="{url}" data-value="{value}">{escape(label)}</a>'
        )
    title = " · ".join(
        [label]
        + ["{}: {}".format(column, ", ".join(values)) for column, values in extras]
    )
    extra = "".join(
        '<span class="m2m-item-sep">·</span>'
        '<span class="m2m-item-extra-value">{}</span>'.format(escape(", ".join(values)))
        for _, values in extras
    )
    return (
        f'<a class="m2m-item m2m-item-has-extra" href="{url}" data-value="{value}" '
        f'title="{escape(title)}"><span class="m2m-item-label">{escape(label)}</span>'
        f'<span class="m2m-item-extra">{extra}</span></a>'
    )


def m2m_items_html(entry, include_total=True, info=None):
    """
    Links to the related rows, followed by a 'N total' link when truncated.
    ``info`` is the relationship's entry in the ``m2m`` extra: the values of
    its ``pill_columns`` are shown in each pill, after the label.
    """
    pill_columns = (info or {}).get("pill_columns") or []
    unique_pair = (info or {}).get("unique_pair", True)
    bits = [_pill_html(item, pill_columns, unique_pair) for item in entry["items"]]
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
        "can_update": info.get("can_update", False),
        "can_create": info.get("can_create", False),
        "create_label_column": info.get("create_label_column"),
        "other_column_is_pk": info.get("other_column_is_pk", False),
        "autocomplete_url": info.get("autocomplete_url"),
        "extra_columns": info.get("extra_columns", []),
        "unique_pair": info.get("unique_pair", True),
        "simple_junction": info.get("simple_junction", True),
        "pill_columns": info.get("pill_columns", []),
        "pill_columns_error": info.get("pill_columns_error"),
        "timed_out": info["timed_out"] or bool(info["error"]),
        "title": (
            "Related {} rows, through the {} junction table. This is not a column of this table.{}"
        ).format(
            info["table"],
            info["junction"],
            (
                " " + info["pill_columns_error"]
                if info.get("pill_columns_error")
                else ""
            ),
        ),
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
                html = m2m_items_html(entry, info=info)
            cells.append(
                {
                    "name": header["name"],
                    "css_class": header["css_class"],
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
            html = m2m_items_html(entry, include_total=False, info=info)
        sections.append(
            {
                **header,
                "row_path": row_path,
                "entry": entry,
                "html": html,
                "total_text": total_text(entry) if entry else None,
            }
        )
    return sections
