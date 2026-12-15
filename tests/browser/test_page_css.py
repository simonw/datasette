from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.playwright


@pytest.mark.parametrize(
    "path,sheets",
    [
        ("", ["app", "catalog"]),
        ("data", ["app", "catalog"]),
        ("-/queries", ["app", "catalog"]),
        ("data/projects", ["app", "results", "table", "data"]),
        ("data/projects/1", ["app", "row", "data"]),
        ("data?sql=select+*+from+projects", ["app", "results", "data"]),
        ("-/patterns", ["app", "results", "table", "data"]),
    ],
)
def test_only_page_styles(page, datasette_server, path, sheets):
    requested = []
    page.on(
        "request",
        lambda req: (
            requested.append(req.url) if req.resource_type == "stylesheet" else None
        ),
    )
    page.goto(datasette_server + path)
    assert all("?_hash=" in url for url in requested)
    assert sorted(urlparse(url).path.split("/")[-1] for url in requested) == sorted(
        name + ".css" for name in sheets
    )


def test_column_dialogs_css_retry(page, datasette_server):
    from playwright.sync_api import expect

    pattern = "**/column-chooser.css*"
    page.route(pattern, lambda route: route.abort())
    page.goto(datasette_server + "data/projects")
    page.locator(".columns-button").click()
    expect(page.locator(".modal-alert-dialog[open]")).to_be_visible()
    expect(page.locator("column-chooser dialog[open]")).to_have_count(0)
    page.unroute(pattern)
    page.locator(".modal-alert-ok").click()
    page.locator(".columns-button").click()
    expect(page.locator("column-chooser dialog[open]")).to_be_visible()
    expect(page.locator('link[href*="column-chooser.css"]')).to_have_count(1)


def test_stats_wait_for_css_even_after_script_loads(page, datasette_server):
    from playwright.sync_api import expect

    held = []
    pattern = "**/column-stats.css*"
    page.route(pattern, lambda route: held.append(route))
    page.goto(datasette_server + "data/stats_demo")
    page.evaluate("DatasetteColumnStats.load()")
    assert not held
    with page.expect_request(pattern):
        page.evaluate('() => { DatasetteColumnStats.open({column: "score"}); }')
    page.evaluate('() => { DatasetteColumnStats.open({column: "city"}); }')
    expect(page.locator("#column-stats-dialog[open]")).to_have_count(0)
    assert len(held) == 1
    held[0].continue_()
    expect(page.locator("#column-stats-dialog[open]")).to_have_attribute(
        "data-column", "city"
    )
