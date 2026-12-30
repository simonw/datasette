import json
import re
from urllib.parse import quote

import pytest

from .helpers import data_query, start_datasette_server


@pytest.fixture
def bulk_server(tmp_path):
    yield from start_datasette_server(
        tmp_path, {"update-row": True, "delete-row": True}
    )


@pytest.mark.playwright
def test_bulk_update_waits_for_latest_preview(page, bulk_server):
    from playwright.sync_api import expect

    # Eight London rows and one Paris row
    page.goto(f"{bulk_server}data/stats_demo?score__lte=9")
    page.locator('th[data-column="city"] .column-menu-trigger').click()
    page.get_by_role("menuitem", name="Bulk update this column").click()
    dialog = page.locator("#bulk-update-dialog")
    field = dialog.get_by_role("textbox", name="New value for city")
    submit = dialog.locator(".bu-submit-btn")
    field.fill("London")
    expect(submit).to_have_text("Update 1 row")
    expect(submit).to_be_enabled()

    # Try to submit in the same event loop turn, before the debounce timer.
    disabled = field.evaluate("""input => {
        input.value = "Oslo";
        input.dispatchEvent(new Event("input", { bubbles: true }));
        const button = document.querySelector(".bu-submit-btn");
        const disabled = button.disabled;
        button.click();
        return disabled;
    }""")
    assert disabled
    expect(submit).to_have_text("Update 9 rows")
    assert data_query(
        bulk_server, "select count(*) from stats_demo where city='London'"
    ) == [[8]]
    submit.click()
    expect(page.locator(".bu-status-banner")).to_contain_text("Updated 9 rows")
    assert data_query(
        bulk_server, "select count(*) from stats_demo where city='London'"
    ) == [[0]]


@pytest.mark.playwright
@pytest.mark.parametrize("action", ["update", "delete"])
def test_bulk_action_rechecks_scope_before_writing(page, bulk_server, action):
    from playwright.sync_api import expect

    page.goto(f"{bulk_server}data/stats_demo?city=London")
    page.locator(f'[data-table-action="bulk-{action}"]').click()
    dialog = page.locator(f"#bulk-{action}-dialog")
    if action == "update":
        dialog.locator(".bu-col-select").select_option("city")
        dialog.get_by_role("textbox", name="New value for city").fill("Oslo")
    submit = dialog.locator(".bu-submit-btn, .bd-submit-btn")
    expect(submit).to_have_text(f"{action.title()} 8 rows")
    # A plugin can change the active query without navigating.
    page.evaluate('history.replaceState(null, "", "?city=Paris")')
    submit.click()
    expect(submit).to_have_text(f"{action.title()} 5 rows")
    expect(dialog.locator(".bu-scope-pill")).to_contain_text("Paris")
    assert data_query(
        bulk_server, "select count(*) from stats_demo where city='Paris'"
    ) == [[5]]


@pytest.mark.playwright
def test_bulk_update_reconfirms_all_rows_after_edit(page, bulk_server):
    from playwright.sync_api import expect

    page.goto(f"{bulk_server}data/stats_demo")
    page.locator('[data-table-action="bulk-update"]').click()
    dialog = page.locator("#bulk-update-dialog")
    dialog.locator(".bu-col-select").select_option("city")
    field = dialog.get_by_role("textbox", name="New value for city")
    field.fill("London")
    submit = dialog.locator(".bu-submit-btn")
    expect(submit).to_have_text("Update 12 rows")
    confirm = dialog.locator(".bu-confirm-all-checkbox")
    confirm.check()
    expect(submit).to_be_enabled()
    field.fill("Paris")
    expect(submit).to_have_text("Update 15 rows")
    expect(confirm).not_to_be_checked()
    expect(submit).to_be_disabled()


@pytest.mark.playwright
def test_bulk_update_clears_selection_and_refreshes_counts(page, bulk_server):
    from playwright.sync_api import expect

    page.goto(f"{bulk_server}data/stats_demo?city=London&_size=4&_facet=city")
    page.locator('[data-table-action="toggle-select-rows"]').click()
    page.locator(".bu-row-checkbox").first.check()
    page.locator(".bu-select-bar-update").click()
    dialog = page.locator("#bulk-update-dialog")
    dialog.locator(".bu-col-select").select_option("city")
    dialog.get_by_role("textbox", name="New value for city").fill("Paris")
    expect(dialog.locator(".bu-diff-table")).to_contain_text("Paris")
    dialog.locator(".bu-submit-btn").click()
    banner = page.locator(".bu-status-banner")
    expect(banner).to_contain_text("Updated 1 row")
    expect(page.locator(".table-summary")).to_contain_text("7 rows")
    expect(page.locator(".page-position-text")).to_contain_text("of 7")
    expect(page.locator(".facet-selected .facet-count")).to_have_text("7")
    expect(page.locator(".bu-row-checkbox:checked")).to_have_count(0)
    expect(page.locator(".bu-select-bar-delete")).to_be_disabled()

    # The next delete must only target the newly checked row, not the hidden one.
    page.locator(".bu-row-checkbox").first.check()
    page.locator(".bu-select-bar-delete").click()
    delete = page.locator("#bulk-delete-dialog")
    expect(delete.locator(".bd-submit-btn")).to_have_text("Delete 1 row")
    expect(delete.locator(".bu-diff-pk-cell code")).to_have_text("2")
    expect(delete.get_by_text("Filtered rows (7)")).to_be_visible()
    delete.locator(".bd-cancel-btn").click()

    banner.get_by_role("button", name="Undo update").click()
    expect(banner).to_contain_text("restored 1 row")
    expect(page.locator(".table-summary")).to_contain_text("8 rows")
    expect(page.locator(".bu-select-bar-delete")).to_be_disabled()


