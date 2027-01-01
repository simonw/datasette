import urllib.parse

import pytest

from .helpers import (
    filter_pill_labels,
)


def m2m_filter_query(page):
    # The filter form also submits the sort order, ?_sort=id
    parsed = urllib.parse.urlparse(page.url)
    assert parsed.path == "/m2m/movies"
    return [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parsed.query)
        if key != "_sort"
    ]


@pytest.mark.playwright
def test_m2m_filter_form_label_follows_key(page, m2m_server):
    from playwright.sync_api import expect

    # The related rows of a filter are pills, labelled by the server for
    # the keys in the URL
    page.goto(f"{m2m_server}m2m/movies?_m2m.movie_actors=7")
    row = page.locator(".filter-row-m2m")
    search = row.locator("input.filter-value")
    key = row.locator("input.filter-value-key")
    op = row.locator(".filter-op select")
    options = row.locator(".datasette-autocomplete-option")
    assert filter_pill_labels(row) == ["Person 7"]
    assert (search.input_value(), key.input_value()) == ("", "7")
    assert search.get_attribute("name") is None
    # The pill is split into the key and the label
    assert row.locator(".filter-value-pill-key").inner_text() == "7"

    # "has" takes one row: choosing another replaces it
    search.click()
    page.keyboard.type("Person 12")
    options.filter(has_text="Person 12 (12)").click()
    assert filter_pill_labels(row) == ["Person 12"]
    assert (search.input_value(), key.input_value()) == ("", "12")

    # "has any of" takes several
    op.select_option("in")
    assert filter_pill_labels(row) == ["Person 12"]
    search.click()
    page.keyboard.type("Person 7")
    options.filter(has_text="Person 7 (7)").click()
    assert filter_pill_labels(row) == ["Person 12", "Person 7"]
    assert key.input_value() == "12,7"
    # Backspace in the empty box removes the last pill
    search.press("Backspace")
    assert filter_pill_labels(row) == ["Person 12"]
    assert key.input_value() == "12"
    page.keyboard.type("Person 7")
    options.filter(has_text="Person 7 (7)").click()
    # ...and each pill has a button that removes it
    row.get_by_role("button", name="Remove Person 12").click()
    assert filter_pill_labels(row) == ["Person 7"]
    assert key.input_value() == "7"

    # Text typed for a pill stays when the operator changes, and is looked
    # up when the form is submitted
    search.fill("person 13")
    expect(options.first).to_be_visible()
    page.keyboard.press("Escape")
    op.select_option("not")
    assert search.input_value() == "person 13"
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_actors__not", "13")]
    assert filter_pill_labels(page.locator(".filter-row-m2m")) == ["Person 13"]


@pytest.mark.playwright
def test_m2m_filter_form_has_any_of_completes_a_list(page, m2m_server):
    from playwright.sync_api import expect

    page.goto(f"{m2m_server}m2m/movies?_m2m.movie_actors=7")
    row = page.locator(".filter-row-m2m")
    search = row.locator("input.filter-value")
    op = row.locator(".filter-op select")
    options = row.locator(".datasette-autocomplete-option")
    multiple = row.locator("datasette-autocomplete.filter-value-relation-multiple")

    op.select_option("in")
    expect(multiple).to_have_count(1)
    assert filter_pill_labels(row) == ["Person 7"]
    search.click()
    page.keyboard.type("Person 12")
    options.filter(has_text="Person 12 (12)").click()
    assert filter_pill_labels(row) == ["Person 7", "Person 12"]
    # Rows that already have a pill are not suggested again
    page.keyboard.type("Person 1")
    expect(options.first).to_be_visible()
    expect(options.filter(has_text="Person 12 (12)")).to_have_count(0)
    search.fill("")
    page.keyboard.press("Escape")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_actors__in", "7,12")]
    # The page describes the filter with the same rows, as pills
    assert filter_pill_labels(page.locator(".filter-row-m2m")) == [
        "Person 7",
        "Person 12",
    ]
    assert page.locator(".table-summary .filter-pill").all_inner_texts() == [
        "7 Person 7",
        "12 Person 12",
    ]

    # Back to "has", which takes one row: the first of them
    page.locator(".filter-row-m2m .filter-op select").select_option("exact")
    expect(multiple).to_have_count(0)
    assert filter_pill_labels(row) == ["Person 7"]
    assert row.locator("input.filter-value-key").input_value() == "7"


