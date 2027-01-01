import json
import subprocess
import sys

import httpx2
import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import (
    find_free_port,
    wait_for_server,
)


def m2m_movie_references(m2m_server, movie_id):
    "Junction and other rows that point at a movie, by table"
    sql = (
        "select (select count(*) from movies where id = :id) as movies, "
        "(select count(*) from movie_genres where movie_id = :id) as movie_genres, "
        "(select count(*) from movie_actors where movie_id = :id) as movie_actors, "
        "(select count(*) from movie_crew where movie_id = :id) as movie_crew, "
        "(select count(*) from reviews where movie_id = :id) as reviews, "
        "(select count(*) from trailers where movie_id = :id) as trailers, "
        "(select count(*) from screenings where movie_id = :id) as screenings, "
        "(select count(*) from posters where movie_id = :id) as posters, "
        "(select count(*) from reviews) as all_reviews, "
        "(select count(*) from trailers) as all_trailers"
    )
    return httpx2.get(
        f"{m2m_server}m2m/-/query.json",
        params={"sql": sql, "id": movie_id, "_shape": "array"},
    ).json()[0]


MOVIE_1_REFERENCES = {
    "movies": 1,
    "movie_genres": 1,
    "movie_actors": 2,
    "movie_crew": 1,
    "reviews": 3,
    "trailers": 2,
    "screenings": 1,
    "posters": 1,
    "all_reviews": 3,
    "all_trailers": 2,
}


