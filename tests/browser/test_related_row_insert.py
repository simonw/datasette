import json
import re

import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import expect, start_datasette_server


def configure_related_rows(db_path, config_path):
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table related_notes (
            id integer primary key,
            project_id integer references projects(id) default 7,
            other_project_id integer references projects(id),
            prior_id integer references related_notes(id),
            title text not null
        );
        create table related_large_keys (
            id integer primary key,
            large_project_id references projects(id)
        );
        create table variant_parents (id integer primary key, name text, code unique);
        create table variant_notes (
            id integer primary key,
            parent_code references variant_parents(code),
            metadata blob default X'12'
        );
        insert into variant_parents values
            (1, 'Integer', 1), (2, 'Text', '1'), (3, 'Real', 1.5),
            (4, 'Blob', X'0A'), (5, 'Null', null), (6, 'Integral real', 2.0);
        create table variant_pk_parents (code primary key, name text);
        create table variant_pk_notes (
            id integer primary key,
            parent_code references variant_pk_parents(code)
        );
        insert into variant_pk_parents values
            (1, 'Integer key'), ('1', 'Text key'), (2.0, 'Real key');
        create table case_parents (
            "Ä" integer primary key, "ä" integer unique, "CoDe" text unique
        );
        create table case_notes (
            id integer primary key,
            upper_key integer references case_parents("Ä"),
            lower_key integer references case_parents("ä"),
            ascii_key text references case_parents(cOdE)
        );
        insert into case_parents values (1, 10, 'alpha'), (10, 1, 'beta');
        create table related_read_only (
            project_id integer references projects(id)
        );
        create table note_tags (id integer primary key, label text);
        create table related_note_tags (
            note_id integer references related_notes(id),
            tag_id integer references note_tags(id),
            primary key (note_id, tag_id)
        );
        insert into note_tags values (1, 'Important');
        """)
    finally:
        conn.close()

    config = json.loads(config_path.read_text())
    config["databases"]["data"]["tables"].update(
        {
            "related_read_only": {"permissions": {"insert-row": False}},
            "note_tags": {"label_column": "label"},
        }
    )
    config_path.write_text(json.dumps(config))


@pytest.fixture
def related_row_server(tmp_path):
    yield from start_datasette_server(tmp_path, configure_data=configure_related_rows)


@pytest.mark.playwright
@pytest.mark.parametrize("width", (390, 1280))
def test_insert_related_row(page, related_row_server, width):
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{related_row_server}data/projects/1")
    reference = page.locator(
        '[data-referenced-by="related_notes"][data-referenced-by-column="project_id"]'
    )
    button = reference.get_by_role("button", name="Insert related_notes row")
    assert page.get_by_role("button", name="Insert related_read_only row").count() == 0
    page.evaluate("window.samePage = true")
    button.click(timeout=3000)
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('[name="project_id"]').wait_for()
    assert (
        dialog.locator(".modal-title").inner_text() == "Insert row into related_notes"
    )
    assert dialog.locator(".row-edit-summary").inner_text() == (
        "Linked to projects row 1 (Build Datasette) through project_id"
    )
    for element in (button, dialog):
        rect = element.bounding_box()
        assert rect["x"] >= 0 and rect["x"] + rect["width"] <= width
    assert dialog.locator('[name="project_id"]').input_value() == "1"
    assert dialog.locator('[name="other_project_id"]').input_value() == ""
    assert dialog.locator(".row-edit-fk-initial-label").inner_text().strip(" ·") == (
        "Build Datasette"
    )
    assert not dialog.locator('[name="project_id"]').is_disabled()
    assert dialog.locator(".row-edit-bulk-insert").is_hidden()
    assert dialog.get_by_role("button", name="Insert and add another").count() == 0
    dialog.get_by_label("title", exact=True).fill("A related note")
    tag = dialog.get_by_label("Search note_tags to link")
    tag.fill("Important")
    page.get_by_role("option", name=re.compile("Important")).click()
    dialog.get_by_role("button", name="Insert row").click()

    reference.get_by_role("link", name="1 total").wait_for()
    assert button.evaluate("(button) => button === document.activeElement")
    assert page.url == f"{related_row_server}data/projects/1"
    assert page.evaluate("window.samePage") is True
    assert reference.locator(".m2m-item").inner_text() == "A related note"
    assert (
        page.locator(".row-mutation-status a")
        .get_attribute("href")
        .endswith("/data/related_notes/1")
    )
    assert page.request.get(f"{related_row_server}data/related_note_tags/1,1.json").ok


@pytest.mark.playwright
def test_insert_related_row_with_fk_changed(page, related_row_server):
    page.goto(f"{related_row_server}data/projects/1")
    reference = page.locator('[data-referenced-by-column="other_project_id"]')
    reference.get_by_role("button", name="Insert related_notes row").click(timeout=3000)
    dialog = page.locator("#row-edit-dialog")
    field = dialog.get_by_label("other_project_id", exact=True)
    field.wait_for()
    assert field.input_value() == "1"
    assert dialog.locator('[name="project_id"]').is_disabled()
    field.fill("42")
    assert dialog.locator(".row-edit-fk-initial-label").count() == 0
    dialog.get_by_label("title", exact=True).fill("Different project")
    with page.expect_response(
        lambda response: response.url.endswith("/data/projects/1")
    ):
        dialog.get_by_role("button", name="Insert row").click()
    dialog.wait_for(state="hidden")
    assert reference.get_by_role("link", name="0 total").is_visible()
    saved = page.request.get(f"{related_row_server}data/related_notes/1.json").json()
    assert saved["row"]["other_project_id"] == 42
    assert saved["row"]["project_id"] == 7


@pytest.mark.playwright
def test_cancel_related_insert_while_loading_then_open_another(
    page, related_row_server
):
    pending = []
    page.route("**/related_notes/-/insert.json", lambda route: pending.append(route))

    page.goto(f"{related_row_server}data/projects/1")
    dialog = page.locator("#row-edit-dialog")
    first = page.locator('[data-referenced-by-column="project_id"] button')
    second = page.locator('[data-referenced-by-column="large_project_id"] button')
    with page.expect_request("**/related_notes/-/insert.json"):
        first.click()
    expect(dialog.get_by_text("Loading insert form...")).to_be_visible()
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()
    expect(first).to_be_focused()

    second.click()
    field = dialog.get_by_label("large_project_id", exact=True)
    expect(field).to_have_value("1", timeout=3000)
    with page.expect_request_finished(
        lambda request: request.url.endswith("/related_notes/-/insert.json")
    ):
        pending[0].continue_()
    expect(dialog.get_by_text("Insert row into related_large_keys")).to_be_visible()
    expect(field).to_have_value("1")


@pytest.mark.playwright
@pytest.mark.parametrize("next_column", ("project_id", "large_project_id"))
@pytest.mark.parametrize("old_response_first", (True, False))
def test_reopen_related_insert_before_close_event(
    page, related_row_server, next_column, old_response_first
):
    page.goto(f"{related_row_server}data/projects/1")
    original = page.locator('[data-referenced-by-column="project_id"] button')
    next_selector = f'[data-referenced-by-column="{next_column}"] button'
    dialog = page.locator("#row-edit-dialog")
    pending = []

    original.focus()
    page.wait_for_function("""() => {
        const open = window.datasetteEditTools?.openRelatedRowInsertDialog;
        return typeof open === "function" && !open.loadsFirst;
    }""")
    page.evaluate("""() => {
        const tools = window.datasetteEditTools;
        const open = tools.openRelatedRowInsertDialog;
        let started = 0;
        window.finishedOpens = [];
        tools.openRelatedRowInsertDialog = async (...args) => {
            const index = started++;
            try {
                return await open(...args);
            } finally {
                window.finishedOpens[index] = true;
            }
        };
    }""")

    page.route("**/-/insert.json", lambda route: pending.append(route))
    with page.expect_request("**/related_notes/-/insert.json"):
        original.press("Enter")
    loading = dialog.get_by_text("Loading insert form...")
    expect(loading).to_be_visible()

    # Native close restores focus immediately and dispatches "close" later.
    # Reopen from that focus event and hold both responses until after "close".
    original.evaluate(
        """(button, nextSelector) => {
            const dialog = document.getElementById("row-edit-dialog");
            dialog.addEventListener("close", () => { window.firstClose = true; },
                                    {once: true});
            button.addEventListener("focus", () => {
                document.querySelector(nextSelector).click();
            }, {once: true});
        }""",
        next_selector,
    )
    table = "related_notes" if next_column == "project_id" else "related_large_keys"
    with page.expect_request(f"**/{table}/-/insert.json"):
        page.keyboard.press("Escape")
    page.wait_for_function("window.firstClose")
    expect(dialog).to_be_visible()

    def finish_open(index):
        pending[index].continue_()
        page.wait_for_function("(index) => window.finishedOpens[index]", arg=index)

    if old_response_first:
        finish_open(0)
        assert dialog.locator(".row-edit-fields input").count() == 0

    finish_open(1)
    field = dialog.get_by_label(next_column, exact=True)
    expect(field).to_have_value("1")
    expect(dialog.locator(":focus")).to_be_visible()

    if not old_response_first:
        field.fill("42")
        finish_open(0)
        expect(field).to_have_value("42")
        expect(field).to_be_focused()

    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()
    expect(page.locator(next_selector)).to_be_focused()


@pytest.mark.playwright
def test_insert_related_row_form_load_error(page, related_row_server):
    page.route(
        "**/related_notes/-/insert.json",
        lambda route: route.fulfill(status=403, json={"error": "Permission denied"}),
    )
    page.goto(f"{related_row_server}data/projects/1")
    button = page.locator('[data-referenced-by-column="project_id"]').get_by_role(
        "button", name="Insert related_notes row"
    )
    button.click(timeout=3000)
    dialog = page.locator("#row-edit-dialog")
    error = dialog.get_by_role("alert")
    error.wait_for()
    assert error.inner_text() == "Could not load the insert form. Permission denied"
    assert dialog.get_by_role("button", name="Insert row").is_disabled()
    dialog.get_by_role("button", name="Cancel").click()
    assert button.evaluate("(button) => button === document.activeElement")
    page.unroute("**/related_notes/-/insert.json")
    button.click()
    dialog.locator('[name="project_id"]').wait_for()


@pytest.mark.playwright
@pytest.mark.parametrize(
    "parent_id, storage_type",
    ((1, "integer"), (2, "text"), (3, "real"), (4, "blob"), (6, "real")),
)
def test_insert_related_row_preserves_fk_storage_type(
    page, related_row_server, parent_id, storage_type
):
    page.goto(f"{related_row_server}data/variant_parents/{parent_id}")
    reference = page.locator('[data-referenced-by-column="parent_code"]')
    reference.get_by_role("button", name="Insert variant_notes row").click()
    dialog = page.locator("#row-edit-dialog")
    dialog.get_by_role("button", name="Insert row").click()
    dialog.wait_for(state="hidden")

    response = page.request.get(
        f"{related_row_server}data/-/query.json",
        params={
            "sql": "select p.id, typeof(n.parent_code) from variant_parents p "
            "join variant_notes n on p.code = +n.parent_code",
            "_shape": "arrays",
        },
    )
    assert response.ok, response.text()
    assert response.json()["rows"] == [[parent_id, storage_type]]


@pytest.mark.playwright
@pytest.mark.parametrize(
    "field, expected", (("upper_key", 1), ("lower_key", 10), ("ascii_key", "alpha"))
)
def test_related_insert_uses_sqlite_identifier_case(
    page, related_row_server, field, expected
):
    page.goto(f"{related_row_server}data/case_parents/1")
    reference = page.locator(f'[data-referenced-by-column="{field}"]')
    reference.get_by_role("button", name="Insert case_notes row").click()
    dialog = page.locator("#row-edit-dialog")
    dialog.get_by_role("button", name="Insert row").click()
    expect(dialog).to_be_hidden()
    expect(reference.get_by_text("1 total")).to_be_visible()

    saved = page.request.get(f"{related_row_server}data/case_notes/1.json")
    assert saved.ok, saved.text()
    assert saved.json()["row"][field] == expected


@pytest.mark.playwright
def test_insert_dialog_prefilled_null_overrides_blob_default(page, related_row_server):
    page.goto(f"{related_row_server}data/projects")
    page.evaluate("""
        () => window.datasetteEditTools.openRowInsertDialog(
            document.querySelector('button[data-table-action="insert-row"]'),
            window.__DATASETTE__,
            {formUrl: "/data/variant_notes/-/insert.json", initialValues: {metadata: null}}
        )
    """)
    dialog = page.locator("#row-edit-dialog")
    with page.expect_request("**/data/variant_notes/-/insert") as request:
        dialog.get_by_role("button", name="Insert row").click()
    page.wait_for_url("**/data/variant_notes/1")
    assert request.value.post_data_json["row"]["metadata"] is None
    saved = page.request.get(f"{related_row_server}data/variant_notes/1.json").json()
    assert saved["row"]["metadata"] is None


@pytest.mark.playwright
def test_insert_related_row_preserves_large_integer_fk(page, related_row_server):
    parent_id = 9007199254740993
    assert page.request.post(
        f"{related_row_server}data/projects/-/insert",
        data={"row": {"id": parent_id, "title": "A large ID"}},
    ).ok
    page.goto(f"{related_row_server}data/projects/{parent_id}")
    reference = page.locator('[data-referenced-by-column="large_project_id"]')
    reference.get_by_role("button", name="Insert related_large_keys row").click()
    dialog = page.locator("#row-edit-dialog")
    field = dialog.get_by_label("large_project_id", exact=True)
    field.wait_for()
    assert field.input_value() == str(parent_id)
    with page.expect_request("**/data/related_large_keys/-/insert") as request:
        dialog.get_by_role("button", name="Insert row").click()

    reference.get_by_role("link", name="1 total").wait_for()
    assert request.value.post_data_json["row"]["large_project_id"] == parent_id
    saved = page.request.get(
        f"{related_row_server}data/related_large_keys/1.json"
    ).json()
    assert saved["row"]["large_project_id"] == parent_id


@pytest.mark.playwright
def test_insert_related_row_preserves_edited_large_integer_fk(page, related_row_server):
    parent_id = 9007199254740993
    assert page.request.post(
        f"{related_row_server}data/projects/-/insert",
        data={
            "rows": [
                {"id": parent_id - 1, "title": "Adjacent ID"},
                {"id": parent_id, "title": "The requested ID"},
            ]
        },
    ).ok
    page.goto(f"{related_row_server}data/projects/1")
    reference = page.locator('[data-referenced-by-column="project_id"]')
    reference.get_by_role("button", name="Insert related_notes row").click()
    dialog = page.locator("#row-edit-dialog")
    field = dialog.locator('[name="project_id"]')
    assert field.input_value() == "1"
    field.fill(str(parent_id))
    dialog.get_by_label("title", exact=True).fill("A note for a different project")
    with page.expect_request("**/data/related_notes/-/insert") as request:
        dialog.get_by_role("button", name="Insert row").click()
    dialog.wait_for(state="hidden")

    assert request.value.post_data_json["row"]["project_id"] == parent_id
    assert reference.get_by_role("link", name="0 total").is_visible()
    saved = page.request.get(f"{related_row_server}data/related_notes/1.json").json()
    assert saved["row"]["project_id"] == parent_id


@pytest.mark.playwright
@pytest.mark.parametrize("choose", ("click", "keyboard"))
def test_insert_related_row_autocomplete_preserves_large_integer_fk(
    page, related_row_server, choose
):
    parent_id = 9007199254740993
    assert page.request.post(
        f"{related_row_server}data/projects/-/insert",
        data={
            "rows": [
                {"id": parent_id - 1, "title": "Adjacent ID"},
                {"id": parent_id, "title": "Select this parent"},
            ]
        },
    ).ok
    page.goto(f"{related_row_server}data/projects/1")
    reference = page.locator('[data-referenced-by-column="project_id"]')
    reference.get_by_role("button", name="Insert related_notes row").click()
    dialog = page.locator("#row-edit-dialog")
    field = dialog.locator('[name="project_id"]')
    assert field.input_value() == "1"
    field.fill("Select this parent")
    option = dialog.get_by_role("option", name=re.compile("Select this parent"))
    option.wait_for()
    if choose == "click":
        option.click()
    else:
        expect(option).to_have_attribute("aria-selected", "true")
        field.press("Enter")
    selected = field.input_value()
    dialog.get_by_label("title", exact=True).fill("The selected parent's note")
    with page.expect_request("**/data/related_notes/-/insert") as request:
        dialog.get_by_role("button", name="Insert row").click()
    dialog.wait_for(state="hidden")

    assert request.value.post_data_json["row"]["project_id"] == parent_id
    assert selected == str(parent_id)
    saved = page.request.get(f"{related_row_server}data/related_notes/1.json").json()
    assert saved["row"]["project_id"] == parent_id


@pytest.mark.playwright
@pytest.mark.parametrize(
    "source_path, label, storage_type",
    (
        ("i:1", "Text key", "text"),
        ("1", "Integer key", "integer"),
        ("1", "Real key", "real"),
    ),
)
def test_insert_related_row_autocomplete_preserves_selected_storage_type(
    page, related_row_server, source_path, label, storage_type
):
    page.goto(f"{related_row_server}data/variant_pk_parents/{source_path}")
    reference = page.locator('[data-referenced-by-column="parent_code"]')
    reference.get_by_role("button", name="Insert variant_pk_notes row").click()
    dialog = page.locator("#row-edit-dialog")
    field = dialog.locator('[name="parent_code"]')
    assert field.input_value() == "1"
    field.fill(label)
    dialog.get_by_role("option", name=re.compile(label)).click()
    with page.expect_request("**/data/variant_pk_notes/-/insert") as request:
        dialog.get_by_role("button", name="Insert row").click()
    dialog.wait_for(state="hidden")

    selected_key = request.value.post_data_json["row"]["parent_code"]
    assert (
        type(selected_key) is {"integer": int, "text": str, "real": float}[storage_type]
    )
    response = page.request.get(
        f"{related_row_server}data/-/query.json",
        params={
            "sql": "select p.name, typeof(n.parent_code) from variant_pk_parents p "
            "join variant_pk_notes n on p.code = +n.parent_code",
            "_shape": "arrays",
        },
    )
    assert response.ok, response.text()
    assert response.json()["rows"] == [[label, storage_type]]


@pytest.mark.playwright
def test_insert_dialog_saved_callback_can_open_another_dialog(page, related_row_server):
    page.goto(f"{related_row_server}data/projects")
    page.evaluate("""
        () => {
            const button = document.querySelector('button[data-table-action="insert-row"]');
            const open = (options) => window.datasetteEditTools.openRowInsertDialog(
                button, window.__DATASETTE__, options
            );
            return open({
                formUrl: "/data/bulk_defaults/-/insert.json",
                onSaved: result => {
                    window.insertResult = result;
                    return open({initialValues: {title: "Second form"}});
                }
            });
        }
    """)
    dialog = page.locator("#row-edit-dialog")
    dialog.get_by_label("title", exact=True).fill("First form")
    dialog.get_by_role("button", name="Insert row").click()
    dialog.get_by_text("Insert row into projects", exact=True).wait_for()
    assert dialog.locator('[name="title"]').input_value() == "Second form"
    assert dialog.get_by_role("button", name="Insert row").is_enabled()
    assert page.evaluate("window.insertResult.rows[0].title") == "First form"
    assert page.url == f"{related_row_server}data/projects"


@pytest.mark.playwright
def test_insert_dialog_rapid_reopen_keeps_saved_callback_with_original_form(
    page, related_row_server
):
    page.goto(f"{related_row_server}data/projects")
    page.evaluate("""async () => {
        const button = document.querySelector('button[data-table-action="insert-row"]');
        const open = options => window.datasetteEditTools.openRowInsertDialog(
            button, window.__DATASETTE__, options
        );
        window.savedForms = [];
        button.focus();
        await open({
            formUrl: "/data/bulk_defaults/-/insert.json",
            onSaved: result => window.savedForms.push(["first", result.rows[0].title])
        });
        const dialog = document.getElementById("row-edit-dialog");
        dialog.addEventListener("close", () => { window.firstClose = true; }, {once: true});
        button.addEventListener("focus", () => {
            open({
                initialValues: {title: "Unsaved second form"},
                onSaved: result => window.savedForms.push(["second", result.rows[0].title])
            });
        }, {once: true});
    }""")
    dialog = page.locator("#row-edit-dialog")
    title = dialog.get_by_label("title", exact=True)
    title.fill("Saved first form")
    dialog.get_by_role("button", name="Insert row").click()

    page.wait_for_function("window.firstClose && window.savedForms.length")
    assert page.evaluate("window.savedForms") == [["first", "Saved first form"]]
    expect(title).to_have_value("Unsaved second form")
    page.evaluate("""() => {
        document.getElementById("row-edit-dialog").addEventListener(
            "close", () => { window.secondClose = true; }, {once: true}
        );
    }""")
    dialog.get_by_role("button", name="Cancel").click()
    page.wait_for_function("window.secondClose")
    expect(dialog).to_be_hidden()
    assert page.evaluate("window.savedForms") == [["first", "Saved first form"]]


@pytest.mark.playwright
def test_insert_dialog_saved_callback_for_bulk_rows(page, related_row_server):
    page.goto(f"{related_row_server}data/projects")
    page.evaluate("""
        () => window.datasetteEditTools.openRowInsertDialog(
            document.querySelector('button[data-table-action="insert-row"]'),
            window.__DATASETTE__,
            {
                formUrl: "/data/bulk_defaults/-/insert.json",
                onSaved: result => { window.bulkInsertResult = result; }
            }
        )
    """)
    dialog = page.locator("#row-edit-dialog")
    dialog.get_by_role("link", name="Insert multiple rows").click()
    dialog.locator(".row-edit-bulk-textarea").fill(
        '[{"title":"Bulk callback A"},{"title":"Bulk callback B"}]'
    )
    dialog.get_by_role("button", name="Preview rows").click()
    dialog.get_by_role("button", name="Insert these rows").click()
    dialog.get_by_role("button", name="Close", exact=True).click()
    dialog.wait_for(state="hidden")
    page.wait_for_function("window.bulkInsertResult !== undefined")
    assert page.url == f"{related_row_server}data/projects"
    result = page.evaluate("window.bulkInsertResult")
    assert result["status"] == "complete"
    assert result["rowsSent"] == 2


@pytest.mark.playwright
def test_insert_related_row_without_javascript(browser, related_row_server):
    context = browser.new_context(java_script_enabled=False)
    try:
        page = context.new_page()
        page.goto(f"{related_row_server}data/projects/1")
        assert page.get_by_role("button", name="Insert related_notes row").count() == 0
    finally:
        context.close()
