import json
import urllib.parse

import httpx2
import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import (
    expect,
    m2m_dialog,
    m2m_posts,
    m2m_sql,
)


def m2m_linked(m2m_server, path):
    return [
        item["value"]
        for item in httpx2.get(f"{m2m_server}m2m/movies/{path}.json?_extra=m2m").json()[
            "m2m"
        ]["movie_genres"]["rows"][path]["items"]
    ]


@pytest.mark.playwright
def test_m2m_row_page_edit_dialog_stages_and_saves(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    genres.locator(".m2m-chip").first.wait_for()
    genres.locator(".m2m-editor-input").click()
    page.keyboard.type("com")
    genres.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    new_chip = genres.locator(".m2m-chip-new")
    new_chip.wait_for()
    # genres is labelled by its name column
    assert new_chip.inner_text().startswith("Comedy")
    # Adding one that is already linked is a visible no-op
    page.keyboard.type("hor")
    option = genres.locator(".datasette-autocomplete-option").first
    option.wait_for()
    assert "linked" in option.inner_text()
    page.keyboard.press("Enter")
    assert "already linked" in genres.locator(".m2m-editor-message").inner_text()
    assert genres.locator(".m2m-chip-new").count() == 1
    # Remove, undo (focus stays on the chip), remove again
    genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-remove").click()
    assert page.evaluate("document.activeElement.dataset.chipAction") == "undo"
    genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-undo").click()
    genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-remove").click()
    assert "1 to add, 1 to remove" in genres.locator(".m2m-editor-summary").inner_text()
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    # The row page reloads, with the new links in Related rows
    section = page.locator('.row-m2m-relationship[data-m2m="movie_genres"]')
    assert section.locator(".m2m-item").all_inner_texts() == ["Comedy"]
    assert m2m_linked(m2m_server, "1") == ["comedy"]


@pytest.mark.playwright
def test_m2m_row_edit_dialog_saves_row_and_links(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    # 300 linked, 20 shown, more on request
    assert actors.locator(".m2m-chip").count() == 20
    assert "300 linked" in actors.locator(".m2m-editor-summary").inner_text()
    actors.locator(".m2m-editor-more").click()
    page.wait_for_function(
        "document.querySelectorAll('[data-m2m=movie_actors] .m2m-chip').length == 70"
    )
    dialog.locator('input[name="title"]').fill("Brazil (1985)")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    genres.locator(".m2m-editor-input").click()
    page.keyboard.type("dram")
    genres.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    genres.locator(".m2m-chip-new").wait_for()
    posted = []
    page.on(
        "request",
        lambda request: request.method == "POST"
        and posted.append(
            (urllib.parse.urlparse(request.url).path, json.loads(request.post_data))
        ),
    )
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert m2m_linked(m2m_server, "2") == ["drama"]
    row = page.locator('tr[data-row="2"]')
    assert "Brazil (1985)" in row.inner_text()
    assert row.locator('td[data-m2m="movie_genres"] .m2m-item').all_inner_texts() == [
        "Drama"
    ]
    # One request for the row and its links, with only the changed
    # relationship
    assert posted == [
        (
            "/m2m/movies/2/-/update",
            {
                "return": True,
                "update": {"title": "Brazil (1985)"},
                "m2m": {"movie_genres": {"add": ["drama"]}},
            },
        )
    ]
    assert page.locator(".row-mutation-status").inner_text() == (
        "Updated row 2. genres: added 1."
    )


@pytest.mark.playwright
def test_m2m_editor_filter_keeps_staged_changes_visible(page, m2m_server):
    # Movie 2 has 300 actors, shown from Person 300 down. Persons 250 and 251
    # are only found by filtering; changes staged on them stay in view once
    # the filter is cleared, and the summary matches what is shown
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    assert actors.locator(".m2m-chip[data-key='250']").count() == 0
    filter_input = actors.locator(".m2m-editor-filter-input")
    filter_input.fill("Person 25")
    filter_input.press("Enter")
    actors.locator(".m2m-chip[data-key='250']").wait_for()
    actors.locator(".m2m-chip[data-key='250'] .m2m-chip-remove").click()
    actors.locator(".m2m-chip[data-key='251'] .m2m-chip-edit").click()
    actors.locator(".m2m-chip-form input[name=role]").fill("Cameo")
    page.keyboard.press("Enter")
    actors.locator(".m2m-chip-edited[data-key='251']").wait_for()
    summary = actors.locator(".m2m-editor-summary")
    assert "1 to remove, 1 to change" in summary.inner_text()

    # A filter that matches neither of them
    filter_input.fill("Person 30")
    filter_input.press("Enter")
    actors.locator(".m2m-chip[data-key='252']").wait_for(state="detached")
    for state in ("filtered", "cleared"):
        if state == "cleared":
            filter_input.fill("")
            filter_input.press("Enter")
            actors.locator(".m2m-chip[data-key='300']").wait_for()
        removed = actors.locator(".m2m-chip[data-key='250']")
        edited = actors.locator(".m2m-chip[data-key='251']")
        assert removed.is_visible(), state
        assert "m2m-chip-removed" in removed.get_attribute("class"), state
        assert edited.is_visible(), state
        assert "m2m-chip-edited" in edited.get_attribute("class"), state
        assert "1 to remove, 1 to change" in summary.inner_text(), state
        # Each shown once
        assert actors.locator(".m2m-chip[data-key='250']").count() == 1
    # Undo still works on a chip that is only shown because it is staged
    actors.locator(".m2m-chip[data-key='251'] .m2m-chip-unedit").click()
    assert actors.locator(".m2m-chip[data-key='251']").count() == 0
    assert "1 to remove" in summary.inner_text()
    assert "to change" not in summary.inner_text()

    posted = []
    page.on(
        "request",
        lambda request: request.method == "POST"
        and posted.append(json.loads(request.post_data)),
    )
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert posted == [{"return": True, "m2m": {"movie_actors": {"remove": [250]}}}]


@pytest.mark.playwright
def test_m2m_editor_shows_m2m_through_error(page, m2m_server):
    # The extra column values of the next page could not be read: the field
    # says so rather than showing chips without them
    def degrade(route):
        response = route.fetch()
        data = response.json()
        data["m2m_through"] = {}
        data["m2m_through_error"] = (
            "Could not read the junction rows for m2m_through: it took too long"
        )
        route.fulfill(response=response, json=data)

    page.route(lambda url: "_extra=m2m_through" in url, degrade)
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    actors.locator(".m2m-editor-more").click()
    message = actors.locator(".m2m-editor-message-error")
    message.wait_for()
    assert message.inner_text() == (
        "Could not load more links: Could not read the junction rows for "
        "m2m_through: it took too long"
    )
    assert actors.locator(".m2m-chip").count() == 20
    filter_input = actors.locator(".m2m-editor-filter-input")
    filter_input.fill("Person 25")
    filter_input.press("Enter")
    expect(message).to_contain_text("Could not filter links: Could not read")


CONTRAST_JS = """
(element) => {
    function rgb(value) {
        const parts = value.match(/[\\d.]+/g).map(Number);
        return {rgb: parts.slice(0, 3), alpha: parts.length > 3 ? parts[3] : 1};
    }
    function luminance([r, g, b]) {
        const [R, G, B] = [r, g, b].map((c) => {
            c = c / 255;
            return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * R + 0.7152 * G + 0.0722 * B;
    }
    let node = element;
    let background = null;
    while (node) {
        const color = rgb(getComputedStyle(node).backgroundColor);
        if (color.alpha > 0) {
            background = color.rgb;
            break;
        }
        node = node.parentElement;
    }
    const style = getComputedStyle(element);
    const foreground = rgb(style.color).rgb;
    const [a, b] = [luminance(foreground), luminance(background || [255, 255, 255])];
    return {
        color: style.color,
        outline: `${style.outlineStyle} ${style.outlineWidth}`,
        contrast: (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05),
    };
}
"""


@pytest.mark.playwright
def test_m2m_editor_show_more_readable_on_hover_and_focus(page, m2m_server):
    # The link-style "Show 50 more" button stays readable on the white dialog
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    more = actors.locator(".m2m-editor-more")
    more.hover()
    hovered = more.evaluate(CONTRAST_JS)
    assert hovered["contrast"] >= 4.5, hovered
    page.mouse.move(0, 0)
    # Focus from the keyboard, so the focus ring shows
    more.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    assert more.evaluate(
        "e => e === document.activeElement && e.matches(':focus-visible')"
    )
    focused = more.evaluate(CONTRAST_JS)
    assert focused["contrast"] >= 4.5, focused
    assert focused["outline"] == "solid 2px"


@pytest.mark.playwright
@pytest.mark.parametrize("outcome", ("success", "failure"))
def test_m2m_editor_disabled_while_saving(page, m2m_server, outcome):
    # Nothing can be changed between pressing Save and the response: such
    # a change would not be sent, and would be lost on success
    held = []
    page.route("**/-/update", lambda route: held.append(route))
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    actors.locator(".m2m-chip[data-key='300'] .m2m-chip-remove").click()
    dialog.locator(".row-edit-save").click()
    while not held:
        page.wait_for_timeout(50)
    controls = actors.locator("button, input")
    assert controls.count() > 5
    for i in range(controls.count()):
        control = controls.nth(i)
        assert control.is_disabled(), control.evaluate("node => node.outerHTML")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    assert genres.locator(".m2m-editor-input").is_disabled()
    body = json.loads(held[0].request.post_data)
    assert body["m2m"] == {"movie_actors": {"remove": [300]}}
    if outcome == "failure":
        held[0].fulfill(
            status=400,
            json={"ok": False, "errors": ["m2m.movie_actors: Nope"], "status": 400},
        )
        actors.locator(".m2m-editor-message-error").wait_for()
        # Everything is still staged, and can be changed again
        assert actors.locator(".m2m-chip-removed[data-key='300']").count() == 1
        assert actors.locator(".m2m-chip[data-key='299'] .m2m-chip-remove").is_enabled()
        assert actors.locator(".m2m-editor-filter-input").is_enabled()
        assert actors.locator(".m2m-editor-more").is_enabled()
        assert genres.locator(".m2m-editor-input").is_enabled()
        assert "m2m-editor-busy" not in actors.locator(".m2m-editor").get_attribute(
            "class"
        )
    else:
        held[0].continue_()
        dialog.wait_for(state="hidden")
        assert page.locator(".row-mutation-status").inner_text() == (
            "Updated row 2. people: removed 1."
        )


@pytest.mark.playwright
@pytest.mark.parametrize("action", ("choose", "escape"))
def test_autocomplete_late_response_does_not_reopen(page, m2m_server, action):
    # A search response that arrives after a choice, or after the box was
    # cleared or the list closed, must not open the list again, where a
    # second Enter would pick another row
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    genres.locator(".m2m-chip").first.wait_for()
    listbox = genres.locator(".datasette-autocomplete-list")
    genres.locator(".m2m-editor-input").click()
    page.keyboard.type("d")
    genres.locator(".datasette-autocomplete-option").first.wait_for()
    held = []
    page.route("**/-/autocomplete*", lambda route: held.append(route))
    page.keyboard.type("r")
    while not held:
        page.wait_for_timeout(20)
    if action == "choose":
        page.keyboard.press("Enter")
        genres.locator(".m2m-chip-new").wait_for()
    else:
        page.keyboard.press("Escape")
    assert listbox.is_hidden()
    for route in held:
        route.continue_()
    page.unroute("**/-/autocomplete*")
    page.wait_for_timeout(500)
    assert listbox.is_hidden(), action
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    assert genres.locator(".m2m-chip-new").count() == (1 if action == "choose" else 0)


@pytest.mark.playwright
def test_autocomplete_late_response_after_clearing(page, m2m_server):
    # The filter form's related table value box: clearing it while a search
    # is on its way leaves the list closed
    page.goto(f"{m2m_server}m2m/movies")
    page.locator(
        "select.filter-column, select[name^=_filter_column]"
    ).first.select_option("_m2m.movie_genres")
    wrapper = page.locator("datasette-autocomplete.filter-value-relation")
    wrapper.wait_for()
    box = wrapper.locator("input.filter-value")
    listbox = wrapper.locator(".datasette-autocomplete-list")
    box.click()
    page.keyboard.type("d")
    wrapper.locator(".datasette-autocomplete-option").first.wait_for()
    held = []
    page.route("**/-/autocomplete*", lambda route: held.append(route))
    page.keyboard.type("r")
    while not held:
        page.wait_for_timeout(20)
    box.fill("")
    page.wait_for_timeout(300)
    assert listbox.is_hidden()
    for route in held:
        route.continue_()
    page.unroute("**/-/autocomplete*")
    page.wait_for_timeout(500)
    assert listbox.is_hidden()
    # The element removed while a search is pending: no list, and nothing
    # left listening for resizes
    page.keyboard.type("d")
    held.clear()
    page.route("**/-/autocomplete*", lambda route: held.append(route))
    while not held:
        page.wait_for_timeout(20)
    page.evaluate("""() => {
        const element = document.querySelector('datasette-autocomplete.filter-value-relation');
        window.__removedAutocomplete = element;
        element.remove();
    }""")
    for route in held:
        route.continue_()
    page.unroute("**/-/autocomplete*")
    page.wait_for_timeout(500)
    assert page.evaluate("""() => window.__removedAutocomplete.listbox.hidden
        && !window.__removedAutocomplete.listening""")


@pytest.mark.playwright
def test_m2m_row_edit_dialog_failure_saves_nothing(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    genres.locator(".m2m-chip").first.wait_for()
    dialog.locator('input[name="title"]').fill("Alien (1979)")
    genres.locator(".m2m-editor-input").click()
    page.keyboard.type("dram")
    genres.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    genres.locator(".m2m-chip-new").wait_for()
    genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-remove").click()
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip[data-key='1'] .m2m-chip-edit").click()
    actors.locator(".m2m-chip-form input[name=role]").fill("Star")
    page.keyboard.press("Enter")

    # The server refuses the request: one of the values it is sent does not
    # exist, so the valid changes are not saved either
    def add_missing_genre(route):
        body = json.loads(route.request.post_data)
        body["m2m"]["movie_genres"]["add"].append("missing")
        route.continue_(post_data=json.dumps(body))

    page.route("**/movies/1/-/update*", add_missing_genre)
    posted = m2m_posts(page)
    dialog.locator(".row-edit-save").click()
    error = dialog.locator(".row-edit-error")
    error.wait_for()
    assert posted == ["/m2m/movies/1/-/update"]
    assert error.inner_text() == (
        "Could not save genres via movie_genres: Values not found in "
        'genres.slug: "missing"'
    )
    # Next to the relationship too
    assert genres.locator(".m2m-editor-message").inner_text() == (
        'Values not found in genres.slug: "missing"'
    )
    # Nothing was written
    assert m2m_sql(m2m_server, "select title from movies where id = 1") == [["Alien"]]
    assert m2m_linked(m2m_server, "1") == ["horror"]
    assert m2m_through(m2m_server, 1, "movie_actors")[1] == {"role": "Lead"}
    # Everything is still staged
    assert dialog.is_visible()
    assert dialog.locator('input[name="title"]').input_value() == "Alien (1979)"
    assert genres.locator(".m2m-chip-new").inner_text().startswith("Drama")
    assert genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-undo").count()
    assert (
        actors.locator(".m2m-chip[data-key='1'] .m2m-chip-label").inner_text()
        == "Person 1 · Star"
    )
    # Saving again, without the bad value, saves everything in one request
    page.unroute("**/movies/1/-/update*")
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert posted == ["/m2m/movies/1/-/update", "/m2m/movies/1/-/update"]
    assert m2m_sql(m2m_server, "select title from movies where id = 1") == [
        ["Alien (1979)"]
    ]
    assert m2m_linked(m2m_server, "1") == ["drama"]
    assert m2m_through(m2m_server, 1, "movie_actors")[1] == {"role": "Star"}


@pytest.mark.playwright
def test_m2m_edit_dialog_extra_columns(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    # Chips show the junction table's extra columns, all of them in the title
    assert actors.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 2",
        "Person 1 · Lead",
    ]
    lead = actors.locator(".m2m-chip[data-key='1']")
    assert lead.locator(".m2m-chip-label").get_attribute("title") == (
        "Person 1\nrole: Lead"
    )
    assert lead.locator(".m2m-visually-hidden").inner_text() == "role: Lead"
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    assert crew.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 3 · Editor · Editorial · credited: 1"
    ]
    # job is required, and is filled in when adding, see
    # test_m2m_edit_dialog_sets_extra_columns
    assert crew.locator(".m2m-editor-input").count() == 1
    # A pair linked by two junction rows is one chip with a count, and long
    # text is truncated in the chip but not in the title
    reviews = dialog.locator('.row-edit-m2m-field[data-m2m="reviews"]')
    labels = reviews.locator(".m2m-chip-label").all_inner_texts()
    assert labels[0].startswith("victor · stars: 4 · A long review")
    assert labels[0].endswith("…")
    assert labels[1] == "ursula · 2 rows"
    title = reviews.locator(".m2m-chip[data-key='1'] .m2m-chip-label").get_attribute(
        "title"
    )
    assert title == (
        "ursula\n2 reviews rows:\n"
        "1. stars: 2, body: First impression: not for me.\n"
        "2. stars: 5, body: Second viewing: I was wrong."
    )
    # Removing says what goes with it
    reviews.locator(".m2m-chip[data-key='1'] .m2m-chip-remove").click()
    assert reviews.locator(".m2m-editor-message").inner_text() == (
        "ursula will be removed when you save, deleting 2 reviews rows: "
        "(1) stars: 2, body: First impression: not for me. "
        "(2) stars: 5, body: Second viewing: I was wrong."
    )
    reviews.locator(".m2m-chip[data-key='1'] .m2m-chip-undo").click()
    assert reviews.locator(".m2m-chip-removed").count() == 0
    assert reviews.locator(".m2m-editor-message").inner_text() == (
        "ursula will stay linked."
    )
    lead.locator(".m2m-chip-remove").click()
    assert actors.locator(".m2m-editor-message").inner_text() == (
        "Person 1 will be removed when you save, deleting role: Lead."
    )
    assert "Lead" in actors.locator(".m2m-chip-removed").inner_text()
    # A link with no extra values says nothing more
    actors.locator(".m2m-chip[data-key='2'] .m2m-chip-remove").click()
    assert actors.locator(".m2m-editor-message").inner_text() == (
        "Person 2 will be removed when you save."
    )
    actors.locator(".m2m-chip[data-key='2'] .m2m-chip-undo").click()
    # Adding opens a form for the extra columns; an optional one can be
    # left empty
    actors.locator(".m2m-editor-input").click()
    page.keyboard.type("Person 5")
    actors.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    actors.locator(".m2m-chip-new").wait_for()
    assert page.evaluate("document.activeElement.name") == "role"
    page.keyboard.press("Enter")
    assert actors.locator(".m2m-chip-form").count() == 0
    # Reviews can link a pair more than once, so their values are not
    # editable here
    assert reviews.locator(".m2m-chip-edit").count() == 0
    assert "can link the same rows more than once" in (
        reviews.locator(".m2m-editor-pair-note").inner_text()
    )
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    data = httpx2.get(f"{m2m_server}m2m/movies/1.json?_extra=m2m").json()["m2m"]
    items = data["movie_actors"]["rows"]["1"]["items"]
    # Person 1 and its role are gone, the new link has no role
    assert len(items) == 2
    assert 1 not in [i["value"] for i in items]
    assert [i["links"][0]["through"] for i in items] == [
        {"role": None},
        {"role": None},
    ]
    assert data["reviews"]["rows"]["1"]["total"] == 2


@pytest.mark.playwright
def test_m2m_edit_dialog_adds_another_link_to_a_linked_row(page, m2m_server):
    # reviews can link the same movie and user more than once. A user who
    # has reviewed the movie can be chosen again, to add another review
    # with values of its own.
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    reviews = dialog.locator('.row-edit-m2m-field[data-m2m="reviews"]')
    reviews.locator(".m2m-chip").first.wait_for()
    assert reviews.locator(".m2m-chip[data-key='1'] .m2m-chip-label").inner_text() == (
        "ursula · 2 rows"
    )
    reviews.locator(".m2m-editor-input").click()
    page.keyboard.type("ursula")
    option = reviews.locator(".datasette-autocomplete-option").first
    option.wait_for()
    assert "linked, choose to add another link" in option.inner_text()
    page.keyboard.press("Enter")
    new = reviews.locator(".m2m-chip-new")
    new.wait_for()
    assert reviews.locator(".m2m-editor-message").inner_text() == (
        "Another link to ursula will be added when you save."
    )
    # The existing chip is still there, and the new link has a form
    assert reviews.locator(".m2m-chip[data-key='1']").count() == 1
    form = reviews.locator(".m2m-chip-form")
    form.locator("[name=stars]").fill("3")
    form.locator("[name=body]").fill("Third time lucky")
    form.locator(".m2m-chip-form-done").click()
    assert "Third time lucky" in new.locator(".m2m-chip-label").inner_text()
    # And again, in the same dialog
    reviews.locator(".m2m-editor-input").click()
    page.keyboard.type("ursula")
    option = reviews.locator(".datasette-autocomplete-option").first
    option.wait_for()
    assert "choose to add another link" in option.inner_text()
    page.keyboard.press("Enter")
    reviews.locator(".m2m-chip-form [name=stars]").fill("1")
    reviews.locator(".m2m-chip-form .m2m-chip-form-done").click()
    assert reviews.locator(".m2m-chip-new").count() == 2
    with (
        page.expect_request(
            lambda request: request.method == "POST" and "/-/update" in request.url
        ) as request,
        page.expect_navigation(),
    ):
        dialog.locator(".row-edit-save").click()
    assert json.loads(request.value.post_data)["m2m"] == {
        "reviews": {
            "add": [
                {"value": 1, "through": {"stars": 3, "body": "Third time lucky"}},
                {"value": 1, "through": {"stars": 1}},
            ]
        }
    }
    data = httpx2.get(f"{m2m_server}m2m/movies/1.json?_extra=m2m").json()["m2m"]
    (ursula,) = [
        item for item in data["reviews"]["rows"]["1"]["items"] if item["value"] == 1
    ]
    assert sorted(link["through"]["stars"] for link in ursula["links"]) == [1, 2, 3, 5]


@pytest.mark.playwright
def test_m2m_edit_dialog_cannot_stage_a_hidden_link(page, m2m_server):
    # movie_crew.job is required. Picking another row while a new link's
    # form is open and invalid must not stage a link that is not shown,
    # which would then be sent without its job.
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/1")
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    search = crew.locator(".m2m-editor-input")

    def pick(text):
        search.fill("")
        search.click()
        page.keyboard.type(text)
        page.wait_for_function(
            """(text) => {
                const option = document.querySelector(
                    '[data-m2m="movie_crew"] .datasette-autocomplete-option'
                );
                return option && option.textContent.startsWith(text);
            }""",
            arg=text,
        )
        page.keyboard.press("Enter")

    posts = []
    page.on(
        "request",
        lambda request: posts.append(request) if request.method == "POST" else None,
    )
    pick("Person 5")
    crew.locator(".m2m-chip-form").wait_for()
    pick("Person 6")
    # Nothing staged for Person 6: Person 5's form stays open with its error
    assert crew.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 5",
        "Person 3 · Editor · Editorial · credited: 1",
    ]
    assert crew.locator(".m2m-chip-form-heading").all_inner_texts() == [
        "New link to Person 5"
    ]
    assert crew.locator(".m2m-editor-message").inner_text() == (
        "Person 5: job is required. Finish or cancel Person 5 before adding "
        "Person 6."
    )
    assert page.evaluate("document.activeElement.name") == "job"
    # The text is kept, to pick it again
    assert search.input_value() == "Person 6"
    page.keyboard.type("Grip")
    page.keyboard.press("Enter")
    assert crew.locator(".m2m-chip-form").count() == 0
    assert crew.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 5 · Grip",
        "Person 3 · Editor · Editorial · credited: 1",
    ]
    # Now Person 6 can be added, with its own form
    pick("Person 6")
    assert crew.locator(".m2m-chip-form-heading").all_inner_texts() == [
        "New link to Person 6"
    ]
    page.keyboard.type("Gaffer")
    page.keyboard.press("Enter")
    assert crew.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 5 · Grip",
        "Person 6 · Gaffer",
        "Person 3 · Editor · Editorial · credited: 1",
    ]

    # Every staged link is checked at save, not just an open form: a link
    # whose form was never confirmed stops the save and gets its form
    page.evaluate("""() => {
        const item = rowEditDialogState.m2mEditors.find(
            (item) => item.relation.junction === "movie_crew"
        );
        m2mStageAdd(item.editor, {
            value: 7, label: "Person 7", url: null, throughRows: [],
            junctionRows: 1,
        }, true);
    }""")
    dialog.locator(".row-edit-save").click()
    crew.locator(".m2m-chip-form").wait_for()
    assert crew.locator(".m2m-chip-form-heading").all_inner_texts() == [
        "New link to Person 7"
    ]
    assert "Fill in the missing values for Person 7" in (
        dialog.locator(".row-edit-error").inner_text()
    )
    assert posts == []
    crew.locator(".m2m-chip-form").get_by_role("button", name="Cancel").click()
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    assert len(posts) == 1
    assert json.loads(posts[0].post_data)["m2m"] == {
        "movie_crew": {
            "add": [
                {"value": 5, "through": {"job": "Grip"}},
                {"value": 6, "through": {"job": "Gaffer"}},
            ]
        }
    }


