import json
import subprocess
import sys

import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import (
    find_free_port,
    m2m_posts,
    m2m_sql,
    wait_for_server,
)


@pytest.fixture
def m2m_create_server(tmp_path):
    # Relationships whose other table rows can, and cannot, be created from
    # the row edit and insert dialogs
    db_path = tmp_path / "m2m.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table movies (id integer primary key, title text);
        create table tags (id integer primary key, name text);
        -- weight is required, so a topics row cannot be created from a name
        create table topics (
            id integer primary key, name text, weight integer not null
        );
        create table genres (slug text primary key);
        create table people (id integer primary key, name text);
        create table movie_tags (
            movie_id integer not null references movies(id),
            tag_id integer not null references tags(id),
            primary key (movie_id, tag_id)
        );
        create table movie_topics (
            movie_id integer not null references movies(id),
            topic_id integer not null references topics(id),
            primary key (movie_id, topic_id)
        );
        create table movie_genres (
            movie_id integer not null references movies(id),
            genre_slug text not null references genres(slug),
            primary key (movie_id, genre_slug)
        );
        create table movie_crew (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            job text not null,
            primary key (movie_id, person_id)
        );
        insert into movies values (1, 'Alien');
        insert into tags values (1, 'python'), (2, 'sqlite');
        insert into topics values (1, 'Space', 1);
        insert into genres values ('horror');
        insert into people values (1, 'Ripley');
        insert into movie_tags values (1, 1);
        """)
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
                        },
                        "tables": {
                            "movies": {
                                "m2m": [
                                    "movie_tags",
                                    "movie_topics",
                                    "movie_genres",
                                    "movie_crew",
                                ]
                            }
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


def m2m_field(dialog, name):
    return dialog.locator(f'.row-edit-m2m-field[data-m2m="{name}"]')


def m2m_type(page, field, text):
    field.locator(".m2m-editor-input").click()
    page.keyboard.type(text)
    # The suggestion list opens, whether or not anything matches
    field.locator(".datasette-autocomplete-list:not([hidden])").wait_for()


@pytest.mark.playwright
def test_m2m_leftover_search_text_blocks_edit_dialog_save(page, m2m_create_server):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    tags = m2m_field(dialog, "movie_tags")
    topics = m2m_field(dialog, "movie_topics")
    tags.locator(".m2m-chip").first.wait_for()
    posted = m2m_posts(page)
    m2m_type(page, tags, "No-match")
    page.keyboard.press("Escape")
    m2m_type(page, topics, "zzz")
    page.keyboard.press("Escape")
    dialog.locator(".row-edit-save").click()
    error = tags.locator(".m2m-editor-input-error")
    error.wait_for()
    assert error.inner_text() == (
        'No tags row matches "No-match". Pick a suggestion, create it, or '
        "clear this box."
    )
    # topics rows cannot be created from a name
    assert topics.locator(".m2m-editor-input-error").inner_text() == (
        'No topics row matches "zzz". Pick a suggestion or clear this box.'
    )
    # The first box has focus, and says it is invalid
    tags_input = tags.locator(".m2m-editor-input")
    assert tags_input.evaluate("el => el === document.activeElement")
    assert tags_input.get_attribute("aria-invalid") == "true"
    assert error.get_attribute("id") in tags_input.get_attribute("aria-describedby")
    assert dialog.is_visible()
    assert posted == []
    # Text that matches something does not claim that nothing matches
    tags_input.fill("pyth")
    dialog.locator(".row-edit-save").click()
    page.wait_for_function(
        "document.querySelector('[data-m2m=movie_tags] .m2m-editor-input-error')"
        ".textContent === 'Pick a suggestion or clear this box.'"
    )
    # Emptying a box clears its error
    tags_input.fill("")
    assert error.is_hidden()
    assert tags_input.get_attribute("aria-invalid") is None
    # Picking a suggestion clears it too
    topics.locator(".m2m-editor-input").fill("")
    m2m_type(page, topics, "Spa")
    topics.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    topics.locator(".m2m-chip-new").wait_for()
    assert topics.locator(".m2m-editor-input-error").is_hidden()
    assert posted == []
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert posted == ["/m2m/movies/1/-/update"]
    assert m2m_sql(m2m_create_server, "select * from movie_topics") == [[1, 1]]
    assert m2m_sql(m2m_create_server, "select count(*) from tags") == [[2]]


@pytest.mark.playwright
def test_m2m_leftover_search_text_blocks_insert_dialog_save(page, m2m_create_server):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('input[name="title"]').fill("Cube")
    tags = m2m_field(dialog, "movie_tags")
    posted = m2m_posts(page)
    m2m_type(page, tags, "No-match")
    page.keyboard.press("Escape")
    dialog.locator(".row-edit-save").click()
    error = tags.locator(".m2m-editor-input-error")
    error.wait_for()
    assert error.inner_text() == (
        'No tags row matches "No-match". Pick a suggestion, create it, or '
        "clear this box."
    )
    assert posted == []
    assert m2m_sql(m2m_create_server, "select count(*) from movies") == [[1]]
    # Clearing the box lets the row be saved
    tags.locator(".m2m-editor-input").fill("")
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert m2m_sql(m2m_create_server, "select title from movies order by id") == [
        ["Alien"],
        ["Cube"],
    ]
    assert m2m_sql(m2m_create_server, "select count(*) from tags") == [[2]]


@pytest.mark.playwright
def test_m2m_no_matching_rows_and_create_item(page, m2m_create_server):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    tags = m2m_field(dialog, "movie_tags")
    topics = m2m_field(dialog, "movie_topics")
    tags.locator(".m2m-chip").first.wait_for()
    # No create item for topics, which needs a weight
    m2m_type(page, topics, "zzz")
    topics_list = topics.locator(".datasette-autocomplete-list")
    assert topics_list.locator(".datasette-autocomplete-empty").inner_text() == (
        "No matching topics rows"
    )
    assert topics_list.locator(".datasette-autocomplete-action").count() == 0
    page.keyboard.press("Escape")
    topics.locator(".m2m-editor-input").fill("")
    # tags rows can be created
    m2m_type(page, tags, "No-match")
    tags_list = tags.locator(".datasette-autocomplete-list")
    tags_list.locator(".datasette-autocomplete-action").wait_for()
    assert tags_list.inner_text().split("\n") == [
        "No matching tags rows",
        '+ Create tags row "No-match"',
    ]
    # Enter alone does not create it: nothing is highlighted
    assert (
        tags.locator(".m2m-editor-input").get_attribute("aria-activedescendant") is None
    )
    # Not offered when a suggestion has exactly that label, ignoring case
    tags.locator(".m2m-editor-input").fill("")
    m2m_type(page, tags, "PYTHON")
    tags_list.locator(".datasette-autocomplete-option").first.wait_for()
    page.wait_for_timeout(300)
    assert tags_list.locator(".datasette-autocomplete-action").count() == 0
    # Offered after the matches when only some of the label matches
    tags.locator(".m2m-editor-input").fill("")
    m2m_type(page, tags, "pyt")
    tags_list.locator(".datasette-autocomplete-action").wait_for()
    assert tags_list.inner_text().split("\n") == [
        "python (1) linked",
        '+ Create tags row "pyt"',
    ]


@pytest.mark.playwright
def test_m2m_create_row_from_edit_dialog(page, m2m_create_server):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    tags = m2m_field(dialog, "movie_tags")
    tags.locator(".m2m-chip").first.wait_for()
    # With the keyboard
    m2m_type(page, tags, "No-match")
    tags.locator(".datasette-autocomplete-action").wait_for()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    new_chip = tags.locator(".m2m-chip-new")
    new_chip.wait_for()
    assert new_chip.locator(".m2m-chip-name").inner_text() == "No-match"
    assert new_chip.locator(".m2m-chip-badge").inner_text().lower() == "new"
    assert tags.locator(".m2m-editor-input").input_value() == ""
    assert tags.locator(".m2m-editor-message").inner_text() == (
        'A new tags row "No-match" will be created and linked when you save.'
    )
    # The same text again, with the mouse: still one chip
    m2m_type(page, tags, "No-match")
    tags.locator(".datasette-autocomplete-action").click()
    assert tags.locator(".m2m-chip-new").count() == 1
    assert "already going to be created" in (
        tags.locator(".m2m-editor-message").inner_text()
    )
    # Undo, and stage it again
    new_chip.locator(".m2m-chip-unadd").click()
    assert tags.locator(".m2m-chip-new").count() == 0
    m2m_type(page, tags, "No-match")
    tags.locator(".datasette-autocomplete-action").click()
    new_chip.wait_for()
    # A text primary key: the label is the key
    genres = m2m_field(dialog, "movie_genres")
    m2m_type(page, genres, "noir")
    genres.locator(".datasette-autocomplete-action").click()
    genres.locator(".m2m-chip-new").wait_for()
    # Nothing is written until the dialog is saved
    assert m2m_sql(m2m_create_server, "select count(*) from tags") == [[2]]
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert m2m_sql(m2m_create_server, "select * from tags order by id") == [
        [1, "python"],
        [2, "sqlite"],
        [3, "No-match"],
    ]
    assert m2m_sql(m2m_create_server, "select * from movie_tags order by 2") == [
        [1, 1],
        [1, 3],
    ]
    assert m2m_sql(m2m_create_server, "select * from movie_genres") == [[1, "noir"]]
    status = page.locator(".row-mutation-status").inner_text()
    assert "tags: created 1, added 1" in status


@pytest.mark.playwright
def test_m2m_create_row_from_insert_dialog_with_required_extra_column(
    page, m2m_create_server
):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('input[name="title"]').fill("Cube")
    tags = m2m_field(dialog, "movie_tags")
    m2m_type(page, tags, "cult")
    tags.locator(".datasette-autocomplete-action").click()
    tags.locator(".m2m-chip-new").wait_for()
    # movie_crew.job is required: the form for it opens first
    crew = m2m_field(dialog, "movie_crew")
    m2m_type(page, crew, "Kazan")
    crew.locator(".datasette-autocomplete-action").click()
    crew.locator(".m2m-chip-form").wait_for()
    assert crew.locator(".m2m-chip-form-heading").inner_text() == (
        "New people row Kazan"
    )
    page.keyboard.type("Director")
    page.keyboard.press("Enter")
    assert crew.locator(".m2m-chip-new .m2m-chip-name").inner_text() == "Kazan"
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert m2m_sql(
        m2m_create_server, "select * from movie_tags where movie_id = 2"
    ) == [[2, 3]]
    assert m2m_sql(m2m_create_server, "select name from tags where id = 3") == [
        ["cult"]
    ]
    assert m2m_sql(
        m2m_create_server,
        "select people.name, job from movie_crew join people on people.id = person_id",
    ) == [["Kazan", "Director"]]


@pytest.mark.playwright
def test_m2m_create_item_at_phone_width(browser, m2m_create_server):
    context = browser.new_context(
        viewport={"width": 390, "height": 664}, has_touch=True
    )
    page = context.new_page()
    try:
        page.goto(f"{m2m_create_server}m2m/movies")
        page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
        dialog = page.locator("#row-edit-dialog")
        # The last field, nearest the bottom of the dialog
        crew = m2m_field(dialog, "movie_crew")
        m2m_type(page, crew, "Somebody")
        action = crew.locator(".datasette-autocomplete-action")
        action.wait_for()
        # Inside the dialog's scrolling body, and inside the viewport
        box = action.bounding_box()
        body = dialog.locator(".row-edit-fields").first.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
        assert box["y"] >= body["y"] - 1
        assert box["y"] + box["height"] <= min(body["y"] + body["height"], 664) + 1
        action.tap()
        crew.locator(".m2m-chip-form").wait_for()
    finally:
        context.close()
