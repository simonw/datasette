import httpx2
import pytest

from .helpers import (
    PNG_1X1_BYTES,
    project_row,
    project_rows,
)


def binary_file_blob(datasette_server, pk):
    response = httpx2.get(
        f"{datasette_server}data/binary_files/{pk}.blob",
        params={"_blob_column": "data"},
    )
    response.raise_for_status()
    return response.content


def wait_for_binary_control_file(binary_control, size, name=None):
    binary_control.locator(
        ".row-edit-binary-size", has_text=f"Binary: {size} bytes"
    ).wait_for()
    if name:
        binary_control.locator(".row-edit-binary-name", has_text=name).wait_for()


@pytest.mark.playwright
def test_edit_tools_js_loaded_on_demand(page, datasette_server):
    requested = []
    page.on(
        "request",
        lambda request: (
            requested.append(request.url) if "/edit-tools.js" in request.url else None
        ),
    )
    page.goto(f"{datasette_server}data/projects")
    page.wait_for_load_state("networkidle")
    assert requested == []
    assert page.evaluate("typeof window.datasetteEditTools") == "undefined"

    page.locator('button[data-table-action="insert-row"]').click()
    page.locator("#row-edit-dialog").wait_for()
    assert len(requested) == 1
    assert page.evaluate("typeof window.datasetteEditTools") == "object"