def m2m_through(m2m_server, movie, name):
    data = httpx2.get(
        f"{m2m_server}m2m/movies/{movie}.json?_extra=m2m&_m2m_size=100"
    ).json()["m2m"][name]["rows"][str(movie)]
    return {i["value"]: i["links"][0]["through"] for i in data["items"]}


@pytest.mark.playwright
def test_m2m_edit_dialog_sets_extra_columns(page, m2m_server):
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/1")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    lead = actors.locator(".m2m-chip[data-key='1']")
    # Edit a role: the form opens under the chip with the current value
    edit = lead.locator(".m2m-chip-edit")
    assert edit.get_attribute("aria-label") == "Edit role for Person 1"
    edit.click()
    form = actors.locator(".m2m-chip-form")
    assert form.locator("input[name=role]").input_value() == "Lead"
    assert page.evaluate("document.activeElement.name") == "role"
    form.locator("input[name=role]").fill("Narrator")
    form.locator(".m2m-chip-form-done").click()
    assert form.count() == 0
    assert lead.locator(".m2m-chip-label").inner_text() == "Person 1 · Narrator"
    assert "edited" in lead.locator(".m2m-chip-badge").inner_text().lower()
    assert "1 to change" in actors.locator(".m2m-editor-summary").inner_text()
    # Removing an edited link describes what is in the database, and wins
    lead.locator(".m2m-chip-remove").click()
    assert actors.locator(".m2m-editor-message").inner_text() == (
        "Person 1 will be removed when you save, deleting role: Lead."
    )
    assert "1 to remove" in actors.locator(".m2m-editor-summary").inner_text()
    assert "to change" not in actors.locator(".m2m-editor-summary").inner_text()
    # Undoing the removal brings the edit back
    lead.locator(".m2m-chip-undo").click()
    assert lead.locator(".m2m-chip-label").inner_text() == "Person 1 · Narrator"
    # Undo the edit, then edit again
    lead.locator(".m2m-chip-unedit").click()
    assert lead.locator(".m2m-chip-label").inner_text() == "Person 1 · Lead"
    lead.locator(".m2m-chip-edit").click()
    form.locator("input[name=role]").fill("Narrator")
    page.keyboard.press("Enter")

    # Add an actor with a role
    actors.locator(".m2m-editor-input").click()
    page.keyboard.type("Person 9")
    actors.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    new_form = actors.locator(".m2m-chip-form")
    new_form.wait_for()
    new_key = actors.locator(".m2m-chip-new").get_attribute("data-key")
    page.keyboard.type("Cameo")
    page.keyboard.press("Enter")
    assert (
        actors.locator(".m2m-chip-new .m2m-chip-label")
        .inner_text()
        .endswith(" · Cameo")
    )

    # Add crew: job is required, credited has a default
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    crew.locator(".m2m-editor-input").click()
    page.keyboard.type("Person 4")
    crew.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    crew_form = crew.locator(".m2m-chip-form")
    crew_form.wait_for()
    crew_key = crew.locator(".m2m-chip-new").get_attribute("data-key")
    assert page.evaluate("document.activeElement.name") == "job"
    crew_form.locator(".m2m-chip-form-done").click()
    # Not confirmed: the error is shown on the field
    assert crew_form.count() == 1
    assert crew_form.locator(
        ".row-edit-field-validation-error:not([hidden])"
    ).inner_text() == ("job is required")
    assert "job is required" in crew.locator(".m2m-editor-message").inner_text()
    # Saving is not possible either
    posted = []
    page.on("request", lambda r: r.method == "POST" and posted.append(r.url))
    dialog.locator(".row-edit-save").click()
    page.wait_for_timeout(300)
    assert posted == []
    assert crew_form.count() == 1
    crew_form.locator("input[name=job]").fill("Gaffer")
    crew_form.locator(".m2m-chip-form-done").click()
    assert crew_form.count() == 0
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    actors_through = m2m_through(m2m_server, 1, "movie_actors")
    assert actors_through[1] == {"role": "Narrator"}
    assert actors_through[int(new_key)] == {"role": "Cameo"}
    crew_through = m2m_through(m2m_server, 1, "movie_crew")
    # The default applied to credited
    assert crew_through[int(crew_key)] == {
        "job": "Gaffer",
        "department": None,
        "credited": 1,
    }


