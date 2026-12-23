import re

import pytest


def open_jump_menu(page):
    page.keyboard.press("/")
    page.locator("navigation-search .search-input").wait_for()


@pytest.mark.playwright
def test_datasette_homepage_contains_datasette(page, datasette_server):
    page.goto(datasette_server)
    assert "Datasette" in page.locator("body").inner_text()


@pytest.mark.playwright
def test_navigation_search_tracks_and_renders_recent_items(page, datasette_server):
    page.goto(datasette_server)
    open_jump_menu(page)
    search = page.locator("navigation-search .search-input")
    search.fill("projects")
    result = page.locator("navigation-search .result-item", has_text="projects").first
    result.wait_for()
    result.click()
    page.wait_for_url("**/data/projects")

    page.goto(datasette_server)
    open_jump_menu(page)
    results = page.locator("navigation-search .results-container")
    results.locator(".results-heading", has_text="Recent").wait_for()
    assert "projects" in results.inner_text()

    page.locator("navigation-search [data-clear-recent-items]").click()
    page.locator("navigation-search .results-container", has_text="Recent").wait_for(
        state="detached"
    )


@pytest.mark.playwright
def test_jump_to_homepage_with_fast_enter(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/projects")
    open_jump_menu(page)
    selected = page.locator("navigation-search .result-item.selected .result-url")
    expect(selected).to_have_text("/data/projects")
    # Press Enter without waiting for the search to replace the Recent list.
    page.keyboard.press("/")
    page.keyboard.press("Enter")
    page.wait_for_url(datasette_server)


@pytest.mark.playwright
def test_jump_by_path(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    open_jump_menu(page)
    selected = page.locator("navigation-search .result-item.selected")
    page.keyboard.press("/")
    expect(selected.locator(".result-name")).to_have_text("Homepage")
    page.keyboard.type("data/proj")
    expect(selected.locator(".result-url")).to_have_text("/data/projects")
    page.keyboard.press("Enter")
    page.wait_for_url("**/data/projects")


@pytest.mark.playwright
def test_navigation_search_renders_jump_sections_from_javascript_plugins(
    page, datasette_server
):
    page.goto(datasette_server)
    open_jump_menu(page)
    button = page.locator("navigation-search [data-playwright-agent-chat]")
    button.wait_for()
    assert button.inner_text() == "Start a new agent chat"
    button.click()
    page.wait_for_url("**/-/playwright-agent")


@pytest.mark.playwright
def test_navigation_search_created_from_javascript(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    page.evaluate("""() => {
        const search = document.createElement('navigation-search');
        search.id = 'additional-search';
        search.setAttribute('items', JSON.stringify([
            {name: 'Projects', url: '/data/projects'}
        ]));
        document.body.append(search);
        const unrelated = document.createElement('div');
        unrelated.className = 'search-container';
        unrelated.id = 'outside-search';
        document.body.append(unrelated);
        search.openMenu();
    }""")
    search = page.locator("#additional-search")
    dialog = search.get_by_role("dialog", name="Jump to", exact=True)
    expect(dialog).to_be_visible()
    # Page styles and ordinary DOM queries can reach the component's controls.
    page.add_style_tag(
        content="#additional-search .search-input { border-top-color: rgb(1, 2, 3); }"
    )
    field = dialog.get_by_role("combobox", name="Jump to", exact=True)
    expect(field).to_have_css("border-top-color", "rgb(1, 2, 3)")
    assert field.evaluate("node => document.getElementById(node.id) === node")
    expect(page.locator("#outside-search")).to_have_css("display", "block")
    field.fill("projects")
    expect(dialog.get_by_role("option")).to_contain_text("Projects")
    field.press("Enter")
    page.wait_for_url("**/data/projects")


@pytest.mark.playwright
def test_homepage_recently_visited(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    recent = page.locator("[data-homepage-recent]")
    expect(recent).to_be_hidden()
    page.goto(datasette_server + "data/projects")
    page.goto(datasette_server + "data")
    page.goto(datasette_server + "data/projects")
    page.goto(datasette_server)
    expect(recent).to_be_visible()
    names = recent.locator(".recent-item-name")
    # Visited twice, so it ranks above the database page
    expect(names.first).to_have_text("projects")
    expect(names.nth(1)).to_have_text("data")
    expect(recent.locator(".recent-item").nth(1).locator(".type-tag")).to_have_text(
        "database"
    )
    # Jump to's Recent list reads the same visit history
    page.keyboard.press("/")
    results = page.locator("navigation-search .results-container")
    results.locator(".results-heading", has_text="Recent").wait_for()
    assert "data: projects" in results.inner_text()
    page.keyboard.press("Escape")
    recent.get_by_role("button", name="Clear").click()
    expect(recent).to_be_hidden()


@pytest.mark.playwright
def test_homepage_search_keyboard_navigation(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    search = page.locator("#homepage-search-input")
    # Focused on load, so typing searches straight away
    expect(search).to_be_focused()
    page.keyboard.type("proj")
    page.wait_for_url("**/?q=proj")
    root = page.locator("[data-homepage]")
    expect(root).to_have_class(re.compile("homepage-searching"))
    expect(page.locator(".homepage-sections")).to_be_hidden()
    links = page.locator(
        "[data-homepage-results] .catalog-item-name, [data-homepage-results] .query-row-name"
    )
    expect(links.first).to_be_visible()
    active = page.locator("[data-homepage-results] .is-active")
    # The top hit is highlighted first
    expect(active).to_have_count(1)
    first_href = links.first.get_attribute("href")
    expect(active.locator("a").first).to_have_attribute("href", first_href)
    if links.count() > 1:
        page.keyboard.press("ArrowDown")
        expect(active.locator("a").first).to_have_attribute(
            "href", links.nth(1).get_attribute("href")
        )
        page.keyboard.press("ArrowUp")
        expect(active.locator("a").first).to_have_attribute("href", first_href)
    # Escape clears the search and brings the other sections back
    page.keyboard.press("Escape")
    expect(search).to_have_value("")
    expect(root).not_to_have_class(re.compile("homepage-searching"))
    # Enter opens the highlighted result
    page.keyboard.type("proj")
    page.wait_for_url("**/?q=proj")
    expect(active).to_have_count(1)
    page.keyboard.press("Enter")
    page.wait_for_url("**" + first_href)


@pytest.mark.playwright
def test_query_list_live_search_keyboard_navigation(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "-/queries")
    search = page.locator("#query-search")
    expect(search).to_be_focused()
    links = page.locator("[data-homepage-results] .query-row-name")
    expect(links).to_have_count(4)
    active = page.locator("[data-homepage-results] .is-active")
    # Nothing is highlighted until an arrow key is pressed, which works even
    # with an empty search box
    expect(active).to_have_count(0)
    page.keyboard.press("ArrowDown")
    expect(active.locator("a")).to_have_text(links.first.inner_text())
    page.keyboard.press("ArrowDown")
    expect(active.locator("a")).to_have_text(links.nth(1).inner_text())
    page.keyboard.press("ArrowUp")
    expect(active.locator("a")).to_have_text(links.first.inner_text())
    page.keyboard.type("project by")
    page.wait_for_url("**/-/queries?q=project+by")
    expect(links).to_have_count(1)
    expect(page.locator(".homepage-summary")).to_contain_text("1 query")
    expect(active).to_have_count(1)
    expect(active.locator("a")).to_have_text("Project by title")
    # Escape clears the search and shows every query again
    page.keyboard.press("Escape")
    expect(search).to_have_value("")
    expect(links).to_have_count(4)
    # Down moves the highlight, Enter opens it
    page.keyboard.type("project")
    page.wait_for_url("**/-/queries?q=project")
    expect(active.locator("a")).to_have_text(links.first.inner_text())
    page.keyboard.press("ArrowDown")
    second_href = links.nth(1).get_attribute("href")
    expect(active.locator("a")).to_have_attribute("href", second_href)
    page.keyboard.press("Enter")
    page.wait_for_url("**" + second_href)


@pytest.mark.playwright
def test_homepage_slash_opens_jump_menu(page, datasette_server):
    page.goto(datasette_server)
    open_jump_menu(page)
    assert page.locator("#homepage-search-input").input_value() == ""


@pytest.mark.playwright
def test_homepage_sections_from_javascript_plugins(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    section = page.locator(
        '.homepage-section[data-homepage-section-id="playwright-homepage"]'
    )
    expect(section.locator(".homepage-section-heading h2")).to_have_text(
        "Playwright section"
    )
    expect(section.locator("[data-playwright-homepage-section]")).to_have_text(
        "Hello from a plugin"
    )
    # Hidden while searching
    page.keyboard.type("proj")
    expect(section).to_be_hidden()
