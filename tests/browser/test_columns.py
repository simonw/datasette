import pytest


@pytest.mark.playwright
def test_column_chooser_selection_and_drag_in_document(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/projects")
    page.emulate_media(reduced_motion="reduce")
    page.evaluate("""() => {
        const chooser = document.createElement('column-chooser');
        chooser.id = 'additional-chooser';
        document.body.append(chooser);
        window.appliedColumns = null;
        chooser.open({
            columns: ['title', 'notes', 'score'],
            selected: ['title', 'notes'],
            onApply: columns => { window.appliedColumns = columns; }
        });
    }""")
    chooser = page.locator("#additional-chooser")
    dialog = chooser.get_by_role("dialog", name="Choose columns")
    expect(dialog).to_be_visible()
    assert dialog.evaluate("""node => {
        const id = node.getAttribute('aria-labelledby');
        return document.querySelectorAll(`#${id}`).length === 1 &&
            node.contains(document.getElementById(id));
    }""")
    expect(dialog.locator(".modal-meta")).to_have_text("2 of 3 selected")
    dialog.get_by_role("button", name="Deselect all", exact=True).click()
    expect(dialog.locator(".modal-meta")).to_have_text("0 of 3 selected")
    dialog.get_by_role("button", name="Select all", exact=True).click()
    expect(dialog.locator(".modal-meta")).to_have_text("3 of 3 selected")
    # Move title after score using the same pointer events as mouse/touch dragging.
    handle = dialog.locator(".drag-handle").first.bounding_box()
    target = dialog.locator(".drag-item").last.bounding_box()
    page.mouse.move(handle["x"] + handle["width"] / 2, handle["y"] + 24)
    page.mouse.down()
    page.mouse.move(target["x"] + 24, target["y"] + target["height"] - 4, steps=5)
    expect(dialog.locator(".drag-reorder-ghost")).to_be_visible()
    page.mouse.up()
    labels = dialog.locator(".drag-list .drag-item-label")
    expect(labels).to_have_text(["notes", "score", "title"])
    # The handles are buttons, which the arrow keys move
    handle = dialog.locator(".drag-list").get_by_role(
        "button", name="Reorder title", exact=True
    )
    handle.focus()
    page.keyboard.press("ArrowUp")
    expect(labels).to_have_text(["notes", "title", "score"])
    expect(handle).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(labels).to_have_text(["notes", "score", "title"])
    dialog.get_by_role("button", name="Apply", exact=True).click()
    expect(dialog).not_to_be_visible()
    assert page.evaluate("appliedColumns") == ["notes", "score", "title"]
    chooser.evaluate(
        "node => node.open({columns: ['title', 'notes'], selected: ['title']})"
    )
    dialog.get_by_role("button", name="Deselect all", exact=True).click()
    dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(dialog).not_to_be_visible()
    assert page.evaluate("appliedColumns") == ["notes", "score", "title"]


def _shown_columns(page):
    return page.evaluate("""() => Array.from(
        document.querySelectorAll("table.rows-and-columns thead th")
    ).map(th => th.dataset.colValue)""")


LAYOUT_KEY = "datasette:columns:/data/projects"


@pytest.mark.playwright
def test_chosen_columns_are_remembered(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    default = _shown_columns(page)
    assert default == ["id", "title", "metadata", "logo", "notes", "score"]
    # Nothing to reset yet
    page.evaluate("openColumnChooser()")
    dialog = page.locator("column-chooser dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("button", name="Reset to default")).to_be_hidden()
    # Untick three columns and apply
    for column in ("metadata", "logo", "notes"):
        dialog.locator(".drag-item", has_text=column).locator("input").uncheck()
    dialog.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(table_url + "?_col=title&_col=score")
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","score"]'
    )
    # A link to the table that says nothing about columns shows them again:
    # a row page's breadcrumbs, and with the page's other arguments kept
    page.goto(datasette_server + "data/projects/1")
    page.locator("p.crumbs a", has_text="projects").click()
    expect(page).to_have_url(table_url + "?_col=title&_col=score")
    assert _shown_columns(page) == ["id", "title", "score"]
    page.goto(table_url + "?_sort_desc=title")
    expect(page).to_have_url(table_url + "?_sort_desc=title&_col=title&_col=score")
    # Going back does not land on the URL that was replaced
    page.go_back()
    expect(page).to_have_url(table_url + "?_col=title&_col=score")


@pytest.mark.playwright
def test_links_with_columns_are_obeyed_and_not_remembered(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    page.evaluate(f'localStorage.setItem({LAYOUT_KEY!r}, \'["title","score"]\')')
    # Someone else's link: its columns, and the remembered ones are kept
    page.goto(table_url + "?_col=notes")
    expect(page).to_have_url(table_url + "?_col=notes")
    assert _shown_columns(page) == ["id", "notes"]
    page.goto(table_url + "?_nocol=notes")
    expect(page).to_have_url(table_url + "?_nocol=notes")
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","score"]'
    )


@pytest.mark.playwright
def test_remembered_columns_that_are_gone(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    # A column that no longer exists is dropped, not a 400 error
    page.evaluate(f'localStorage.setItem({LAYOUT_KEY!r}, \'["title","gone","score"]\')')
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_col=title&_col=score")
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","score"]'
    )
    # If none of them exist the table shows its default columns
    page.evaluate(f"localStorage.setItem({LAYOUT_KEY!r}, '[\"gone\"]')")
    page.goto(table_url)
    expect(page).to_have_url(table_url)
    assert len(_shown_columns(page)) == 6
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None


@pytest.mark.playwright
def test_reset_and_column_menu_update_remembered_columns(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    # "Hide this column" in the column menu is remembered too
    page.locator('th[data-column="notes"] .column-menu-trigger').click()
    panel = page.locator("#column-actions-menu")
    panel.get_by_role("menuitem", name="Hide this column", exact=True).click()
    expect(page).to_have_url(
        table_url + "?_col=title&_col=metadata&_col=logo&_col=score"
    )
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","metadata","logo","score"]'
    )
    # Reset to default forgets them
    page.evaluate("openColumnChooser()")
    dialog = page.locator("column-chooser dialog")
    dialog.get_by_role("button", name="Reset to default").click()
    expect(page).to_have_url(table_url)
    assert len(_shown_columns(page)) == 6
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None
    # ...and so does "Show all columns"
    page.evaluate(f"localStorage.setItem({LAYOUT_KEY!r}, '[\"title\"]')")
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_col=title")
    page.locator('th[data-column="title"] .column-menu-trigger').click()
    panel.get_by_role("menuitem", name="Show all columns", exact=True).click()
    expect(page).to_have_url(table_url)
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None


@pytest.mark.playwright
def test_hiding_a_column_does_not_load_the_page(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url + "?_size=1")
    page.evaluate("window.notReloaded = true")
    page.locator('th[data-column="notes"] .column-menu-trigger').click()
    page.locator("#column-actions-menu").get_by_role(
        "menuitem", name="Hide this column", exact=True
    ).click()
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)
    expect(page).to_have_url(
        table_url + "?_size=1&_col=title&_col=metadata&_col=logo&_col=score"
    )
    assert page.evaluate("window.notReloaded") is True
    # Every row lost its cell too
    assert page.evaluate("""() => Array.from(
        document.querySelectorAll("table.rows-and-columns tr")
    ).every(tr => tr.children.length === 5)""")
    # Links the server wrote with the old columns have the new ones
    sort = page.locator('th[data-column="title"] a')
    assert sort.get_attribute("href") == (
        "/data/projects?_size=1&_sort=title&_col=title&_col=metadata"
        "&_col=logo&_col=score"
    )
    sort.click()
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)
    expect(page.locator('th[data-column="title"]')).to_have_count(1)