@pytest.mark.playwright
def test_m2m_edit_dialog_edits_paged_in_link(page, m2m_server):
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/2")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-editor-more").click()
    page.wait_for_function(
        "document.querySelectorAll('[data-m2m=movie_actors] .m2m-chip').length == 70"
    )
    # Person 231 was loaded by "Show 50 more"
    chip = actors.locator(".m2m-chip[data-key='231']")
    chip.locator(".m2m-chip-edit").click()
    actors.locator(".m2m-chip-form input[name=role]").fill("Extra")
    page.keyboard.press("Enter")
    assert chip.locator(".m2m-chip-label").inner_text() == "Person 231 · Extra"
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    # The 100 highest keys include 231
    assert m2m_through(m2m_server, 2, "movie_actors")[231] == {"role": "Extra"}


@pytest.mark.playwright
def test_m2m_editor_paged_in_links_show_extra_columns(page, m2m_server, tmp_path):
    # Links loaded by "Show 50 more" and "Filter linked" come from the
    # m2m_through extra, with the same chips as the links shown at first
    conn = sqlite3.connect(tmp_path / "m2m.db")
    with conn:
        conn.executescript("""
            update movie_actors set role = 'Stunt double'
                where movie_id = 2 and person_id = 240;
            with recursive n(i) as (select 3 union all select i + 1 from n where i < 62)
            insert into users select i, 'user ' || i from n;
            insert into reviews (movie_id, user_id, stars, body)
                select 2, id, 3, 'Fine' from users where id >= 3;
            -- More junction rows than are read for one pair, and two
            with recursive n(i) as (select 1 union all select i + 1 from n where i < 11)
            insert into reviews (movie_id, user_id, stars, body)
                select 2, 40, i, 'Again' from n;
            insert into reviews (movie_id, user_id, stars, body)
                values (2, 41, 1, 'Twice');
        """)
    conn.close()
    requested = []
    page.on(
        "request",
        lambda request: "_extra=m2m_through" in request.url
        and requested.append(request.url),
    )
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/2")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-editor-more").click()
    chip = actors.locator(".m2m-chip[data-key='240'] .m2m-chip-label")
    chip.wait_for()
    assert chip.inner_text() == "Person 240 · Stunt double"
    assert chip.get_attribute("title") == "Person 240\nrole: Stunt double"
    assert (
        actors.locator(".m2m-chip[data-key='239'] .m2m-chip-label").inner_text()
        == "Person 239"
    )
    reviews = dialog.locator('.row-edit-m2m-field[data-m2m="reviews"]')
    reviews.locator(".m2m-editor-more").click()
    many = reviews.locator(".m2m-chip[data-key='40'] .m2m-chip-label")
    many.wait_for()
    assert many.inner_text() == "user 40 · 10+ rows"
    title = many.get_attribute("title").split("\n")
    assert title[:3] == [
        "user 40",
        "10+ reviews rows:",
        "1. stars: 3, body: Fine",
    ]
    assert title[-1] == "and more"
    two = reviews.locator(".m2m-chip[data-key='41'] .m2m-chip-label")
    assert two.inner_text() == "user 41 · 2 rows"
    assert (
        reviews.locator(".m2m-chip[data-key='42'] .m2m-chip-label").inner_text()
        == "user 42 · stars: 3 · Fine"
    )
    # Filtering asks the server, as not every actor is loaded
    filter_input = actors.locator(".m2m-editor-filter-input")
    filter_input.fill("Person 24")
    filter_input.press("Enter")
    actors.locator(".m2m-chip[data-key='24']").wait_for()
    expect(actors.locator(".m2m-chip[data-key='300']")).to_have_count(0)
    assert actors.locator(".m2m-chip-label").all_inner_texts()[:3] == [
        "Person 249",
        "Person 248",
        "Person 247",
    ]
    assert chip.inner_text() == "Person 240 · Stunt double"
    assert len(requested) == 3


