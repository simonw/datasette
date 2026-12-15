from urllib.parse import urlparse

import pytest

from .helpers import start_datasette_server

pytestmark = pytest.mark.playwright
ROWS = "**/edit-tools-rows.css*"
INSERT = 'button[data-table-action="insert-row"]'
EDIT = 'tr[data-row="1"] button[data-row-action="edit"]'


@pytest.fixture
def styles(page):
    """All stylesheets requested after the initial page load."""
    urls = []

    def record(request):
        if request.resource_type == "stylesheet":
            urls.append(request.url)

    page.on("request", record)

    def names():
        assert all("?_hash=" in url for url in urls)
        return sorted(urlparse(url).path.rsplit("/", 1)[1] for url in urls)

    return names


def test_edit_tools_wait_for_css_once(page, datasette_server, styles):
    from playwright.sync_api import expect

    held = []
    page.route(ROWS, lambda route: held.append(route))
    page.goto(datasette_server + "data/projects")
    initial = styles()
    insert = page.locator(INSERT)
    insert.focus()
    insert.hover()
    # The prefetched scripts can finish without starting any CSS requests.
    page.wait_for_function(
        'typeof window.datasetteEditTools?.openRowInsertDialog === "function"'
    )
    assert styles() == initial
    with page.expect_request(ROWS):
        insert.click()
    expect(insert).to_have_attribute("aria-busy", "true")
    expect(page.locator("dialog.row-edit-dialog[open]")).to_have_count(0)
    assert len(held) == 1
    held.pop().continue_()
    dialog = page.locator("dialog.row-edit-dialog[open]")
    expect(dialog).to_be_visible()
    expect(dialog).to_have_css("width", "720px")
    dialog.locator('input[name="title"]').wait_for()
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    page.locator(EDIT).click()
    expect(dialog).to_be_visible()
    assert styles() == sorted(
        initial
        + ["edit-tools-row-common.css", "edit-tools-rows.css", "edit-tools-import.css"]
    )


@pytest.fixture
def label_server(tmp_path):
    yield from start_datasette_server(tmp_path, {"set-label-column": True})


@pytest.mark.parametrize(
    "path, trigger, opener, dialog, files",
    [
        (
            "data/projects",
            EDIT,
            "openRowEditDialog",
            "#row-edit-dialog",
            ["edit-tools-row-common", "edit-tools-rows"],
        ),
        (
            "data/projects",
            'tr[data-row="1"] button[data-row-action="delete"]',
            "openRowDeleteDialog",
            "#row-delete-dialog",
            ["edit-tools-row-common", "edit-tools-delete"],
        ),
        (
            "data",
            'button[data-database-action="create-table"]',
            "openTableCreateDialog",
            "#table-create-dialog",
            [
                "edit-tools-table",
                "edit-tools-create",
                "edit-tools-import",
                "drag-reorder",
            ],
        ),
        (
            "data/projects",
            'button[data-table-action="alter-table"]',
            "openTableAlterDialog",
            "#table-alter-dialog",
            ["edit-tools-table", "edit-tools-alter", "drag-reorder"],
        ),
        (
            "data/projects",
            ".columns-button",
            None,
            "column-chooser dialog",
            ["drag-reorder", "column-chooser"],
        ),
        (
            "data/projects",
            'button[data-table-action="set-label-column"]',
            None,
            "#set-label-column-dialog",
            ["set-label-column"],
        ),
    ],
)
def test_css_only_on_open(
    page, label_server, styles, path, trigger, opener, dialog, files
):
    page.goto(label_server + path)
    initial = styles()
    if "data-table-action" in trigger or "data-database-action" in trigger:
        page.locator("details.actions-menu-links summary").click()
    button = page.locator(trigger)
    button.hover()
    button.focus()
    if opener:
        page.wait_for_function(
            "name => window.datasetteEditTools?.[name] && !window.datasetteEditTools[name].loadsFirst",
            arg=opener,
        )
    assert styles() == initial
    button.press("Enter")
    page.locator(dialog + "[open]").wait_for()
    assert styles() == sorted(initial + [f + ".css" for f in files])


def test_canceled_drag_does_not_load_css(page, datasette_server, styles):
    page.goto(datasette_server + "data")
    initial = styles()
    page.evaluate("""() => {
        const dataTransfer = new DataTransfer();
        dataTransfer.items.add(new File(["a"], "a.csv", { type: "text/csv" }));
        const h1 = document.querySelector("h1");
        for (const type of ["dragenter", "dragleave"]) {
            h1.dispatchEvent(new DragEvent(type, { bubbles: true, dataTransfer }));
        }
    }""")
    page.wait_for_function(
        'typeof window.datasetteEditTools?.openTableCreateDialog === "function"'
    )
    assert styles() == initial


def test_edit_tools_css_retry(page, datasette_server):
    from playwright.sync_api import expect

    page.route(ROWS, lambda route: route.abort())
    page.goto(datasette_server + "data/projects")
    insert = page.locator(INSERT)
    insert.click()
    expect(
        page.locator(".modal-alert-dialog[open] .modal-confirm-message")
    ).to_have_text("Could not load the dialog styles. Please try again.")
    expect(page.locator("dialog.row-edit-dialog")).to_have_count(0)
    expect(page.locator('link[href*="edit-tools-rows.css"]')).to_have_count(0)
    page.unroute(ROWS)
    page.locator(".modal-alert-ok").click()
    insert.click()
    expect(page.locator("dialog.row-edit-dialog[open]")).to_have_css("width", "720px")
    expect(page.locator('link[href*="edit-tools-rows.css"]')).to_have_count(1)


def test_edit_tools_css_override(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/projects")
    page.add_style_tag(content="dialog.row-edit-dialog { width: 631px }")
    page.locator(INSERT).click()
    expect(page.locator("dialog.row-edit-dialog[open]")).to_have_css("width", "631px")
