from contextlib import closing

import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import start_datasette_server


@pytest.fixture
def extract_label_server(tmp_path):
    yield from start_datasette_server(tmp_path, {"set-label-column": True})


@pytest.fixture(params=["create-table", "insert-row"])
def restricted_extract_server(tmp_path, request):
    yield from start_datasette_server(tmp_path, {request.param: False})


@pytest.mark.playwright
def test_extract_requires_database_permissions(page, restricted_extract_server):
    from playwright.sync_api import expect

    page.goto(f"{restricted_extract_server}data/projects")
    # The projects table itself still grants insert-row and alter-table.
    expect(page.locator('button[data-table-action="insert-row"]')).to_be_visible()
    menu = page.locator("details.actions-menu-links summary")
    menu.click()
    expect(page.locator('button[data-table-action="alter-table"]')).to_be_visible()
    expect(page.locator('button[data-table-action="extract-columns"]')).to_have_count(0)
    menu.click()

    page.locator('th[data-column="score"] .column-menu-trigger').click()
    expect(page.get_by_role("menuitem", name="Sort descending")).to_be_visible()
    expect(page.get_by_role("menuitem", name="Extract this column")).to_have_count(0)


@pytest.mark.playwright
def test_api_explorer_checks_extraction_destination(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(f"{datasette_server}-/api?database=data&table=projects")
    endpoints = page.locator("#endpoint-docs li[data-actions]")
    extract = endpoints.filter(has_text="Extract columns.").locator(".denied")
    insert = endpoints.filter(has_text="Insert.").locator(".denied")
    expect(extract).to_be_hidden()
    expect(insert).to_be_hidden()

    # On a change of identity, only deny inserts on the example destination.
    page.route(
        "**/-/api.json?*table=new_lookup&*",
        lambda route: route.fulfill(json={"allowed": {"insert-row": False}}),
    )
    page.get_by_role("radio", name="An API token").check()
    expect(extract).to_be_visible()
    expect(insert).to_be_hidden()


@pytest.mark.playwright
def test_extract_suggested_group(page, datasette_server, tmp_path):
    from playwright.sync_api import expect

    with closing(sqlite3.connect(tmp_path / "data.db")) as conn:
        conn.executescript("""
            alter table projects add column author_id integer;
            alter table projects add column author_name text;
            update projects set author_id=42, author_name='Kim';
            insert into projects (title, author_id, author_name)
            values ('Second', 42, 'Kim'), ('Third', 19, 'Lee');
        """)
    posts = []

    def collect(request):
        if request.method == "POST" and "/-/extract-columns" in request.url:
            posts.append(request.post_data_json)

    page.on("request", collect)
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="extract-columns"]').click()
    dialog = page.locator("#extract-columns-dialog")
    button = dialog.locator('.extract-group[data-pk="author_id"]')
    expect(button).to_contain_text("author_name")
    expect(dialog.locator(".extract-save")).to_be_disabled()
    assert not posts
    button.click()
    expect(dialog.locator(".extract-stat-value")).to_have_text(["3", "2"])
    expect(dialog.locator(".extract-primary-key")).to_have_value("author_id")
    expect(dialog.locator(".extract-primary-key")).not_to_be_focused()
    expect(dialog.locator(".extract-fk-column")).to_have_value("author_id")
    expect(dialog.locator(".extract-table-name")).to_have_value("author")
    assert len(posts) == 1 and not posts[0].get("confirm")
    assert posts[0]["columns"] == ["author_id", "author_name"]
    assert posts[0]["pk"] == "author_id"
    expect(dialog.locator('li[data-column="author_id"]')).to_be_in_viewport()
    expect(dialog.locator('li[data-column="author_name"]')).to_be_in_viewport()


