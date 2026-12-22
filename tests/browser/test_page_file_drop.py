"""Dragging a file onto a database or table page, see bindPageFileDrop()
in edit-tools-loader.js"""

import re

import pytest

from .helpers import expect

# Drags files over the page and drops them onto the drop zone, as a file
# dragged from the desktop would be. files is a list of [contents, name,
# type]. Resolves to the drop zone's text while the files were over it.
DRAG_AND_DROP = """async (files) => {
    const dataTransfer = new DataTransfer();
    files.forEach(([contents, name, type]) => {
        dataTransfer.items.add(new File([contents], name, { type }));
    });
    const fire = (target, type) => target.dispatchEvent(
        new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer })
    );
    fire(document.querySelector("h1"), "dragenter");
    const overlay = document.querySelector(".page-file-drop");
    if (!overlay || overlay.hidden) {
        return null;
    }
    // The pointer moves from the heading onto the drop zone
    fire(overlay, "dragenter");
    fire(document.querySelector("h1"), "dragleave");
    fire(overlay, "dragover");
    const text = overlay.innerText;
    fire(overlay, "drop");
    return text;
}"""

CSV = "title,score\nDropped one,3\nDropped two,4"


def drag_and_drop(page, files):
    return page.evaluate(DRAG_AND_DROP, files)


@pytest.mark.playwright
def test_drop_file_on_database_page_opens_create_table_dialog(page, datasette_server):
    page.goto(f"{datasette_server}data")
    text = drag_and_drop(page, [[CSV, "Dropped Projects.csv", "text/csv"]])
    assert text == (
        "Create a new table\n\n"
        "Drop one or more CSV, TSV or JSON files to create a table from each in data"
    )
    assert page.locator(".page-file-drop").is_hidden()

    # It goes straight to the preview
    dialog = page.locator("#table-create-dialog")
    expect(dialog.locator(".table-create-data-preview-summary")).to_have_text(
        "Previewing 2 rows."
    )
    assert dialog.locator(".table-create-data-textarea").is_hidden()
    assert dialog.locator(".table-create-data-textarea").input_value() == CSV
    assert dialog.locator(".table-create-table-name").input_value() == (
        "dropped_projects"
    )
    assert dialog.locator(".table-create-columns").is_hidden()
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    expect(dialog.locator(".table-create-data-primary-key")).to_be_focused()

    # Back goes to the data, as usual
    dialog.locator(".table-create-cancel").click()
    expect(dialog.locator(".table-create-data-textarea")).to_have_value(CSV)
    expect(dialog.locator(".table-create-save")).to_have_text("Preview rows")


