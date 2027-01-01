import re
import subprocess
import sys
import urllib.parse

import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import (
    filter_pill_labels,
    find_free_port,
    wait_for_server,
)


@pytest.fixture
def filter_values_server(tmp_path):
    db_path = tmp_path / "city.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
            create table agencies (id integer primary key, name text);
            create table requests (
                id integer primary key,
                category text,
                reference text,
                agency_id integer references agencies(id)
            );
            create index requests_agency_id on requests(agency_id);
            insert into agencies values
                (1, 'Public Works'), (2, 'Parks'), (3, 'Unused');
            """)
        categories = ["Graffiti"] * 20 + ["Pothole"] * 15 + ["Tree"] * 5
        conn.executemany(
            "insert into requests (category, reference, agency_id) values (?, ?, ?)",
            [
                (category, f"REF-{i:03d}", 1 if i % 2 else 2)
                for i, category in enumerate(categories)
            ],
        )
        conn.commit()
    finally:
        conn.close()
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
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


def filter_values_query(page):
    # The filter form also submits the sort order, ?_sort=id
    return [
        (key, value)
        for key, value in urllib.parse.parse_qsl(urllib.parse.urlparse(page.url).query)
        if key != "_sort"
    ]


@pytest.mark.playwright
def test_filter_form_suggests_column_values(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")
    options = row.locator(".datasette-autocomplete-option")
    wrapper = row.locator("datasette-autocomplete.filter-value-column-values")

    # A column with few values lists them all, most common first
    column.select_option("category")
    value.click()
    expect(options).to_have_text(["Graffiti 20", "Pothole 15", "Tree 5"])
    page.keyboard.type("po")
    expect(options).to_have_text(["Pothole 15"])
    page.keyboard.press("Enter")
    assert value.input_value() == "Pothole"

    # Only = and != suggest values
    op.select_option("contains")
    expect(wrapper).to_have_count(0)
    assert value.input_value() == "Pothole"
    assert value.get_attribute("name") == "_filter_value"
    assert value.get_attribute("role") is None
    op.select_option("not")
    expect(wrapper).to_have_count(1)

    # A column with many values lists nothing until something is typed
    column.select_option("reference")
    value.fill("")
    with page.expect_response(re.compile(r"/-/column-values\?column=reference")):
        value.click()
    expect(options).to_have_count(0)
    page.keyboard.type("REF-01")
    expect(options).to_have_count(10)
    expect(options.first).to_have_text("REF-010 1")
    page.keyboard.press("Escape")

    column.select_option("category")
    op.select_option("exact")
    value.fill("Tree")
    page.keyboard.press("Escape")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert filter_values_query(page) == [("category__exact", "Tree")]
    # The row for the filter in the URL suggests values too
    expect(
        page.locator(".filter-controls-row").first.locator(
            "datasette-autocomplete.filter-value-column-values"
        )
    ).to_have_count(1)


@pytest.mark.playwright
def test_filter_form_foreign_key_shows_label_and_submits_key(
    page, filter_values_server
):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")
    key = row.locator("input.filter-value-key")
    options = row.locator(".datasette-autocomplete-option")

    # A foreign key column searches the table it points at, and says how
    # many rows of this table point at each row
    column.select_option("agency_id")
    value.click()
    page.keyboard.type("par")
    expect(options).to_have_text(["Parks (2) 20"])
    page.keyboard.press("Enter")
    # The row is a pill, and its key is submitted
    assert filter_pill_labels(row) == ["Parks"]
    assert (value.input_value(), key.input_value()) == ("", "2")
    assert value.get_attribute("name") is None
    assert key.get_attribute("name") == "_filter_value"

    # Other operators compare the key, so the input holds it
    op.select_option("gt")
    assert value.input_value() == "2"
    assert value.get_attribute("name") == "_filter_value"
    assert key.count() == 0
    assert filter_pill_labels(row) == []
    # Back to =: a pill again
    op.select_option("exact")
    assert filter_pill_labels(row) == ["Parks"]
    assert key.input_value() == "2"

    # Text that matches nothing is not submitted
    value.fill("nothing like this")
    page.locator(".filters input[type=submit]").click()
    expect(row.locator(".filter-value-error")).to_contain_text(
        "No row matches “nothing like this”"
    )
    assert filter_values_query(page) == []

    # A label typed without choosing a suggestion is looked up
    value.fill("public works")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert filter_values_query(page) == [("agency_id__exact", "1")]
    # The row for the filter in the URL has a pill for its key, and so
    # does the sentence that describes the filters
    assert filter_pill_labels(row) == ["Public Works"]
    assert key.input_value() == "1"
    assert key.get_attribute("name") == "_filter_value_1"
    summary = page.locator(".table-summary-description")
    assert summary.inner_text() == "where agency_id = 1 Public Works sorted by id"
    assert summary.locator(".filter-pill-key").inner_text().strip() == "1"
    assert summary.locator(".filter-pill-label").inner_text() == "Public Works"

    # A key means nothing in another column
    column.select_option("category")
    assert value.input_value() == ""
    assert key.count() == 0
    assert value.get_attribute("name") == "_filter_value_1"


@pytest.mark.playwright
def test_filter_form_in_and_not_in_complete_a_list(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")
    key = row.locator("input.filter-value-key")
    options = row.locator(".datasette-autocomplete-option")
    submit = page.locator(".filters input[type=submit]")

    column.select_option("category")
    op.select_option("in")
    value.click()
    expect(options).to_have_text(["Graffiti 20", "Pothole 15", "Tree 5"])
    page.keyboard.type("po")
    expect(options).to_have_text(["Pothole 15"])
    page.keyboard.press("Enter")
    assert value.input_value() == "Pothole, "
    # The next item is completed, without values already in the list
    page.keyboard.press("ArrowDown")
    expect(options).to_have_text(["Graffiti 20", "Tree 5"])
    page.keyboard.type("tr")
    expect(options).to_have_text(["Tree 5"])
    page.keyboard.press("Enter")
    assert value.input_value() == "Pothole, Tree, "
    # The trailing comma is not submitted as an empty value
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("category__in", "Pothole,Tree")]
    expect(page.locator("table.rows-and-columns tbody tr")).to_have_count(20)

    # A list stays as it is when the operator changes to a single value
    op.select_option("exact")
    assert value.input_value() == "Pothole,Tree"
    expect(row.locator("datasette-autocomplete[multiple]")).to_have_count(0)

    # A foreign key column takes a list of rows, as pills
    column.select_option("agency_id")
    value.click()
    page.keyboard.type("par")
    expect(options).to_have_text(["Parks (2) 20"])
    page.keyboard.press("Enter")
    assert filter_pill_labels(row) == ["Parks"]
    op.select_option("notin")
    assert filter_pill_labels(row) == ["Parks"]
    assert key.get_attribute("name") == "_filter_value_1"
    value.click()
    page.keyboard.type("unu")
    expect(options).to_have_text(["Unused (3) 0"])
    page.keyboard.press("Enter")
    assert filter_pill_labels(row) == ["Parks", "Unused"]
    assert (value.input_value(), key.input_value()) == ("", "2,3")
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("agency_id__notin", "2,3")]
    expect(page.locator("table.rows-and-columns tbody tr")).to_have_count(20)
    assert filter_pill_labels(row) == ["Parks", "Unused"]
    summary = page.locator(".table-summary-description")
    assert summary.inner_text() == (
        "where agency_id not in 2 Parks 3 Unused sorted by id"
    )


@pytest.mark.playwright
def test_filter_form_value_input_suits_the_operator(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")
    date = row.locator(".filter-value-date")
    submit = page.locator(".filters input[type=submit]")

    column.select_option("reference")
    expect(date).to_have_count(0)
    # "date" is typed as yyyy-mm-dd, with a button for the browser's date
    # picker, which would show the date in the browser's own format
    op.select_option("date")
    expect(date).to_have_count(1)
    assert value.get_attribute("type") == "text"
    assert value.get_attribute("placeholder") == "yyyy-mm-dd"
    expect(date.get_by_role("button", name="Choose a date")).to_be_visible()
    # Choosing a day in the picker writes it in the box
    date.locator("input.filter-date-picker").evaluate("""(picker) => {
        picker.value = "2024-01-02";
        picker.dispatchEvent(new Event("change", { bubbles: true }));
    }""")
    assert value.input_value() == "2024-01-02"
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("reference__date", "2024-01-02")]
    expect(date).to_have_count(1)
    assert value.input_value() == "2024-01-02"
    op.select_option("contains")
    expect(date).to_have_count(0)
    assert value.get_attribute("placeholder") is None

    # Operators that take no value have no input
    op.select_option("notnull__1")
    expect(value).to_be_hidden()
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("reference__notnull", "1")]
    expect(value).to_be_hidden()
    op.select_option("exact")
    expect(value).to_be_visible()


@pytest.mark.playwright
def test_filter_form_apply_button_is_quiet_until_something_changes(
    page, filter_values_server
):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests?agency_id=2")
    form = page.locator("form.filters")
    unchanged = re.compile(r"\bfilters-unchanged\b")
    row = page.locator(".filter-controls-row").first
    value = row.locator("input.filter-value")
    blank = page.locator(".filter-controls-row").last

    # The pill that stands for the key is not a change
    assert filter_pill_labels(row) == ["Parks"]
    expect(form).to_have_class(unchanged)

    # A new filter is a change once it has a value
    blank.locator("select").first.select_option("category")
    expect(form).to_have_class(unchanged)
    blank.locator("input.filter-value").fill("Tree")
    expect(form).not_to_have_class(unchanged)
    blank.locator("input.filter-value").fill("")
    expect(form).to_have_class(unchanged)
    # ...or straight away, if its operator takes no value
    blank.locator(".filter-op select").select_option("isnull__1")
    expect(form).not_to_have_class(unchanged)
    blank.locator("select").first.select_option("")
    expect(form).to_have_class(unchanged)

    value.fill("Public")
    expect(form).not_to_have_class(unchanged)
    value.fill("")
    expect(form).to_have_class(unchanged)
    page.keyboard.press("Escape")

    page.locator("input[name=_sort_by_desc]").check()
    expect(form).not_to_have_class(unchanged)
    page.locator("input[name=_sort_by_desc]").uncheck()
    expect(form).to_have_class(unchanged)

    row.locator(".filter-row-remove").click()
    expect(form).not_to_have_class(unchanged)


@pytest.mark.playwright
def test_filter_form_apply_button_counts_rows(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests?agency_id=2")
    submit = page.locator(".filters input[type=submit]")
    blank = page.locator(".filter-controls-row").last
    expect(submit).to_have_value("Apply filters")

    # 20 rows have agency 2, 10 of them are Graffiti
    blank.locator("select").first.select_option("category")
    blank.locator("input.filter-value").fill("Graffiti")
    expect(submit).to_have_value("Apply filters · 10 rows")
    blank.locator(".filter-op select").select_option("not")
    expect(submit).to_have_value("Apply filters · 10 rows")
    blank.locator(".filter-op select").select_option("isnull__1")
    expect(submit).to_have_value("Apply filters · 0 rows")
    blank.locator(".filter-op select").select_option("in")
    blank.locator("input.filter-value").fill("Graffiti, Tree, ")
    expect(submit).to_have_value("Apply filters · 12 rows")
    page.keyboard.press("Escape")

    # Back to the filters on the page: nothing to apply, so no count
    blank.locator("select").first.select_option("")
    expect(submit).to_have_value("Apply filters")

    # The count is the number of rows the button leads to
    first = page.locator(".filter-controls-row").first
    first.locator(".filter-op select").select_option("not")
    expect(submit).to_have_value("Apply filters · 20 rows")
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("agency_id__not", "2")]
    expect(page.locator("table.rows-and-columns tbody tr")).to_have_count(20)
    expect(page.locator(".filters input[type=submit]")).to_have_value("Apply filters")


@pytest.mark.playwright
def test_filter_form_suggestions_count_rows_the_other_filters_leave(
    page, filter_values_server
):
    from playwright.sync_api import expect

    # 5 rows are Tree: 3 for agency 1 and 2 for agency 2
    page.goto(f"{filter_values_server}city/requests?category=Tree")
    blank = page.locator(".filter-controls-row").last
    options = blank.locator(".datasette-autocomplete-option")
    blank.locator("select").first.select_option("agency_id")
    blank.locator("input.filter-value").click()
    expect(options.filter(has_text="Public Works (1)")).to_have_text(
        "Public Works (1) 3"
    )
    expect(options.filter(has_text="Parks (2)")).to_have_text("Parks (2) 2")
    page.keyboard.press("Escape")
    # A filter that has not been applied yet counts too
    first = page.locator(".filter-controls-row").first
    first.locator("input.filter-value").fill("Graffiti")
    page.keyboard.press("Escape")
    blank.locator("input.filter-value").click()
    page.keyboard.type("par")
    expect(options).to_have_text(["Parks (2) 10"])
    page.keyboard.press("Enter")

    # The values of a column are counted the same way, without that
    # column's own filter
    first.locator("input.filter-value").fill("")
    first.locator("input.filter-value").click()
    expect(first.locator(".datasette-autocomplete-option")).to_have_text(
        ["Graffiti 10", "Pothole 8", "Tree 2"]
    )


@pytest.mark.playwright
def test_filter_form_tables_that_link_here(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/agencies")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")

    # The same words as the heading of the column for those rows
    assert column.locator(
        'optgroup[label="Tables that link here"] option'
    ).all_inner_texts() == ["requests (where agency_id = this)"]
    column.select_option("_ref.requests.agency_id")
    assert op.locator("option").all_inner_texts() == ["has any", "has none"]
    # There is no value to type, and nothing to suggest: a note says what
    # the filter means instead
    expect(value).to_be_hidden()
    assert row.locator("datasette-autocomplete").count() == 0
    note = row.locator(".filter-value-note")
    expect(note).to_have_text("agencies with at least one row in requests")

    op.select_option(label="has none")
    expect(note).to_have_text("agencies with no rows in requests")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert filter_values_query(page) == [("_ref.requests.agency_id", "0")]
    assert page.locator("table.rows-and-columns tbody tr").count() == 1
    # The filter in the URL is a row of the form
    assert column.input_value() == "_ref.requests.agency_id"
    assert op.input_value() == "exact__0"
    expect(value).to_be_hidden()

    op.select_option(label="has any")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert filter_values_query(page) == [("_ref.requests.agency_id", "1")]
    assert page.locator("table.rows-and-columns tbody tr").count() == 2

    # Back to a column: its operators and a value to type
    column.select_option("name")
    assert "contains" in op.locator("option").all_inner_texts()
    assert op.input_value() == "exact"
    expect(value).to_be_visible()
    assert value.input_value() == ""
