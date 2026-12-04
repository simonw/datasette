import pytest

from .helpers import (
    start_datasette_server,
)


@pytest.fixture
def datasette_server_set_label_column(tmp_path):
    # The same, with permission to set the label column of any table in the
    # data database
    yield from start_datasette_server(tmp_path, {"set-label-column": True})


@pytest.mark.playwright
def test_set_label_column_dialog(page, datasette_server_set_label_column):
    from playwright.sync_api import expect

    server = datasette_server_set_label_column
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(server + "data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.get_by_role("menuitem", name="Set label column for projects").click()
    dialog = page.locator("#set-label-column-dialog")
    expect(dialog).to_be_visible()
    # projects has label_column: title in its configuration
    expect(dialog.get_by_role("radio", name="Default")).to_be_checked()
    expect(dialog).to_contain_text("From the table configuration: title")
    expect(dialog.locator(".set-label-column-preview li").first).to_have_text(
        "Build Datasette"
    )
    # Build a template with the insert buttons and typing
    dialog.get_by_role("button", name="Insert {title}").click()
    page.keyboard.type(" #")
    dialog.get_by_role("button", name="Insert {id}").click()
    expect(dialog.get_by_role("radio", name="A template")).to_be_checked()
    expect(dialog.get_by_label("Label template")).to_have_value("{title} #{id}")
    expect(dialog.locator(".set-label-column-preview li").first).to_have_text(
        "Build Datasette #1"
    )
    # Columns inserted next to each other get a space between them, but
    # not after text that was typed between them
    dialog.get_by_label("Label template").fill("")
    dialog.get_by_role("button", name="Insert {title}").click()
    dialog.get_by_role("button", name="Insert {notes}").click()
    expect(dialog.get_by_label("Label template")).to_have_value("{title} {notes}")
    page.keyboard.type(".")
    dialog.get_by_role("button", name="Insert {id}").click()
    expect(dialog.get_by_label("Label template")).to_have_value("{title} {notes}.{id}")
    # Inserting just before a column adds the space after it instead
    page.keyboard.press("Home")
    dialog.get_by_role("button", name="Insert {score}").click()
    expect(dialog.get_by_label("Label template")).to_have_value(
        "{score} {title} {notes}.{id}"
    )
    # A literal }} is not a column
    dialog.get_by_label("Label template").fill("{{x}}")
    dialog.get_by_role("button", name="Insert {id}").click()
    expect(dialog.get_by_label("Label template")).to_have_value("{{x}}{id}")
    # A column that does not exist is reported next to the template
    dialog.get_by_label("Label template").fill("{nope}")
    expect(dialog.locator(".set-label-column-template-error")).to_have_text(
        "Column not found: nope"
    )
    dialog.get_by_label("Label template").fill("{title} #{id}")
    with page.expect_navigation():
        dialog.get_by_role("button", name="Save").click()
    current = page.evaluate("window._setLabelColumnData.current")
    assert current["label_template"] == "{title} #{id}"
    assert current["source"] == "saved"
    # Back to the configured label column
    page.locator("details.actions-menu-links summary").click()
    page.get_by_role("menuitem", name="Set label column for projects").click()
    expect(dialog.get_by_label("Label template")).to_have_value("{title} #{id}")
    dialog.get_by_role("radio", name="Default").check()
    with page.expect_navigation():
        dialog.get_by_role("button", name="Save").click()
    assert page.evaluate("window._setLabelColumnData.saved") is None
    assert page.evaluate("window._setLabelColumnData.current.label_column") == "title"
    assert page_errors == []