@pytest.mark.playwright
def test_m2m_filter_form_add_change_remove(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies")
    blank = page.locator(".filter-row").filter(
        has=page.locator("select[name=_filter_column]")
    )
    column = blank.locator("select[name=_filter_column]")
    column.focus()
    column.select_option("_m2m.movie_genres")
    # The row switched to the many-to-many operators and a search of genres,
    # leaving focus on the column select
    assert blank.locator(".filter-op option").all_inner_texts() == [
        "has",
        "does not have",
        "has any of",
        "has none of",
    ]
    assert page.evaluate("document.activeElement.name") == "_filter_column"
    search = blank.locator("datasette-autocomplete input.filter-value")
    assert search.get_attribute("aria-label") == "Filter value: search genres"
    search.click()
    page.keyboard.type("dram")
    blank.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    # The value shows genres' label, its name column, and submits the key
    assert filter_pill_labels(blank) == ["Drama"]
    assert blank.locator("input.filter-value-key").input_value() == "drama"
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_genres", "drama")]
    assert "where genres has" in page.locator("h3.table-summary").inner_text()

    # The filter is now a row showing the label, submitting the key
    row = page.locator(".filter-row-m2m")
    assert row.count() == 1
    assert row.locator("select").first.input_value() == "_m2m.movie_genres"
    assert row.locator(".filter-op select").input_value() == "exact"
    assert filter_pill_labels(row) == ["Drama"]
    assert row.locator("input.filter-value-key").get_attribute("name") == (
        "_filter_value_1"
    )

    # Change it to "does not have" horror, typed without choosing a
    # suggestion: an exact label or key match is looked up on submit
    row.locator(".filter-op select").select_option("not")
    row.locator("input.filter-value").fill("horror")
    row.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Escape")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_genres__not", "horror")]

    # Text that matches nothing is not submitted
    row = page.locator(".filter-row-m2m")
    row.locator("input.filter-value").fill("nothing like this")
    page.locator(".filters input[type=submit]").click()
    error = row.locator(".filter-value-error")
    error.wait_for()
    assert "No genres matches" in error.inner_text()
    assert m2m_filter_query(page) == [("_m2m.movie_genres__not", "horror")]

    # Add a second relationship from the blank row, then remove it again
    page.goto(f"{m2m_server}m2m/movies?_m2m.movie_genres=drama&_m2m.movie_actors=7")
    rows = page.locator(".filter-row-m2m")
    assert rows.count() == 2
    assert filter_pill_labels(rows.nth(1)) == ["Person 7"]
    # A typed label, ignoring case
    rows.nth(1).locator("input.filter-value").fill("person 12")
    rows.nth(1).locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Escape")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [
        ("_m2m.movie_genres", "drama"),
        ("_m2m.movie_actors", "12"),
    ]
    rows = page.locator(".filter-row-m2m")
    assert filter_pill_labels(rows.nth(1)) == ["Person 12"]
    rows.nth(1).locator(".filter-row-remove").click()
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_genres", "drama")]

    # Switching the row back to a column restores the column operators
    row = page.locator(".filters .filter-controls-row").first
    row.locator("select").first.select_option("title")
    assert "contains" in row.locator(".filter-op option").all_inner_texts()
    # It no longer searches the related table: it suggests the column's
    # values instead, with no hidden input for a key
    assert row.locator("datasette-autocomplete.filter-value-relation").count() == 0
    assert row.locator("input.filter-value-key").count() == 0
    assert row.locator("datasette-autocomplete.filter-value-column-values").count() == 1
    assert row.locator("input.filter-value").get_attribute("name") == (
        "_filter_value_1"
    )