@pytest.mark.playwright
def test_column_actions_in_the_columns_dialog(page, datasette_server):
    # On a small screen, where the headings and their menus are not shown,
    # each column's actions are listed under it in the "Choose columns" dialog
    from playwright.sync_api import expect

    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.set_viewport_size({"width": 390, "height": 844})
    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    expect(page.locator(".column-actions-mobile")).to_have_count(0)
    page.locator(".columns-button").click()
    dialog = page.locator("column-chooser dialog")
    expect(dialog).to_be_visible()
    # The primary key is listed first and cannot be unticked, but has actions
    first = dialog.locator(".drag-item").first
    expect(first.locator(".drag-item-label")).to_have_text("id")
    expect(first.locator("input")).to_be_checked()
    expect(first.locator("input")).to_be_disabled()
    expect(first.get_by_role("button", name="Actions for column id")).to_be_visible()
    # Select all and deselect all leave it alone
    dialog.get_by_role("button", name="Deselect all", exact=True).click()
    expect(first.locator("input")).to_be_checked()
    dialog.get_by_role("button", name="Select all", exact=True).click()

    title = dialog.locator(".drag-item", has_text="title")
    toggle = title.get_by_role("button", name="Actions for column title")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    actions = title.locator(".drag-item-actions")
    expect(actions.get_by_role("link", name="Sort descending")).to_be_visible()
    # Hiding a column is its checkbox
    expect(actions.get_by_text("Hide this column")).to_have_count(0)

    # Column statistics opens on top, and closing it leaves the dialog as it was
    dialog.locator(".drag-item", has_text="notes").locator("input").uncheck()
    actions.get_by_role("button", name="Column statistics").click()
    stats = page.get_by_role("dialog", name="Column statistics")
    expect(stats).to_be_visible()
    page.keyboard.press("Escape")
    expect(stats).not_to_be_visible()
    expect(dialog).to_be_visible()
    expect(actions.get_by_role("button", name="Column statistics")).to_be_focused()
    expect(
        dialog.locator(".drag-item", has_text="notes").locator("input")
    ).not_to_be_checked()

    # A link applies the columns that have not been applied yet as well
    actions.get_by_role("link", name="Sort descending").click()
    expect(page).to_have_url(
        table_url + "?_sort_desc=title&_col=title&_col=metadata&_col=logo&_col=score"
    )
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","metadata","logo","score"]'
    )
    assert page_errors == []