@pytest.mark.playwright
def test_bulk_delete_filter_clears_selection(page, bulk_server):
    from playwright.sync_api import expect

    page.goto(f"{bulk_server}data/stats_demo?city=London")
    page.locator('[data-table-action="toggle-select-rows"]').click()
    page.locator(".bu-row-checkbox").first.check()
    page.locator(".bu-select-bar-delete").click()
    dialog = page.locator("#bulk-delete-dialog")
    dialog.get_by_text("Filtered rows (8)").click()
    dialog.get_by_role("button", name="Delete 8 rows").click()
    expect(page.locator(".bu-status-banner")).to_contain_text("Deleted 8 rows")
    expect(page.locator(".table-summary")).to_contain_text("0 rows")
    expect(page.locator(".bu-select-bar-update")).to_be_disabled()
    expect(page.locator(".zero-results")).to_have_text("0 records")


@pytest.mark.playwright
def test_bulk_map_values_previews_loaded_mapping(page, bulk_server):
    from playwright.sync_api import expect

    operation = {
        "column": "city",
        "op": "map_values",
        "entries": [{"from": "London", "to": "Oslo"}],
    }
    payload = quote(json.dumps({"operations": [operation]}))
    page.goto(f"{bulk_server}data/stats_demo?score__lte=9#bulk-update={payload}")
    dialog = page.locator("#bulk-update-dialog")
    expect(dialog.locator(".bu-submit-btn")).to_have_text("Update 8 rows")
    expect(dialog.locator(".bu-diff-table")).to_contain_text("Oslo")


def _update_london_rows(page, bulk_server):
    page.goto(f"{bulk_server}data/stats_demo?city=London")
    page.locator('[data-table-action="bulk-update"]').click()
    dialog = page.locator("#bulk-update-dialog")
    dialog.locator(".bu-col-select").select_option("city")
    dialog.get_by_role("textbox", name="New value for city").fill("Oslo")
    dialog.get_by_role("button", name="Update 8 rows").click()
    page.locator(".bu-status-banner").wait_for()


@pytest.mark.playwright
def test_backup_is_read_only_and_expiry_controls_work(page, bulk_server):
    from playwright.sync_api import expect

    _update_london_rows(page, bulk_server)
    page.locator('.bu-status-banner a[href*="__undo_"]').click()
    banner = page.locator(".undo-expiry-banner")
    expect(banner).to_be_visible()
    expect(page.locator("table.rows-and-columns tbody tr")).to_have_count(8)
    expect(page.locator("[data-row-action]")).to_have_count(0)
    expect(page.locator('[data-table-action^="bulk-"]')).to_have_count(0)
    banner.get_by_role("button", name="Never expire").click()
    expect(banner.locator(".undo-expiry-countdown")).to_have_text("Never expires")
    page.reload()
    expect(banner.locator(".undo-expiry-countdown")).to_have_text("Never expires")
    banner.get_by_role("link", name="stats_demo").click()
    page.get_by_role("button", name="Undo last bulk update").click()
    dialog = page.locator("#bulk-undo-dialog")
    expect(dialog.locator(".bundo-expiry-pill")).to_have_text("Never expires")
    expect(dialog.get_by_role("button", name="Extend backup")).to_have_count(0)