@pytest.mark.playwright
def test_extract_columns_flow(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="extract-columns"]').click()

    dialog = page.locator("#extract-columns-dialog")
    dialog.wait_for()
    save = dialog.locator(".extract-save")
    expect(save).to_be_disabled()
    expect(dialog.locator(".extract-preview-empty-title")).to_have_text(
        "Pick the columns to extract"
    )
    # A primary key cannot be extracted
    expect(dialog.locator('li[data-column="id"] input[type=checkbox]')).to_be_disabled()

    dialog.locator('li[data-column="notes"] input[type=checkbox]').check()
    table_name = dialog.locator(".extract-table-name")
    fk_column = dialog.locator(".extract-fk-column")
    expect(dialog.locator(".extract-target-label")).to_have_text("New table name")
    expect(table_name).to_have_value("notes")
    expect(fk_column).to_have_value("notes_id")
    expect(save).to_be_enabled()
    # This actor can extract columns but cannot set a table's label.
    expect(dialog.locator(".extract-label-column")).to_be_hidden()
    expect(save).to_have_text("Extract column")
    expect(dialog.locator(".extract-stat-value")).to_have_text(["1", "1"])
    expect(dialog.locator(".extract-card-column-fk")).to_contain_text("notes_id")
    expect(dialog.locator(".extract-sample-table tbody td").first).to_have_text(
        "Initial notes"
    )

    # The foreign key column follows the table name until it is edited
    table_name.fill("projects")
    expect(fk_column).to_have_value("projects_id")
    expect(dialog.locator(".extract-table-problem")).to_contain_text(
        "projects already exists: pick a different name"
    )
    expect(save).to_be_disabled()

    # Deleting a name leaves it empty while the field is being edited. It
    # goes back to the default only once the field is left empty
    table_name.fill("")
    expect(table_name).to_have_value("")
    expect(fk_column).to_have_value("")
    table_name.press("p")
    expect(table_name).to_have_value("p")
    expect(fk_column).to_have_value("p_id")
    table_name.fill("")
    fk_column.focus()
    expect(table_name).to_have_value("notes")
    expect(fk_column).to_have_value("notes_id")

    table_name.fill("project_notes")
    fk_column.fill("")
    expect(fk_column).to_have_value("")
    fk_column.press("x")
    expect(fk_column).to_have_value("x")
    fk_column.fill("")
    table_name.focus()
    expect(fk_column).to_have_value("project_notes_id")
    dialog.locator('li[data-column="notes"] .extract-column-rename').fill("text")
    expect(dialog.locator(".extract-table-problem")).to_be_hidden()
    expect(dialog.locator(".extract-card-column-new")).to_have_text("text")
    expect(save).to_be_enabled()
    save.click()

    expect(dialog.locator(".extract-done-title")).to_have_text(
        "Created project_notes with 1 row"
    )
    expect(dialog.locator(".extract-done-view")).to_have_attribute(
        "href", f"{datasette_server}data/project_notes"
    )
    dialog.locator(".extract-done-close").click()

    # The page reloads to show the foreign key in place of the column
    expect(page.locator('th[data-column="project_notes_id"]')).to_be_visible()
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)
    expect(page.locator("td.col-project_notes_id a")).to_have_text("Initial notes")


