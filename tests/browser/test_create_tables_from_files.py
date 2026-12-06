"""Creating several tables at once from files that were dropped, pasted or
opened together, see loadTableCreateDataFiles() in edit-tools-table.js"""

import json

import pytest

from .helpers import data_query, expect, start_datasette_server
from .test_page_file_drop import drag_and_drop, paste

TREES = ["species,height\nOak,20\nElm,25\nAsh,18", "Trees.csv", "text/csv"]
BIRDS = [
    json.dumps([{"code": "rob", "name": "Robin"}, {"code": "wre", "name": "Wren"}]),
    "birds.json",
    "application/json",
]
ROCKS = ["rock\tkind\nGranite\tigneous", "Rocks.tsv", "text/tab-separated-values"]
SPREADSHEET = ["PK", "sheet.xlsx", "application/vnd.ms-excel"]
EMPTY = ["", "empty.csv", "text/csv"]


@pytest.fixture
def datasette_server(tmp_path):
    yield from start_datasette_server(tmp_path, {"drop-table": True})


def as_upload(file):
    contents, name, mime_type = file
    return {"name": name, "mimeType": mime_type, "buffer": contents.encode("utf-8")}


def step(dialog):
    return dialog.locator(".table-create-batch-file").inner_text()


@pytest.mark.playwright
def test_drop_files_creates_a_table_from_each(page, datasette_server):
    page.goto(f"{datasette_server}data")
    drag_and_drop(page, [TREES, SPREADSHEET, BIRDS, EMPTY, ROCKS])
    dialog = page.locator("#table-create-dialog")
    name = dialog.locator(".table-create-table-name")
    save = dialog.locator(".table-create-save")
    cancel = dialog.locator(".table-create-cancel")
    pk = dialog.locator(".table-create-data-primary-key")

    # The first file, and the files that cannot be used
    expect(dialog.locator(".table-create-batch-count")).to_have_text("1/3 files")
    assert step(dialog) == "1/3 files\nTrees.csv (35 bytes)\nSkip this file"
    assert dialog.locator(".table-create-batch-left-out").inner_text() == (
        "2 files were left out:\n\n"
        "sheet.xlsx: not a CSV, TSV or JSON file\n"
        "empty.csv: That file is empty."
    )
    expect(name).to_have_value("trees")
    expect(dialog.locator(".table-create-data-preview-summary")).to_have_text(
        "Previewing 3 rows."
    )
    expect(save).to_have_text("Next file")
    expect(cancel).to_have_text("Cancel")
    expect(pk).to_be_focused()
    assert dialog.locator(".table-create-manual").is_hidden()
    assert dialog.locator(".table-create-data-editor").is_hidden()

    # Configure it
    name.fill("tall_trees")
    dialog.locator(".table-create-data-preview-column-name").nth(0).fill("tree")
    pk.select_option(label="tree")
    save.click()

    # The second
    expect(dialog.locator(".table-create-batch-count")).to_have_text("2/3 files")
    assert "birds.json" in step(dialog)
    expect(name).to_have_value("birds")
    expect(pk).to_have_value("code")
    expect(save).to_have_text("Next file")
    expect(cancel).to_have_text("Back")
    assert data_query(
        datasette_server,
        "select count(*) from sqlite_master where name = 'tall_trees'",
    ) == [[0]]

    # Back keeps what the first was set to, and what this one is set to
    pk.select_option(label="name")
    cancel.click()
    expect(dialog.locator(".table-create-batch-count")).to_have_text("1/3 files")
    expect(name).to_have_value("tall_trees")
    expect(pk).to_have_value("tree")
    expect(
        dialog.locator(".table-create-data-preview-column-name").nth(0)
    ).to_have_value("tree")
    save.click()
    expect(name).to_have_value("birds")
    expect(pk).to_have_value("name")
    save.click()

    # The last
    expect(dialog.locator(".table-create-batch-count")).to_have_text("3/3 files")
    expect(name).to_have_value("rocks")
    expect(save).to_have_text("Create 3 tables")
    save.click()

    # Every import, and nothing to go to on its own
    imports = dialog.locator(".table-create-batch-import")
    expect(imports).to_have_count(3)
    expect(save).to_have_text("Done")
    assert cancel.is_hidden()
    assert dialog.locator(".table-create-table-name-field").is_hidden()
    assert dialog.locator(".table-create-batch-step").is_hidden()
    assert (
        imports.evaluate_all("""nodes => nodes.map(node => [
            node.dataset.status,
            node.querySelector('.table-create-batch-import-title').innerText,
            node.querySelector('.import-progress-status').innerText,
            node.querySelector('progress').value === node.querySelector('progress').max,
            node.querySelector('.table-create-batch-import-title a').pathname,
        ])""")
        == [
            ["complete", "tall_trees from Trees.csv", "3 rows imported.", True]
            + ["/data/tall_trees"],
            ["complete", "birds from birds.json", "2 rows imported.", True]
            + ["/data/birds"],
            ["complete", "rocks from Rocks.tsv", "1 row imported.", True]
            + ["/data/rocks"],
        ]
    )
    assert dialog.locator(".table-create-data-import-summary p").count() == 0
    assert data_query(
        datasette_server, "select tree, height from tall_trees order by 1"
    ) == [
        ["Ash", 18],
        ["Elm", 25],
        ["Oak", 20],
    ]
    assert data_query(datasette_server, "select name, code from birds order by 1") == [
        ["Robin", "rob"],
        ["Wren", "wre"],
    ]
    assert data_query(datasette_server, "select rock, kind from rocks") == [
        ["Granite", "igneous"]
    ]

    # Done shows the new tables in the list
    with page.expect_navigation():
        save.click()
    expect(page.locator("#table-create-dialog[open]")).to_have_count(0)
    expect(page.locator('a[href$="/data/tall_trees"]').first).to_be_visible()