@pytest.mark.playwright
def test_insert_row_flow_uses_custom_column_field(page, datasette_server):
    page.add_init_script("""
        (() => {
            let clipboardText = "";
            Object.defineProperty(navigator, "clipboard", {
                configurable: true,
                get: () => ({
                    writeText: async (text) => {
                        clipboardText = String(text);
                    },
                    readText: async () => clipboardText,
                }),
            });
        })();
        """)
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    bulk_insert = dialog.locator(".row-edit-bulk-insert")
    bulk_insert.wait_for()
    assert bulk_insert.inner_text() == "Insert multiple rows"
    current_url = page.url
    bulk_insert.click()
    assert page.url == current_url
    assert dialog.evaluate("node => node.open")
    assert dialog.locator(".row-edit-fields").is_hidden()
    assert dialog.locator(".row-edit-bulk").is_visible()
    assert dialog.locator(".row-edit-save").inner_text() == "Preview rows"
    assert dialog.locator(".row-edit-bulk-note").inner_text() == (
        "Paste TSV, CSV, or JSON"
    )
    assert dialog.locator(".row-edit-bulk-open-file").inner_text() == "Open a file"
    assert (
        dialog.locator(".row-edit-bulk-editor").evaluate(
            """node => Array.from(node.children)
            .filter((child) => !child.hidden)
            .map((child) => child.className)
            .join(" ")"""
        )
        == (
            "row-edit-bulk-note row-edit-input row-edit-bulk-textarea "
            "data-drop-zone row-edit-bulk-drop-zone row-edit-bulk-actions"
        )
    )
    assert dialog.locator(".row-edit-bulk-drop-zone").inner_text() == (
        "Drop a CSV, TSV or JSON file here\nOpen a file\n\n"
        "Tip: you can also drop a file anywhere on the table page to open "
        "this dialog with it already loaded."
    )
    copy_template = dialog.locator(".row-edit-copy-template")
    assert copy_template.inner_text() == "Copy spreadsheet template"
    assert (
        dialog.get_by_label("Paste TSV, CSV, or JSON").get_attribute("id")
        == "row-edit-bulk-textarea"
    )
    assert dialog.locator(".row-edit-copy-template-label-narrow").text_content() == (
        "Copy template"
    )
    assert dialog.locator(".row-edit-bulk-template-note").inner_text() == (
        "You can paste the template into Google Sheets or Excel."
    )
    assert dialog.locator(".row-edit-bulk-template-note-narrow").text_content() == (
        "Paste into Google Sheets or Excel"
    )
    copy_template.click()
    page.wait_for_function(
        """() => document.querySelector(".row-edit-copy-template").textContent === "Copied" """
    )
    assert page.evaluate("navigator.clipboard.readText()") == (
        "title\tmetadata\tlogo\tnotes\tscore"
    )
    textarea = dialog.locator(".row-edit-bulk-textarea")
    textarea.fill("title\tmetadata\nFrom TSV\t{}")
    assert textarea.input_value() == "title\tmetadata\nFrom TSV\t{}"
    dropped_value = textarea.evaluate("""node => new Promise((resolve) => {
            node.addEventListener("input", () => resolve(node.value), { once: true });
            const file = new File(["\\n\\ntitle,metadata\\nFrom CSV,{}\\n,\\n  ,  \\n"], "rows.csv", { type: "text/csv" });
            const dataTransfer = new DataTransfer();
            dataTransfer.items.add(file);
            node.dispatchEvent(new DragEvent("dragenter", { bubbles: true, cancelable: true, dataTransfer }));
            node.dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer }));
            node.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer }));
        })""")
    assert dropped_value == "\n\ntitle,metadata\nFrom CSV,{}\n,\n  ,  \n"
    dialog.locator(".row-edit-save").click()
    assert dialog.evaluate("node => node.open")
    assert dialog.locator(".row-edit-bulk-textarea").is_hidden()
    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    assert dialog.locator(".row-edit-bulk-preview-summary").inner_text() == (
        "Previewing 1 row."
    )
    preview_text = dialog.locator(".row-edit-bulk-preview-table").inner_text()
    assert "id" in preview_text
    assert "title" in preview_text
    assert "metadata" in preview_text
    assert "From CSV" in preview_text
    assert dialog.locator(".row-edit-bulk-preview-auto").first.text_content() == "auto"
    assert "null" not in preview_text
    assert "undefined" not in preview_text
    preview_cell_style = dialog.locator(
        ".row-edit-bulk-preview-table td"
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
    assert dialog.locator(".row-edit-cancel").inner_text() == "Back"
    dialog.locator(".row-edit-cancel").click()
    assert dialog.evaluate("node => node.open")
    assert dialog.locator(".row-edit-bulk-textarea").is_visible()
    assert dialog.locator(".row-edit-bulk-textarea").input_value() == (
        "\n\ntitle,metadata\nFrom CSV,{}\n,\n  ,  \n"
    )
    assert dialog.locator(".row-edit-save").inner_text() == "Preview rows"
    single_insert = dialog.locator(".row-edit-single-insert")
    assert single_insert.inner_text() == "Insert single row"
    single_insert.click()
    assert dialog.locator(".row-edit-bulk").is_hidden()
    assert dialog.locator(".row-edit-fields").is_visible()
    assert dialog.locator(".row-edit-save").inner_text() == "Insert row"
    dialog.locator('input[name="title"]').fill("Launch Datasette Cloud")
    dialog.locator('textarea[name="metadata"]').fill(
        '{"ok": false, "source": "playwright"}'
    )
    dialog.locator('textarea[name="notes"]').fill("Inserted from Playwright")

    asset = dialog.locator(".playwright-asset-picker")
    asset.wait_for()
    assert asset.get_attribute("data-column") == "logo"
    assert asset.get_attribute("data-database") == "data"
    assert asset.get_attribute("data-table") == "projects"
    assert asset.get_attribute("data-mode") == "insert"
    asset.locator(".playwright-asset-select").click()
    assert asset.locator(".playwright-asset-value").inner_text() == "asset-from-plugin"

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Inserted row 2").wait_for()
    row = page.locator('tr[data-row="2"]')
    row.wait_for()
    assert "Launch Datasette Cloud" in row.inner_text()

    data = project_row(datasette_server, 2)
    assert data["title"] == "Launch Datasette Cloud"
    assert data["metadata"] == '{"ok": false, "source": "playwright"}'
    assert data["logo"] == "asset-from-plugin"
    assert data["notes"] == "Inserted from Playwright"
    assert data["score"] == 5


@pytest.mark.playwright
def test_insert_and_add_another(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    add_another = dialog.locator(".row-edit-save-add-another")
    add_another.wait_for()
    assert add_another.inner_text() == "Insert and add another"
    assert dialog.locator(".row-edit-cancel").inner_text() == "Cancel"

    # Not offered when inserting multiple rows
    dialog.locator(".row-edit-bulk-insert").click()
    assert add_another.is_hidden()
    dialog.locator(".row-edit-single-insert").click()
    assert add_another.is_visible()

    title = dialog.locator('input[name="title"]')
    title.fill("First of several")
    add_another.click()

    # The dialog stays open, says what was inserted and clears the fields
    summary = dialog.locator(".row-edit-summary")
    summary.wait_for()
    assert summary.inner_text() == "Inserted row 2 (First of several)."
    assert dialog.evaluate("node => node.open")
    assert title.input_value() == ""
    assert title.evaluate("node => node === document.activeElement")
    assert dialog.locator(".row-edit-cancel").inner_text() == "Close"
    assert add_another.inner_text() == "Insert and add another"
    # The new row is already in the table behind the dialog
    assert "First of several" in page.locator('tr[data-row="2"]').inner_text()

    # Enter in a field still means "Insert row", which closes the dialog
    title.fill("Second of several")
    title.press("Enter")
    page.locator(".row-mutation-status", has_text="Inserted row 3").wait_for()
    assert not dialog.evaluate("node => node.open")
    assert "Second of several" in page.locator('tr[data-row="3"]').inner_text()

    assert project_row(datasette_server, 2)["title"] == "First of several"
    assert project_row(datasette_server, 3)["title"] == "Second of several"

    # Opening the dialog again starts afresh
    page.locator('button[data-table-action="insert-row"]').click()
    dialog.locator('input[name="title"]').wait_for()
    assert dialog.locator(".row-edit-summary").is_hidden()
    assert dialog.locator(".row-edit-cancel").inner_text() == "Cancel"


@pytest.mark.playwright
def test_insert_and_add_another_mobile_footer(page, datasette_server):
    page.set_viewport_size({"width": 390, "height": 844})
    # Measure the buttons after the dialog stops moving, not during its
    # slide-in animation, where each measurement catches a different frame
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('input[name="title"]').wait_for()
    # The dialog scales up as it opens, which moves its buttons
    dialog.evaluate("""node => Promise.all(
            node.getAnimations({ subtree: true }).map(animation => animation.finished)
        )""")

    def box(selector):
        return dialog.locator(selector).bounding_box()

    add_another = box(".row-edit-save-add-another")
    save = box(".row-edit-save")
    cancel = box(".row-edit-cancel")
    link = box(".row-edit-bulk-insert")
    # Both insert buttons on one line, each on a single line of text
    assert add_another["y"] == pytest.approx(save["y"], abs=2)
    assert add_another["x"] < save["x"]
    assert add_another["height"] < 50
    # The mode link and Cancel on the line below
    assert cancel["y"] > save["y"] + save["height"]
    assert link["y"] > save["y"] + save["height"]
    assert link["x"] < cancel["x"]


@pytest.mark.playwright
def test_edit_row_flow_validates_json_and_saves_changes(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    assert dialog.locator(".row-edit-bulk-insert").is_hidden()
    assert dialog.locator(".row-edit-single-insert").is_hidden()
    assert dialog.locator(".row-edit-save-add-another").is_hidden()
    assert dialog.locator(".row-edit-bulk").is_hidden()
    title = dialog.locator('input[name="title"]')
    title.wait_for()
    title.fill("Build Datasette, edited")

    metadata = dialog.locator('textarea[name="metadata"]')
    metadata.fill("{")
    dialog.locator(
        ".row-edit-field-validation-error", has_text="Invalid JSON"
    ).wait_for()
    dialog.locator(".row-edit-save").click()
    assert dialog.evaluate("node => node.open")
    assert project_row(datasette_server, 1)["title"] == "Build Datasette"

    metadata.fill('{"ok": true, "edited": true}')
    dialog.locator(
        ".row-edit-field-validation-error", has_text="Invalid JSON"
    ).wait_for(state="hidden")
    dialog.locator('textarea[name="notes"]').fill("Edited from Playwright")
    asset = dialog.locator(".playwright-asset-picker")
    asset.wait_for()
    assert asset.get_attribute("data-mode") == "edit"
    asset.locator(".playwright-asset-select").click()

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Updated row 1").wait_for()
    row = page.locator('tr[data-row="1"]')
    assert "Build Datasette, edited" in row.inner_text()

    data = project_row(datasette_server, 1)
    assert data["title"] == "Build Datasette, edited"
    assert data["metadata"] == '{"ok": true, "edited": true}'
    assert data["logo"] == "asset-from-plugin"
    assert data["notes"] == "Edited from Playwright"


@pytest.mark.playwright
def test_edit_row_binary_control_shows_size_and_image_preview(page, datasette_server):
    page.goto(f"{datasette_server}data/binary_files")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    raw_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    raw_control.wait_for()
    assert (
        raw_control.locator(".row-edit-binary-size").inner_text() == "Binary: 4 bytes"
    )
    assert raw_control.locator(".row-edit-binary-preview img").count() == 0
    assert dialog.locator('textarea[name="data"]').count() == 0
    assert dialog.locator('input[type="hidden"][name="data"]').count() == 1

    dialog.locator(".row-edit-cancel").click()
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()

    image_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    image_control.wait_for()
    assert (
        image_control.locator(".row-edit-binary-size").inner_text()
        == f"Binary: {len(PNG_1X1_BYTES)} bytes"
    )
    image = image_control.locator(".row-edit-binary-preview img")
    image.wait_for()
    assert image.get_attribute("src").startswith("blob:")


@pytest.mark.playwright
def test_edit_row_binary_control_replaces_blob_from_file(page, datasette_server):
    replacement = b"Replacement \x00 bytes"

    page.goto(f"{datasette_server}data/binary_files")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()

    dialog = page.locator("#row-edit-dialog")
    binary_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    binary_control.wait_for()
    binary_control.locator('input[type="file"]').set_input_files(
        {
            "name": "replacement.bin",
            "mimeType": "application/octet-stream",
            "buffer": replacement,
        }
    )
    wait_for_binary_control_file(binary_control, len(replacement), "replacement.bin")

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Updated row 1").wait_for()
    assert binary_file_blob(datasette_server, 1) == replacement


@pytest.mark.playwright
def test_edit_row_binary_control_handles_null_blob(page, datasette_server):
    replacement = b"From NULL"

    page.goto(f"{datasette_server}data/binary_files")
    page.locator('tr[data-row="3"] button[data-row-action="edit"]').click()

    dialog = page.locator("#row-edit-dialog")
    binary_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    binary_control.wait_for()
    assert (
        binary_control.locator(".row-edit-binary-size").inner_text() == "No binary data"
    )
    binary_control.locator('input[type="file"]').set_input_files(
        {
            "name": "from-null.bin",
            "mimeType": "application/octet-stream",
            "buffer": replacement,
        }
    )
    wait_for_binary_control_file(binary_control, len(replacement), "from-null.bin")

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Updated row 3").wait_for()
    assert binary_file_blob(datasette_server, 3) == replacement


@pytest.mark.playwright
def test_insert_row_binary_control_accepts_pasted_file(page, datasette_server):
    pasted = b"Pasted \x00 bytes"

    page.goto(f"{datasette_server}data/binary_files")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator('input[name="name"]').fill("Pasted bytes")
    binary_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    binary_control.wait_for()
    binary_control.evaluate(
        """(node, bytes) => {
          const transfer = new DataTransfer();
          transfer.items.add(
            new File([new Uint8Array(bytes)], "pasted.bin", {
              type: "application/octet-stream"
            })
          );
          const event = new Event("paste", { bubbles: true, cancelable: true });
          Object.defineProperty(event, "clipboardData", { value: transfer });
          node.dispatchEvent(event);
        }""",
        list(pasted),
    )
    wait_for_binary_control_file(binary_control, len(pasted), "pasted.bin")

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Inserted row 4").wait_for()
    assert binary_file_blob(datasette_server, 4) == pasted


@pytest.mark.playwright
def test_delete_row_flow_removes_row(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('tr[data-row="1"] button[data-row-action="delete"]').click()

    dialog = page.locator("#row-delete-dialog")
    dialog.wait_for()
    assert dialog.locator(".modal-title").inner_text() == "Delete row 1 from projects?"
    assert dialog.locator(".row-delete-label").inner_text() == "Build Datasette"
    # Enter does nothing until the lookup of what links to the row is done
    page.wait_for_function(
        "!document.querySelector('.row-delete-confirm')"
        ".hasAttribute('aria-disabled')"
    )
    dialog.locator(".row-delete-confirm").press("Enter")

    page.locator(".row-mutation-status", has_text="Deleted row 1").wait_for()
    page.locator('tr[data-row="1"]').wait_for(state="detached")
    assert project_rows(datasette_server, id=1) == []


@pytest.mark.playwright
def test_foreign_key_suggests_last_chosen_row_first(page, m2m_server):
    from playwright.sync_api import expect

    def open_field(table, column):
        page.goto(f"{m2m_server}m2m/{table}")
        page.locator('button[data-table-action="insert-row"]').click()
        field = page.locator(f'#row-edit-dialog input[name="{column}"]')
        # The open list of the field above can cover this one, so not a click
        field.focus()
        return field, field.locator("..").locator(".datasette-autocomplete-option")

    # Not one of the ten rows suggested for an empty field
    field, options = open_field("movie_crew", "person_id")
    expect(options.first).to_have_text("Person 300 (300)")
    field.fill("Person 250")
    expect(options).to_have_text(["Person 250 (250)"])
    options.first.click()

    field, options = open_field("movie_crew", "person_id")
    expect(options).to_have_count(11)
    expect(options.nth(0)).to_have_text("Person 250 (250)")
    expect(options.nth(1)).to_have_text("Person 300 (300)")
    # One of the ten moves up instead of being listed twice
    options.nth(3).click()
    expect(field).to_have_value("298")
    field, options = open_field("movie_crew", "person_id")
    expect(options).to_have_count(10)
    expect(options.nth(0)).to_have_text("Person 298 (298)")
    expect(options.nth(1)).to_have_text("Person 300 (300)")

    # Not when searching
    field.fill("Person 29")
    expect(options.first).to_have_text("Person 29 (29)")

    # Nor for the same column of another table, or another column
    _, options = open_field("movie_actors", "person_id")
    expect(options.first).to_have_text("Person 300 (300)")
    _, options = open_field("follows", "follower_id")
    options.nth(2).click()
    _, options = open_field("follows", "followed_id")
    expect(options.first).to_have_text("Person 300 (300)")


@pytest.mark.playwright
def test_foreign_key_forgets_last_chosen_row_once_deleted(page, m2m_server):
    from playwright.sync_api import expect

    page.goto(f"{m2m_server}m2m/movie_crew")
    page.evaluate(
        "localStorage.setItem('datasette:foreign-key:/m2m/movie_crew:person_id', '999')"
    )
    page.locator('button[data-table-action="insert-row"]').click()
    field = page.locator('#row-edit-dialog input[name="person_id"]')
    field.focus()
    options = field.locator("..").locator(".datasette-autocomplete-option")
    expect(options).to_have_count(10)
    expect(options.first).to_have_text("Person 300 (300)")