def open_m2m_delete_dialog(page, m2m_server, movie_id):
    page.goto(f"{m2m_server}m2m/movies?id={movie_id}")
    page.locator(f'tr[data-row="{movie_id}"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    dialog.wait_for()
    return dialog


def wait_for_delete_references(page):
    page.wait_for_function(
        "document.querySelector('#row-delete-dialog .row-delete-references')"
        " && !document.querySelector("
        "'#row-delete-dialog .row-delete-references-loading')"
    )


def visible_delete_options(dialog):
    return dialog.locator(
        ".row-delete-links-option:visible, .row-delete-data-option:visible"
    ).count()


MOVIE_1_DEFAULT_LABEL = "Delete row and 4 linked rows, clear 5 references"


@pytest.mark.playwright
def test_row_delete_dialog_lists_links_and_deletes_them(page, m2m_server):
    assert m2m_movie_references(m2m_server, 1) == MOVIE_1_REFERENCES
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    # One line, collapsed, that opens to a line per relationship
    linked = dialog.locator("details.row-delete-linked")
    assert linked.locator("summary").inner_text() == "Linked to 6 rows via 4 tables"
    assert linked.get_attribute("open") is None
    # Focus stays on the Delete button while it loads, which says what it
    # will do
    assert page.evaluate("document.activeElement.textContent") == (
        MOVIE_1_DEFAULT_LABEL
    )
    linked.locator("summary").click()
    assert dialog.locator(".row-delete-links li").all_inner_texts() == [
        "1 genres row via movie_genres",
        "2 people rows via movie_actors, including role",
        "1 people row via movie_crew, including job, department and credited",
        "2 users rows via reviews (3 reviews rows), including stars and body",
    ]
    # References that can't be cleared: a warning each, with a link and the
    # reason
    warnings = dialog.locator(".row-delete-warnings li")
    assert warnings.all_inner_texts() == [
        (
            "1 posters row references this row through movie_id, which you "
            "don't have permission to change, and will be left pointing at "
            "this deleted row's old ID."
        ),
        (
            "1 screenings row references this row through movie_id, which "
            "can't be blank, and will be left pointing at this deleted row's "
            "old ID."
        ),
    ]
    assert (
        warnings.nth(1).locator("a").get_attribute("href")
        == "/m2m/screenings?movie_id=1"
    )
    assert warnings.nth(1).locator("code").inner_text() == "movie_id"
    # What leaving a checkbox unticked does is said once, above them all
    assert dialog.locator("#row-delete-options-intro").inner_text() == (
        "Anything left unticked stays behind, pointing at this deleted row's " "old ID."
    )
    checkbox = dialog.get_by_role("checkbox", name="Also delete 4 linked rows")
    assert checkbox.is_checked()
    assert checkbox.get_attribute("aria-describedby") == (
        "row-delete-options-intro row-delete-links-note"
    )
    assert dialog.locator("#row-delete-links-note").inner_text() == (
        "1 movie_genres row, 2 movie_actors rows and 1 movie_crew row."
    )
    # reviews is configured, but its rows hold data of their own: a choice,
    # keeping them and clearing their movie_id by default
    group = dialog.get_by_role("group", name="3 reviews rows")
    assert group.locator("legend").inner_text() == (
        "3 reviews rows (each has its own stars and body)"
    )
    assert group.locator("label").all_inner_texts() == [
        "Keep them, and clear their movie_id",
        "Delete them",
        "Leave them pointing at this deleted row's old ID",
    ]
    assert group.get_by_role(
        "radio", name="Keep them, and clear their movie_id"
    ).is_checked()
    # trailers is an ordinary reference that can be cleared: ticked
    clear = dialog.get_by_role("checkbox", name="Clear movie_id in 2 trailers rows")
    assert clear.is_checked()
    assert dialog.locator("#row-delete-clear-note-0").inner_text() == (
        "The rows are kept, but will no longer say which movies row they "
        "belonged to."
    )
    # The notes are not live regions: they never change
    assert dialog.locator(".row-delete-links-note[aria-live]").count() == 0
    # The warning is part of the dialog's description
    assert dialog.get_attribute("aria-describedby") == "row-delete-message"
    assert dialog.locator("#row-delete-message .row-delete-links").count() == 1

    with page.expect_request("**/1/-/delete") as request:
        dialog.locator(".row-delete-confirm").click()
    assert json.loads(request.value.post_data) == {
        "delete_m2m": ["movie_genres", "movie_actors", "movie_crew"],
        "clear_references": ["reviews.movie_id", "trailers.movie_id"],
    }
    page.locator(
        ".row-mutation-status",
        has_text="Deleted row 1 and 4 links, cleared 5 references.",
    ).wait_for()
    page.locator('tr[data-row="1"]').wait_for(state="detached")
    assert m2m_movie_references(m2m_server, 1) == {
        **MOVIE_1_REFERENCES,
        "movies": 0,
        "movie_genres": 0,
        "movie_actors": 0,
        "movie_crew": 0,
        # Kept, no longer pointing at the movie
        "reviews": 0,
        "trailers": 0,
    }


@pytest.mark.playwright
def test_row_delete_dialog_rows_with_their_own_data(page, m2m_server):
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    confirm = dialog.locator(".row-delete-confirm")
    outcome = dialog.locator(".row-delete-outcome")
    notes = dialog.locator(".row-delete-options")
    notes_before = notes.inner_text()
    group = dialog.get_by_role("group", name="3 reviews rows")
    assert confirm.inner_text() == MOVIE_1_DEFAULT_LABEL
    # Delete them: they count as linked rows, and are not cleared
    group.get_by_role("radio", name="Delete them").check()
    assert confirm.inner_text() == "Delete row and 7 linked rows, clear 2 references"
    assert outcome.inner_text() == ("Delete row and 7 linked rows, clear 2 references.")
    # Leave them
    group.get_by_role("radio", name="Leave them pointing").check()
    assert confirm.inner_text() == "Delete row and 4 linked rows, clear 2 references"
    dialog.get_by_role("checkbox", name="Also delete 4 linked rows").uncheck()
    assert confirm.inner_text() == "Delete row, clear 2 references"
    dialog.get_by_role("checkbox", name="Clear movie_id in 2 trailers rows").uncheck()
    assert confirm.inner_text() == "Delete row"
    group.get_by_role("radio", name="Keep them, and clear their movie_id").check()
    assert confirm.inner_text() == "Delete row, clear 3 references"
    # The notes and labels say the same whatever is chosen
    assert notes.inner_text() == notes_before
    group.get_by_role("radio", name="Delete them").check()
    assert confirm.inner_text() == "Delete row and 3 linked rows"
    with page.expect_request("**/1/-/delete") as request:
        dialog.locator(".row-delete-confirm").click()
    assert json.loads(request.value.post_data) == {"delete_m2m": ["reviews"]}
    page.locator(
        ".row-mutation-status", has_text="Deleted row 1 and 3 links."
    ).wait_for()
    assert m2m_movie_references(m2m_server, 1) == {
        **MOVIE_1_REFERENCES,
        "movies": 0,
        "reviews": 0,
        "all_reviews": 0,
    }


@pytest.mark.playwright
def test_row_delete_dialog_unchecked_leaves_links(page, m2m_server):
    # From the row page, with Row actions
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    dialog.wait_for()
    wait_for_delete_references(page)
    checkbox = dialog.get_by_role("checkbox", name="Also delete 4 linked rows")
    note = dialog.locator("#row-delete-links-note")
    note_before = note.inner_text()
    confirm = dialog.locator(".row-delete-confirm")
    assert confirm.inner_text() == MOVIE_1_DEFAULT_LABEL
    checkbox.uncheck()
    dialog.get_by_role("checkbox", name="Clear movie_id in 2 trailers rows").uncheck()
    dialog.get_by_role("radio", name="Leave them pointing").check()
    assert note.inner_text() == note_before
    assert confirm.inner_text() == "Delete row"
    with page.expect_request("**/1/-/delete?_redirect_to_table=1") as request:
        dialog.locator(".row-delete-confirm").click()
    # Exactly the request the dialog sent before
    assert request.value.post_data is None
    page.wait_for_url(f"{m2m_server}m2m/movies")
    assert m2m_movie_references(m2m_server, 1) == {**MOVIE_1_REFERENCES, "movies": 0}


@pytest.mark.playwright
def test_row_delete_dialog_row_page_deletes_links(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    dialog.wait_for()
    wait_for_delete_references(page)
    dialog.locator(".row-delete-confirm").click()
    page.wait_for_url(f"{m2m_server}m2m/movies")
    assert (
        "Deleted row 1 (Alien) and 4 links, cleared 5 references"
        in page.locator(".message-info").inner_text()
    )
    references = m2m_movie_references(m2m_server, 1)
    assert (references["movie_actors"], references["trailers"]) == (0, 0)


@pytest.mark.playwright
def test_row_delete_dialog_linked_list_collapsed_by_default(page, m2m_server):
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    linked = dialog.locator("details.row-delete-linked")
    summary = linked.locator("summary")
    # Inside the dialog's description, collapsed, the lines not shown
    assert dialog.locator("#row-delete-message details.row-delete-linked").count() == 1
    assert linked.get_attribute("open") is None
    assert dialog.locator(".row-delete-links li").first.is_hidden()
    # The warnings about rows left dangling are never collapsed
    assert dialog.locator(".row-delete-warnings li").first.is_visible()
    # Opens with a click, or from the keyboard
    summary.click()
    assert linked.get_attribute("open") == ""
    assert dialog.locator(".row-delete-links li").nth(3).is_visible()
    summary.click()
    assert linked.get_attribute("open") is None
    summary.focus()
    page.keyboard.press("Enter")
    assert linked.get_attribute("open") == ""
    # Opening it changes nothing that would be deleted
    assert dialog.locator(".row-delete-confirm").inner_text() == (MOVIE_1_DEFAULT_LABEL)


def scrollable_regions_in_delete_dialog(page):
    return page.evaluate(
        """() => [...document.querySelectorAll('#row-delete-dialog, #row-delete-dialog *')]
        .filter(el => {
            const style = getComputedStyle(el);
            return /(auto|scroll)/.test(style.overflowY)
                && el.scrollHeight > el.clientHeight + 1;
        })
        .map(el => el.className)"""
    )


@pytest.mark.playwright
@pytest.mark.parametrize("height", [844, 600])
def test_row_delete_dialog_options_scroll_into_view_on_a_phone(
    page, m2m_server, height
):
    page.set_viewport_size({"width": 390, "height": height})
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    # Measure after the dialog's opening animation
    dialog.evaluate(
        "d => Promise.all(d.getAnimations({subtree: true}).map(a => a.finished))"
    )
    # Open the list too, so there is the most to scroll past
    dialog.locator(".row-delete-linked-summary").click()
    # One scrolling area at most: the body, with the options inside it
    regions = scrollable_regions_in_delete_dialog(page)
    assert regions in ([], ["row-delete-body"])
    if height == 600:
        assert regions == ["row-delete-body"]
    assert dialog.locator(".row-delete-body .row-delete-options").count() == 1
    body = dialog.locator(".row-delete-body").bounding_box()
    footer = dialog.locator(".modal-footer").bounding_box()
    dialog_box = dialog.bounding_box()
    assert footer["y"] + footer["height"] <= height
    # Every control and note can be scrolled into view above the buttons,
    # and none is cut off at the sides
    for selector in (
        "#row-delete-options-intro",
        "#row-delete-links-note",
        ".row-delete-data-option label >> nth=2",
        ".row-delete-clear-checkbox",
        "#row-delete-clear-note-0",
    ):
        locator = dialog.locator(selector)
        locator.evaluate("el => el.scrollIntoView({block: 'nearest'})")
        box = locator.bounding_box()
        assert box["y"] >= body["y"] - 1
        assert box["y"] + box["height"] <= body["y"] + body["height"] + 1
        assert box["x"] >= dialog_box["x"]
        assert box["x"] + box["width"] <= dialog_box["x"] + dialog_box["width"]
        # The buttons have not moved
        assert dialog.locator(".modal-footer").bounding_box() == footer
    # The longest Delete label fits, with Cancel, inside the dialog
    dialog.get_by_role("radio", name="Delete them").check()
    assert dialog.locator(".row-delete-confirm").inner_text() == (
        "Delete row and 7 linked rows, clear 2 references"
    )
    box = dialog.bounding_box()
    for selector in (".row-delete-cancel", ".row-delete-confirm"):
        button = dialog.locator(selector)
        button_box = button.bounding_box()
        assert button_box["x"] >= box["x"]
        assert button_box["x"] + button_box["width"] <= box["x"] + box["width"]
        assert button_box["y"] + button_box["height"] <= box["y"] + box["height"]
        assert page.evaluate(
            "el => el.scrollWidth <= el.clientWidth", button.element_handle()
        )


@pytest.mark.playwright
def test_row_delete_dialog_counts_a_self_link_once(page, m2m_server):
    page.goto(f"{m2m_server}m2m/people?id=5")
    page.locator('tr[data-row="5"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    wait_for_delete_references(page)
    summary = dialog.locator(".row-delete-linked-summary")
    assert summary.inner_text() == "Linked to 5 rows via 2 tables"
    summary.click()
    assert dialog.locator(".row-delete-links li").all_inner_texts() == [
        "2 people rows via follows (followed_id)",
        "2 people rows via follows (follower_id)",
        "1 movies row via movie_actors, including role",
    ]
    # (5, 5), (5, 6) and (7, 5): three follows rows, not four
    checkbox = dialog.get_by_role("checkbox", name="Also delete 4 linked rows")
    assert checkbox.is_checked()
    assert dialog.locator("#row-delete-links-note").inner_text() == (
        "3 follows rows and 1 movie_actors row."
    )
    assert (
        dialog.locator(".row-delete-confirm").inner_text()
        == "Delete row and 4 linked rows"
    )
    with page.expect_response("**/5/-/delete") as response:
        dialog.locator(".row-delete-confirm").click()
    assert response.value.json()["m2m_deleted"] == {
        "movie_actors": 1,
        "follows.followed_id": 2,
        "follows.follower_id": 1,
    }


@pytest.mark.playwright
def test_m2m_repeatable_junction_relationship_has_no_link_field(page, m2m_server):
    # reviews is detected on users, but it is a repeatable junction table,
    # and not configured there: shown, with no link
    # field and no links deleted with the row
    page.goto(f"{m2m_server}m2m/users")
    page.locator('th[data-m2m="reviews"]').wait_for()
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('input[name="name"]').wait_for()
    page.wait_for_timeout(200)
    assert dialog.locator(".row-edit-m2m-field").count() == 0
    page.keyboard.press("Escape")
    dialog.wait_for(state="hidden")
    page.locator('tr[data-row="1"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    wait_for_delete_references(page)
    # An ordinary reference, which is never deleted, but can be cleared
    assert dialog.locator(".row-delete-links li").count() == 0
    assert dialog.locator(".row-delete-warnings li").count() == 0
    assert dialog.locator(".row-delete-references").is_hidden()
    clear = dialog.get_by_role("checkbox", name="Clear user_id in 2 reviews rows")
    assert clear.is_checked()
    assert dialog.locator("#row-delete-clear-note-0").inner_text() == (
        "The rows are kept, but will no longer say which users row they " "belonged to."
    )
    # With only one checkbox, the sentence above it is about that one
    assert dialog.locator("#row-delete-options-intro").inner_text() == (
        "If the box below is left unticked, those rows keep pointing at this "
        "deleted row's old ID."
    )
    confirm = dialog.locator(".row-delete-confirm")
    assert confirm.inner_text() == "Delete row, clear 2 references"
    clear.uncheck()
    assert confirm.inner_text() == "Delete row"
    assert dialog.locator(".row-delete-outcome").inner_text() == "Delete row."
    clear.check()
    with page.expect_response("**/1/-/delete") as response:
        confirm.click()
    assert json.loads(response.value.request.post_data) == {
        "clear_references": ["reviews.user_id"]
    }
    assert response.value.json()["references_cleared"] == {"reviews.user_id": 2}
    page.locator(
        ".row-mutation-status", has_text="Deleted row 1, cleared 2 references."
    ).wait_for()


@pytest.fixture
def m2m_hidden_junction_server(tmp_path):
    # posts shows only post_cats: post_tags and post_refs are plain junction
    # tables hidden by the m2m configuration, and the anonymous
    # actor cannot delete post_refs rows
    db_path = tmp_path / "hidden.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table posts (id integer primary key, title text);
        create table tags (id integer primary key, name text);
        create table cats (id integer primary key, name text);
        create table post_tags (
            id integer primary key,
            post_id integer references posts(id),
            tag_id integer references tags(id)
        );
        create table post_refs (
            id integer primary key,
            post_id integer references posts(id),
            ref_id integer references posts(id)
        );
        create table post_cats (
            post_id integer references posts(id),
            cat_id integer references cats(id),
            primary key (post_id, cat_id)
        );
        create table comments (
            id integer primary key,
            post_id integer references posts(id),
            body text
        );
        insert into posts values (1, 'One'), (2, 'Two');
        insert into tags values (1, 'a'), (2, 'b');
        insert into cats values (1, 'x');
        insert into post_tags (post_id, tag_id) values (1, 1), (1, 2);
        insert into post_refs (post_id, ref_id) values (1, 2);
        insert into post_cats values (1, 1);
        insert into comments (post_id, body) values (1, 'Hi');
        """)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "hidden": {
                        "permissions": {"update-row": True, "delete-row": True},
                        "tables": {
                            "posts": {"m2m": ["post_cats"]},
                            "post_refs": {"permissions": {"delete-row": False}},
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


@pytest.mark.playwright
@pytest.mark.parametrize("m2m_unavailable", (False, True))
def test_row_delete_dialog_hidden_junction_is_deleted_not_cleared(
    page, m2m_hidden_junction_server, m2m_unavailable
):
    # A junction table that the m2m extra does not list, because the m2m
    # configuration hides it, or because relationships could not be worked
    # out at all (m2m_error), is still offered as linked rows to delete,
    # never as a foreign key to clear
    server = m2m_hidden_junction_server
    if m2m_unavailable:

        def degrade(route):
            response = route.fetch()
            data = response.json()
            data["m2m"] = {}
            data["m2m_error"] = "Could not detect many-to-many relationships"
            route.fulfill(response=response, json=data)

        page.route(lambda url: "_extra=m2m" in url, degrade)
    page.goto(f"{server}hidden/posts?id=1")
    page.locator('tr[data-row="1"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    wait_for_delete_references(page)
    # post_cats (1 row) and post_tags (2 rows); comments is an ordinary
    # reference, so it can still be cleared
    assert dialog.locator(".row-delete-links-checkbox-label").inner_text() == (
        "Also delete 3 linked rows"
    )
    assert dialog.locator(".row-delete-links-checkbox").is_checked()
    assert [
        checkbox.get_attribute("value")
        for checkbox in dialog.locator(".row-delete-clear-checkbox").all()
    ] == ["comments.post_id"]
    # post_refs rows cannot be deleted by this actor: a warning, no Clear
    left = dialog.locator(".row-delete-links-left li").all_inner_texts()
    assert len(left) == 1 and "via post_refs" in left[0]
    with page.expect_request(
        lambda request: request.method == "POST" and "/-/delete" in request.url
    ) as request:
        dialog.locator(".row-delete-confirm").click()
    body = json.loads(request.value.post_data)
    assert sorted(body["delete_m2m"]) == ["post_cats", "post_tags"]
    assert body["clear_references"] == ["comments.post_id"]
    dialog.wait_for(state="hidden")
    counts = httpx2.get(
        f"{server}hidden/-/query.json",
        params={
            "sql": "select (select count(*) from post_tags) as post_tags, "
            "(select count(*) from post_refs where post_id = 1) as post_refs",
            "_shape": "array",
        },
    ).json()[0]
    assert counts == {"post_tags": 0, "post_refs": 1}


@pytest.mark.playwright
def test_row_delete_dialog_junction_unknown_clears_are_unticked(
    page, m2m_hidden_junction_server
):
    # When the server could not work out which tables are junction tables,
    # a junction table's foreign key arrives as an ordinary reference.
    # Clearing it would leave junction rows with a null key, so no Clear
    # checkbox starts ticked
    server = m2m_hidden_junction_server

    def degrade(route):
        response = route.fetch()
        data = response.json()
        data["m2m"] = {}
        data["m2m_error"] = "Could not detect many-to-many relationships"
        for item in data["foreign_key_details"]:
            item.update(
                {
                    "junction": False,
                    "m2m": None,
                    "m2m_table": None,
                    "m2m_column": None,
                    "junction_kind": None,
                    "can_remove": None,
                    "junction_unknown": True,
                }
            )
        route.fulfill(response=response, json=data)

    page.route(lambda url: "_extra=m2m" in url, degrade)
    page.goto(f"{server}hidden/posts?id=1")
    page.locator('tr[data-row="1"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    wait_for_delete_references(page)
    checkboxes = dialog.locator(".row-delete-clear-checkbox")
    values = [checkbox.get_attribute("value") for checkbox in checkboxes.all()]
    assert "post_tags.post_id" in values and "comments.post_id" in values
    assert not any(checkbox.is_checked() for checkbox in checkboxes.all())
    # The note is the usual one
    assert "will no longer say which posts row" in (
        dialog.locator(".row-delete-clear-option").first.inner_text()
    )
    # Only what the user ticks is cleared
    dialog.locator('.row-delete-clear-checkbox[value="comments.post_id"]').check()
    with page.expect_request(
        lambda request: request.method == "POST" and "/-/delete" in request.url
    ) as request:
        dialog.locator(".row-delete-confirm").click()
    body = json.loads(request.value.post_data)
    assert body["clear_references"] == ["comments.post_id"]
    dialog.wait_for(state="hidden")


@pytest.mark.playwright
def test_row_delete_dialog_with_nothing_pointing_at_the_row(page, m2m_server):
    response = httpx2.post(
        f"{m2m_server}m2m/movies/-/insert",
        json={"row": {"id": 3, "title": "Cube"}},
    )
    assert response.status_code == 201, response.text
    dialog = open_m2m_delete_dialog(page, m2m_server, 3)
    wait_for_delete_references(page)
    assert dialog.locator(".row-delete-references").is_hidden()
    assert visible_delete_options(dialog) == 0
    assert dialog.locator(".row-delete-options-intro").is_hidden()
    assert dialog.locator(".row-delete-message").inner_text() == (
        "Cube\n\nThis can't be undone."
    )
    assert dialog.locator(".row-delete-confirm").inner_text() == "Delete row"


@pytest.mark.playwright
def test_row_delete_dialog_lookup_failure_still_deletes(page, m2m_server):
    page.route("**/m2m/movies/1.json?*", lambda route: route.abort())
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    dialog.locator(".row-delete-warning").wait_for()
    assert dialog.locator(".row-delete-warning").inner_text() == (
        "Links and references to this row could not be checked. Deleting it "
        "may leave rows in other tables pointing at this deleted row's old ID."
    )
    assert visible_delete_options(dialog) == 0
    # Nothing to say about links it could not check
    assert dialog.locator(".row-delete-confirm").inner_text() == "Delete"
    with page.expect_request("**/1/-/delete") as request:
        dialog.locator(".row-delete-confirm").click()
    # Neither delete_m2m nor clear_references
    assert request.value.post_data is None
    page.locator(".row-mutation-status", has_text="Deleted row 1.").wait_for()
    assert m2m_movie_references(m2m_server, 1) == {**MOVIE_1_REFERENCES, "movies": 0}


@pytest.mark.playwright
@pytest.mark.parametrize("lookup", ("succeeds", "fails"))
def test_row_delete_dialog_cannot_confirm_before_lookup(page, m2m_server, lookup):
    # Confirming before the lookup returns would send no body, deleting the
    # row and leaving its links behind
    held = []
    page.route("**/m2m/movies/1.json?*", lambda route: held.append(route))
    deletes = []
    page.on(
        "request",
        lambda request: deletes.append(request) if "/-/delete" in request.url else None,
    )
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    while not held:
        page.wait_for_timeout(20)
    confirm = dialog.locator(".row-delete-confirm")
    # The loading state, with the Delete button focused but unavailable
    dialog.locator(".row-delete-references-loading").wait_for()
    assert confirm.get_attribute("aria-disabled") == "true"
    assert page.evaluate(
        "document.activeElement === document.querySelector('.row-delete-confirm')"
    )
    page.keyboard.press("Enter")
    # Playwright's click() waits for an aria-disabled button to be enabled
    confirm.dispatch_event("click")
    page.wait_for_timeout(300)
    assert deletes == []
    assert dialog.is_visible()
    assert m2m_movie_references(m2m_server, 1) == MOVIE_1_REFERENCES
    # Cancel still works while it loads
    assert dialog.locator(".row-delete-cancel").is_enabled()
    if lookup == "fails":
        held[0].abort()
        dialog.locator(".row-delete-warning").wait_for()
        expected_label = "Delete"
    else:
        held[0].continue_()
        wait_for_delete_references(page)
        expected_label = MOVIE_1_DEFAULT_LABEL
    page.wait_for_function(
        "!document.querySelector('.row-delete-confirm')"
        ".hasAttribute('aria-disabled')"
    )
    # Focus has not moved, and screen readers are told it can now be used
    assert page.evaluate(
        "document.activeElement === document.querySelector('.row-delete-confirm')"
    )
    assert confirm.inner_text() == expected_label
    assert dialog.locator(".row-delete-outcome").inner_text() == expected_label + "."
    with page.expect_request("**/1/-/delete*") as request:
        page.keyboard.press("Enter")
    if lookup == "fails":
        # The documented behaviour when the lookup fails: no link options
        assert request.value.post_data is None
    else:
        assert json.loads(request.value.post_data)["delete_m2m"] == [
            "movie_genres",
            "movie_actors",
            "movie_crew",
        ]
    assert len(deletes) == 1


@pytest.mark.playwright
@pytest.mark.parametrize("counts", ("capped", "timed_out"))
def test_row_delete_dialog_capped_and_uncounted_references(page, m2m_server, counts):
    # foreign_key_tables counts stop at 10,000, and are all null if counting
    # times out. The dialog joins them to foreign_key_details.
    def rewrite(route):
        response = route.fetch()
        data = response.json()
        assert "foreign_key_details" in data
        for item in data["foreign_key_tables"]:
            if counts == "capped":
                if item["count"]:
                    item["count"] = 10000
                    item["count_capped"] = True
            else:
                item["count"] = None
                item["count_capped"] = False
        route.fulfill(response=response, json=data)

    page.route(
        lambda url: "/m2m/movies/1.json" in url and "foreign_key_tables" in url,
        rewrite,
    )
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    linked = dialog.locator("details.row-delete-linked")
    assert linked.locator("summary").inner_text() == "Linked to 6 rows via 4 tables"
    linked.locator("summary").click()
    links = dialog.locator(".row-delete-links li").all_inner_texts()
    warnings = dialog.locator(".row-delete-warnings li").all_inner_texts()
    clear = dialog.locator(".row-delete-clear-checkbox")
    assert clear.count() == 1
    assert clear.get_attribute("value") == "trailers.movie_id"
    assert clear.is_checked()
    assert dialog.get_by_role(
        "checkbox", name="Clear movie_id in all trailers rows that reference it"
    ).is_checked()
    if counts == "capped":
        assert links == [
            "1 genres row via movie_genres (10,000+ movie_genres rows)",
            (
                "2 people rows via movie_actors (10,000+ movie_actors rows), "
                "including role"
            ),
            (
                "1 people row via movie_crew (10,000+ movie_crew rows), including "
                "job, department and credited"
            ),
            (
                "2 users rows via reviews (10,000+ reviews rows), including stars "
                "and body"
            ),
        ]
        assert warnings == [
            (
                "10,000+ posters rows reference this row through movie_id, which "
                "you don't have permission to change, and will be left pointing "
                "at this deleted row's old ID."
            ),
            (
                "10,000+ screenings rows reference this row through movie_id, "
                "which can't be blank, and will be left pointing at this deleted "
                "row's old ID."
            ),
        ]
        assert dialog.locator(".row-delete-links-checkbox-label").inner_text() == (
            "Also delete all linked rows"
        )
        assert dialog.locator("#row-delete-links-note").inner_text() == (
            "All its movie_genres rows, all its movie_actors rows and all its "
            "movie_crew rows."
        )
        assert dialog.locator(".row-delete-confirm").inner_text() == (
            "Delete row and all linked rows, clear all references"
        )
    else:
        # The m2m extra still counts the related rows
        assert links == [
            "1 genres row via movie_genres",
            "2 people rows via movie_actors, including role",
            "1 people row via movie_crew, including job, department and credited",
            "2 users rows via reviews, including stars and body",
        ]
        assert warnings == [
            (
                "posters rows may reference this row through movie_id, which you "
                "don't have permission to change, and would be left pointing at "
                "this deleted row's old ID. They could not be counted."
            ),
            (
                "screenings rows may reference this row through movie_id, which "
                "can't be blank, and would be left pointing at this deleted row's "
                "old ID. They could not be counted."
            ),
        ]
        assert dialog.locator(".row-delete-links-checkbox-label").inner_text() == (
            "Also delete 4 linked rows"
        )
        assert dialog.locator(".row-delete-confirm").inner_text() == (
            "Delete row and 4 linked rows, clear all references"
        )
        # reviews can link the same pair of rows twice, so the 2 users the
        # m2m extra counted do not say how many reviews rows there are
        legend = dialog.locator(".row-delete-data-legend")
        assert legend.inner_text() == (
            "All its reviews rows (each has its own stars and body)"
        )
        dialog.get_by_role("radio", name="Delete them").check()
        assert dialog.locator(".row-delete-confirm").inner_text() == (
            "Delete row and all linked rows, clear all references"
        )
        dialog.get_by_role("radio", name="Keep them").check()
    with page.expect_request("**/1/-/delete") as request:
        dialog.locator(".row-delete-confirm").click()
    assert json.loads(request.value.post_data) == {
        "delete_m2m": ["movie_genres", "movie_actors", "movie_crew"],
        "clear_references": ["reviews.movie_id", "trailers.movie_id"],
    }
