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


def pill_extra_values(link, pill_columns):
    """
    ``[(column, text)]`` for the extra column values shown in the pill for
    one link (junction row). Empty values (null or blank) are left out. A
    value that was cut to ``M2M_VALUE_DISPLAY_LENGTH`` characters ends with
    an ellipsis.
    """
    through = link.get("through")
    if not pill_columns or not through:
        return []
    truncated_columns = set(link.get("truncated_columns") or [])
    shown = []
    for column in pill_columns:
        text = _pill_text(through.get(column))
        if text is not None:
            if column in truncated_columns:
                text = text.rstrip() + "…"
            shown.append((column, text))
    return shown


def _plain_pill_html(item):
    escape = markupsafe.escape
    return '<a class="m2m-item" href="{}" data-value="{}">{}</a>'.format(
        escape(item["url"]), _json_attr(item["value"]), escape(item["label"])
    )


def _title_value(value):
    "One extra column value in the title of a pill's right half"
    if value is None:
        return "null"
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    text = str(value)
    return text if text.strip() else "(empty)"


def pill_title(link, junction):
    """
    The title of a pill's right half: every extra column of the link, with
    its value, not only those shown, such as ``movie_crew row: job: Editor,
    department: Editing, credited: 1``. Values that were cut end with an
    ellipsis. ``through`` has every extra column, in table order.
    """
    through = link.get("through") or {}
    truncated_columns = set(link.get("truncated_columns") or [])
    bits = []
    for column, value in through.items():
        text = _title_value(value)
        if column in truncated_columns:
            text = text.rstrip() + "…"
        bits.append(f"{column}: {text}")
    if not bits:
        return f"{junction} row"
    return "{} row: {}".format(junction, ", ".join(bits))


def _split_pill_html(item, link, extras, more, junction):
    """
    One pill for one link, in two halves: the related row's label, linking
    to that row, then the link's extra column values, linking to the
    junction row - or plain text if there is no URL for it. If the
    junction table has extra columns that are not shown, the values end
    with "+N", or are just "+N" if the link has none to show. Labels and
    values are user data, so everything is escaped.
    """
    escape = markupsafe.escape
    label = item["label"]
    title = pill_title(link, junction)
    inner = ""
    if extras:
        inner += '<span class="m2m-item-values">{}</span>'.format(
            escape(" · ".join(value for _, value in extras))
        )
    if more:
        inner += f'<span class="m2m-item-more">+{more}</span>'
    url = link.get("url")
    extra_tag = "a" if url else "span"
    href = f' href="{escape(url)}"' if url else ""
    classes = "m2m-item-extra" if extras else "m2m-item-extra m2m-item-extra-more"
    return (
        f'<span class="m2m-item m2m-item-split" data-value="{_json_attr(item["value"])}">'
        f'<a class="m2m-item-label" href="{escape(item["url"])}" '
        f'title="{escape(label)}">{escape(label)}</a>'
        f'<{extra_tag} class="{classes}"{href} title="{escape(title)}" '
        f'aria-label="{escape(title)}">{inner}</{extra_tag}>'
        "</span>"
    )


def _shows_split_pills(info):
    "True if the pills of a relationship have a right half for each link"
    return bool(info.get("pill_columns") or info.get("pill_columns_more"))


def _item_pills_html(item, pill_columns, more, junction):
    """
    The pills for one related row. Without pill columns, or other extra
    columns to count as "+N", that is one plain pill. With them it is one
    split pill for each link (junction row) that has values to show or
    "+N", and one plain pill if any of its links have neither.
    """
    if not pill_columns and not more:
        return _plain_pill_html(item)
    bits = []
    plain = False
    for link in item.get("links") or []:
        extras = pill_extra_values(link, pill_columns)
        if extras or more:
            bits.append(_split_pill_html(item, link, extras, more, junction))
        elif not plain:
            plain = True
            bits.append(_plain_pill_html(item))
    html = "".join(bits) or _plain_pill_html(item)
    if item.get("links_truncated") and item.get("links_url"):
        # Only the first M2M_LINKS_LIMIT links of this pair have pills
        escape = markupsafe.escape
        html += (
            '<a class="m2m-total m2m-links-more" href="{}" aria-label="{}">'
            "+ more</a>"
        ).format(
            escape(item["links_url"]),
            escape(f"More {junction} rows linking to {item['label']}"),
        )
    return html


def m2m_items_html(entry, include_total=True, info=None):
    """
    Links to the related rows, followed by a 'N total' link when truncated.
    ``info`` is the relationship's entry in the ``m2m`` extra: the values of
    its ``pill_columns``, then "+N" for its ``pill_columns_more``, are shown
    in a split pill for each link, after the label. 'N total' counts
    related rows, not links.
    """
    info = info or {}
    pill_columns = info.get("pill_columns") or []
    more = info.get("pill_columns_more") or 0
    junction = info.get("junction") or ""
    bits = [
        _item_pills_html(item, pill_columns, more, junction) for item in entry["items"]
    ]
    html = ""
    if bits:
        html = '<span class="{}">{}</span>'.format(
            "m2m-items m2m-items-split" if _shows_split_pills(info) else "m2m-items",
            "".join(bits),
        )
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
        "label_template": info.get("label_template"),
        # The write endpoint for one row, see M2MWriteView
        "write_path_template": f"{table_url}/{{row_path}}/-/m2m/{name}",
        "css_class": "m2m-col-" + to_css_class(name),
        "label": info["label"],
        "junction": info["junction"],
        # The "via <junction>" link in the column heading
        "junction_url": info.get("junction_url"),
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
        "junction_kind": info.get("junction_kind", "plain"),
        "pill_columns": info.get("pill_columns", []),
        "pill_columns_more": info.get("pill_columns_more", 0),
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


def m2m_cells_for_rows(m2m, display_rows, table_url):
    """
    ``(headers, cells)`` for the relationships in ``m2m`` (the ``m2m``
    extra): a column header for each, and for each of ``display_rows`` a
    list with a cell for each.
    """
    headers = [m2m_column_header(name, info, table_url) for name, info in m2m.items()]
    rows_cells = []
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
        rows_cells.append(cells)
    return headers, rows_cells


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