@pytest.mark.playwright
def test_drop_file_on_table_page_opens_bulk_insert_dialog(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    text = drag_and_drop(page, [[CSV, "more.csv", "text/csv"]])
    assert text == (
        "Insert rows\n\nDrop a CSV, TSV or JSON file to insert its rows into projects"
    )

    # It goes straight to the preview
    dialog = page.locator("#row-edit-dialog")
    expect(dialog.locator(".row-edit-bulk-preview-summary")).to_have_text(
        "Previewing 2 rows."
    )
    assert dialog.locator(".row-edit-bulk-textarea").input_value() == CSV
    save = dialog.locator(".row-edit-save")
    expect(save).to_have_text("Insert these rows")
    expect(save).to_be_focused()
    save.click()
    expect(dialog.locator(".row-edit-bulk-progress-status")).to_have_text(
        "2 rows inserted."
    )


@pytest.mark.playwright
def test_drop_zone_hides_when_drag_leaves_page(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.evaluate("""() => {
        const dataTransfer = new DataTransfer();
        dataTransfer.items.add(new File(["a"], "a.csv", { type: "text/csv" }));
        const h1 = document.querySelector("h1");
        h1.dispatchEvent(new DragEvent("dragenter", { bubbles: true, dataTransfer }));
    }""")
    overlay = page.locator(".page-file-drop")
    expect(overlay).to_be_visible()
    page.evaluate("""() => {
        const dataTransfer = new DataTransfer();
        document.querySelector("h1").dispatchEvent(
            new DragEvent("dragleave", { bubbles: true, dataTransfer })
        );
    }""")
    expect(overlay).to_be_hidden()
    expect(page.locator("#table-create-dialog")).to_have_count(0)


@pytest.mark.playwright
@pytest.mark.parametrize(
    "path,files,message",
    (
        (
            # Several files only make sense where each becomes a table
            "data/projects",
            [["a", "a.csv", "text/csv"], ["b", "b.csv", "text/csv"]],
            "Drop one file at a time.",
        ),
        (
            "data",
            [["PK", "sheet.xlsx", "application/vnd.ms-excel"]],
            "sheet.xlsx does not look like a CSV, TSV or JSON file.",
        ),
        (
            "data",
            [
                ["PK", "sheet.xlsx", "application/vnd.ms-excel"],
                ["PNG", "photo.png", "image/png"],
            ],
            "None of those look like CSV, TSV or JSON files.",
        ),
    ),
)
def test_drop_rejected_files(page, datasette_server, path, files, message):
    page.goto(f"{datasette_server}{path}")
    drag_and_drop(page, files)
    alert = page.locator(".modal-alert-dialog")
    expect(alert).to_contain_text(message)
    expect(page.locator("#table-create-dialog")).to_have_count(0)
    expect(page.locator("#row-edit-dialog")).to_have_count(0)


@pytest.mark.playwright
def test_no_drop_zone_without_permission(page, datasette_server):
    # Neither tables nor rows can be created in fixtures
    for path in ("fixtures", "fixtures/facetable"):
        page.goto(f"{datasette_server}{path}")
        assert drag_and_drop(page, [[CSV, "a.csv", "text/csv"]]) is None


@pytest.mark.playwright
def test_no_drop_zone_while_dialog_is_open(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()
    expect(page.locator("#row-edit-dialog")).to_be_visible()
    assert drag_and_drop(page, [[CSV, "a.csv", "text/csv"]]) is None


# Pastes files onto selector, or the focused element if selector is null.
# files is a list of [contents, name, type], text is plain text that is on
# the clipboard too. Resolves to whether the paste was taken over.
PASTE = """([selector, files, text]) => {
    const dataTransfer = new DataTransfer();
    files.forEach(([contents, name, type]) => {
        dataTransfer.items.add(new File([contents], name, { type }));
    });
    if (text) {
        dataTransfer.setData("text/plain", text);
    }
    const ev = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(ev, "clipboardData", { value: dataTransfer });
    const target = selector
        ? document.querySelector(selector)
        : document.activeElement || document.body;
    target.dispatchEvent(ev);
    return ev.defaultPrevented;
}"""


def paste(page, selector, files, text=None):
    return page.evaluate(PASTE, [selector, files, text])


@pytest.mark.playwright
def test_paste_file_on_database_page_opens_create_table_dialog(page, datasette_server):
    page.goto(f"{datasette_server}data")
    assert paste(page, "h1", [[CSV, "pasted.csv", "text/csv"]])
    dialog = page.locator("#table-create-dialog")
    expect(dialog.locator(".table-create-data-preview-summary")).to_have_text(
        "Previewing 2 rows."
    )
    assert dialog.locator(".table-create-table-name").input_value() == "pasted"


@pytest.mark.playwright
def test_paste_file_on_table_page_opens_bulk_insert_dialog(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    assert paste(page, "h1", [[CSV, "pasted.csv", "text/csv"]])
    dialog = page.locator("#row-edit-dialog")
    expect(dialog.locator(".row-edit-bulk-preview-summary")).to_have_text(
        "Previewing 2 rows."
    )


@pytest.mark.playwright
def test_cancelled_paste_cannot_fill_the_next_insert_dialog(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.evaluate("""
        () => {
            const read = Blob.prototype.text;
            Blob.prototype.text = function () {
                if (this.name === "slow.csv") {
                    return new Promise(resolve => {
                        window.resumeFile = () => read.call(this).then(resolve);
                    });
                }
                return read.call(this);
            };
        }
    """)
    assert paste(page, "h1", [[CSV, "slow.csv", "text/csv"]])
    page.wait_for_function("window.resumeFile !== undefined")
    dialog = page.locator("#row-edit-dialog")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()
    button = page.locator('button[data-table-action="insert-row"]')

    button.click()
    expect(dialog).to_be_hidden()
    expect(button).to_have_attribute("aria-busy", "true")
    page.evaluate("window.resumeFile()")
    expect(button).not_to_have_attribute("aria-busy", "true")

    button.click()
    dialog.get_by_role("link", name="Insert multiple rows").click()
    expect(dialog.locator(".row-edit-bulk-textarea")).to_have_value("")


@pytest.mark.playwright
def test_page_paste_left_alone(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    # Into a field that can be typed in
    page.locator(".filters input.filter-value").first.focus()
    assert not paste(page, None, [[CSV, "pasted.csv", "text/csv"]])
    # A picture, or plain text
    assert not paste(page, "h1", [["PNG", "image.png", "image/png"]])
    assert not paste(page, "h1", [], "a,b\n1,2")
    expect(page.locator("#row-edit-dialog")).to_have_count(0)


@pytest.mark.playwright
@pytest.mark.parametrize(
    "url,editor,textarea",
    (
        ("data", ".table-create-data-editor", ".table-create-data-textarea"),
        ("data/projects", ".row-edit-bulk-editor", ".row-edit-bulk-textarea"),
    ),
)
def test_paste_file_into_dialog(page, datasette_server, url, editor, textarea):
    page.goto(f"{datasette_server}{url}")
    if url == "data":
        page.locator("details.actions-menu-links summary").click()
        page.locator('button[data-database-action="create-table"]').click()
        page.locator(".table-create-from-data").click()
    else:
        page.locator('button[data-table-action="insert-row"]').click()
        page.locator(".row-edit-bulk-insert").click()
    page.locator(textarea).fill("title\nfirst")
    # Copying spreadsheet cells puts a picture of them on the clipboard
    # too: their text is pasted as usual
    assert not paste(
        page, textarea, [["PNG", "image.png", "image/png"]], "title\tscore"
    )
    assert paste(page, textarea, [[CSV, "second.csv", "text/csv"]])
    expect(page.locator(textarea)).to_have_value(CSV)
    # Dragging a file over the editor highlights the drop zone
    page.evaluate(
        """(editor) => {
            const dataTransfer = new DataTransfer();
            dataTransfer.items.add(new File(["a"], "a.csv", { type: "text/csv" }));
            document.querySelector(editor).dispatchEvent(
                new DragEvent("dragenter", { bubbles: true, cancelable: true, dataTransfer })
            );
        }""",
        editor,
    )
    expect(page.locator(f"{editor} .data-drop-zone")).to_have_class(
        re.compile(r"\bis-drop-target\b")
    )


@pytest.mark.playwright
def test_drop_file_that_cannot_be_previewed(page, datasette_server):
    # Stays on the data, with the reason, so it can be fixed
    page.goto(f"{datasette_server}data/projects")
    drag_and_drop(page, [["title,city\nAda,London", "people.csv", "text/csv"]])
    dialog = page.locator("#row-edit-dialog")
    expect(dialog.locator(".row-edit-error")).to_have_text(
        "Unknown column city in header row."
    )
    textarea = dialog.locator(".row-edit-bulk-textarea")
    expect(textarea).to_be_visible()
    expect(textarea).to_have_value("title,city\nAda,London")
    expect(dialog.locator(".row-edit-save")).to_have_text("Preview rows")