@pytest.mark.playwright
def test_skip_file_and_table_names_must_differ(page, datasette_server):
    page.goto(f"{datasette_server}data")
    # Two files of the same name start with different table names
    drag_and_drop(page, [TREES, ["species\nPine", "trees.csv", "text/csv"], BIRDS])
    dialog = page.locator("#table-create-dialog")
    name = dialog.locator(".table-create-table-name")
    save = dialog.locator(".table-create-save")
    count = dialog.locator(".table-create-batch-count")
    expect(count).to_have_text("1/3 files")
    assert dialog.locator(".table-create-batch-left-out").is_hidden()
    save.click()
    expect(count).to_have_text("2/3 files")
    expect(name).to_have_value("trees_2")

    name.fill("Trees")
    save.click()
    expect(dialog.locator(".table-create-error")).to_have_text(
        "Trees.csv is also set to create a table called Trees. "
        "Give one of them a different name."
    )
    expect(count).to_have_text("2/3 files")

    # Skipping it moves on to the next
    dialog.locator(".table-create-batch-skip").click()
    expect(count).to_have_text("2/2 files")
    assert dialog.locator(".table-create-error").is_hidden()
    expect(name).to_have_value("birds")
    expect(save).to_have_text("Create 2 tables")

    # Skipping the last file goes back to the one before it
    dialog.locator(".table-create-batch-skip").click()
    expect(count).to_have_text("1/1 file")
    expect(name).to_have_value("trees")
    expect(save).to_have_text("Create table")

    # And with nothing left, back to choosing data
    dialog.locator(".table-create-batch-skip").click()
    expect(dialog.locator(".table-create-data-textarea")).to_be_focused()
    expect(dialog.locator(".table-create-data-textarea")).to_have_value("")
    expect(name).to_have_value("")
    expect(save).to_have_text("Preview rows")
    assert dialog.locator(".table-create-batch-step").is_hidden()
    assert data_query(
        datasette_server,
        "select count(*) from sqlite_master where name in ('trees', 'birds')",
    ) == [[0]]


@pytest.mark.playwright
def test_cancel_asks_before_discarding_files(page, datasette_server):
    page.goto(f"{datasette_server}data")
    drag_and_drop(page, [TREES, BIRDS])
    dialog = page.locator("#table-create-dialog")
    expect(dialog.locator(".table-create-batch-count")).to_have_text("1/2 files")
    dialog.locator(".table-create-cancel").click()
    confirm = page.locator(".modal-confirm-dialog")
    expect(confirm).to_contain_text("Discard these new tables?")


@pytest.mark.playwright
@pytest.mark.parametrize("how", ("open", "drop", "paste"))
def test_several_files_into_dialog(page, datasette_server, how):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()
    dialog = page.locator("#table-create-dialog")
    dialog.locator(".table-create-from-data").click()
    file_input = dialog.locator(".table-create-data-file-input")
    assert file_input.evaluate("node => node.multiple")
    if how == "open":
        file_input.set_input_files([as_upload(TREES), as_upload(BIRDS)])
    elif how == "drop":
        page.evaluate(
            """(files) => {
                const dataTransfer = new DataTransfer();
                files.forEach(([contents, name, type]) => {
                    dataTransfer.items.add(new File([contents], name, { type }));
                });
                document.querySelector(".table-create-data-drop-zone").dispatchEvent(
                    new DragEvent("drop", {
                        bubbles: true, cancelable: true, dataTransfer
                    })
                );
            }""",
            [TREES, BIRDS],
        )
    else:
        assert paste(page, ".table-create-data-textarea", [TREES, BIRDS])
    expect(dialog.locator(".table-create-batch-count")).to_have_text("1/2 files")
    expect(dialog.locator(".table-create-table-name")).to_have_value("trees")
    dialog.locator(".table-create-save").click()
    expect(dialog.locator(".table-create-table-name")).to_have_value("birds")
    expect(dialog.locator(".table-create-save")).to_have_text("Create 2 tables")