@pytest.mark.playwright
def test_undo_checks_again_before_retrying_a_conflict(page, bulk_server):
    from playwright.sync_api import expect

    _update_london_rows(page, bulk_server)
    toolbar = page.get_by_role("button", name="Undo last bulk update")
    toolbar.hover()
    expect(toolbar).to_have_attribute("title", re.compile("8 rows.*city.*just now"))
    toolbar.click()
    dialog = page.locator("#bulk-undo-dialog")
    submit = dialog.get_by_role("button", name="Undo update (revert 8 rows)")
    expect(submit).to_be_enabled()
    extend = dialog.get_by_role("button", name="Extend backup")
    expect(extend).to_be_enabled()

    # The row changes between the initial preview and confirmation.
    row_url = f"{bulk_server}data/stats_demo/3/-/update"
    assert page.request.post(row_url, data={"update": {"city": "Rome"}}).ok
    submit.click()
    expect(dialog).to_contain_text("Unable to undo this update")
    expect(dialog).to_contain_text("No changes were made.")
    expect(dialog.get_by_role("link", name="View row 3")).to_have_attribute(
        "href", "/data/stats_demo/3"
    )
    expect(dialog.get_by_role("link", name="View backup")).to_have_attribute(
        "href", re.compile(r"/data/__undo_\d+_stats_demo$")
    )
    expect(dialog.locator(".bundo-expiry-pill")).to_contain_text("Expires in")
    with page.expect_response("**/-/undo-expiry") as extension:
        extend.click()
    backup = extension.value.json()
    assert backup["seconds_remaining"] > 24 * 60 * 60
    expect(dialog).to_contain_text("Backup extended by 24 hours.")
    expect(dialog.locator(".bundo-expiry-pill")).to_contain_text("1d")

    # Resolving the conflict makes undo available again. Checking is read-only.
    assert page.request.post(row_url, data={"update": {"city": "Oslo"}}).ok
    with page.expect_response("**/bulk-update/undo-preview*") as preview:
        dialog.get_by_role("button", name="Check again").click()
    assert preview.value.request.method == "GET"
    assert f"log_id={backup['log_id']}" in preview.value.url
    expect(submit).to_be_enabled()
    expect(dialog.locator(".bundo-expiry-pill")).to_contain_text("1d")
    count = "select count(*) from stats_demo where city='London'"
    assert data_query(bulk_server, count) == [[0]]
    submit.click()
    expect(dialog).to_be_hidden()
    assert data_query(bulk_server, count) == [[8]]


@pytest.mark.playwright
def test_missing_undo_row_offers_backup_without_broken_link(page, bulk_server):
    from playwright.sync_api import expect

    _update_london_rows(page, bulk_server)
    assert page.request.post(f"{bulk_server}data/stats_demo/4/-/delete", data={}).ok
    page.reload()
    toolbar = page.get_by_role("button", name="Undo last bulk update")
    toolbar.focus()
    expect(toolbar).to_have_accessible_description(re.compile("8 rows.*city.*just now"))
    toolbar.click()
    dialog = page.locator("#bulk-undo-dialog")
    expect(dialog).to_contain_text("Unable to undo this update")
    expect(dialog).to_contain_text("Row 4")
    expect(dialog.get_by_role("link", name="View backup")).to_be_visible()
    expect(dialog.locator('a[href="/data/stats_demo/4"]')).to_have_count(0)
    expect(dialog.get_by_role("button", name="Check again")).to_be_enabled()


@pytest.mark.playwright
def test_quick_undo_delete_shows_the_conflicting_row(page, bulk_server):
    from playwright.sync_api import expect

    page.goto(f"{bulk_server}data/stats_demo?city=London")
    page.locator('[data-table-action="bulk-delete"]').click()
    page.locator("#bulk-delete-dialog").get_by_role(
        "button", name="Delete 8 rows"
    ).click()
    toolbar = page.get_by_role("button", name="Undo last bulk delete")
    toolbar.hover()
    expect(toolbar).to_have_attribute("title", re.compile("8 rows.*city.*just now"))
    assert page.request.post(
        f"{bulk_server}data/stats_demo/-/insert",
        data={"row": {"id": 5, "city": "Rome"}},
    ).ok
    page.locator(".bu-status-banner").get_by_role("button", name="Undo delete").click()
    dialog = page.locator("#bulk-undo-dialog")
    expect(dialog).to_contain_text("Unable to undo this delete")
    expect(dialog).to_contain_text("No changes were made.")
    expect(dialog.locator('a[href="/data/stats_demo/5"]')).to_be_visible()
    expect(dialog.get_by_role("button", name="Check again")).to_be_enabled()
    assert data_query(bulk_server, "select city from stats_demo where id<=8") == [
        ["Rome"]
    ]


@pytest.mark.playwright
def test_audit_log_undo_reopens_preview_after_a_conflict(page, bulk_server):
    from playwright.sync_api import expect

    _update_london_rows(page, bulk_server)
    page.goto(f"{bulk_server}data/stats_demo")
    page.locator('[data-table-action="bulk-update"]').click()
    editor = page.locator("#bulk-update-dialog")
    editor.get_by_role("tab", name="Audit log").click()
    history = editor.locator(".bu-history-panel")
    row_url = f"{bulk_server}data/stats_demo/3/-/update"
    assert page.request.post(row_url, data={"update": {"city": "Rome"}}).ok
    history.get_by_role("button", name="Undo", exact=True).click()
    dialog = page.locator("#bulk-undo-dialog")
    expect(dialog.get_by_role("link", name="View row 3")).to_be_visible()
    dialog.locator(".bundo-cancel-btn").click()

    # Even after closing the error, the shortcut must only refresh the preview.
    assert page.request.post(row_url, data={"update": {"city": "Oslo"}}).ok
    history.get_by_role("button", name="Check again").click()
    submit = dialog.get_by_role("button", name="Undo update (revert 8 rows)")
    expect(submit).to_be_enabled()
    assert data_query(bulk_server, "select city from stats_demo where id=3") == [
        ["Oslo"]
    ]
    submit.click()
    expect(dialog).to_be_hidden()
    expect(history.locator(".bu-history-badge-undone")).to_be_visible()