@pytest.mark.playwright
def test_reorder_columns_below_the_primary_key(page, datasette_server):
    # The primary key's row is not one of the rows that can be moved, so
    # moving the others puts the right columns in the right places
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    page.locator(".columns-button").click()
    dialog = page.locator("column-chooser dialog")
    handle = dialog.get_by_role("button", name="Reorder title")
    handle.focus()
    page.keyboard.press("ArrowDown")
    dialog.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(
        table_url + "?_col=metadata&_col=title&_col=logo&_col=notes&_col=score"
    )


@pytest.mark.playwright
def test_show_all_columns_after_hiding_one_in_place(page, datasette_server):
    # Starting from the default columns, the "Show all columns" link has no
    # columns in it, the same as the page as it loaded: it must not be given
    # the columns from after the change
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url + "?_size=1")
    panel = page.locator("#column-actions-menu")
    page.locator('th[data-column="notes"] .column-menu-trigger').click()
    panel.get_by_role("menuitem", name="Hide this column", exact=True).click()
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)
    page.locator('th[data-column="title"] .column-menu-trigger').click()
    panel.get_by_role("menuitem", name="Show all columns", exact=True).click()
    expect(page).to_have_url(table_url + "?_size=1")
    expect(page.locator('th[data-column="notes"]')).to_have_count(1)
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None


KNOWN_KEY = "datasette:columns-known:/data/projects"


@pytest.mark.playwright
def test_remembered_columns_show_columns_added_since(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    # Remembered when the table had no notes column: it was not hidden, it
    # was not there. metadata, logo and score were there, and were hidden
    page.evaluate(f"""() => {{
        localStorage.setItem({LAYOUT_KEY!r}, '["title"]');
        localStorage.setItem(
            {KNOWN_KEY!r}, '["id","title","metadata","logo","score"]'
        );
    }}""")
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_col=title&_col=notes")
    assert _shown_columns(page) == ["id", "title", "notes"]
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","notes"]'
    )
    # Hiding it now is remembered: it does not come back
    page.locator('th[data-column="notes"] .column-menu-trigger').click()
    page.locator("#column-actions-menu").get_by_role(
        "menuitem", name="Hide this column", exact=True
    ).click()
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_col=title")


