import json

import httpx2
import pytest

from .helpers import (
    data_query,
    large_csv,
    project_rows,
)


def bulk_default_rows(datasette_server, **filters):
    params = {
        "_shape": "objects",
        **{key: str(value) for key, value in filters.items()},
    }
    response = httpx2.get(f"{datasette_server}data/bulk_defaults.json", params=params)
    response.raise_for_status()
    return response.json()["rows"]


def upsert_item_rows(datasette_server, **filters):
    params = {
        "_shape": "objects",
        **{key: str(value) for key, value in filters.items()},
    }
    response = httpx2.get(f"{datasette_server}data/upsert_items.json", params=params)
    response.raise_for_status()
    return response.json()["rows"]


def upsert_item_row(datasette_server, pk):
    rows = upsert_item_rows(datasette_server, id=pk)
    assert len(rows) == 1
    return rows[0]


def open_bulk_insert_dialog(page, url):
    page.goto(url)
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator(".row-edit-bulk-insert").click()
    # The import tools are fetched when the dialog is switched to multiple
    # rows. What is typed before they arrive is checked once they have.
    page.wait_for_function("typeof runRowImport === 'function'")
    return dialog


@pytest.mark.playwright
def test_bulk_insert_preview_inserts_rows(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator(".row-edit-bulk-insert").click()
    dialog.locator(".row-edit-bulk-textarea").fill(
        json.dumps(
            {
                "metadata": [{"title": "Ignored", "metadata": "{}"}],
                "projects": [
                    {"title": "Bulk one", "metadata": "{}"},
                    {"title": "Bulk two", "metadata": "{}"},
                ],
            }
        )
    )
    dialog.locator(".row-edit-save").click()
    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    dialog.locator(".row-edit-save").click()
    dialog.locator(
        ".row-edit-bulk-progress-status", has_text="2 rows inserted."
    ).wait_for()
    assert dialog.locator(".row-edit-cancel").inner_text() == "Close and view table"
    dialog.locator(".row-edit-cancel").click()
    page.wait_for_load_state("domcontentloaded")
    assert page.url == f"{datasette_server}data/projects"

    assert project_rows(datasette_server, title="Bulk one")
    assert project_rows(datasette_server, title="Bulk two")


@pytest.mark.playwright
def test_bulk_insert_upsert_option_updates_existing_and_inserts_new(
    page, datasette_server
):
    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/upsert_items")
    textarea = dialog.locator(".row-edit-bulk-textarea")
    conflict_field = dialog.locator(".row-edit-bulk-conflict")
    conflict_select = dialog.locator(".row-edit-bulk-conflict-mode")

    assert conflict_field.is_hidden()
    textarea.fill("title\nNo primary key")
    assert conflict_field.is_hidden()

    textarea.fill(
        "id,title,metadata\nexisting,Updated by upsert,{}\nnew,Inserted by upsert,{}"
    )
    assert conflict_field.is_visible()
    assert (
        dialog.locator(".row-edit-bulk-conflict-label").inner_text()
        == "If the row exists already"
    )
    assert conflict_select.input_value() == "ignore"
    assert (
        conflict_select.evaluate("""node => Array.from(node.options)
        .filter((option) => !option.hidden)
        .map((option) => option.textContent.trim())""")
        == [
            "Stop with an error",
            "Skip existing rows",
            "Update existing and insert new",
        ]
    )

    conflict_select.select_option("upsert")
    assert conflict_select.input_value() == "upsert"
    dialog.locator(".row-edit-save").click()

    assert dialog.locator(".row-edit-save").inner_text() == "Update or insert rows"
    preview_text = dialog.locator(".row-edit-bulk-preview-table").inner_text()
    assert "Updated by upsert" in preview_text
    assert "Inserted by upsert" in preview_text

    dialog.locator(".row-edit-save").click()
    dialog.locator(
        ".row-edit-bulk-progress-status", has_text="2 rows upserted."
    ).wait_for()

    assert upsert_item_row(datasette_server, "existing")["title"] == (
        "Updated by upsert"
    )
    assert upsert_item_row(datasette_server, "new")["title"] == "Inserted by upsert"


@pytest.mark.playwright
def test_bulk_insert_large_csv_file_upserts(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(f"{datasette_server}data/upsert_items")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    # The import tools are only fetched for inserting multiple rows
    assert page.evaluate("typeof runRowImport") == "undefined"
    dialog.locator(".row-edit-bulk-insert").click()
    page.wait_for_function("typeof runRowImport === 'function'")
    # Several batches, without needing a file of many megabytes
    page.evaluate("IMPORT_BATCH_ROWS = 2500")

    def rows(padding):
        return [f"existing,Updated by file,{padding}"] + [
            f"new-{i},Title {i},{padding}" for i in range(1, 12001)
        ]

    dialog.locator(".row-edit-bulk-file-input").set_input_files(
        {
            "name": "items.csv",
            "mimeType": "text/csv",
            "buffer": large_csv(rows, header="id,title,metadata"),
        }
    )
    # The file takes the place of the textarea, which stays empty
    expect(dialog.locator(".row-edit-bulk-file")).to_be_visible()
    assert (
        dialog.locator(".row-edit-bulk-file-name")
        .inner_text()
        .startswith("items.csv (1.")
    )
    assert dialog.locator(".row-edit-bulk-textarea").is_hidden()
    assert dialog.locator(".row-edit-bulk-textarea").input_value() == ""
    # Its header has the primary key, so what to do about existing rows
    conflict_select = dialog.locator(".row-edit-bulk-conflict-mode")
    assert dialog.locator(".row-edit-bulk-conflict").is_visible()
    conflict_select.select_option("upsert")

    dialog.locator(".row-edit-save").click()
    assert dialog.locator(".row-edit-save").inner_text() == "Update or insert rows"
    summary = dialog.locator(".row-edit-bulk-preview-summary").inner_text()
    assert summary.startswith("Previewing the first 100 rows of this 1.")
    assert summary.endswith(" MB file.")
    assert dialog.locator(".row-edit-bulk-preview-table tbody tr").count() == 100

    # Back shows the file again
    dialog.locator(".row-edit-cancel").click()
    assert dialog.locator(".row-edit-bulk-file").is_visible()
    dialog.locator(".row-edit-save").click()

    dialog.locator(".row-edit-save").click()
    dialog.locator(
        ".row-edit-bulk-progress-status", has_text="12,001 rows upserted."
    ).wait_for()
    assert dialog.locator(".row-edit-cancel").inner_text() == "Close and view table"
    assert dialog.locator(".row-edit-save").is_disabled()
    assert data_query(
        datasette_server,
        "select count(*), sum(title = 'Updated by file') from upsert_items "
        "where id = 'existing' or id like 'new-%'",
    ) == [[12001, 1]]

    with page.expect_navigation():
        dialog.locator(".row-edit-cancel").click()


@pytest.mark.playwright
def test_bulk_insert_large_csv_file_bad_rows(page, datasette_server):
    from playwright.sync_api import expect

    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/bulk_defaults")
    before = data_query(datasette_server, "select count(*) from bulk_defaults")[0][0]

    def rows(padding):
        result = []
        for i in range(1, 12001):
            score = "lots" if i == 3000 else i
            extra = ",extra" if i == 8000 else ""
            result.append(f"{padding} {i},{score}{extra}")
        return result

    dialog.locator(".row-edit-bulk-file-input").set_input_files(
        {
            "name": "defaults.csv",
            "mimeType": "text/csv",
            "buffer": large_csv(rows, header="title,score"),
        }
    )
    expect(dialog.locator(".row-edit-bulk-file")).to_be_visible()
    # No primary key in the file, so nothing to ask about existing rows
    assert dialog.locator(".row-edit-bulk-conflict").is_hidden()
    dialog.locator(".row-edit-save").click()
    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    dialog.locator(".row-edit-save").click()

    question = dialog.locator(".import-progress-question")
    expect(question).to_be_visible()
    assert dialog.locator(".import-progress-message").inner_text() == (
        "Row 3,000, on line 3,001, score must be a number"
    )
    assert dialog.locator(".row-edit-cancel").is_disabled()
    question.get_by_text("Skip this row").click()

    expect(dialog.locator(".import-progress-message")).to_have_text(
        "Row 8,000, on line 8,001, has 3 values, but only 2 columns were provided."
    )
    question.get_by_text("Stop import").click()

    dialog.locator(
        ".row-edit-bulk-progress-status",
        has_text="Import stopped. 7,998 rows inserted, 1 skipped.",
    ).wait_for()
    assert dialog.locator(".row-edit-cancel").inner_text() == "Close and view table"
    # status was not in the file, so its default was used
    assert data_query(
        datasette_server,
        "select count(*), sum(status = 'todo'), max(score) from bulk_defaults",
    ) == [[before + 7998, before + 7998, 7999]]


@pytest.mark.playwright
def test_bulk_insert_skip_existing_rows_reports_counts(page, datasette_server):
    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/upsert_items")
    dialog.locator(".row-edit-bulk-textarea").fill(
        "id,title\nexisting,Not used\nnew-1,One\nnew-2,Two\nnew-1,One again"
    )
    assert dialog.locator(".row-edit-bulk-conflict-mode").input_value() == "ignore"
    dialog.locator(".row-edit-save").click()
    dialog.locator(".row-edit-save").click()
    # How many were inserted, and how many were skipped as existing
    dialog.locator(
        ".row-edit-bulk-progress-status",
        has_text="2 rows inserted, 2 already existed.",
    ).wait_for()
    assert upsert_item_row(datasette_server, "existing")["title"] != "Not used"
    assert upsert_item_row(datasette_server, "new-1")["title"] == "One"


@pytest.mark.playwright
def test_bulk_insert_conflicts_hide_upsert_without_update_permission(
    page, datasette_server
):
    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/bulk_defaults")
    textarea = dialog.locator(".row-edit-bulk-textarea")
    conflict_field = dialog.locator(".row-edit-bulk-conflict")
    conflict_select = dialog.locator(".row-edit-bulk-conflict-mode")

    textarea.fill("title\nOnly title")
    assert conflict_field.is_hidden()

    textarea.fill("id,title\n1,Only title")
    assert conflict_field.is_visible()
    assert conflict_select.input_value() == "ignore"
    assert (
        conflict_select.evaluate("""node => Array.from(node.options)
        .filter((option) => !option.hidden)
        .map((option) => option.textContent.trim())""")
        == [
            "Stop with an error",
            "Skip existing rows",
        ]
    )
    assert conflict_select.locator('option[value="upsert"]').evaluate(
        "node => node.hidden && node.disabled"
    )


@pytest.mark.playwright
def test_bulk_insert_live_validation_reports_unknown_columns(page, datasette_server):
    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/projects")
    textarea = dialog.locator(".row-edit-bulk-textarea")
    error = dialog.locator(".row-edit-error")
    save = dialog.locator(".row-edit-save")

    textarea.fill(json.dumps([{"id2": 1, "title": "Unknown column"}]))
    error.wait_for()
    assert error.inner_text() == "JSON row 1 has unknown column id2."
    assert save.is_disabled()
    assert textarea.evaluate("node => document.activeElement === node")

    textarea.fill("id2,title\n1,Unknown column")
    assert error.inner_text() == "Unknown column id2 in header row."
    assert save.is_disabled()

    textarea.fill("[")
    assert error.is_hidden()
    assert not save.is_disabled()

    textarea.fill(json.dumps([{"id": 1, "title": "Known column"}]))
    assert error.is_hidden()
    assert not save.is_disabled()
    assert dialog.locator(".row-edit-bulk-conflict").is_visible()
    assert dialog.locator(".row-edit-bulk-conflict-mode").input_value() == "ignore"


@pytest.mark.playwright
def test_bulk_insert_omits_columns_absent_from_pasted_input(page, datasette_server):
    page.goto(f"{datasette_server}data/bulk_defaults")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator(".row-edit-bulk-insert").click()
    dialog.locator(".row-edit-bulk-textarea").fill("title\nOnly title")
    dialog.locator(".row-edit-save").click()

    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    preview_text = dialog.locator(".row-edit-bulk-preview-table").inner_text()
    assert "Only title" in preview_text
    assert "undefined" not in preview_text
    assert dialog.locator(".row-edit-bulk-preview-auto").inner_text() == "auto"

    dialog.locator(".row-edit-save").click()
    dialog.locator(
        ".row-edit-bulk-progress-status", has_text="1 row inserted."
    ).wait_for()

    rows = bulk_default_rows(datasette_server, title="Only title")
    assert rows == [
        {
            "id": 1,
            "title": "Only title",
            "status": "todo",
            "score": 5,
        }
    ]


@pytest.mark.playwright
def test_bulk_insert_preview_accepts_single_column_input(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator(".row-edit-bulk-insert").click()
    dialog.locator(".row-edit-bulk-textarea").fill("title\none\ntwo\nthree")
    dialog.locator(".row-edit-save").click()

    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    assert dialog.locator(".row-edit-bulk-preview-summary").inner_text() == (
        "Previewing 3 rows."
    )
    preview_text = dialog.locator(".row-edit-bulk-preview-table").inner_text()
    assert "one" in preview_text
    assert "two" in preview_text
    assert "three" in preview_text
    assert "null" not in preview_text
    assert "undefined" not in preview_text
