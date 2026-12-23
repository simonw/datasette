import csv
import hashlib
import io

import markupsafe

from datasette import hookimpl
from datasette.utils import path_from_row_pks, row_has_null_primary_key
from datasette.utils.asgi import Response
from datasette.views.base import DatasetteError, stream_requested

# TSV uses Excel's tab-separated dialect, so it pastes cleanly into Excel and
# Google Sheets: values containing tabs, newlines or double quotes are wrapped
# in double quotes, with any double quotes inside them doubled.
FORMATS = {
    # extension: (csv module dialect, content type used for downloads)
    "csv": ("excel", "text/csv; charset=utf-8"),
    "tsv": ("excel-tab", "text/tab-separated-values; charset=utf-8"),
}


def _blob_url(
    datasette, request, database, table, pks, columns, row, column, view_offset
):
    "URL that serves the binary content of this cell"
    cell = row[columns.index(column)]
    # If this is a table page with a way to identify the row, use
    # .urls.row_blob(). Views usually have no rowid, and rows with a null
    # primary key cannot be identified, so they use the content hash.
    if (
        view_offset is None
        and table
        and (pks or "rowid" in columns)
        and not row_has_null_primary_key(row, pks)
    ):
        return datasette.absolute_url(
            request,
            datasette.urls.row_blob(
                database, table, path_from_row_pks(row, pks, not pks), column
            ),
        )
    # Search the whole page that produced this link. A smaller LIMIT can
    # change SQLite's query plan and reorder rows with tied sort values.
    replace = None
    if view_offset is not None:
        replace = {"_stream": None, "_next": view_offset or None}
        if not request.args.get("_size") and datasette.max_returned_rows:
            replace["_size"] = "max"
    return datasette.absolute_url(
        request,
        datasette.urls.modify(
            request,
            format="blob",
            replace=replace,
            add={
                "_blob_column": column,
                "_blob_hash": hashlib.sha256(cell).hexdigest(),
            },
        ),
    )


def render_delimited(
    format_, datasette, request, columns, row_stream, database, table, page, error
):
    if error:
        raise DatasetteError(error, title="Invalid SQL", status=400)

    dialect, download_content_type = FORMATS[format_]
    pks = page.get("primary_keys") or []
    # Columns expanded using ?_labels= get an additional column_label heading
    expanded_columns = set(page.get("expanded_columns") or [])
    headings = []
    for column in columns:
        headings.append(column)
        if column in expanded_columns:
            headings.append(f"{column}_label")

    streaming_view = page.get("is_view") and stream_requested(
        datasette, request, format_
    )

    def cells(row, view_offset):
        labels = getattr(row, "labels", {})
        for column, cell in zip(columns, row):
            if isinstance(cell, bytes):
                cell = _blob_url(
                    datasette,
                    request,
                    database,
                    table,
                    pks,
                    columns,
                    row,
                    column,
                    view_offset,
                )
            if column not in expanded_columns:
                yield cell
            elif cell is None:
                yield ""
                yield ""
            elif column in labels:
                yield cell
                yield labels[column]
            else:
                yield cell
                yield ""

    # ?_trace=1 wraps the output in HTML so the trace can be shown below it
    trace = request.args.get("_trace")

    async def body():
        buffer = io.StringIO()
        writer = csv.writer(buffer, dialect=dialect)

        def written():
            value = buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
            return str(markupsafe.escape(value)) if trace else value

        if trace:
            yield (
                f"<html><head><title>{format_.upper()} debug</title></head>"
                '<body><textarea style="width: 90%; height: 70vh">'
            )
        if request.args.get("_header") != "off":
            writer.writerow(headings)
        # Send one chunk for each page of rows
        view_offset = 0 if streaming_view else None
        async for rows in row_stream.pages():
            for row in rows:
                writer.writerow(cells(row, view_offset))
            if view_offset is not None:
                view_offset += len(rows)
            yield written()
        if trace:
            yield "</textarea></body></html>"

    if trace:
        content_type = "text/html; charset=utf-8"
    elif request.args.get("_dl"):
        content_type = download_content_type
    else:
        content_type = "text/plain; charset=utf-8"
    return Response.stream(body(), content_type=content_type)


def render_csv(datasette, request, columns, row_stream, database, table, page, error):
    return render_delimited(
        "csv", datasette, request, columns, row_stream, database, table, page, error
    )


def render_tsv(datasette, request, columns, row_stream, database, table, page, error):
    return render_delimited(
        "tsv", datasette, request, columns, row_stream, database, table, page, error
    )


# tryfirst so that a plugin registering one of these extensions replaces it
@hookimpl(tryfirst=True)
def register_output_renderer():
    return [
        {
            "extension": "tsv",
            "render": render_tsv,
            "extras": ["expanded_columns", "is_view"],
            "label": "TSV",
            "description": "Tab-separated values, for pasting into Excel or Google Sheets",
        },
        {
            "extension": "csv",
            "render": render_csv,
            "extras": ["expanded_columns", "is_view"],
            "label": "CSV",
            "description": "Comma-separated values, for spreadsheets and other tools",
        },
    ]
