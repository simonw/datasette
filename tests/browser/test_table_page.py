import json
import re
import subprocess
import sys

import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import (
    find_free_port,
    wait_for_server,
)


@pytest.fixture(scope="module")
def name_collision_server(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("name-collisions")
    db_paths = []
    for database in ("data", "tag", "swatch", "table"):
        db_path = tmp_path / f"{database}.db"
        db_paths.append(str(db_path))
        conn = sqlite3.connect(db_path)
        try:
            tables = ["items"]
            if database == "data":
                tables += [
                    "create-column-headings",
                    "alter-column-headings",
                    "create-column-label",
                    "alter-column-label",
                    "create-icon-button",
                    "alter-icon-button",
                    "wrapper",
                    "tools",
                    "schema",
                    "row-toolbar",
                    "count",
                ]
            for table in tables:
                conn.execute(f'create table "{table}" (id integer primary key)')
                conn.executemany(
                    f'insert into "{table}" values (?)',
                    ((n,) for n in range(1, 10003 if table == "count" else 51)),
                )
            conn.commit()
        finally:
            conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "data": {
                        "queries": {
                            name: {"sql": "select * from items"}
                            for name in (
                                "row-detail",
                                "card-sql",
                                "row",
                                "cards",
                                "list-filters",
                            )
                        }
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
            *db_paths,
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--setting",
            "num_sql_threads",
            "1",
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
def test_count_all(page, datasette_server):
    page.goto(datasette_server + "data/count_numbers?id__gt=1&_sort=id")
    assert page.locator(".table-count").inner_text() == "10,000+ rows"
    with page.expect_response("**/count_numbers/-/count?*") as response:
        page.get_by_role("button", name="count all", exact=True).click()
    assert response.value.request.method == "POST"
    assert response.value.request.post_data is None
    assert "content-type" not in response.value.request.headers
    assert response.value.json() == {"ok": True, "count": 10001}
    page.wait_for_function(
        'document.querySelector(".table-count").textContent === "10,001 rows"'
    )
    assert page.locator(".count-all").count() == 0
    assert "id" in page.locator("h3").first.inner_text()


@pytest.mark.playwright
@pytest.mark.parametrize("width", (390, 1280))
@pytest.mark.parametrize(
    "path",
    (
        "data/create-column-headings",
        "data/alter-column-headings",
        "data/create-column-label",
        "data/alter-column-label",
        "data/create-icon-button",
        "data/alter-icon-button",
        "data/tools",
        "data/schema",
        "data/row-toolbar",
        "data/row-detail",
        "data/card-sql",
        "data/row",
        "data/cards",
        "data/list-filters",
        "tag/items",
        "swatch/items",
        "table/items",
    ),
)
def test_resource_names_do_not_change_page_layout(
    page, name_collision_server, width, path
):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": width, "height": 664})
    page.goto(name_collision_server + path)
    expect(page.locator("h1")).to_be_visible()
    assert page.locator("body").bounding_box()["width"] == pytest.approx(width, abs=1)
    assert page.evaluate("document.documentElement.scrollWidth") <= width + 1
    page.mouse.move(width / 2, 550)
    page.mouse.wheel(0, 500)
    page.wait_for_function("scrollY > 0")


@pytest.mark.playwright
@pytest.mark.parametrize(
    "table",
    (
        "create-column-headings",
        "alter-column-headings",
        "create-column-label",
        "alter-column-label",
    ),
)
def test_row_pages_are_visible_with_component_table_names(
    page, name_collision_server, table
):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": 390, "height": 664})
    page.goto(f"{name_collision_server}data/{table}/1")
    expect(page.locator("h1")).to_be_visible()
    expect(page.locator(".row-fields")).to_be_visible()
    assert page.locator("body").bounding_box()["width"] == pytest.approx(390, abs=1)


@pytest.mark.playwright
def test_count_all_preserves_page_for_table_named_count(page, name_collision_server):
    from playwright.sync_api import expect

    page.goto(name_collision_server + "data/count?id__gt=1")
    page.get_by_role("button", name="count all", exact=True).click()
    expect(page.locator(".table-summary .table-count")).to_have_text("10,001 rows")
    expect(page.locator("h1")).to_be_visible()
    expect(page.locator("table.rows-and-columns")).to_be_visible()
    expect(page.locator(".count-all")).to_have_count(0)


@pytest.mark.playwright
def test_count_all_error_retry(page, datasette_server):
    page.goto(datasette_server + "data/count_numbers?id__gt=1")
    page.route(
        "**/count_numbers/-/count?*",
        lambda route: route.fulfill(
            status=400,
            content_type="application/json",
            body=json.dumps({"ok": False, "errors": ["Count query timed out"]}),
        ),
    )
    button = page.get_by_role("button", name="count all", exact=True)
    button.click()
    page.wait_for_function(
        'document.querySelector(".count-error").textContent === "Count query timed out"'
    )
    assert button.is_enabled()
    page.unroute("**/count_numbers/-/count?*")
    button.click()
    page.wait_for_function(
        'document.querySelector(".table-count").textContent === "10,001 rows"'
    )
    assert page.locator(".count-error").inner_text() == ""


@pytest.mark.playwright
def test_long_values_are_clamped_and_expand(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/long_notes")
    # Only the twelve-line value is clamped
    boxes = page.locator("table.rows-and-columns .long-value")
    expect(boxes).to_have_count(1)
    assert page.locator("td.col-body").nth(1).inner_text() == "A short note"
    cell_height = page.locator("td.col-body").first.evaluate(
        "td => td.getBoundingClientRect().height"
    )
    assert cell_height < 100

    toggle = page.locator(".long-value-toggle")
    expect(toggle).to_have_text("expand")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(toggle).to_have_attribute("aria-label", "expand: body, Long")
    column_toggle = page.locator('th[data-column="body"] .column-expand-toggle')
    expect(column_toggle).to_have_text("expand all")

    toggle.click()
    expect(toggle).to_have_text("collapse")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(boxes).to_have_class(re.compile(r"\bis-expanded\b"))
    expect(column_toggle).to_have_text("collapse all")
    assert (
        page.locator("td.col-body").first.evaluate(
            "td => td.getBoundingClientRect().height"
        )
        > 200
    )

    # The column header toggle collapses every long value
    column_toggle.click()
    expect(toggle).to_have_text("expand")
    expect(column_toggle).to_have_text("expand all")


@pytest.mark.playwright
@pytest.mark.parametrize("width", (320, 390, 576, 1280))
@pytest.mark.parametrize("query_name", ("𝐜𝐢𝐭𝐢𝐞𝐬", "long_sql_token"))
def test_saved_query_sql_fits_viewport(page, datasette_server, width, query_name):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": width, "height": 844})
    page.goto(datasette_server + "fixtures/" + query_name)
    sql = page.locator("pre#sql-query")
    expect(sql).to_be_visible()
    assert sql.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert page.evaluate("document.documentElement.scrollWidth") <= width + 1


@pytest.mark.playwright
def test_long_values_are_clamped_on_query_page(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/-/query?sql=select+title,+body+from+long_notes")
    expect(page.locator("table.rows-and-columns .long-value")).to_have_count(1)
    expect(page.locator(".long-value-toggle")).to_have_attribute(
        "aria-label", "expand: body, Long"
    )
    expect(page.locator("thead .column-expand-toggle")).to_have_text("expand all")


@pytest.mark.playwright
def test_freeze_pin_on_query_page_freezes_header_only(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/-/query?sql=select+title,+body+from+long_notes")
    table = page.locator("table.rows-and-columns")
    # Query results have no primary key: the pin goes in the first header
    pin = page.locator("thead th").first.locator(".freeze-toggle")
    expect(pin).to_have_attribute("aria-label", "Freeze the header row")
    pin.click()
    expect(pin).to_have_attribute("aria-pressed", "true")
    expect(table).to_have_attribute("data-freeze", "0")
    position = "el => getComputedStyle(el).position"
    assert page.locator("thead th").first.evaluate(position) == "sticky"
    assert page.locator("tbody td").first.evaluate(position) == "static"


@pytest.mark.playwright
def test_freeze_pin_freezes_header_and_key_column(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/long_notes")
    table = page.locator("table.rows-and-columns")
    pin = page.locator('th[data-column="id"] .freeze-toggle')
    expect(pin).to_have_attribute("aria-pressed", "false")
    expect(table).not_to_have_attribute("data-freeze", "1")

    pin.click()
    expect(pin).to_have_attribute("aria-pressed", "true")
    expect(table).to_have_attribute("data-freeze", "1")
    assert (
        page.locator("thead th").first.evaluate("th => getComputedStyle(th).position")
        == "sticky"
    )
    assert page.evaluate("localStorage.getItem('datasette-table-freeze')") == "1"

    # The choice applies to every table, and survives a reload
    page.goto(datasette_server + "data/projects")
    expect(page.locator('th[data-column="id"] .freeze-toggle')).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(table).to_have_attribute("data-freeze", "1")

    page.locator('th[data-column="id"] .freeze-toggle').click()
    expect(table).not_to_have_attribute("data-freeze", "1")
    assert page.evaluate("localStorage.getItem('datasette-table-freeze')") == "0"


PANEL_PLUGIN_SCRIPT = """
document.addEventListener("datasette_init", function (event) {
  event.detail.registerPlugin("panel-plugin", {
    version: 0.1,
    makeAboveTablePanelConfigs: () => ["First", "Second", "Third"].map((name) => ({
      id: name.toLowerCase() + "-panel",
      label: name + " panel",
      render: (node) => {
        node.innerHTML = "<p>" + name + " panel content</p>";
      },
    })),
  });
});
"""


@pytest.mark.playwright
def test_above_table_panel_tabs_show_selected_state(page, datasette_server):
    from playwright.sync_api import expect

    page.add_init_script(PANEL_PLUGIN_SCRIPT)
    page.goto(f"{datasette_server}data/projects")

    tablist = page.get_by_role("tablist")
    expect(tablist).to_have_count(1)
    expect(tablist).to_have_accessible_name("Panels")
    tabs = tablist.get_by_role("tab")
    expect(tabs).to_have_count(3)
    first, second, third = tabs.nth(0), tabs.nth(1), tabs.nth(2)

    def expect_selected(selected):
        for tab in (first, second, third):
            is_selected = tab == selected
            expect(tab).to_have_attribute(
                "aria-selected", "true" if is_selected else "false"
            )
            # Only the selected tab is in the tab order
            expect(tab).to_have_attribute("tabindex", "0" if is_selected else "-1")
            panel = page.locator(f"#{tab.get_attribute('aria-controls')}")
            expect(panel).to_have_attribute("role", "tabpanel")
            expect(panel).to_have_attribute("aria-labelledby", tab.get_attribute("id"))
            if is_selected:
                expect(panel).to_be_visible()
                expect(panel).to_have_accessible_name(tab.inner_text())
            else:
                expect(panel).to_be_hidden()

    def underline(tab):
        return tab.evaluate("el => getComputedStyle(el).borderBottomWidth")

    # The first panel is selected by default
    expect_selected(first)
    expect(page.get_by_role("tabpanel")).to_have_text("First panel content")
    # ... and the selected state is visible without relying on colour
    assert underline(first) == "3px"
    assert underline(second) == "0px"

    second.click()
    expect_selected(second)
    assert underline(first) == "0px"
    assert underline(second) == "3px"

    # Arrow keys move between the tabs, wrapping at either end
    page.keyboard.press("ArrowRight")
    expect(third).to_be_focused()
    expect_selected(third)
    page.keyboard.press("ArrowRight")
    expect(first).to_be_focused()
    expect_selected(first)
    page.keyboard.press("ArrowLeft")
    expect(third).to_be_focused()
    expect_selected(third)
    page.keyboard.press("Home")
    expect(first).to_be_focused()
    expect_selected(first)
    page.keyboard.press("End")
    expect(third).to_be_focused()
    expect_selected(third)

    # Tab leaves the tablist for the selected panel
    page.keyboard.press("Tab")
    expect(page.get_by_role("tabpanel")).to_be_focused()
    expect(page.get_by_role("tabpanel")).to_have_text("Third panel content")


@pytest.mark.playwright
def test_above_table_panel_keeps_selection_when_plugin_registers_later(
    page, datasette_server
):
    from playwright.sync_api import expect

    page.add_init_script(PANEL_PLUGIN_SCRIPT)
    page.goto(f"{datasette_server}data/projects")
    tabs = page.get_by_role("tab")
    tabs.nth(1).click()
    page.evaluate("""
        window.__DATASETTE__.registerPlugin("late-plugin", {
          version: 0.1,
          makeAboveTablePanelConfigs: () => [
            {id: "late", label: "Late panel", render: (node) => {}},
          ],
        });
        """)
    expect(page.get_by_role("tablist")).to_have_count(1)
    expect(tabs).to_have_count(4)
    expect(tabs.nth(1)).to_have_attribute("aria-selected", "true")
    expect(tabs.nth(3)).to_have_attribute("aria-selected", "false")
    expect(page.get_by_role("tabpanel")).to_have_text("Second panel content")


@pytest.mark.playwright
def test_suggested_facets_load_after_page(page, datasette_server):
    held = []
    page.route("**/facetable/-/suggested-facets*", held.append)
    page.goto(datasette_server + "fixtures/facetable?planet_int=1")
    # The page is usable while the suggestions are being calculated
    suggested = page.locator(".suggested-facets")
    suggested.get_by_text("Loading").wait_for()
    assert page.locator("table.rows-and-columns tbody tr").count() > 0
    held[0].continue_()
    link = suggested.get_by_role("link", name="state", exact=True)
    link.wait_for()
    assert suggested.count() == 1
    assert suggested.get_by_text("Loading").count() == 0
    page.unroute("**/facetable/-/suggested-facets*")
    link.click()
    page.wait_for_url("**/fixtures/facetable?planet_int=1&_facet=state")
    page.locator(".facet-info").first.wait_for()


def _table_top(page):
    return page.locator("table.rows-and-columns").bounding_box()["y"]


@pytest.mark.playwright
@pytest.mark.parametrize(
    "status,message", ((200, "None found"), (500, "Could not be loaded"))
)
def test_suggested_facets_none(page, datasette_server, status, message):
    held = []
    page.route("**/facetable/-/suggested-facets*", held.append)
    page.goto(datasette_server + "fixtures/facetable")
    page.locator(".suggested-facets-status").wait_for()
    before = _table_top(page)
    held[0].fulfill(status=status, content_type="text/html", body="")
    page.locator(".suggested-facets").get_by_text(message).wait_for()
    assert _table_top(page) == before


@pytest.mark.playwright
@pytest.mark.parametrize("width", (375, 1200))
def test_suggested_facets_one_line(page, datasette_server, width):
    page.set_viewport_size({"width": width, "height": 800})
    held = []
    page.route("**/facetable/-/suggested-facets*", held.append)
    page.goto(datasette_server + "fixtures/facetable")
    page.locator(".suggested-facets-status").wait_for()
    before = _table_top(page)
    held[0].continue_()
    more = page.locator(".suggested-facets-more")
    more.wait_for()
    assert abs(_table_top(page) - before) < 1
    links = page.locator("a.suggested-facet")
    visible = links.locator("visible=true")
    collapsed_count = visible.count()
    assert 1 <= collapsed_count < links.count()
    assert more.inner_text() == f"+{links.count() - collapsed_count} more"
    assert more.get_attribute("aria-expanded") == "false"
    first_box = links.first.bounding_box()
    more.click()
    assert more.inner_text() == "Show fewer"
    assert more.get_attribute("aria-expanded") == "true"
    assert visible.count() == links.count()
    label = page.locator(".suggested-facets-label").bounding_box()
    # The first line stays beside the label, the next starts below the label
    expanded_box = links.first.bounding_box()
    assert abs(expanded_box["x"] - first_box["x"]) < 1
    assert abs(expanded_box["y"] - first_box["y"]) < 1
    second_line = next(
        box
        for box in (link.bounding_box() for link in links.all())
        if box["y"] > first_box["y"] + 5
    )
    assert abs(second_line["x"] - label["x"]) < 1
    more.click()
    assert visible.count() == collapsed_count
    # A narrower window has room for fewer
    if width == 1200:
        page.set_viewport_size({"width": 375, "height": 800})
        page.wait_for_function(
            "n => document.querySelectorAll("
            "'.suggested-facets-list li:not([hidden]) a').length < n",
            arg=collapsed_count,
        )


@pytest.mark.playwright
def test_suggested_facets_keep_columns_changed_while_loading(page, datasette_server):
    held = []
    page.route("**/facetable/-/suggested-facets*", held.append)
    page.goto(datasette_server + "fixtures/facetable")
    page.locator(".suggested-facets-status").wait_for()
    assert page.evaluate("showColumnsInPlace(['state', 'created'])")
    held[0].continue_()
    link = page.locator("a.suggested-facet", has_text="state").first
    link.wait_for()
    href = link.get_attribute("href")
    assert "_col=state&_col=created" in href
    assert "_facet=state" in href


@pytest.mark.playwright
@pytest.mark.parametrize("width", (375, 1200))
@pytest.mark.parametrize("cached", (False, True))
def test_suggested_facets_do_not_move_table(page, tmp_path, width, cached):
    db_path = tmp_path / "many.db"
    conn = sqlite3.connect(db_path)
    columns = [f"column_number_{i}" for i in range(12)]
    conn.execute(f"create table t (id integer primary key, {', '.join(columns)})")
    conn.executemany(
        f"insert into t values (null, {', '.join('?' for _ in columns)})",
        ([str(n % 3)] * 12 for n in range(200)),
    )
    conn.commit()
    conn.close()
    port = find_free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "datasette", str(db_path), "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        page.set_viewport_size({"width": width, "height": 800})
        if cached:
            assert page.request.get(url + "many/t/-/suggested-facets").ok
        fetches = []
        page.on(
            "request",
            lambda request: (
                fetches.append(request.url)
                if "suggested-facets" in request.url
                else None
            ),
        )
        # Where the page puts the table before any of table.js has run
        page.route("**/table.js*", lambda route: route.abort())
        page.goto(url + "many/t")
        assert page.locator(".suggested-facets-more").count() == 0
        before = _table_top(page)
        page.unroute("**/table.js*")
        page.goto(url + "many/t")
        page.locator(".suggested-facets-more").wait_for()
        assert abs(_table_top(page) - before) < 1
        assert len(fetches) == (0 if cached else 1)
    finally:
        process.terminate()
        process.communicate(timeout=10)