@pytest.mark.playwright
def test_several_files_none_usable_in_dialog(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()
    dialog = page.locator("#table-create-dialog")
    dialog.locator(".table-create-from-data").click()
    dialog.locator(".table-create-data-file-input").set_input_files(
        [as_upload(EMPTY), as_upload(["a,b", "header.csv", "text/csv"])]
    )
    expect(dialog.locator(".table-create-error")).to_have_text(
        "None of those files can be used. empty.csv: That file is empty. "
        "header.csv: No data rows found to preview."
    )
    expect(dialog.locator(".table-create-save")).to_have_text("Preview rows")


@pytest.mark.playwright
def test_paste_files_on_database_page(page, datasette_server):
    page.goto(f"{datasette_server}data")
    assert paste(page, None, [TREES, BIRDS])
    dialog = page.locator("#table-create-dialog")
    expect(dialog.locator(".table-create-batch-count")).to_have_text("1/2 files")
    # Pictures are left alone
    page.goto(f"{datasette_server}data")
    png = ["PNG", "photo.png", "image/png"]
    assert not paste(page, None, [png, png])
    expect(page.locator("#table-create-dialog")).to_have_count(0)


@pytest.mark.playwright
def test_imports_that_did_not_go_cleanly(page, datasette_server):
    page.goto(f"{datasette_server}data")
    drag_and_drop(
        page,
        [
            TREES,
            # A duplicate primary key, which asks what to do
            ["code,name\nrob,Robin\nrob,Robin again", "birds.csv", "text/csv"],
            # Cannot be created: the name is a reserved word of the API
            ["a\n1", "rocks.csv", "text/csv"],
        ],
    )
    dialog = page.locator("#table-create-dialog")
    save = dialog.locator(".table-create-save")
    pk = dialog.locator(".table-create-data-primary-key")
    expect(dialog.locator(".table-create-batch-count")).to_have_text("1/3 files")
    save.click()
    expect(dialog.locator(".table-create-batch-count")).to_have_text("2/3 files")
    pk.select_option(label="code")
    save.click()
    expect(dialog.locator(".table-create-batch-count")).to_have_text("3/3 files")
    # A table that exists already, with other columns
    dialog.locator(".table-create-table-name").fill("projects")
    pk.select_option(label="a")

    # The create request for the last table fails
    page.route(
        "**/data/-/create",
        lambda route: (
            route.fulfill(
                status=400,
                content_type="application/json",
                body=json.dumps({"ok": False, "errors": ["No rocks allowed"]}),
            )
            if route.request.post_data_json["table"] == "projects"
            else route.continue_()
        ),
    )
    save.click()

    imports = dialog.locator(".table-create-batch-import")
    expect(imports).to_have_count(3)
    trees, birds, rocks = imports.nth(0), imports.nth(1), imports.nth(2)
    expect(trees.locator(".import-progress-status")).to_have_text("3 rows imported.")
    expect(rocks).to_have_attribute("data-status", "failed")
    expect(rocks.locator(".table-create-data-import-result")).to_have_text(
        "Could not create this table: No rocks allowed."
    )
    assert rocks.locator("a").count() == 0
    assert rocks.locator(".import-progress").is_hidden()

    # The others carry on while this one waits for an answer
    expect(birds.locator(".import-progress-message")).to_contain_text(
        "Row 2 was rejected"
    )
    expect(save).to_have_text("Importing...")
    expect(save).to_be_disabled()
    expect(dialog.locator(".table-create-cancel")).to_have_text("Stop imports")
    birds.locator('[data-import-choice="stop"]').click()
    expect(save).to_have_text("Done")
    expect(birds).to_have_attribute("data-status", "stopped")
    expect(birds.locator(".table-create-data-import-result")).to_have_text(
        "Import stopped. 1 row was imported into birds before it stopped."
    )
    assert birds.locator(".table-create-batch-import-title a").count() == 1

    # Its table can be dropped
    birds.locator(".table-create-data-drop-table").click()
    expect(birds.locator(".table-create-data-import-result")).to_have_text(
        "Dropped table birds."
    )
    expect(birds).to_have_attribute("data-status", "dropped")
    assert birds.locator("a").count() == 0
    assert data_query(
        datasette_server,
        "select name from sqlite_master where name in ('trees', 'birds') order by 1",
    ) == [["trees"]]


@pytest.mark.playwright
def test_primary_key_not_focused_on_touch_screen(browser, datasette_server):
    # A select that takes focus by itself looks as if it had been tapped
    context = browser.new_context(
        viewport={"width": 390, "height": 760}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    try:
        page.goto(f"{datasette_server}data")
        assert page.evaluate("matchMedia('(pointer: coarse)').matches")
        for files in ([TREES], [TREES, BIRDS]):
            drag_and_drop(page, files)
            dialog = page.locator("#table-create-dialog")
            save = dialog.locator(".table-create-save")
            expect(dialog.locator(".table-create-data-primary-key")).to_be_visible()
            expect(save).to_be_focused()
            if len(files) > 1:
                save.click()
                expect(dialog.locator(".table-create-batch-count")).to_have_text(
                    "2/2 files"
                )
                expect(save).to_be_focused()
            page.reload()
    finally:
        context.close()