@pytest.mark.playwright
def test_extract_columns_with_label_column(page, extract_label_server):
    from playwright.sync_api import expect

    page.goto(f"{extract_label_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="extract-columns"]').click()
    dialog = page.locator("#extract-columns-dialog")
    dialog.locator('li[data-column="logo"] input[type=checkbox]').check()
    dialog.locator('li[data-column="notes"] input[type=checkbox]').check()
    dialog.locator(".extract-table-name").fill("project_details")
    label = dialog.locator(".extract-label-column")
    expect(label).to_be_visible()
    expect(label).to_have_value("logo")
    expect(label.locator('option[value="logo"]')).to_have_count(1)
    label.select_option("notes")

    # The choice follows the column when it is renamed in the new table.
    dialog.locator('li[data-column="notes"] .extract-column-rename').fill("summary")
    expect(label).to_have_value("summary")
    expect(label.locator('option[value="notes"]')).to_have_count(0)
    dialog.locator(".extract-save").click()
    dialog.locator(".extract-done-close").click()

    expect(page.locator("td.col-project_details_id a")).to_have_text("Initial notes")
    page.goto(f"{extract_label_server}data/project_details")
    current = page.evaluate("window._setLabelColumnData.current")
    assert current["source"] == "saved"
    assert current["label_column"] == "summary"


@pytest.mark.playwright
def test_extract_default_label_skips_ids(page, extract_label_server, tmp_path):
    from playwright.sync_api import expect

    with closing(sqlite3.connect(tmp_path / "data.db")) as conn:
        conn.executescript("""
            alter table projects add column user_id integer;
            alter table projects add column user_login text;
            alter table projects add column user_name text;
            update projects set user_id = 72, user_login = 'sam', user_name = 'Sam Lee';
            """)
    page.goto(f"{extract_label_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="extract-columns"]').click()
    dialog = page.locator("#extract-columns-dialog")
    label = dialog.locator(".extract-label-column")
    dialog.locator('li[data-column="user_id"] input[type=checkbox]').check()
    expect(label).to_be_visible()
    expect(label).to_have_value("")
    dialog.locator('li[data-column="user_login"] input[type=checkbox]').check()
    dialog.locator('li[data-column="user_name"] input[type=checkbox]').check()
    dialog.locator(".extract-table-name").fill("users")
    expect(label).to_have_value("user_login")
    dialog.locator(".extract-primary-key").select_option("user_id")
    expect(dialog.locator(".extract-save")).to_be_enabled()
    expect(label).to_have_value("user_login")
    # Choosing Automatic explicitly must survive a later preview.
    label.select_option("")
    dialog.locator(".extract-fk-column").fill("observer")
    expect(dialog.locator(".extract-save")).to_be_enabled()
    expect(label).to_have_value("")


def _preview_ratings(page, server):
    from playwright.sync_api import expect

    page.goto(f"{server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="extract-columns"]').click()
    dialog = page.locator("#extract-columns-dialog")
    dialog.locator('li[data-column="notes"] input[type=checkbox]').check()
    dialog.locator('li[data-column="score"] input[type=checkbox]').check()
    dialog.locator(".extract-table-name").fill("ratings")
    pk = dialog.locator(".extract-primary-key")
    expect(pk).to_have_value("")
    expect(dialog.locator(".extract-fk-column")).to_have_value("ratings_id")
    pk.select_option("score")
    expect(dialog.locator(".extract-fk-column")).to_have_value("score")
    expect(dialog.locator(".extract-save")).to_be_enabled()
    return dialog


@pytest.mark.playwright
def test_extract_columns_with_primary_key_and_label(page, extract_label_server):
    from playwright.sync_api import expect

    server = extract_label_server
    dialog = _preview_ratings(page, server)
    # Only the destination column changes name. The foreign key stays "score".
    dialog.locator('li[data-column="score"] .extract-column-rename').fill("code")
    expect(dialog.locator(".extract-save")).to_be_enabled()
    pk = dialog.locator(".extract-primary-key")
    expect(pk).to_have_value("score")
    expect(pk.locator("option:checked")).to_have_text("code")
    expect(dialog.locator(".extract-fk-column")).to_have_value("score")
    label = dialog.locator(".extract-label-column")
    expect(label.locator('option[value="code"]')).to_have_count(0)
    expect(label).to_have_value("notes")
    dialog.locator(".extract-save").click()
    dialog.locator(".extract-done-close").click()

    # The link should use the original score of 5.
    link = page.locator("td.col-score a")
    expect(link).to_have_text("Initial notes")
    expect(link).to_have_attribute("href", "/data/ratings/5")
    details = page.request.get(
        f"{server}data/ratings.json?_extra=primary_keys,set_label_column_ui"
    ).json()
    assert details["primary_keys"] == ["code"]
    assert details["set_label_column_ui"]["saved"] == "notes"


@pytest.mark.playwright
def test_extract_primary_key_conflict_after_preview(page, datasette_server, tmp_path):
    from playwright.sync_api import expect

    dialog = _preview_ratings(page, datasette_server)
    # A second project with the same key but different notes arrives after
    # preview. Confirming must leave both projects intact.
    with closing(sqlite3.connect(tmp_path / "data.db")) as conn:
        conn.execute(
            "insert into projects (title, notes, score) "
            "values ('Other', 'New notes', 5)"
        )
        conn.commit()
        with page.expect_response("**/data/projects/-/extract-columns") as response:
            dialog.locator(".extract-save").click()
        assert response.value.status == 400
        expect(dialog.locator(".extract-error")).to_be_visible()
        expect(dialog.locator(".extract-primary-key")).to_be_enabled()
        rows = conn.execute("select score, notes from projects order by id").fetchall()
        assert rows == [(5, "Initial notes"), (5, "New notes")]
        assert not conn.execute(
            "select 1 from sqlite_master where name = 'ratings'"
        ).fetchone()


@pytest.mark.playwright
def test_extract_new_table_appears_after_preview(page, datasette_server, tmp_path):
    from playwright.sync_api import expect

    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="extract-columns"]').click()
    dialog = page.locator("#extract-columns-dialog")
    dialog.locator('li[data-column="notes"] input[type=checkbox]').check()
    expect(dialog.locator(".extract-save")).to_be_enabled()
    with closing(sqlite3.connect(tmp_path / "data.db")) as conn:
        conn.execute("create table notes (id integer primary key, notes text unique)")
        conn.commit()
        dialog.locator(".extract-save").click()
        expect(dialog.locator(".extract-error")).to_contain_text("already exists")
        assert not conn.execute("select * from notes").fetchall()
        assert conn.execute("select notes from projects").fetchone() == (
            "Initial notes",
        )


@pytest.mark.playwright
def test_extract_columns_into_existing_table(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="extract-columns"]').click()

    dialog = page.locator("#extract-columns-dialog")
    dialog.wait_for()
    suggestions = dialog.locator(".extract-suggestion")
    expect(dialog.locator(".extract-suggestions")).to_be_hidden()

    # Existing tables are suggested if they have a unique key that suits
    # the selected columns: logos does for a text column, drop_demo has no
    # unique key and no table has one for an integer column
    dialog.locator('li[data-column="score"] input[type=checkbox]').check()
    expect(dialog.locator(".extract-stat-value")).to_have_text(["1", "1"])
    expect(suggestions).to_have_count(0)
    dialog.locator('li[data-column="score"] input[type=checkbox]').uncheck()
    dialog.locator('li[data-column="logo"] input[type=checkbox]').check()
    expect(suggestions).to_have_count(1)
    expect(suggestions.locator(".extract-suggestion-table")).to_have_text("logos")

    # A name that is typed has to be unused
    table_name = dialog.locator(".extract-table-name")
    table_name.fill("logos")
    expect(dialog.locator(".extract-table-problem")).to_have_text(
        "logos already exists: pick a different name, or choose it from "
        "the existing tables below"
    )
    expect(dialog.locator(".extract-save")).to_be_disabled()

    suggestions.click()
    expect(suggestions).to_have_attribute("aria-pressed", "true")
    expect(table_name).to_be_hidden()
    expect(dialog.locator(".extract-existing-name")).to_have_text("logos")
    expect(dialog.locator(".extract-target-label")).to_have_text("Existing table")
    expect(dialog.locator(".extract-primary-key")).to_be_hidden()
    expect(dialog.locator(".extract-table-problem")).to_be_hidden()

    # The values go into the column of its unique key, and the foreign key
    # is named for the column it replaces
    column_map = dialog.locator('li[data-column="logo"] .extract-column-map')
    expect(column_map).to_have_value("name")
    expect(dialog.locator(".extract-fk-column")).to_have_value("logo_id")
    expect(dialog.locator(".extract-card-badge")).to_have_text("existing")
    expect(dialog.locator(".extract-stat-value")).to_have_text(["1", "1"])
    expect(dialog.locator(".extract-sample-badge")).to_have_text("new")

    # Selecting a second column leaves nothing in logos to match, so it
    # goes back to a new table
    dialog.locator('li[data-column="notes"] input[type=checkbox]').check()
    expect(table_name).to_be_visible()
    expect(suggestions).to_have_count(0)
    dialog.locator('li[data-column="notes"] input[type=checkbox]').uncheck()
    suggestions.click()

    save = dialog.locator(".extract-save")
    expect(save).to_be_enabled()
    save.click()
    expect(dialog.locator(".extract-done-title")).to_have_text("Added 1 row to logos")
    dialog.locator(".extract-done-close").click()
    expect(page.locator('th[data-column="logo_id"]')).to_be_visible()
    expect(page.locator("td.col-logo_id a")).to_have_text("asset-original")


@pytest.mark.playwright
def test_extract_this_column_from_column_menu(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(f"{datasette_server}data/projects")
    page.locator('th[data-column="score"] .column-menu-trigger').click()
    page.get_by_role("menuitem", name="Extract this column").click()

    dialog = page.locator("#extract-columns-dialog")
    dialog.wait_for()
    expect(
        dialog.locator('li[data-column="score"] input[type=checkbox]')
    ).to_be_checked()
    expect(dialog.locator(".extract-table-name")).to_have_value("score")
    expect(dialog.locator(".extract-table-name")).to_be_focused()
    expect(dialog.locator(".extract-save")).to_be_enabled()

    # The primary key's menu does not offer it
    dialog.locator(".extract-cancel").click()
    page.locator('th[data-column="id"] .column-menu-trigger').click()
    expect(page.get_by_role("menuitem", name="Sort descending")).to_be_visible()
    expect(page.get_by_role("menuitem", name="Extract this column")).to_have_count(0)


@pytest.mark.playwright
def test_extract_from_column_chooser(page, datasette_server):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{datasette_server}data/projects")
    page.locator(".columns-button").click()
    chooser = page.locator("column-chooser dialog")
    chooser.get_by_role("button", name="Actions for column score").click()
    action = chooser.get_by_role("button", name="Extract this column")
    action.click()
    dialog = page.locator("#extract-columns-dialog")
    expect(dialog.locator(".extract-table-name")).to_have_value("score")
    dialog.locator(".extract-cancel").click()
    expect(action).to_be_focused()
