import json
import re

import pytest

from datasette.utils.sqlite import sqlite3

from .helpers import (
    stub_clipboard,
)


@pytest.mark.playwright
def test_row_page_json_pretty_print_toggle(page, datasette_server):
    stub_clipboard(page)
    page.goto(f"{datasette_server}fixtures/facetable/1")
    toggles = page.locator(".row-field-json")
    # Only object/array JSON values get a toggle: not "CA", not "n1"
    assert [
        toggle.evaluate("el => el.closest('.row-field').dataset.column")
        for toggle in toggles.all()
    ] == ["tags", "complex_array"]

    field = page.locator('.row-field[data-column="complex_array"]')
    toggle = field.locator(".row-field-json")
    value = field.locator(".row-field-value")
    copy = field.locator("datasette-copy-button")
    pretty = '[\n  {\n    "foo": "bar"\n  }\n]'
    assert toggle.get_attribute("aria-pressed") == "false"
    assert value.text_content() == '[{"foo": "bar"}]'

    toggle.click()
    assert toggle.get_attribute("aria-pressed") == "true"
    assert value.text_content() == pretty
    copy.click()
    assert page.evaluate("navigator.clipboard.readText()") == pretty

    toggle.click()
    assert toggle.get_attribute("aria-pressed") == "false"
    assert value.text_content() == '[{"foo": "bar"}]'
    copy.click()
    assert page.evaluate("navigator.clipboard.readText()") == '[{"foo": "bar"}]'

    # "[]" is already as pretty as it gets, so no toggle
    page.goto(f"{datasette_server}fixtures/facetable/3")
    assert page.locator(".row-field-json").count() == 0


@pytest.mark.playwright
def test_row_page_json_pretty_print_expands_long_value(
    page, datasette_server, tmp_path
):
    # datasette_server shares this tmp_path, so this writes to its data.db
    conn = sqlite3.connect(tmp_path / "data.db")
    try:
        conn.execute("create table json_docs (id integer primary key, doc text)")
        conn.execute(
            "insert into json_docs values (1, ?)",
            [json.dumps({f"key{i}": "value " * 5 for i in range(30)})],
        )
        conn.commit()
    finally:
        conn.close()
    page.goto(f"{datasette_server}data/json_docs/1")
    field = page.locator('.row-field[data-column="doc"]')
    toggle = field.locator(".row-field-json")
    wrap = field.locator(".row-field-long")
    expand = field.locator(".row-field-expand")

    def is_expanded():
        return "is-expanded" in wrap.get_attribute("class").split()

    assert not is_expanded()
    # Pretty-printing reveals the whole value, switching back collapses it
    toggle.click()
    assert is_expanded()
    assert expand.get_attribute("aria-expanded") == "true"
    toggle.click()
    assert not is_expanded()
    assert expand.get_attribute("aria-expanded") == "false"

    # A value the user expanded themselves stays expanded
    expand.click()
    toggle.click()
    toggle.click()
    assert is_expanded()


@pytest.mark.playwright
def test_row_page_long_value_replaced_by_plugin_is_not_clamped(
    page, datasette_server, tmp_path
):
    from playwright.sync_api import expect

    # datasette_server shares this tmp_path, so this writes to its data.db
    conn = sqlite3.connect(tmp_path / "data.db")
    try:
        conn.execute("create table long_text (id integer primary key, body text)")
        conn.execute("insert into long_text values (1, ?)", ["word " * 2000])
        conn.commit()
    finally:
        conn.close()
    page.goto(f"{datasette_server}data/long_text/1")
    field = page.locator('.row-field[data-column="body"]')
    wrap = field.locator(".row-field-long")
    value = field.locator(".row-field-value")
    expand = field.locator(".row-field-expand")

    # A long text value is clamped, with a toggle to show the rest
    expect(wrap).not_to_have_class(re.compile(r"\bis-rich\b"))
    expect(expand).to_be_visible()
    clamped_height = value.bounding_box()["height"]
    assert clamped_height < 300

    # Marked-up text is still text
    value.evaluate(
        "el => { el.innerHTML = 'word '.repeat(2000) + '<a href=\"/\">link</a>'; }"
    )
    expect(expand).to_be_visible()
    expect(wrap).not_to_have_class(re.compile(r"\bis-rich\b"))

    # A plugin replaces the text with something that is not text, as
    # a plugin that draws a map or a chart would
    value.evaluate("""el => {
        const div = document.createElement("div");
        div.style.height = "400px";
        el.replaceChildren(div);
    }""")
    expect(wrap).to_have_class(re.compile(r"\bis-rich\b"))
    expect(expand).to_be_hidden()
    assert value.bounding_box()["height"] == 400
    assert value.evaluate("el => getComputedStyle(el).overflowY") == "visible"

    # Back to text, back to being clamped
    value.evaluate("el => { el.textContent = 'word '.repeat(2000); }")
    expect(wrap).not_to_have_class(re.compile(r"\bis-rich\b"))
    expect(expand).to_be_visible()
    assert value.bounding_box()["height"] == clamped_height
