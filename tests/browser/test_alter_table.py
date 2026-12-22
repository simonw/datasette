import time
from contextlib import closing
from urllib.parse import unquote

import httpx2
import pytest

from datasette.utils.sqlite import sqlite3


@pytest.mark.playwright
def test_alter_table_foreign_key_selection_updates_blank_column(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    dialog.locator(".table-alter-add-column").click()

    column_name = dialog.locator(".table-alter-column-name").last
    type_select = dialog.locator(".table-alter-column-type").last
    foreign_key_select = dialog.locator(".table-alter-foreign-key-target").last
    assert column_name.input_value() == ""
    assert type_select.input_value() == "text"

    foreign_key_select.select_option("projects\u001fid")
    assert column_name.input_value() == "projects_id"
    assert type_select.input_value() == "integer"
    assert foreign_key_select.input_value() == "projects\u001fid"


@pytest.mark.playwright
def test_alter_table_unix_default_expression_updates_column_type(
    page, datasette_server
):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    dialog.locator(".table-alter-add-column").click()
    row = dialog.locator(".table-alter-column-row").last

    type_select = row.locator(".table-alter-column-type")
    default_expr = row.locator(".table-alter-default-expr")
    assert type_select.input_value() == "text"
    assert (
        "Current Unix time, integer seconds since the epoch"
        in default_expr.locator("option").all_inner_texts()
    )

    default_expr.select_option("current_unixtime")
    assert type_select.input_value() == "integer"


@pytest.mark.playwright
def test_alter_table_existing_default_expression_populates_select(
    page, datasette_server
):
    page.goto(f"{datasette_server}data/defaults_demo")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    row = dialog.locator(".table-alter-column-row").nth(1)
    row.locator(".table-alter-more-options").click()

    assert row.locator(".table-alter-default-expr").input_value() == (
        "current_unixtime_ms"
    )
    assert row.locator(".table-alter-default").input_value() == ""


@pytest.mark.playwright
def test_alter_table_flow(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    assert dialog.locator(".modal-title").inner_text() == "Alter table projects"
    assert dialog.locator(".table-alter-save").is_disabled()
    assert (
        dialog.locator(".table-alter-column-name").first.get_attribute("placeholder")
        == "column name"
    )
    assert dialog.locator(".table-alter-column-main").first.evaluate("""node => {
            const inputHeight = node.querySelector(
                ".table-alter-column-name"
            ).getBoundingClientRect().height;
            const selectHeight = node.querySelector(
                ".table-alter-column-type"
            ).getBoundingClientRect().height;
            return Math.abs(inputHeight - selectHeight) <= 1;
        }""")
    type_options = dialog.locator(".table-alter-column-type").first.locator("option")
    assert type_options.all_inner_texts() == [
        "text",
        "integer",
        "floating point number",
        "blob - binary data",
    ]
    first_more_options = dialog.locator(".table-alter-more-options").first
    assert first_more_options.inner_text() == "Options"
    assert first_more_options.get_attribute("aria-expanded") == "false"
    first_more_options.click()
    assert first_more_options.get_attribute("aria-expanded") == "true"
    expanded_options_text = dialog.locator(
        ".table-alter-column-details"
    ).first.inner_text()
    assert dialog.locator(".table-alter-fields").evaluate(
        "node => node.scrollWidth <= node.clientWidth + 1"
    )
    assert "Not null" in expanded_options_text
    assert "This value cannot be left unset" in expanded_options_text
    assert "Default value" in expanded_options_text
    assert "Primary key" in expanded_options_text
    assert "This ID uniquely identifies the record" in expanded_options_text
    assert "Foreign key" in expanded_options_text
    first_defaults = dialog.locator(".table-alter-default-options").first
    assert "Or default expression" in first_defaults.inner_text()
    first_default_expr = first_defaults.locator(".table-alter-default-expr")
    first_default_input = first_defaults.locator(".table-alter-default")
    assert (
        "Current timestamp in UTC, e.g. 2026-05-01 13:34:00"
        in first_default_expr.locator("option").nth(1).inner_text()
    )
    first_default_expr.select_option("current_timestamp")
    assert first_default_input.is_enabled()
    first_default_input.fill("manual")
    assert first_default_expr.input_value() == ""

    dialog.locator(".table-alter-add-column").click()
    assert dialog.locator(".table-alter-save").is_enabled()
    dialog.locator(".table-alter-column-name").last.fill("status")
    dialog.locator(".table-alter-column-type").last.select_option("text")
    dialog.locator(".table-alter-default").last.fill("planned")
    dialog.locator(".table-alter-save").click()
    review = dialog.locator(".table-alter-review")
    review.wait_for()
    assert not dialog.locator(".table-alter-column-list").is_visible()
    review_text = review.inner_text()
    assert "Add column status as text, with default value planned." in review_text
    assert "Set column order to" not in review_text
    assert dialog.locator(".table-alter-back").is_visible()
    assert dialog.locator(".table-alter-save").inner_text() == "Apply changes"
    dialog.locator(".table-alter-save").click()

    columns = []
    for _ in range(20):
        response = httpx2.get(f"{datasette_server}data/projects.json?_extra=columns")
        response.raise_for_status()
        columns = response.json()["columns"]
        if "status" in columns:
            break
        time.sleep(0.1)
    assert "status" in columns


@pytest.mark.playwright
def test_alter_table_primary_key_columns_stay_at_top(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    rows = dialog.locator(".table-alter-column-row")
    assert rows.nth(0).locator(".table-alter-column-name").input_value() == "id"
    # Not the copy of a row that is shown while it is dragged
    column_list = dialog.locator(".table-alter-column-list")
    names = column_list.locator(".table-alter-column-name")
    handles = column_list.locator(".table-alter-drag-handle")
    # The move buttons were replaced by a drag handle
    assert dialog.locator(".table-alter-move-controls").count() == 0
    assert handles.count() == rows.count()
    assert handles.nth(0).is_disabled()
    assert (
        handles.nth(0).get_attribute("title")
        == "Primary key columns are always listed first"
    )
    assert handles.nth(1).is_enabled()
    assert handles.nth(1).get_attribute("aria-label") == "Reorder column"

    def column_names():
        return names.evaluate_all("inputs => inputs.map(input => input.value)")

    assert column_names() == ["id", "title", "metadata", "logo", "notes", "score"]
    assert dialog.locator(".table-alter-save").is_disabled()

    # Dragging the last column above the primary key leaves it just below
    handle = handles.nth(5).bounding_box()
    first_row = rows.nth(0).bounding_box()
    page.mouse.move(
        handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    )
    page.mouse.down()
    page.mouse.move(first_row["x"] + 40, first_row["y"] + 2, steps=5)
    expect(dialog.locator(".drag-reorder-ghost")).to_be_visible()
    expect(dialog.locator(".drag-reorder-indicator")).to_be_visible()
    page.mouse.up()
    assert column_names() == ["id", "score", "title", "metadata", "logo", "notes"]
    expect(dialog.locator(".drag-reorder-ghost")).to_have_count(0)
    assert dialog.locator(".table-alter-save").is_enabled()

    # Escape cancels a drag, without closing the dialog
    handle = handles.nth(1).bounding_box()
    last_row = rows.nth(5).bounding_box()
    page.mouse.move(
        handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    )
    page.mouse.down()
    page.mouse.move(last_row["x"] + 40, last_row["y"] + 2, steps=5)
    expect(dialog.locator(".drag-reorder-ghost")).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog.locator(".drag-reorder-ghost")).to_have_count(0)
    page.mouse.up()
    expect(dialog).to_be_visible()
    assert column_names() == ["id", "score", "title", "metadata", "logo", "notes"]

    # The arrow keys move the column of the focused handle
    handles.nth(1).focus()
    page.keyboard.press("ArrowUp")
    assert column_names() == ["id", "score", "title", "metadata", "logo", "notes"]
    page.keyboard.press("ArrowDown")
    assert column_names() == ["id", "title", "score", "metadata", "logo", "notes"]
    expect(handles.nth(2)).to_be_focused()
    expect(dialog.locator(".drag-reorder-status")).to_have_text(
        "Moved to position 3 of 6"
    )
    page.keyboard.press("End")
    assert column_names() == ["id", "title", "metadata", "logo", "notes", "score"]
    page.keyboard.press("Home")
    assert column_names() == ["id", "score", "title", "metadata", "logo", "notes"]

    # A column made a primary key joins the others at the top and is locked
    rows.nth(3).locator(".table-alter-more-options").click()
    rows.nth(3).locator(".table-alter-primary-key-input").check()
    assert column_names() == ["id", "metadata", "score", "title", "logo", "notes"]
    assert handles.nth(1).is_disabled()
    assert handles.nth(2).is_enabled()


@pytest.mark.playwright
def test_create_table_columns_reordered_with_drag_handles(page, datasette_server):
    from playwright.sync_api import expect

    requested = []
    page.on(
        "request",
        lambda request: (
            requested.append(request.url) if "/drag-reorder.js" in request.url else None
        ),
    )
    page.goto(f"{datasette_server}data")
    page.wait_for_load_state("networkidle")
    # Loaded on demand, with the rest of the dialog's code
    assert requested == []
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    assert len(requested) == 1
    column_list = dialog.locator(".table-create-column-list")
    names = column_list.locator(".table-create-column-name")
    handles = column_list.locator(".table-create-drag-handle")
    assert dialog.locator(".table-create-move-controls").count() == 0

    def column_names():
        return names.evaluate_all("inputs => inputs.map(input => input.value)")

    # The primary key column the dialog starts with stays first
    assert names.nth(0).input_value() == "id"
    assert handles.nth(0).is_disabled()
    dialog.locator(".table-create-add-column").click()
    assert names.count() == 3
    names.nth(1).fill("title")
    names.nth(2).fill("body")

    handles.nth(2).focus()
    page.keyboard.press("ArrowUp")
    assert column_names() == ["id", "body", "title"]
    page.keyboard.press("ArrowUp")
    assert column_names() == ["id", "body", "title"]

    handle = handles.nth(1).bounding_box()
    last_row = dialog.locator(".table-create-column-row").nth(2).bounding_box()
    page.mouse.move(
        handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    )
    page.mouse.down()
    page.mouse.move(last_row["x"] + 40, last_row["y"] + last_row["height"] - 2, steps=5)
    expect(dialog.locator(".drag-reorder-ghost")).to_be_visible()
    page.mouse.up()
    assert column_names() == ["id", "title", "body"]


@pytest.mark.playwright
@pytest.mark.parametrize(
    "before,after",
    [
        ("_facet=project_id&_facet=name&id=1", "_facet=project&_facet=name&id=1"),
        (
            "_facet=PROJECT_ID&project_id=1&_sort_desc=project_id",
            "_facet=project&project=1&_sort_desc=project",
        ),
        (
            '_facet={"column":"project_id"}&project_id__exact=1',
            '_facet={"column":"project"}&project__exact=1',
        ),
    ],
)
def test_alter_table_rename_faceted_foreign_key(
    page, datasette_server, tmp_path, before, after
):
    with closing(sqlite3.connect(tmp_path / "data.db")) as conn:
        conn.executescript("""
            alter table drop_demo add column project_id integer references projects(id);
            update drop_demo set project_id = 1;
        """)
    table_url = f"{datasette_server}data/drop_demo"
    assert page.goto(table_url + "?" + before).status == 200
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()
    dialog = page.locator("#table-alter-dialog")
    dialog.locator(".table-alter-column-name").last.fill("project")
    dialog.locator(".table-alter-drag-handle").last.press("ArrowUp")
    save = dialog.locator(".table-alter-save")
    save.click()
    dialog.locator(".table-alter-review").wait_for()
    with page.expect_navigation() as navigation:
        save.click()
    assert navigation.value.status == 200
    assert unquote(page.url) == table_url + "?" + after
    with closing(sqlite3.connect(tmp_path / "data.db")) as conn:
        assert [r[1] for r in conn.execute("pragma table_info(drop_demo)")] == [
            "id",
            "project",
            "name",
        ]
        fk = conn.execute("pragma foreign_key_list(drop_demo)").fetchone()
        assert fk[2:5] == ("projects", "project", "id")


@pytest.mark.playwright
def test_alter_table_drop_faceted_column(page, datasette_server):
    url = f"{datasette_server}data/projects"
    page.goto(url + "?_facet=score&score__gte=0&_facet=title&_facet_size=5")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()
    dialog = page.locator("#table-alter-dialog")
    dialog.locator(".table-alter-remove-column").last.click()
    save = dialog.locator(".table-alter-save")
    save.click()
    dialog.locator(".table-alter-review").wait_for()
    with page.expect_navigation() as navigation:
        save.click()
    assert navigation.value.status == 200
    assert page.url == url + "?_facet=title&_facet_size=5"


@pytest.mark.playwright
def test_alter_table_review_rename_primary_key_column(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    save = dialog.locator(".table-alter-save")
    assert save.is_disabled()
    dialog.locator(".table-alter-column-name").first.fill("id3")
    assert save.is_enabled()
    save.click()

    review = dialog.locator(".table-alter-review")
    review.wait_for()
    review_text = review.inner_text()
    assert "Rename column id to id3." in review_text
    assert "Set primary key to" not in review_text
    assert dialog.locator(".table-alter-review-name").all_inner_texts() == [
        "id",
        "id3",
    ]


@pytest.mark.playwright
def test_alter_table_review_rename_table(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    save = dialog.locator(".table-alter-save")
    rename_details = dialog.locator(".table-alter-table-options")
    assert rename_details.locator("summary").inner_text() == "Rename table"
    assert not dialog.locator(".table-alter-table-name").is_visible()
    assert save.is_disabled()

    rename_details.locator("summary").click()
    table_name = dialog.locator(".table-alter-table-name")
    assert table_name.input_value() == "projects"
    assert table_name.get_attribute("placeholder") == "table name"
    table_name.fill("projects_archive")
    assert save.is_enabled()
    save.click()

    review = dialog.locator(".table-alter-review")
    review.wait_for()
    assert "Rename table to projects_archive." in review.inner_text()
    assert dialog.locator(".table-alter-review-name").all_inner_texts() == [
        "projects_archive",
    ]


@pytest.mark.playwright
def test_alter_table_review_not_null_wording(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    dialog.locator(".table-alter-more-options").first.click()
    dialog.locator(".table-alter-not-null-input").first.check()
    dialog.locator(".table-alter-save").click()

    review = dialog.locator(".table-alter-review")
    review.wait_for()
    assert "Change column id: not null (require values)." in review.inner_text()


@pytest.mark.playwright
def test_alter_table_review_warns_when_dropping_column(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    remove_buttons = dialog.locator(".table-alter-remove-column")
    remove_buttons.nth(remove_buttons.count() - 1).click()
    dialog.locator(".table-alter-save").click()

    review = dialog.locator(".table-alter-review")
    review.wait_for()
    assert not dialog.locator(".table-alter-column-list").is_visible()
    review_text = review.inner_text()
    assert "Warning: data in dropped columns will be permanently lost." in review_text
    assert "Drop column score." in review_text
    assert "Set column order to" not in review_text
    assert dialog.locator(".table-alter-review-damaging").inner_text() == (
        "Drop column score."
    )

    dialog.locator(".table-alter-back").click()
    assert dialog.locator(".table-alter-column-list").is_visible()
    assert dialog.locator(".table-alter-save").inner_text() == "Review changes"


@pytest.mark.playwright
def test_alter_table_cancel_skips_discard_prompt(page, datasette_server):
    def open_alter_dialog():
        page.locator("details.actions-menu-links").evaluate("node => node.open = true")
        page.locator('button[data-table-action="alter-table"]').click()
        dialog = page.locator("#table-alter-dialog")
        dialog.wait_for()
        return dialog

    page.goto(f"{datasette_server}data/projects")
    page.evaluate("""
        () => {
            window.__discardConfirmMessages = [];
            DatasetteModal.confirm = (options) => {
                window.__discardConfirmMessages.push(options.message);
                return Promise.resolve(false);
            };
        }
        """)

    dialog = open_alter_dialog()
    dialog.locator(".table-alter-add-column").click()
    dialog.locator(".table-alter-column-name").last.fill("cancel_me")
    dialog.locator(".table-alter-cancel").click()
    assert dialog.evaluate("node => node.open") is False
    assert page.evaluate("() => window.__discardConfirmMessages") == []

    dialog = open_alter_dialog()
    dialog.locator(".table-alter-add-column").click()
    dialog.locator(".table-alter-column-name").last.fill("escape_me")
    page.keyboard.press("Escape")
    page.wait_for_function("window.__discardConfirmMessages.length === 1")
    assert page.evaluate("() => window.__discardConfirmMessages") == [
        "Discard table changes?"
    ]
    assert dialog.evaluate("node => node.open") is True

    page.evaluate("() => window.__discardConfirmMessages = []")
    page.mouse.click(2, 2)
    assert page.evaluate("() => window.__discardConfirmMessages") == [
        "Discard table changes?"
    ]
    assert dialog.evaluate("node => node.open") is True


@pytest.mark.playwright
def test_alter_table_drop_table_confirms_in_dialog(page, datasette_server):
    # Embedded browsers can silently dismiss window.confirm(), so dropping a
    # table must be confirmed in the dialog without any native prompt
    native_prompts = []

    def dismiss(prompt):
        native_prompts.append(prompt.message)
        prompt.dismiss()

    page.on("dialog", dismiss)
    page.goto(f"{datasette_server}data/drop_demo")
    page.locator("details.actions-menu-links").evaluate("node => node.open = true")
    page.locator('button[data-table-action="alter-table"]').click()
    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    drop_button = dialog.locator(".table-alter-drop")
    confirm_button = dialog.locator(".table-alter-drop-confirm")
    assert drop_button.is_visible()
    assert confirm_button.is_hidden()

    drop_button.click()
    assert dialog.locator(".table-alter-review-title").inner_text() == "Drop table"
    assert dialog.locator(".table-alter-review-warning").inner_text() == (
        'Permanently delete the table "drop_demo"? '
        "This will delete all of its data and cannot be undone."
    )
    assert confirm_button.is_visible()
    assert confirm_button.inner_text() == "Drop table"
    assert drop_button.is_hidden()
    assert dialog.locator(".table-alter-save").is_hidden()
    assert dialog.locator(".table-alter-fields").is_hidden()
    # Nothing is dropped until the confirmation button is clicked
    assert httpx2.get(f"{datasette_server}data/drop_demo.json").status_code == 200

    dialog.locator(".table-alter-back").click()
    assert dialog.locator(".table-alter-fields").is_visible()
    assert dialog.locator(".table-alter-save").is_visible()
    assert drop_button.is_visible()
    assert confirm_button.is_hidden()
    assert httpx2.get(f"{datasette_server}data/drop_demo.json").status_code == 200

    drop_button.click()
    confirm_button.click()
    page.wait_for_url(f"{datasette_server}data")
    assert httpx2.get(f"{datasette_server}data/drop_demo.json").status_code == 404
    assert native_prompts == []


@pytest.mark.playwright
def test_alter_table_options_summary(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.evaluate("""() => document.querySelector(
            'button[data-table-action="alter-table"]').click()""")
    dialog = page.locator("#table-alter-dialog")
    rows = dialog.locator(".table-alter-column-row")
    assert rows.first.locator(".table-alter-options-summary").inner_text() == (
        "Primary key"
    )
    # A new column has no options set, so it has no summary until it does
    dialog.locator(".table-alter-add-column").click()
    row = rows.last
    summary = row.locator(".table-alter-options-summary")
    assert not summary.is_visible()
    row.locator(".table-alter-not-null-input").check()
    # The summary is only shown while the options are not
    assert not summary.is_visible()
    options = row.locator(".table-alter-more-options")
    options.click()
    assert summary.is_visible()
    assert summary.inner_text() == "Not null"
    options.click()
    row.locator(".table-alter-default").fill("5")
    assert summary.text_content() == "Not null, default 5"
    # Choosing an expression clears the default value
    expression = row.locator(".table-alter-default-expr")
    expression.select_option(index=1)
    label = expression.locator("option:checked").inner_text()
    assert summary.text_content() == f"Not null, default {label}"


@pytest.mark.playwright
@pytest.mark.parametrize("width", (320, 375, 768, 1280))
def test_alter_table_dialog_fits_width(page, datasette_server, width):
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"{datasette_server}data/projects")
    page.evaluate("""() => document.querySelector(
            'button[data-table-action="alter-table"]').click()""")
    dialog = page.locator("#table-alter-dialog")
    dialog.locator(".table-alter-column-row").first.wait_for()
    assert dialog.locator(".table-alter-fields").evaluate(
        "node => node.scrollWidth <= node.clientWidth"
    )
    assert dialog.locator(".modal-footer").evaluate(
        "node => node.scrollWidth <= node.clientWidth"
    )
    # The Options button, focus ring included, is as tall as the type select
    row = dialog.locator(".table-alter-column-row").first
    options = row.locator(".table-alter-more-options")
    options.focus()
    page.keyboard.press("Enter")
    # Measured together, as the dialog may still be moving as it opens
    differences = row.evaluate("""row => {
            const box = selector => row.querySelector(selector).getBoundingClientRect();
            const options = box(".table-alter-more-options");
            const select = box(".table-alter-column-type");
            return [options.top - select.top, options.bottom - select.bottom];
        }""")
    assert differences == pytest.approx([0, 0], abs=0.5)
    assert options.evaluate("""node => {
            const style = getComputedStyle(node);
            return style.outlineStyle === "none" ||
                parseFloat(style.outlineOffset) <= -parseFloat(style.outlineWidth);
        }""")