@pytest.mark.playwright
def test_alter_table_with_chosen_columns(page, datasette_server):
    # Renaming a column that the URL lists must not reload onto a 400 error,
    # and a column that is added is shown
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    page.locator('th[data-column="metadata"] .column-menu-trigger').click()
    page.locator("#column-actions-menu").get_by_role(
        "menuitem", name="Hide this column", exact=True
    ).click()
    expect(page).to_have_url(table_url + "?_col=title&_col=logo&_col=notes&_col=score")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()
    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    names = dialog.locator(".table-alter-column-name")
    index = [names.nth(i).input_value() for i in range(names.count())].index("notes")
    names.nth(index).fill("remarks")
    dialog.locator(".table-alter-add-column").click()
    dialog.locator(".table-alter-column-name").last.fill("status")
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review").wait_for()
    dialog.locator(".table-alter-save").click()
    # The remembered columns, without the one that is gone and with the two
    # that are new
    expect(page).to_have_url(
        table_url + "?_col=title&_col=logo&_col=score&_col=remarks&_col=status"
    )
    assert _shown_columns(page) == ["id", "title", "logo", "score", "remarks", "status"]


def _drag_handle(page, column):
    return page.locator(f'th[data-column="{column}"] .column-drag-handle')


@pytest.mark.playwright
def test_drag_a_column_heading_to_move_and_hide(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.set_viewport_size({"width": 1400, "height": 800})
    page.goto(table_url)
    page.evaluate("window.notReloaded = true")

    def centre(locator):
        box = locator.bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    # Drag notes to before title
    x, y = centre(_drag_handle(page, "notes"))
    target_x, _ = centre(page.locator('th[data-column="title"]'))
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 20, y, steps=2)
    page.mouse.move(target_x - 30, y, steps=8)
    expect(page.locator(".column-remove-zone.is-shown")).to_be_visible()
    page.mouse.up()
    expect(page).to_have_url(
        table_url + "?_col=notes&_col=title&_col=metadata&_col=logo&_col=score"
    )
    assert _shown_columns(page) == ["id", "notes", "title", "metadata", "logo", "score"]
    # Drop logo on the "Hide column" strip at the left of the window
    x, y = centre(_drag_handle(page, "logo"))
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 20, y, steps=2)
    page.mouse.move(20, y, steps=8)
    expect(page.locator(".column-remove-zone.is-active")).to_be_visible()
    page.mouse.up()
    expect(page.locator('th[data-column="logo"]')).to_have_count(0)
    expect(page).to_have_url(
        table_url + "?_col=notes&_col=title&_col=metadata&_col=score"
    )
    # Hold score and press D
    x, y = centre(_drag_handle(page, "score"))
    page.mouse.move(x, y)
    page.mouse.down()
    page.keyboard.press("d")
    page.mouse.up()
    expect(page.locator('th[data-column="score"]')).to_have_count(0)
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["notes","title","metadata"]'
    )
    assert page.evaluate("window.notReloaded") is True
    expect(page.locator(".column-remove-zone.is-shown")).to_have_count(0)


@pytest.mark.playwright
def test_clicking_a_drag_handle_near_the_left_edge_hides_nothing(
    page, datasette_server
):
    # A handle that is already over where the "Hide column" strip appears:
    # pressing and releasing it without moving is not a drop on the strip
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.set_viewport_size({"width": 1400, "height": 800})
    page.goto(table_url)
    handle = _drag_handle(page, "title")
    handle.evaluate("""handle => {
        const wrapper = handle.closest(".table-wrapper");
        wrapper.style.width = "300px";
        wrapper.style.overflowX = "auto";
        wrapper.scrollLeft += handle.getBoundingClientRect().right - 60;
    }""")
    box = handle.bounding_box()
    assert box["x"] < 96
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.up()
    page.wait_for_timeout(400)
    expect(page.locator('th[data-column="title"]')).to_have_count(1)
    expect(page).to_have_url(table_url)
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None
