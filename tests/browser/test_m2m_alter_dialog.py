import json
import subprocess
import sys

import httpx2
import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import (
    expect,
    find_free_port,
    wait_for_server,
)


@pytest.fixture
def m2m_schema_server(tmp_path):
    # For the Relationships sections of the create and alter table dialogs
    yield from _m2m_schema_server(tmp_path)


@pytest.fixture
def m2m_schema_server_hidden(tmp_path):
    # The same, with movies_tags hidden from the anonymous actor
    yield from _m2m_schema_server(tmp_path, {"movies_tags": {"allow": False}})


@pytest.fixture
def m2m_schema_server_two_databases(tmp_path):
    # The same, with a pairs table that has a compound primary key, and a
    # second database that also has a tags table
    yield from _m2m_schema_server(
        tmp_path,
        extra_sql="create table pairs (a integer, b integer, primary key (a, b));",
        other_database=True,
    )


def _m2m_schema_server(tmp_path, extra_tables=None, extra_sql="", other_database=False):
    db_path = tmp_path / "m2m.db"
    extra_paths = []
    if other_database:
        other_path = tmp_path / "other.db"
        conn = sqlite3.connect(other_path)
        conn.executescript("""
        create table tags (id integer primary key, tag text);
        create table only_other (id integer primary key);
        """)
        conn.close()
        extra_paths.append(str(other_path))
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table movies (id integer primary key, title text);
        create table tags (id integer primary key, tag text);
        create table genres (slug text primary key, name text);
        create table people (id integer primary key, name text);
        create table movie_actors (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            role text,
            primary key (movie_id, person_id)
        );
        -- A repeatable junction table: listed, but can't be removed there
        create table reviews (
            id integer primary key,
            movie_id integer references movies(id),
            person_id integer references people(id),
            stars integer
        );
        create index reviews_movie on reviews(movie_id);
        create table movies_tags (id integer primary key);
        insert into movies values (1, 'Alien'), (2, 'Brazil');
        insert into tags values (1, 'space'), (2, 'dystopia');
        insert into people values (1, 'Ann'), (2, 'Bo');
        insert into movie_actors values (1, 1, 'Lead'), (2, 1, null), (2, 2, null);
        """ + extra_sql)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "m2m": {
                        "permissions": {
                            "insert-row": True,
                            "update-row": True,
                            "delete-row": True,
                            "create-table": True,
                            "alter-table": True,
                            "drop-table": True,
                        },
                        "tables": {
                            "people": {"m2m": ["movie_actors"]},
                            **(extra_tables or {}),
                        },
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            *extra_paths,
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def open_alter_dialog(page, url):
    page.goto(url)
    page.locator("details.actions-menu-links summary").first.click()
    page.locator('button[data-table-action="alter-table"]').click()
    dialog = page.locator("#table-alter-dialog")
    dialog.locator(".m2m-schema-section .m2m-schema-add").wait_for()
    return dialog


def pick_m2m_other(dialog, prefix, table):
    """
    Chooses the table to link to in a Relationships form: "self" or "new"
    for those choices, or a table, found by typing its name in the search
    box and clicking its suggestion. prefix is "table-alter" or
    "table-create".
    """
    if table in ("self", "new"):
        dialog.locator(f"#{prefix}-m2m-kind-{table}").check()
        return
    search = dialog.locator(f"#{prefix}-m2m-other")
    search.fill(table)
    dialog.locator(
        f'#{prefix}-m2m-other-listbox [role="option"][data-value="{table}"]'
    ).click()
    expect(search).to_have_value(table)
    assert dialog.locator(f"#{prefix}-m2m-kind-existing").is_checked()


def m2m_names(server, table):
    return list(httpx2.get(f"{server}m2m/{table}.json?_extra=m2m").json()["m2m"])


def m2m_table_names(server):
    return {
        row[0]
        for row in httpx2.get(
            f"{server}m2m/-/query.json",
            params={"sql": "select name from sqlite_master", "_shape": "arrays"},
        ).json()["rows"]
    }


def review_lines(dialog):
    return [
        " ".join(text.split())
        for text in dialog.locator(".table-alter-review-list > li").all_inner_texts()
    ]


def hold_m2m_lookups(page):
    """
    Holds the dialogs' /-/schema.json name lookups until the test answers
    them: returns a dict of held routes by table name
    """
    held = {}

    def hold(route):
        held[route.request.url.split("/")[-3]] = route

    page.route("**/-/schema.json", hold)
    return held


def wait_for_held(page, held, name):
    while name not in held:
        page.wait_for_timeout(20)
    return held.pop(name)


def settle_m2m_lookups(page):
    # Lets the dialog act on a lookup response that has arrived
    page.evaluate("() => new Promise((resolve) => setTimeout(resolve, 50))")


def fulfill_lookup(page, route, status):
    with page.expect_response(route.request.url):
        route.fulfill(
            status=status,
            content_type="application/json",
            body=json.dumps({"ok": status == 200}),
        )
    settle_m2m_lookups(page)


@pytest.mark.playwright
def test_m2m_dialog_lookup_suggests_next_free_name(page, m2m_schema_server):
    # The suggested name shows at once, and is looked up: movies_tags is
    # taken, so it becomes movies_tags_2 once that is found to be free
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    held = hold_m2m_lookups(page)
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    junction = dialog.locator("#table-alter-m2m-junction")
    first = wait_for_held(page, held, "movies_tags")
    assert junction.input_value() == "movies_tags"
    first.continue_()
    second = wait_for_held(page, held, "movies_tags_2")
    second.continue_()
    expect(junction).to_have_value("movies_tags_2")
    settle_m2m_lookups(page)
    assert held == {}
    # A name typed in a text field is looked up once typing stops
    pick_m2m_other(dialog, "table-alter", "new")
    dialog.locator("#table-alter-m2m-new-table").press_sequentially("awards")
    expect(junction).to_have_value("awards_movies")
    route = wait_for_held(page, held, "awards_movies")
    fulfill_lookup(page, route, 404)
    assert junction.input_value() == "awards_movies"


@pytest.mark.playwright
@pytest.mark.parametrize("failure", ["403", "network"])
def test_m2m_dialog_lookup_failure_keeps_name(page, m2m_schema_server, failure):
    # A lookup that cannot tell leaves the suggested name as it is. The
    # request leaves the name out, so the server chooses: movies_tags is
    # taken, so it creates movies_tags_2
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    held = hold_m2m_lookups(page)
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    route = wait_for_held(page, held, "movies_tags")
    if failure == "403":
        fulfill_lookup(page, route, 403)
    else:
        with page.expect_event("requestfailed"):
            route.abort()
        settle_m2m_lookups(page)
    junction = dialog.locator("#table-alter-m2m-junction")
    assert junction.input_value() == "movies_tags"
    assert held == {}
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    with (
        page.expect_request("**/m2m/movies/-/alter") as request,
        page.expect_navigation(),
    ):
        dialog.locator(".table-alter-save").click()
    assert json.loads(request.value.post_data)["operations"] == [
        {"op": "add_m2m", "args": {"other_table": "tags"}}
    ]
    assert "movies_tags_2" in m2m_names(m2m_schema_server, "movies")


@pytest.mark.playwright
def test_m2m_dialog_index_name_clash_reported_by_server(page, m2m_schema_server):
    # Indexes are not looked up: the server refuses the name
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "genres")
    dialog.locator("#table-alter-m2m-junction").fill("reviews_movie")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    dialog.locator(".table-alter-save").click()
    error = dialog.locator(".table-alter-error")
    error.wait_for()
    assert (
        "Cannot create junction table reviews_movie: an index named reviews_movie "
        "already exists"
    ) in error.inner_text()
    dialog.get_by_role("button", name="Back").click()
    assert section.locator('.m2m-schema-item[data-junction="reviews_movie"]').count()


@pytest.mark.playwright
def test_m2m_dialog_lookup_keeps_typed_name(page, m2m_schema_server):
    # A name typed while the suggestion is being looked up is kept
    page.goto(f"{m2m_schema_server}m2m")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()
    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    held = hold_m2m_lookups(page)
    dialog.locator("#table-create-name").fill("movies")
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-create", "tags")
    junction = dialog.locator("#table-create-m2m-junction")
    route = wait_for_held(page, held, "movies_tags")
    assert junction.input_value() == "movies_tags"
    junction.fill("my_links")
    fulfill_lookup(page, route, 200)
    assert junction.input_value() == "my_links"


@pytest.mark.playwright
def test_m2m_dialog_lookup_latest_choice_wins(page, m2m_schema_server):
    # Choosing another table while the first suggestion is being looked up:
    # the late answer for the first one does not replace the second
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    held = hold_m2m_lookups(page)
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    first = wait_for_held(page, held, "movies_tags")
    pick_m2m_other(dialog, "table-alter", "genres")
    junction = dialog.locator("#table-alter-m2m-junction")
    assert junction.input_value() == "genres_movies"
    second = wait_for_held(page, held, "genres_movies")
    fulfill_lookup(page, second, 404)
    fulfill_lookup(page, first, 200)
    assert junction.input_value() == "genres_movies"
    assert held == {}


@pytest.mark.playwright
def test_m2m_alter_dialog_hidden_name(page, m2m_schema_server_hidden):
    # movies_tags is hidden, so looking it up gives a 403 and the dialog
    # suggests it. The server chooses the next free name
    server = m2m_schema_server_hidden
    dialog = open_alter_dialog(page, f"{server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    with page.expect_response("**/m2m/movies_tags/-/schema.json") as response:
        pick_m2m_other(dialog, "table-alter", "tags")
    assert response.value.status == 403
    junction = dialog.locator("#table-alter-m2m-junction")
    settle_m2m_lookups(page)
    assert junction.input_value() == "movies_tags"
    section.locator(".m2m-schema-inline-add").click()
    # The first click shows the review, the second applies the changes
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    with page.expect_navigation():
        dialog.locator(".table-alter-save").click()
    assert "movies_tags_2" in m2m_table_names(server)
    # Typed, a hidden name is refused with the server's error, and the
    # changes stay in the dialog
    dialog = open_alter_dialog(page, f"{server}m2m/movies")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "genres")
    junction.fill("movies_tags")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    dialog.locator(".table-alter-save").click()
    error = dialog.locator(".table-alter-error")
    error.wait_for()
    assert (
        "Cannot create junction table movies_tags: a table named movies_tags "
        "already exists"
    ) in error.inner_text()
    dialog.get_by_role("button", name="Back").click()
    assert section.locator('.m2m-schema-item[data-junction="movies_tags"]').count()


@pytest.mark.playwright
def test_m2m_alter_dialog_stages_added_relationship(page, m2m_schema_server):
    names_before = m2m_table_names(m2m_schema_server)
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    items = section.locator(".m2m-schema-item")
    assert items.count() == 2
    actors = section.locator('.m2m-schema-item[data-junction="movie_actors"]')
    assert "people via movie_actors" in actors.inner_text()
    assert "3 links" in actors.inner_text()
    assert "Extra columns: role." in actors.inner_text()
    reviews = section.locator('.m2m-schema-item[data-junction="reviews"]')
    assert "Edit or remove this on the reviews table." in reviews.inner_text()
    assert (
        reviews.locator("a", has_text="reviews")
        .last.get_attribute("href")
        .endswith("/m2m/reviews")
    )
    assert reviews.locator("button").count() == 0
    save = dialog.locator(".table-alter-save")
    assert save.is_disabled()

    section.locator(".m2m-schema-add").click()
    other = dialog.locator("#table-alter-m2m-other")
    assert other.evaluate("node => document.activeElement === node")
    # The search box suggests the database's tables, the table itself among
    # them; it and a new table are also choices of their own
    expect(dialog.locator("#table-alter-m2m-other-listbox")).to_contain_text(
        "movies (this table)"
    )
    assert dialog.locator(".m2m-schema-self-label").inner_text() == (
        "movies (this table)"
    )
    assert dialog.locator('label[for="table-alter-m2m-kind-new"]').inner_text() == (
        "A new table…"
    )
    pick_m2m_other(dialog, "table-alter", "tags")
    # movies_tags is taken, so the suggestion is the next free name
    junction = dialog.locator("#table-alter-m2m-junction")
    expect(junction).to_have_value("movies_tags_2")
    assert (
        "movies_id and tags_id"
        in dialog.locator(".m2m-schema-junction-hint").inner_text()
    )
    # A name the dialog has found to exist is refused
    junction.fill("movies_tags")
    section.locator(".m2m-schema-inline-add").click()
    assert (
        "movies_tags already exists"
        in dialog.locator(".m2m-schema-field-error").inner_text()
    )
    section.locator(".m2m-schema-inline-add").click()
    junction.fill("movie_tag_links")
    section.locator(".m2m-schema-inline-add").click()
    added = section.locator('.m2m-schema-item[data-junction="movie_tag_links"]')
    assert " ".join(added.locator(".m2m-schema-item-main").text_content().split()) == (
        "tags via movie_tag_links New"
    )
    assert "It is created when you apply the changes" in (
        section.locator(".m2m-schema-status").inner_text()
    )
    assert save.is_enabled()
    # Nothing has been created yet
    assert m2m_table_names(m2m_schema_server) == names_before

    # A second one: its suggested name avoids the one already added
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    expect(junction).to_have_value("movies_tags_2")
    junction.fill("movie_tag_links")
    section.locator(".m2m-schema-inline-add").click()
    assert "movie_tag_links already exists" in (
        dialog.locator(".m2m-schema-field-error").inner_text()
    )
    section.locator(".m2m-schema-inline-cancel").click()

    # Undo takes it off the list
    added.locator(".m2m-schema-undo").click()
    assert added.count() == 0
    assert save.is_disabled()
    # Cancel discards everything
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "genres")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-cancel").click()
    expect(dialog).to_be_hidden()
    assert m2m_table_names(m2m_schema_server) == names_before
    # And it is gone when the dialog is opened again
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    assert dialog.locator(".m2m-schema-item").count() == 2
    assert dialog.locator(".table-alter-save").is_disabled()


@pytest.mark.playwright
def test_m2m_alter_dialog_applies_relationship_with_column_change(
    page, m2m_schema_server
):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    requests = []
    page.on(
        "request",
        lambda request: (
            requests.append(request.url) if request.method == "POST" else None
        ),
    )
    dialog.locator(".table-alter-add-column").click()
    dialog.locator(".table-alter-column-name").last.fill("year")
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "new")
    new_table = dialog.locator("#table-alter-m2m-new-table")
    assert new_table.evaluate("node => document.activeElement === node")
    new_table.fill("awards")
    dialog.locator("#table-alter-m2m-label-column").fill("award")
    assert dialog.locator("#table-alter-m2m-junction").input_value() == (
        "awards_movies"
    )
    assert "text award column" in dialog.locator(".m2m-schema-new-hint").inner_text()
    # Enter in a field adds it, it does not submit the dialog
    dialog.locator("#table-alter-m2m-junction").press("Enter")
    item = dialog.locator('.m2m-schema-item[data-junction="awards_movies"]')
    assert " ".join(item.locator(".m2m-schema-item-main").text_content().split()) == (
        "awards via awards_movies new table New"
    )
    dialog.locator(".table-alter-save").click()
    lines = review_lines(dialog)
    assert lines[-2:] == [
        "Create table awards with columns id, award.",
        "Create junction table awards_movies linking movies to awards.",
    ]
    assert any(line.startswith("Add column year") for line in lines)
    assert "If one of them fails, none of them are" in (
        dialog.locator(".table-alter-review-intro").inner_text()
    )
    assert requests == []
    with page.expect_navigation():
        dialog.locator(".table-alter-save").click()
    # One request did everything
    assert [url for url in requests if "/-/alter" in url] == requests
    assert len(requests) == 1
    page.locator('th[data-m2m="awards_movies"]').wait_for()
    assert "awards_movies" in m2m_names(m2m_schema_server, "movies")
    data = httpx2.get(f"{m2m_schema_server}m2m/awards.json?_extra=columns").json()
    assert data["columns"] == ["id", "award"]
    data = httpx2.get(f"{m2m_schema_server}m2m/movies.json?_extra=columns").json()
    assert "year" in data["columns"]


@pytest.mark.playwright
def test_m2m_alter_dialog_explicit_config_says_not_shown(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/people")
    note = dialog.locator(".m2m-schema-note")
    assert "lists the relationships its pages show" in note.inner_text()
    dialog.locator(".m2m-schema-add").click()
    save = dialog.locator(".table-alter-save")
    assert save.is_disabled()
    pick_m2m_other(dialog, "table-alter", "tags")
    # Chosen but not added yet: Review changes adds it
    assert save.is_enabled()
    dialog.locator(".m2m-schema-inline-cancel").click()
    assert save.is_disabled()
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    dialog.locator(".m2m-schema-inline-add").click()
    item = dialog.locator('.m2m-schema-item[data-junction="people_tags"]')
    expected = (
        "Not shown on this table's pages, because its m2m configuration "
        "lists the relationships to show: add people_tags to that list to "
        "show it."
    )
    assert expected in item.inner_text()
    dialog.locator(".table-alter-save").click()
    assert review_lines(dialog) == [
        "Create junction table people_tags linking people to tags. " + expected
    ]
    with page.expect_navigation():
        dialog.locator(".table-alter-save").click()
    assert "people_tags" in m2m_table_names(m2m_schema_server)
    # Not shown, because people lists its relationships
    assert m2m_names(m2m_schema_server, "people") == ["movie_actors"]


@pytest.mark.playwright
def test_m2m_alter_dialog_removes_relationship(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    item = dialog.locator('.m2m-schema-item[data-junction="movie_actors"]')
    item.locator(".m2m-schema-remove").click()
    assert "Will be removed" in item.text_content()
    undo = item.locator(".m2m-schema-undo")
    assert undo.evaluate("node => document.activeElement === node")
    # Undo puts it back
    undo.click()
    assert "Will be removed" not in item.text_content()
    assert dialog.locator(".table-alter-save").is_disabled()
    item.locator(".m2m-schema-remove").click()
    save = dialog.locator(".table-alter-save")
    save.click()
    checkbox = dialog.locator(".m2m-schema-confirm-input")
    confirm = dialog.locator(".m2m-schema-confirm")
    expect(confirm).to_have_text("Confirm: delete movie_actors and its 3 rows")
    assert review_lines(dialog)[0].startswith(
        "Drop junction table movie_actors, deleting 3 rows and its role data."
    )
    assert "Removing a relationship drops its junction table and deletes its rows" in (
        dialog.locator(".table-alter-review-warning").inner_text()
    )
    # Nothing is ticked or enabled until the user says so
    assert not checkbox.is_checked()
    assert save.is_disabled()
    # Back leaves it alone
    dialog.locator(".table-alter-back").click()
    assert "movie_actors" in m2m_names(m2m_schema_server, "movies")
    assert "Will be removed" in item.text_content()
    save.click()
    expect(confirm).to_have_text("Confirm: delete movie_actors and its 3 rows")
    assert save.is_disabled()
    checkbox.check()
    assert save.is_enabled()
    checkbox.uncheck()
    assert save.is_disabled()
    checkbox.check()
    with page.expect_navigation():
        save.click()
    assert page.locator('th[data-m2m="movie_actors"]').count() == 0
    assert "movie_actors" not in m2m_names(m2m_schema_server, "movies")
    assert "movie_actors" not in m2m_table_names(m2m_schema_server)
    assert (
        "dropped the table and its 3 rows"
        in page.locator(".message-warning").inner_text()
    )


@pytest.mark.playwright
def test_m2m_alter_dialog_removal_when_rows_cannot_be_counted(page, m2m_schema_server):
    # The rows are counted with the drop table API, without confirm
    requests = []

    def refuse(route):
        requests.append(route.request.post_data_json)
        route.fulfill(
            status=403,
            content_type="application/json",
            body=json.dumps({"ok": False, "errors": ["Permission denied"]}),
        )

    page.route("**/m2m/movie_actors/-/drop", refuse)
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    dialog.locator(
        '.m2m-schema-item[data-junction="movie_actors"] .m2m-schema-remove'
    ).click()
    save = dialog.locator(".table-alter-save")
    save.click()
    confirm = dialog.locator(".m2m-schema-confirm")
    expect(confirm).to_have_text("Confirm: delete movie_actors and all its rows")
    assert requests == [{}]
    assert review_lines(dialog)[0].startswith(
        "Drop junction table movie_actors, deleting all its rows and its role "
        "data. Could not count its rows: Permission denied"
    )
    assert save.is_disabled()
    dialog.locator(".m2m-schema-confirm-input").check()
    assert save.is_enabled()
    page.unroute("**/m2m/movie_actors/-/drop")
    dialog.locator(".table-alter-cancel").click()
    assert "movie_actors" in m2m_table_names(m2m_schema_server)


@pytest.mark.playwright
def test_m2m_alter_dialog_cancel_keeps_staged_removal_unapplied(
    page, m2m_schema_server
):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    dialog.locator(
        '.m2m-schema-item[data-junction="movie_actors"] .m2m-schema-remove'
    ).click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".m2m-schema-confirm-input").check()
    dialog.locator(".table-alter-cancel").click()
    expect(dialog).to_be_hidden()
    assert "movie_actors" in m2m_table_names(m2m_schema_server)


@pytest.mark.playwright
def test_m2m_create_table_dialog_with_relationships(page, m2m_schema_server):
    page.goto(f"{m2m_schema_server}m2m")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()
    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    dialog.locator("#table-create-name").fill("books")
    dialog.locator(".table-create-column-name").nth(1).fill("title")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    assert dialog.locator(".m2m-schema-self-label").inner_text() == (
        "books (this new table)"
    )
    pick_m2m_other(dialog, "table-create", "genres")
    assert dialog.locator("#table-create-m2m-junction").input_value() == (
        "books_genres"
    )
    section.locator(".m2m-schema-inline-add").click()
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-create", "new")
    dialog.locator("#table-create-m2m-new-table").fill("authors")
    # Enter adds the relationship, it does not create the table
    dialog.locator("#table-create-m2m-new-table").press("Enter")
    items = section.locator(".m2m-schema-item")
    texts = [
        " ".join(text.split())
        for text in items.locator(".m2m-schema-item-main").all_inner_texts()
    ]
    assert texts == [
        "genres via books_genres",
        "authors via authors_books new table",
    ]
    # Junction names follow the table name
    dialog.locator("#table-create-name").fill("novels")
    assert "genres via genres_novels" in items.nth(0).inner_text()
    with page.expect_navigation():
        dialog.locator(".table-create-save").click()
    assert page.url.endswith("/m2m/novels")
    page.locator('th[data-m2m="genres_novels"]').wait_for()
    page.locator('th[data-m2m="authors_novels"]').wait_for()
    assert sorted(m2m_names(m2m_schema_server, "novels")) == [
        "authors_novels",
        "genres_novels",
    ]


@pytest.mark.playwright
def test_m2m_alter_dialog_links_table_to_itself(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/tags")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "self")
    assert dialog.locator(".m2m-schema-new").is_hidden()
    junction = dialog.locator("#table-alter-m2m-junction").input_value()
    assert junction
    section.locator(".m2m-schema-inline-add").click()
    assert "Added a relationship with this table" in (
        section.locator(".m2m-schema-status").inner_text()
    )
    dialog.locator(".table-alter-save").click()
    assert review_lines(dialog) == [
        f"Create junction table {junction} linking tags to itself."
    ]
    with (
        page.expect_request("**/m2m/tags/-/alter") as request,
        page.expect_navigation(),
    ):
        dialog.locator(".table-alter-save").click()
    assert json.loads(request.value.post_data)["operations"] == [
        {"op": "add_m2m", "args": {"other_table": "tags"}}
    ]
    # Both directions of the relationship are shown
    assert sorted(m2m_names(m2m_schema_server, "tags")) == [
        f"{junction}.related_tags_id",
        f"{junction}.tags_id",
    ]


@pytest.mark.playwright
def test_m2m_dialog_choices_work_from_the_keyboard(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    search = dialog.locator("#table-alter-m2m-other")
    expect(search).to_be_focused()
    listbox = dialog.locator("#table-alter-m2m-other-listbox")
    # Suggestions are shown without typing; Escape closes them, not the form
    expect(listbox.locator('[data-value="tags"]')).to_be_visible()
    search.press("Escape")
    expect(listbox).to_be_hidden()
    expect(section.locator(".m2m-schema-inline")).to_be_visible()
    # The arrow keys and Enter choose a suggestion, without adding it yet
    search.press_sequentially("genre")
    expect(listbox.locator('[data-value="genres"]')).to_be_visible()
    search.press("Enter")
    expect(search).to_have_value("genres")
    expect(dialog.locator("#table-alter-m2m-junction")).to_have_value("genres_movies")
    assert section.locator(".m2m-schema-item-new").count() == 0
    # Shift+Tab goes back to the choices, and the arrow keys move from a
    # table in this database to this table, then to a new table, which
    # moves on to its name
    search.press("Shift+Tab")
    existing = dialog.locator("#table-alter-m2m-kind-existing")
    expect(existing).to_be_focused()
    assert existing.is_checked()
    existing.press("ArrowDown")
    self_choice = dialog.locator("#table-alter-m2m-kind-self")
    expect(self_choice).to_be_checked()
    expect(dialog.locator("#table-alter-m2m-junction")).to_have_value("movies_movies")
    self_choice.press("ArrowDown")
    new_table = dialog.locator("#table-alter-m2m-new-table")
    expect(new_table).to_be_focused()
    assert dialog.locator("#table-alter-m2m-kind-new").is_checked()
    new_table.press_sequentially("awards")
    new_table.press("Enter")
    item = section.locator('.m2m-schema-item[data-junction="awards_movies"]')
    assert " ".join(item.locator(".m2m-schema-item-main").text_content().split()) == (
        "awards via awards_movies new table New"
    )


@pytest.mark.playwright
def test_m2m_dialog_search_offers_only_this_databases_tables(
    page, m2m_schema_server_two_databases
):
    server = m2m_schema_server_two_databases
    dialog = open_alter_dialog(page, f"{server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    search = dialog.locator("#table-alter-m2m-other")
    listbox = dialog.locator("#table-alter-m2m-other-listbox")
    # only_other is in the other database
    with page.expect_response("**/-/jump.json?*q=only_other*") as response:
        search.fill("only_other")
    assert "database=m2m" in response.value.url
    assert "type=table" in response.value.url
    expect(listbox).to_contain_text("No matching tables")
    assert listbox.locator('[role="option"]').count() == 0
    # Both databases have a tags table: only this database's is offered
    with page.expect_response("**/-/jump.json?*q=tags*"):
        search.fill("tags")
    options = listbox.locator('[role="option"]')
    expect(options).to_have_count(2)
    assert [option.get_attribute("data-value") for option in options.all()] == [
        "tags",
        "movies_tags",
    ]
    options.first.click()
    expect(dialog.locator("#table-alter-m2m-junction")).to_have_value("movies_tags_2")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    with page.expect_navigation():
        dialog.locator(".table-alter-save").click()
    assert "movies_tags_2" in m2m_names(server, "movies")
    junctions = httpx2.get(f"{server}m2m/movies/-/m2m").json()["junctions"]
    assert any(
        item["junction"] == "movies_tags_2" and item["other_table"] == "tags"
        for item in junctions
    )


@pytest.mark.playwright
def test_m2m_dialog_compound_primary_key_refused_by_server(
    page, m2m_schema_server_two_databases
):
    # The search offers pairs, which has a compound primary key: the server
    # refuses it and the changes stay in the dialog
    server = m2m_schema_server_two_databases
    dialog = open_alter_dialog(page, f"{server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "pairs")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    dialog.locator(".table-alter-save").click()
    error = dialog.locator(".table-alter-error")
    error.wait_for()
    assert error.inner_text().startswith(
        "Cannot create a many-to-many relationship with pairs: it has a "
        "compound primary key (a, b)"
    )
    dialog.get_by_role("button", name="Back").click()
    assert section.locator('.m2m-schema-item[data-junction="movies_pairs"]').count()
    assert dialog.locator(".table-alter-save").is_enabled()
    assert "movies_pairs" not in m2m_table_names(server)


@pytest.mark.playwright
def test_m2m_dialog_search_waits_for_typing_to_stop(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    queries = []
    page.on(
        "request",
        lambda request: (
            queries.append(request.url.split("q=")[-1].split("&")[0])
            if "/-/jump.json" in request.url
            else None
        ),
    )
    with page.expect_response("**/-/jump.json?*_initial=1*"):
        dialog.locator(".m2m-schema-add").click()
    with page.expect_response("**/-/jump.json?*q=genres*"):
        dialog.locator("#table-alter-m2m-other").press_sequentially("genres")
    typed = [query for query in queries if query]
    assert typed[-1] == "genres"
    assert len(typed) < len("genres")
