from urllib.parse import parse_qs, urlsplit

import pytest


@pytest.mark.playwright
def test_heading_sort_is_remembered_per_table(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/stats_demo"
    page.goto(table_url + "?_size=1")
    second_page = page.locator(".page-position-next").first.evaluate("a => a.href")
    heading = page.locator('th[data-column="score"] a')
    heading.click()
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_sort=score")
    heading.click()

    # This other table also has a score column
    page.goto(datasette_server + "data/projects")
    expect(page).to_have_url(datasette_server + "data/projects")
    # A cursor issued in primary key order must still use that order
    page.goto(second_page)
    expect(page).to_have_url(second_page)
    rows = page.locator("table.rows-and-columns tbody tr")
    expect(rows).to_have_attribute("data-row", "2")

    # Even a link that hides score can sort by it
    page.goto(table_url + "?_col=city")
    expect(rows.first).to_have_attribute("data-row", "20")
    assert parse_qs(urlsplit(page.url).query) == {
        "_col": ["city"],
        "_sort_desc": ["score"],
    }
    expect(page.locator("#sort_by")).to_have_value("score")


@pytest.mark.playwright
def test_chooser_columns_and_sort_restored_in_one_redirect(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    page.locator(".columns-button").click()
    dialog = page.locator("column-chooser dialog")
    dialog.locator(".drag-item", has_text="notes").locator("input").uncheck()
    dialog.get_by_role("button", name="Actions for column score").click()
    dialog.get_by_role("link", name="Sort descending").click()
    expect(page.locator("#sort_by")).to_have_value("score")
    chosen_url = page.url

    navigations = []
    page.on(
        "request", lambda r: r.is_navigation_request() and navigations.append(r.url)
    )
    page.goto(table_url + "?id=1#results")
    expect(page.locator("#sort_by")).to_have_value("score")
    assert len(navigations) == 2, navigations
    url = urlsplit(page.url)
    assert url.fragment == "results"
    assert parse_qs(url.query) == {
        "id": ["1"],
        "_col": ["title", "metadata", "logo", "score"],
        "_sort_desc": ["score"],
    }
    page.go_back()
    expect(page).to_have_url(chosen_url)
    # A link can specify just the sort order and keep the saved columns.
    page.goto(table_url + "?_sort=title")
    expect(page.locator("#sort_by")).to_have_value("title")
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)


@pytest.mark.playwright
def test_links_and_filter_only_submissions_leave_saved_sort_alone(
    page, datasette_server
):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    page.locator('th[data-column="score"] .column-menu-trigger').click()
    page.get_by_role("menuitem", name="Sort descending").click()
    expect(page).to_have_url(table_url + "?_sort_desc=score")
    notice = page.locator(".filter-actions-row .sort-notice")
    expect(notice).to_be_visible()
    for query in ("?_sort=", "?_sort_desc=title", "?_sort=title"):
        page.goto(table_url + query)
        expect(page).to_have_url(table_url + query)
        expect(notice).not_to_be_visible()

    # Apply a filter to the last link, leaving its sort controls untouched
    page.locator('select[name="_filter_column"]').select_option("id")
    page.locator('select[name="_filter_op"]').select_option("notnull__1")
    page.locator(".filters input[type=submit]").click()
    assert parse_qs(urlsplit(page.url).query) == {
        "id__notnull": ["1"],
        "_sort": ["title"],
    }
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_sort_desc=score")
    expect(notice).not_to_be_visible()


@pytest.mark.playwright
def test_sort_notice_after_each_heading_click(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.clock.install()
    page.goto(table_url)
    notice = page.locator(".filter-actions-row .sort-notice")
    expect(notice).not_to_be_visible()
    for query in ("?_sort=score", "?_sort_desc=score"):
        page.locator('th[data-column="score"] a').click()
        expect(page).to_have_url(table_url + query)
        expect(notice).to_be_visible()
        expect(notice).to_have_text("Sort order saved in this browser")
        expect(notice.get_by_role("button")).to_have_count(0)
        page.clock.fast_forward(6000)
        expect(notice).not_to_be_visible()


@pytest.mark.playwright
def test_change_and_reset_sort_in_filter_form(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    sort = page.locator("#sort_by")
    submit = page.locator(".filters input[type=submit]")
    sort.select_option("title")
    submit.click()
    expect(page.locator(".filter-actions-row .sort-notice")).to_be_visible()
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_sort=title")
    page.locator("input[name=_sort_by_desc]").check()
    submit.click()
    expect(page).to_have_url(table_url + "?_sort_desc=title")
    expect(page.locator(".filter-actions-row .sort-notice")).to_be_visible()
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_sort_desc=title")
    sort.select_option(label="Default order")
    expect(page.locator("input[name=_sort_by_desc]")).not_to_be_checked()
    submit.click()
    expect(page).to_have_url(table_url + "?_sort=")
    page.goto(table_url)
    expect(page).to_have_url(table_url)
    expect(sort).to_have_value("id")


@pytest.mark.playwright
def test_applying_a_filter_does_not_save_the_default_sort(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    page.locator('select[name="_filter_column"]').select_option("id")
    page.locator('select[name="_filter_op"]').select_option("notnull__1")
    page.locator(".filters input[type=submit]").click()
    expect(page.locator(".table-summary")).to_contain_text("sorted by id")
    expect(page.locator(".sort-notice")).not_to_be_visible()
    page.goto(table_url)
    expect(page).to_have_url(table_url)


@pytest.mark.playwright
def test_sort_saved_only_after_filter_lookup_succeeds(page, m2m_server):
    from playwright.sync_api import expect

    table_url = m2m_server + "m2m/movies"
    page.goto(table_url)
    page.locator("#sort_by").select_option("title")
    page.locator('select[name="_filter_column"]').select_option("_m2m.movie_genres")
    search = page.locator("datasette-autocomplete input.filter-value")
    submit = page.locator(".filters input[type=submit]")
    search.fill("no such genre")
    submit.click()
    expect(page.locator(".filter-value-error")).to_be_visible()
    assert page.evaluate("localStorage.getItem('datasette:sort:/m2m/movies')") is None
    search.fill("Drama")
    with page.expect_navigation():
        submit.click()
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_sort=title")


@pytest.mark.playwright
def test_stale_sort_is_forgotten_without_losing_columns(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    page.evaluate("""() => {
        localStorage.setItem("datasette:columns:/data/projects", '["title"]');
        localStorage.setItem("datasette:sort:/data/projects", '{"column":"gone","descending":true}');
    }""")
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_col=title")
    assert (
        page.evaluate("localStorage.getItem('datasette:sort:/data/projects')") is None
    )
