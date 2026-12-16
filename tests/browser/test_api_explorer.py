import pytest


@pytest.mark.playwright
@pytest.mark.parametrize("allow_signed_tokens", ["on", "off"])
def test_send_as_options(page, serve_with_plugins, allow_signed_tokens):
    from playwright.sync_api import expect

    _, port = serve_with_plugins(
        {"actor": """
from datasette import hookimpl

@hookimpl
def actor_from_request(request):
    return {"id": "user"}
"""},
        "--setting",
        "allow_signed_tokens",
        allow_signed_tokens,
    )
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"http://127.0.0.1:{port}/-/api")
    token_option = page.locator('input[name="send_as"][value="token"]')
    if allow_signed_tokens == "on":
        token_option.check()
        expect(page.locator("#api-token")).to_be_focused()
    else:
        expect(token_option).to_have_count(0)
        expect(page.locator("#api-token")).to_have_count(0)
    for identity, message in (("nobody", "sent anonymously"), ("you", "sent as you")):
        page.locator(f'input[name="send_as"][value="{identity}"]').check()
        page.locator("#path").fill("/-/versions.json")
        page.locator('#api-explorer-form input[type="submit"]').click()
        expect(page.locator("#response-meta")).to_contain_text(message)
        expect(page.locator("#response-status")).to_contain_text("HTTP 200")
    assert not errors
