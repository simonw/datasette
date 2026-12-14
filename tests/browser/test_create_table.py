import json
import re
import time

import httpx2
import pytest

from .helpers import (
    data_query,
    expect,
    large_csv,
    start_datasette_server,
)


@pytest.fixture
def datasette_server_drop_table(tmp_path):
    # The same, with permission to drop any table in the data database
    yield from start_datasette_server(tmp_path, {"drop-table": True})


@pytest.mark.playwright
def test_create_table_flow(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    assert dialog.locator(".modal-title").inner_text() == "Create a table in data"
    placeholder_select = dialog.locator(".table-create-custom-column-type").nth(0)
    assert placeholder_select.input_value() == ""
    assert (
        placeholder_select.locator("option:checked").inner_text() == "- custom type -"
    )
    assert "table-create-input-placeholder" in placeholder_select.get_attribute("class")
    assert (
        dialog.locator(".table-create-column-name").nth(0).get_attribute("placeholder")
        == "column name"
    )
    assert dialog.locator(".table-create-column-main").first.evaluate("""node => {
            const inputHeight = node.querySelector(
                ".table-create-column-name"
            ).getBoundingClientRect().height;
            const selectHeight = node.querySelector(
                ".table-create-column-type"
            ).getBoundingClientRect().height;
            return Math.abs(inputHeight - selectHeight) <= 1;
        }""")
    dialog.locator('input[name="table"]').fill("playwright_created")
    dialog.locator(".table-create-column-name").nth(1).fill("title")
    dialog.locator(".table-create-more-options").nth(1).click()
    dialog.locator(".table-create-not-null-input").nth(1).check()
    title_defaults = dialog.locator(".table-create-default-options").nth(1)
    assert title_defaults.locator("summary").inner_text() == "Set a default value"
    title_defaults.locator("summary").click()
    assert "or default to a specific value" in title_defaults.inner_text()
    title_default_expr = title_defaults.locator(".table-create-default-expr")
    title_default_input = title_defaults.locator(".table-create-default")
    assert (
        "Current timestamp in UTC, e.g. 2026-05-01 13:34:00"
        in title_default_expr.locator("option").nth(1).inner_text()
    )
    title_default_expr.select_option("current_timestamp")
    assert title_default_input.is_enabled()
    title_default_input.fill("Untitled")
    assert title_default_expr.input_value() == ""
    dialog.locator(".table-create-add-column").click()
    dialog.locator(".table-create-column-name").nth(2).fill("score")
    dialog.locator(".table-create-column-type").nth(2).select_option("integer")
    dialog.locator(".table-create-add-column").click()
    dialog.locator(".table-create-column-name").nth(3).fill("metadata")
    dialog.locator(".table-create-column-type").nth(3).select_option("integer")
    dialog.locator(".table-create-more-options").nth(3).click()
    dialog.locator(".table-create-custom-column-type").nth(3).select_option("json")
    assert dialog.locator(".table-create-column-type").nth(3).input_value() == "text"
    assert "table-create-input-placeholder" not in dialog.locator(
        ".table-create-custom-column-type"
    ).nth(3).get_attribute("class")

    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_created")
    assert "playwright_created" in page.locator("h1").inner_text()

    response = httpx2.get(
        f"{datasette_server}data/playwright_created.json?_extra=columns,column_types"
    )
    response.raise_for_status()
    data = response.json()
    assert data["columns"] == [
        "id",
        "title",
        "score",
        "metadata",
    ]
    assert data["column_types"] == {
        "metadata": {"type": "json", "config": None},
    }
    schema_response = httpx2.get(
        f"{datasette_server}data/-/query.json",
        params={
            "sql": (
                "select sql from sqlite_master where type = 'table' "
                "and name = 'playwright_created'"
            )
        },
    )
    schema_response.raise_for_status()
    schema = schema_response.json()["rows"][0]["sql"]
    assert "title" in schema
    assert "NOT NULL DEFAULT 'Untitled'" in schema


@pytest.mark.playwright
def test_create_table_from_data_flow(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    from_data = dialog.locator(".table-create-from-data")
    assert from_data.inner_text() == "Create table from data"
    from_data.click()

    assert dialog.locator(".table-create-columns").is_hidden()
    assert dialog.locator(".table-create-data").is_visible()
    assert dialog.locator(".table-create-save").inner_text() == "Preview rows"
    assert dialog.locator(".table-create-data-note").inner_text() == (
        "Paste TSV, CSV, or JSON"
    )
    assert dialog.locator(".table-create-data-open-file").inner_text() == "Open files"
    assert (
        dialog.locator(".table-create-data-editor").evaluate(
            """node => Array.from(node.children)
            .filter((child) => !child.hidden)
            .map((child) => child.className)
            .join(" ")"""
        )
        == (
            "table-create-data-note table-create-input table-create-data-textarea "
            "data-drop-zone table-create-data-drop-zone"
        )
    )
    drop_zone = dialog.locator(".table-create-data-drop-zone")
    assert drop_zone.inner_text() == (
        "Drop one or more CSV, TSV or JSON files here\nOpen files\n\n"
        "Tip: you can also drop files anywhere on the database page to open "
        "this dialog with them already loaded."
    )
    assert dialog.locator(".table-create-manual").inner_text() == (
        "Create table manually"
    )
    assert (
        dialog.get_by_label("Paste TSV, CSV, or JSON").get_attribute("id")
        == "table-create-data-textarea"
    )

    textarea = dialog.locator(".table-create-data-textarea")
    dropped_value = textarea.evaluate("""node => new Promise((resolve) => {
            node.addEventListener("input", () => resolve(node.value), { once: true });
            const file = new File(["short_id,name\\nx,Ada"], "Repo Export 2026!!.CSV", { type: "text/csv" });
            const dataTransfer = new DataTransfer();
            dataTransfer.items.add(file);
            node.dispatchEvent(new DragEvent("dragenter", { bubbles: true, cancelable: true, dataTransfer }));
            node.dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer }));
            node.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer }));
        })""")
    assert dropped_value == "short_id,name\nx,Ada"
    assert dialog.locator(".table-create-table-name").input_value() == (
        "repo_export_2026"
    )

    dialog.locator(".table-create-table-name").fill("playwright_from_data")
    textarea.fill(
        json.dumps(
            {
                "metadata": [{"short_id": "a", "name": "Ignored", "score": 9}],
                "people": [
                    {"short_id": "b", "name": "Ada", "score": 1},
                    {"short_id": "c", "name": "Bob", "score": 2.5},
                ],
            }
        )
    )
    dialog.locator(".table-create-save").click()

    assert dialog.locator(".table-create-data-textarea").is_hidden()
    assert dialog.locator(".table-create-save").inner_text() == "Create table"
    assert dialog.locator(".table-create-cancel").inner_text() == "Back"
    assert dialog.locator(".table-create-data-preview-summary").inner_text() == (
        "Previewing 2 rows."
    )
    assert dialog.locator(".table-create-data-primary-key").input_value() == "short_id"
    names = dialog.locator(".table-create-data-preview-column-name")
    assert [names.nth(i).input_value() for i in range(names.count())] == [
        "short_id",
        "name",
        "score",
    ]
    preview_text = dialog.locator(".table-create-data-preview-table").inner_text()
    assert "Ada" in preview_text
    assert "2.5" in preview_text
    preview_cell_style = dialog.locator(
        ".table-create-data-preview-table td"
    ).first.evaluate(
        """node => ({
            overflowWrap: getComputedStyle(node).overflowWrap,
            whiteSpace: getComputedStyle(node).whiteSpace
        })"""
    )
    assert preview_cell_style == {
        "overflowWrap": "anywhere",
        "whiteSpace": "normal",
    }

    dialog.locator(".table-create-cancel").click()
    assert dialog.evaluate("node => node.open")
    assert dialog.locator(".table-create-data-textarea").is_visible()
    assert '"people"' in dialog.locator(".table-create-data-textarea").input_value()
    assert dialog.locator(".table-create-save").inner_text() == "Preview rows"

    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-save").inner_text() == "Create table"
    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_from_data")

    response = httpx2.get(
        f"{datasette_server}data/playwright_from_data.json?_shape=objects"
    )
    response.raise_for_status()
    data = response.json()
    assert data["rows"] == [
        {"short_id": "b", "name": "Ada", "score": 1},
        {"short_id": "c", "name": "Bob", "score": 2.5},
    ]


@pytest.mark.playwright
def test_create_table_from_csv_leading_zeros_and_hex_are_text(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    dialog.locator(".table-create-from-data").click()
    dialog.locator(".table-create-table-name").fill("playwright_leading_zeros")
    dialog.locator(".table-create-data-textarea").fill(
        "name,zip,code,hex,count,ratio\n"
        "A,94107,7,0x1A,0,0.5\n"
        "B,01234,-007,12,10,-.25\n"
        "C,10001,8,13,-3,1e3"
    )
    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-save").inner_text() == "Create table"
    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_leading_zeros")

    response = httpx2.get(
        f"{datasette_server}data/playwright_leading_zeros.json?_shape=objects"
    )
    response.raise_for_status()
    assert response.json()["rows"] == [
        {
            "name": "A",
            "zip": "94107",
            "code": "7",
            "hex": "0x1A",
            "count": 0,
            "ratio": 0.5,
        },
        {
            "name": "B",
            "zip": "01234",
            "code": "-007",
            "hex": "12",
            "count": 10,
            "ratio": -0.25,
        },
        {
            "name": "C",
            "zip": "10001",
            "code": "8",
            "hex": "13",
            "count": -3,
            "ratio": 1000.0,
        },
    ]


def _open_create_table_from_data(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()
    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    # The import tools are only fetched once the dialog is used for data
    assert page.evaluate("typeof runRowImport") == "undefined"
    dialog.locator(".table-create-from-data").click()
    page.wait_for_function("typeof runRowImport === 'function'")
    return dialog


@pytest.mark.playwright
def test_import_parser_matches_parser_for_pasted_text(page, datasette_server):
    # createDelimitedParser() is given text a piece at a time. Whatever the
    # pieces, it has to find the rows that splitDelimitedRows() finds.
    _open_create_table_from_data(page, datasette_server)
    result = page.evaluate("""() => {
        const alphabet = ["a", "b", ",", ",", '"', '"', "\\n", "\\r", "\\r\\n", "\\t", " ", "é", '""'];
        let seed = 7;
        const random = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
        const blank = (row) => row.every((value) => value.trim() === "");
        let compared = 0;
        let unclosed = 0;
        for (let t = 0; t < 3000; t += 1) {
            let text = "";
            const length = Math.floor(random() * 30);
            for (let i = 0; i < length; i += 1) {
                text += alphabet[Math.floor(random() * alphabet.length)];
            }
            for (const delimiter of [",", "\\t"]) {
                let expected = null;
                try {
                    expected = splitDelimitedRows(text, delimiter);
                } catch (error) {
                    expected = null;
                }
                const parser = createDelimitedParser(delimiter, {});
                let rows = [];
                let failed = false;
                try {
                    let position = 0;
                    while (position < text.length) {
                        const size = 1 + Math.floor(random() * 5);
                        rows = rows.concat(parser.push(text.slice(position, position + size)).rows);
                        position += size;
                    }
                    rows = rows.concat(parser.end().rows);
                } catch (error) {
                    failed = true;
                }
                if (expected === null) {
                    if (!failed) {
                        return "Expected an unclosed quote error for " + JSON.stringify(text);
                    }
                    unclosed += 1;
                    continue;
                }
                const want = JSON.stringify(expected.filter((row) => !blank(row)));
                const got = failed ? "error" : JSON.stringify(rows.filter((row) => !blank(row)));
                if (want !== got) {
                    return JSON.stringify(text) + " gave " + got + ", expected " + want;
                }
                compared += 1;
            }
        }
        const parser = createDelimitedParser(",", {});
        const first = parser.push('h1,h2\\r\\n1,"a\\nb"\\n\\n3,4');
        const last = parser.end();
        return {
            compared: compared > 1000,
            unclosed: unclosed > 1000,
            lines: first.lines.concat(last.lines),
            rows: first.rows.concat(last.rows),
        };
    }""")
    assert result == {
        "compared": True,
        "unclosed": True,
        # The line that each row starts on: the second row has two lines
        "lines": [1, 2, 4, 5],
        "rows": [["h1", "h2"], ["1", "a\nb"], [""], ["3", "4"]],
    }


@pytest.mark.playwright
def test_create_table_from_large_csv_file(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)
    # Several batches, without needing a file of many megabytes
    page.evaluate("IMPORT_BATCH_ROWS = 3000")

    def rows(padding):
        # score is blank for more rows than types are detected from, and
        # one of the values after that is not a number
        return [
            "name {},{},{}".format(
                i, "" if i <= 1200 else ("N/A" if i == 1500 else i), padding
            )
            for i in range(1, 16001)
        ]

    dialog.locator(".table-create-data-file-input").set_input_files(
        {"name": "Big Import.csv", "mimeType": "text/csv", "buffer": large_csv(rows)}
    )
    # It goes straight to the preview, without filling the textarea
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    assert dialog.locator(".table-create-table-name").input_value() == "big_import"
    assert dialog.locator(".table-create-data-textarea").input_value() == ""
    summary = dialog.locator(".table-create-data-preview-summary").inner_text()
    assert summary.startswith("Previewing the first 100 rows of this 1.")
    assert summary.endswith(
        "MB file. Column types are detected from the first 1,000 rows."
    )
    assert dialog.locator(".table-create-data-preview-table tbody tr").count() == 100
    assert dialog.locator(".table-create-data-primary-key").input_value() == (
        "__datasette_automatic_pk__"
    )
    types = dialog.locator(".table-create-data-preview-type")
    assert [types.nth(i).input_value() for i in range(3)] == ["text", "text", "text"]

    # Back shows the file, not the textarea
    dialog.locator(".table-create-cancel").click()
    assert dialog.locator(".table-create-data-textarea").is_hidden()
    assert (
        dialog.locator(".table-create-data-file-name")
        .inner_text()
        .startswith("Big Import.csv (1.")
    )
    dialog.locator(".table-create-save").click()
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")

    # score was blank in every row that was looked at: make it an integer
    types = dialog.locator(".table-create-data-preview-type")
    types.nth(1).select_option("integer")
    assert (
        dialog.locator(".table-create-data-preview-table tbody td").nth(1).inner_text()
        == "null"
    )
    dialog.locator(".table-create-save").click()

    # One value was not an integer, so the dialog stays open to say so
    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    assert dialog.locator(".table-create-data-import-result").inner_text() == (
        "Imported 16,000 rows into big_import."
    )
    assert dialog.locator(
        ".table-create-data-import-mismatches li"
    ).all_inner_texts() == ["score: 1 value is not an integer"]
    assert dialog.locator(".import-progress-status").inner_text() == (
        "16,000 rows imported."
    )
    assert dialog.locator(".table-create-data-drop-table").count() == 0
    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/big_import")

    assert data_query(
        datasette_server,
        "select count(*), min(id), max(id), sum(score is null), "
        "sum(typeof(score) = 'integer'), sum(typeof(score) = 'text') "
        "from big_import",
    ) == [[16000, 1, 16000, 1200, 14799, 1]]
    assert data_query(
        datasette_server,
        "select id, name, score from big_import where id in (1, 1500, 16000)",
    ) == [[1, "name 1", None], [1500, "name 1500", "N/A"], [16000, "name 16000", 16000]]


@pytest.mark.playwright
def test_create_table_from_large_csv_file_skips_bad_rows(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)

    def rows(padding):
        # Two rows have too many values, and two have the same key
        result = []
        for i in range(1, 12001):
            key = 2000 if i == 9000 else i
            extra = ",extra" if i in (5000, 7000) else ""
            result.append(f"{key},{i},{padding}{extra}")
        return result

    dialog.locator(".table-create-data-file-input").set_input_files(
        {
            "name": "bad_rows.csv",
            "mimeType": "text/csv",
            "buffer": large_csv(rows, header="key,score,note"),
        }
    )
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    assert dialog.locator(".table-create-data-primary-key").input_value() == "key"
    dialog.locator(".table-create-save").click()

    question = dialog.locator(".import-progress-question")
    expect(question).to_be_visible()
    assert dialog.locator(".import-progress-message").inner_text() == (
        "Row 5,000, on line 5,001, has 4 values, but only 3 columns were provided."
    )
    # Every row before it has been saved, and the import cannot be stopped
    # from the footer while it is asking
    assert data_query(datasette_server, "select count(*) from bad_rows") == [[4999]]
    assert dialog.locator(".table-create-cancel").is_disabled()
    assert question.locator("button").all_inner_texts() == [
        "Skip this row",
        "Skip all rows like this",
        "Stop import",
    ]
    question.get_by_text("Skip all rows like this").click()

    # The duplicate key is rejected by the server, and found by sending
    # smaller and smaller parts of its batch
    expect(dialog.locator(".import-progress-message")).to_have_text(
        "Row 9,000 was rejected: UNIQUE constraint failed: bad_rows.key"
    )
    assert question.locator("button").all_inner_texts() == [
        "Skip this row",
        "Skip all rejected rows",
        "Skip all duplicates",
        "Stop import",
    ]
    question.get_by_text("Skip this row").click()

    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    assert dialog.locator(".table-create-data-import-result").inner_text() == (
        "Imported 11,997 rows into bad_rows. 3 rows were skipped."
    )
    assert data_query(
        datasette_server,
        "select count(*), sum(score), sum(key in (5000, 7000, 9000)) from bad_rows",
    ) == [[11997, sum(range(1, 12001)) - 5000 - 7000 - 9000, 0]]
    # Closing reloads the page, which now lists the table
    # There was no permission to drop the table, so no button for that
    assert dialog.locator(".table-create-data-drop-table").count() == 0
    with page.expect_navigation():
        dialog.locator(".table-create-cancel").click()
    expect(page.locator('a[href$="/data/bad_rows"]').first).to_be_visible()


@pytest.mark.playwright
def test_create_table_from_csv_skip_all_duplicates(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)
    dialog.locator(".table-create-table-name").fill("with_duplicates")
    dialog.locator(".table-create-data-textarea").fill(
        "code,name\n" + "\n".join(f"c{i % 40},Name {i}" for i in range(50))
    )
    dialog.locator(".table-create-save").click()
    # name is unique in the rows, but code is the shorter of the two
    dialog.locator(".table-create-data-primary-key").select_option("code")
    dialog.locator(".table-create-save").click()

    question = dialog.locator(".import-progress-question")
    expect(dialog.locator(".import-progress-message")).to_have_text(
        "Row 41 was rejected: UNIQUE constraint failed: with_duplicates.code"
    )
    question.get_by_text("Skip all duplicates").click()

    # The server says how many rows it left out
    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    assert dialog.locator(".table-create-data-import-result").inner_text() == (
        "Imported 40 rows into with_duplicates. " "10 rows were left out as duplicates."
    )
    assert dialog.locator(".import-progress-status").inner_text() == (
        "40 rows imported, 10 already existed."
    )
    assert data_query(
        datasette_server, "select count(*), max(name) from with_duplicates"
    ) == [[40, "Name 9"]]


@pytest.mark.playwright
def test_create_table_from_csv_retries_after_lost_response(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)
    page.evaluate("IMPORT_BATCH_ROWS = 10")
    dialog.locator(".table-create-table-name").fill("lost_response")
    dialog.locator(".table-create-data-textarea").fill(
        "name,score\n" + "\n".join(f"Name {i},{i}" for i in range(1, 36))
    )
    dialog.locator(".table-create-save").click()
    dialog.locator(".table-create-data-primary-key").select_option(
        "__datasette_automatic_pk__"
    )

    # The second batch is saved, but its response never arrives
    requests = []

    def handle(route):
        requests.append(route.request.post_data_json)
        if len(requests) == 2:
            route.fetch()
            route.abort()
        else:
            route.continue_()

    page.route("**/data/lost_response/-/insert", handle)
    dialog.locator(".table-create-save").click()

    question = dialog.locator(".import-progress-question")
    expect(dialog.locator(".import-progress-message")).to_have_text(
        "Could not save rows 11 to 20: The connection failed."
    )
    assert dialog.locator(".import-progress-detail").inner_text() == (
        "They may or may not have been saved. Trying again will not add them twice."
    )
    assert question.locator("button").all_inner_texts() == [
        "Try again",
        "Skip these rows",
        "Stop import",
    ]
    question.get_by_text("Try again").click()

    # Nothing to report, so it goes straight to the table
    page.wait_for_url("**/data/lost_response")
    assert data_query(
        datasette_server, "select count(*), min(id), max(id) from lost_response"
    ) == [[35, 1, 35]]
    assert [len(request["rows"]) for request in requests] == [10, 10, 10, 10, 5]
    assert requests[0]["columns"] == ["id", "name", "score"]
    # Numbers are sent as their text, for SQLite to convert
    assert requests[0]["rows"][0] == [1, "Name 1", "1"]


@pytest.mark.playwright
def test_create_table_from_csv_stop_import_button(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)
    page.evaluate("IMPORT_BATCH_ROWS = 10")
    dialog.locator(".table-create-table-name").fill("stopped_early")
    dialog.locator(".table-create-data-textarea").fill(
        "name,score\n" + "\n".join(f"Name {i},{i}" for i in range(1, 501))
    )
    dialog.locator(".table-create-save").click()

    def handle(route):
        time.sleep(0.05)
        route.continue_()

    page.route("**/data/stopped_early/-/insert", handle)
    dialog.locator(".table-create-save").click()
    cancel = dialog.locator(".table-create-cancel")
    expect(cancel).to_have_text("Stop import")
    assert dialog.locator(".table-create-save").is_disabled()
    assert dialog.locator(".table-create-save").inner_text() == "Importing..."
    cancel.click()

    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    result = dialog.locator(".table-create-data-import-result").inner_text()
    match = re.match(
        r"^Import stopped\. (\d+) rows were imported into stopped_early "
        r"before it stopped\.$",
        result,
    )
    assert match, result
    imported = int(match.group(1))
    # It stopped at the end of a batch, part of the way through
    assert 0 < imported < 500
    assert imported % 10 == 0
    assert data_query(datasette_server, "select count(*) from stopped_early") == [
        [imported]
    ]


@pytest.mark.playwright
def test_create_table_from_large_csv_file_stop_and_drop(
    page, datasette_server_drop_table
):
    from playwright.sync_api import expect

    datasette_server = datasette_server_drop_table
    dialog = _open_create_table_from_data(page, datasette_server)

    def rows(padding):
        return [
            "name {},{},{}{}".format(i, i, padding, ",extra" if i == 6000 else "")
            for i in range(1, 12001)
        ]

    dialog.locator(".table-create-data-file-input").set_input_files(
        {"name": "stopped.csv", "mimeType": "text/csv", "buffer": large_csv(rows)}
    )
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    dialog.locator(".table-create-save").click()
    question = dialog.locator(".import-progress-question")
    expect(question).to_be_visible()
    question.get_by_text("Stop import").click()

    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    assert dialog.locator(".table-create-cancel").inner_text() == "Close"
    assert dialog.locator(".table-create-data-import-result").inner_text() == (
        "Import stopped. 5,999 rows were imported into stopped before it stopped."
    )
    assert data_query(datasette_server, "select count(*) from stopped") == [[5999]]

    drop = dialog.locator(".table-create-data-drop-table")
    assert drop.inner_text() == "Drop table stopped"
    drop.click()
    # Back at the preview, ready to try again
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    assert dialog.locator(".table-create-data-preview").is_visible()
    assert dialog.locator(".table-create-data-import").is_hidden()
    assert data_query(
        datasette_server,
        "select count(*) from sqlite_master where name = 'stopped'",
    ) == [[0]]


@pytest.mark.playwright
def test_create_table_from_csv_keeps_numeric_type_when_values_are_blank(
    page, datasette_server
):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    dialog.locator(".table-create-from-data").click()
    dialog.locator(".table-create-table-name").fill("playwright_numeric_blanks")
    dialog.locator(".table-create-data-textarea").fill("name,score\nA,1\nB,")
    dialog.locator(".table-create-save").click()

    assert dialog.locator(".table-create-save").inner_text() == "Create table"
    preview_text = dialog.locator(".table-create-data-preview-table").inner_text()
    assert "A" in preview_text
    assert "1" in preview_text
    assert "B" in preview_text
    assert "null" in preview_text

    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_numeric_blanks")

    response = httpx2.get(
        f"{datasette_server}data/playwright_numeric_blanks.json?_shape=objects"
    )
    response.raise_for_status()
    assert response.json()["rows"] == [
        {"name": "A", "score": 1},
        {"name": "B", "score": None},
    ]

    schema_response = httpx2.get(
        f"{datasette_server}data/-/query.json",
        params={
            "sql": (
                "select type from pragma_table_info('playwright_numeric_blanks') "
                "where name = 'score'"
            )
        },
    )
    schema_response.raise_for_status()
    assert schema_response.json()["rows"] == [{"type": "INTEGER"}]


@pytest.mark.playwright
def test_create_table_from_csv_blank_and_repeated_headers(page, datasette_server):
    # A blank header, a repeated header and a trailing comma on every line
    dialog = _open_create_table_from_data(page, datasette_server)
    dialog.locator(".table-create-table-name").fill("playwright_messy_headers")
    dialog.locator(".table-create-data-textarea").fill(
        "name,,score,Name,\nAda,x,1,first,\nBob,y,2,second,\n"
    )
    dialog.locator(".table-create-save").click()
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    assert dialog.locator(".table-create-error").is_hidden()

    names = dialog.locator(".table-create-data-preview-column-name")
    types = dialog.locator(".table-create-data-preview-type")

    def column_names():
        return [names.nth(i).input_value() for i in range(names.count())]

    assert column_names() == ["name", "untitled_2", "score", "Name_2", "untitled_5"]
    assert dialog.locator(".table-create-data-preview-renamed").inner_text() == (
        "Column 2 has no header, so it is named untitled_2. "
        "Column 4 repeats the header Name, so it is named Name_2. "
        "Column 5 has no header, so it is named untitled_5. "
        "You can change the name of any column below."
    )
    assert names.nth(1).get_attribute("aria-label") == "Name of column 2"
    pk = dialog.locator(".table-create-data-primary-key")
    # Its values are the shortest, so it is suggested as the primary key
    assert pk.input_value() == "untitled_2"

    # The primary key follows its column when the column is renamed
    names.nth(0).fill("person")
    names.nth(1).fill("code")
    assert pk.input_value() == "code"

    # A name that is already used is marked, and stops the table being made
    names.nth(1).fill("Score")
    assert names.nth(1).get_attribute("aria-invalid") == "true"
    assert names.nth(2).get_attribute("aria-invalid") == "true"
    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-error").inner_text() == (
        "Duplicate column name: score"
    )
    names.nth(1).fill("")
    assert names.nth(2).get_attribute("aria-invalid") is None
    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-error").inner_text() == (
        "Column 2 needs a name."
    )
    names.nth(1).fill("code")
    assert names.nth(1).get_attribute("aria-invalid") is None
    assert pk.input_value() == "code"

    # A skipped column is greyed out and cannot be the primary key
    types.nth(4).select_option("skip")
    assert names.nth(4).is_disabled()
    assert "table-create-data-preview-skipped" in (
        dialog.locator(".table-create-data-preview-table th")
        .nth(4)
        .get_attribute("class")
    )
    pk_options = pk.locator("option").all_inner_texts()
    assert pk_options == ["Automatic ID column", "person", "code", "score", "Name_2"]
    types.nth(1).select_option("skip")
    assert pk.input_value() == "__datasette_automatic_pk__"
    types.nth(1).select_option("text")
    pk.select_option("person")

    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_messy_headers")
    assert data_query(
        datasette_server,
        "select name, type, pk from pragma_table_info('playwright_messy_headers')",
    ) == [
        ["person", "TEXT", 1],
        ["code", "TEXT", 0],
        ["score", "INTEGER", 0],
        ["Name_2", "TEXT", 0],
    ]
    assert data_query(
        datasette_server, "select * from playwright_messy_headers order by person"
    ) == [["Ada", "x", 1, "first"], ["Bob", "y", 2, "second"]]


@pytest.mark.playwright
def test_create_table_from_json_blank_key_and_skipped_column(page, datasette_server):
    dialog = _open_create_table_from_data(page, datasette_server)
    dialog.locator(".table-create-table-name").fill("playwright_json_blank_key")
    dialog.locator(".table-create-data-textarea").fill(
        json.dumps([{"": "a", "n": 1, "x": "drop"}, {"": "b", "n": 2, "x": "me"}])
    )
    dialog.locator(".table-create-save").click()
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    names = dialog.locator(".table-create-data-preview-column-name")
    assert [names.nth(i).input_value() for i in range(3)] == ["untitled_1", "n", "x"]
    assert dialog.locator(".table-create-data-preview-renamed").inner_text() == (
        "Column 1 has no header, so it is named untitled_1. "
        "You can change the name of any column below."
    )
    dialog.locator(".table-create-data-primary-key").select_option(
        "__datasette_automatic_pk__"
    )
    types = dialog.locator(".table-create-data-preview-type")
    for i in range(3):
        types.nth(i).select_option("skip")
    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-error").inner_text() == (
        "Every column is skipped. Choose at least one column to import."
    )
    types.nth(0).select_option("text")
    types.nth(1).select_option("integer")
    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_json_blank_key")
    assert data_query(
        datasette_server, "select * from playwright_json_blank_key order by id"
    ) == [[1, "a", 1], [2, "b", 2]]


@pytest.mark.playwright
def test_create_table_foreign_key_selection_updates_column_type(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    dialog.locator(".table-create-more-options").nth(1).click()

    column_name = dialog.locator(".table-create-column-name").nth(1)
    type_select = dialog.locator(".table-create-column-type").nth(1)
    foreign_key_select = dialog.locator(".table-create-foreign-key-target").nth(1)
    assert column_name.input_value() == ""
    assert type_select.input_value() == "text"

    foreign_key_select.select_option("projects\u001fid")
    assert column_name.input_value() == "projects_id"
    assert type_select.input_value() == "integer"
    assert foreign_key_select.input_value() == "projects\u001fid"


@pytest.mark.playwright
def test_create_table_unix_default_expression_updates_column_type(
    page, datasette_server
):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    row = dialog.locator(".table-create-column-row").nth(1)
    row.locator(".table-create-more-options").click()
    row.locator(".table-create-default-options summary").click()

    type_select = row.locator(".table-create-column-type")
    default_expr = row.locator(".table-create-default-expr")
    assert type_select.input_value() == "text"
    assert (
        "Current Unix time, integer milliseconds since the epoch"
        in default_expr.locator("option").last.inner_text()
    )

    default_expr.select_option("current_unixtime_ms")
    assert type_select.input_value() == "integer"
