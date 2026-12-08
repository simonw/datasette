import pytest

from .helpers import (
    stub_clipboard,
)


@pytest.mark.playwright
def test_copy_button_copies_schema(page, datasette_server):
    from playwright.sync_api import expect

    stub_clipboard(page)
    page.goto(f"{datasette_server}fixtures/-/schema")
    button = page.get_by_role("button", name="Copy fixtures schema")
    expect(button).to_have_attribute("title", "Copy to clipboard")
    button.click()
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(1)
    expect(button).to_have_attribute("title", "Copied")
    expect(page.locator(".datasette-copy-button-status")).to_have_text(
        "Copied fixtures schema to clipboard"
    )
    copied = page.evaluate("navigator.clipboard.readText()")
    assert "CREATE TABLE simple_primary_key" in copied
    assert copied == page.locator("pre code").text_content()
    # The tick goes away again
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(0)
    expect(button).to_have_attribute("title", "Copy to clipboard")

    # Schema for a single table
    page.goto(f"{datasette_server}fixtures/simple_primary_key/-/schema")
    page.get_by_role("button", name="Copy simple_primary_key schema").click()
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(1)
    table_schema = page.evaluate("navigator.clipboard.readText()")
    assert table_schema.startswith("CREATE TABLE simple_primary_key (")

    # The collapsed schema at the bottom of the table page
    page.goto(f"{datasette_server}fixtures/simple_primary_key")
    button = page.get_by_role("button", name="Copy table schema")
    expect(button).to_be_hidden()
    page.locator("details.table-schema > summary").click()
    button.click()
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(1)
    # The table page adds a trailing semicolon
    assert page.evaluate("navigator.clipboard.readText()") == table_schema + ";"

    page.goto(f"{datasette_server}fixtures/simple_view")
    page.locator("details.table-schema > summary").click()
    page.get_by_role("button", name="Copy view definition").click()
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(1)
    assert page.evaluate("navigator.clipboard.readText()").startswith(
        "CREATE VIEW simple_view AS"
    )


@pytest.mark.playwright
def test_copy_button_value_and_failure(page, datasette_server):
    from playwright.sync_api import expect

    stub_clipboard(page)
    page.goto(f"{datasette_server}fixtures/simple_primary_key/1")
    field = page.locator('.row-field[data-column="content"]')
    button = field.get_by_role("button", name="Copy content")
    status = page.locator(".datasette-copy-button-status")
    button.click()
    expect(status).to_have_text("Copied content to clipboard")
    assert page.evaluate("navigator.clipboard.readText()") == "hello"

    # The value can be changed from JavaScript
    field.locator("datasette-copy-button").evaluate("el => el.value = 'changed'")
    button.click()
    expect(status).to_have_text("Copied content to clipboard")
    assert page.evaluate("navigator.clipboard.readText()") == "changed"

    # Neither the clipboard API nor the execCommand fallback works
    page.evaluate("""() => {
        Object.defineProperty(navigator, "clipboard", {
            configurable: true,
            get: () => ({ writeText: async () => { throw new Error("no"); } }),
        });
        document.execCommand = () => false;
    }""")
    page.locator("datasette-copy-button[copied]").wait_for(state="detached")
    button.click()
    expect(status).to_have_text("Could not copy content")
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(0)


@pytest.mark.playwright
def test_copy_button_for_plugins(page, datasette_server):
    from playwright.sync_api import expect

    stub_clipboard(page)
    # Available on every page, here the homepage
    page.goto(datasette_server)
    page.evaluate("""() => {
        document.querySelector("section.content").insertAdjacentHTML(
            "beforeend",
            `<input id="copy-input" value="initial">
            <datasette-copy-button for="copy-input" name="input">
            </datasette-copy-button>
            <ol><li id="copy-li">list item</li></ol>
            <datasette-copy-button for="copy-li"></datasette-copy-button>`
        );
    }""")
    status = page.locator(".datasette-copy-button-status")
    # for= reads the current value of a form field when clicked
    page.locator("#copy-input").fill("typed later")
    page.get_by_role("button", name="Copy input").click()
    expect(status).to_have_text("Copied input to clipboard")
    assert page.evaluate("navigator.clipboard.readText()") == "typed later"
    # and the text content of anything else
    page.get_by_role("button", name="Copy to clipboard").click()
    expect(status).to_have_text("Copied to clipboard")
    assert page.evaluate("navigator.clipboard.readText()") == "list item"
    # copy() resolves to whether the text was copied
    assert (
        page.evaluate("document.querySelector('datasette-copy-button').copy()") is True
    )