@pytest.mark.playwright
def test_m2m_insert_dialog_sets_extra_columns(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('input[name="title"]').fill("Cube")
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    crew.locator(".m2m-editor-input").click()
    page.keyboard.type("Person 7")
    crew.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    crew.locator(".m2m-chip-form").wait_for()
    key = crew.locator(".m2m-chip-new").get_attribute("data-key")
    page.keyboard.type("Grip")
    page.keyboard.press("Enter")
    posted = m2m_posts(page)
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    # The row and its links are inserted by one request
    assert posted == ["/m2m/movies/-/insert"]
    assert m2m_through(m2m_server, 3, "movie_crew") == {
        int(key): {"job": "Grip", "department": None, "credited": 1}
    }


@pytest.mark.playwright
def test_m2m_edit_dialog_extra_columns_permissions(page, m2m_server):
    # Without can_update there is no way to edit values, and without
    # can_add no way to add links (and so no form for new ones)
    def without_permissions(route):
        response = route.fetch()
        data = response.json()
        for name in ("movie_actors", "movie_crew"):
            data["m2m"][name]["can_update"] = False
        data["m2m"]["movie_crew"]["can_add"] = False
        route.fulfill(response=response, json=data)

    page.route("**/m2m/movies/1.json*", without_permissions)
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/1")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    assert actors.locator(".m2m-chip-edit").count() == 0
    assert actors.locator(".m2m-chip-extra-editable").count() == 0
    assert crew.locator(".m2m-chip-edit").count() == 0
    assert crew.locator(".m2m-editor-input").count() == 0
    # Adding still works where can_add is true, with the form
    assert actors.locator(".m2m-editor-input").count() == 1
