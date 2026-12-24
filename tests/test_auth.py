import asyncio
import time
from unittest.mock import AsyncMock

import pytest
from bs4 import BeautifulSoup as Soup
from click.testing import CliRunner

from datasette.cli import cli
from datasette.resources import (
    DatabaseResource,
    TableResource,
)
from datasette.utils import baseconv

from .utils import cookie_was_deleted, last_event


async def test_auth_token(ds_client):
    """The /-/auth-token endpoint sets the correct cookie"""
    assert ds_client.ds._root_token is not None
    path = f"/-/auth-token?token={ds_client.ds._root_token}"
    response = await ds_client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"] == "/"
    assert ds_client.ds.unsign(response.cookies["ds_actor"], "actor") == {
        "a": {"id": "root"}
    }
    # Should have recorded a login event
    event = last_event(ds_client.ds)
    assert event.name == "login"
    assert event.actor == {"id": "root"}
    # Check that a second with same token fails
    assert ds_client.ds._root_token is None
    assert (await ds_client.get(path)).status_code == 403
    # But attempting with same token while logged in as root should redirect to /
    response = await ds_client.get(
        path, cookies={"ds_actor": ds_client.actor_cookie({"id": "root"})}
    )
    assert response.status_code == 302
    assert response.headers["Location"] == "/"


async def test_actor_cookie(ds_client):
    """A valid actor cookie sets request.scope['actor']"""
    cookie = ds_client.actor_cookie({"id": "test"})
    await ds_client.get("/", cookies={"ds_actor": cookie})
    assert ds_client.ds._last_request.scope["actor"] == {"id": "test"}


async def test_actor_cookie_invalid(ds_client):
    cookie = ds_client.actor_cookie({"id": "test"})
    # Break the signature
    await ds_client.get("/", cookies={"ds_actor": cookie[:-1] + "."})
    assert ds_client.ds._last_request.scope["actor"] is None
    # Break the cookie format
    cookie = ds_client.ds.sign({"b": {"id": "test"}}, "actor")
    await ds_client.get("/", cookies={"ds_actor": cookie})
    assert ds_client.ds._last_request.scope["actor"] is None


@pytest.mark.parametrize(
    "offset,expected",
    [
        ((24 * 60 * 60), {"id": "test"}),
        (-(24 * 60 * 60), None),
    ],
)
async def test_actor_cookie_that_expires(ds_client, offset, expected):
    expires_at = int(time.time()) + offset
    cookie = ds_client.ds.sign(
        {"a": {"id": "test"}, "e": baseconv.base62.encode(expires_at)}, "actor"
    )
    await ds_client.get("/", cookies={"ds_actor": cookie})
    assert ds_client.ds._last_request.scope["actor"] == expected


async def test_logout(ds_client):
    response = await ds_client.get(
        "/-/logout", cookies={"ds_actor": ds_client.actor_cookie({"id": "test"})}
    )
    assert response.status_code == 200
    assert "<p>You are logged in as <strong>test</strong></p>" in response.text
    # Actors without an id get full serialization
    response2 = await ds_client.get(
        "/-/logout", cookies={"ds_actor": ds_client.actor_cookie({"name2": "bob"})}
    )
    assert response2.status_code == 200
    assert (
        "<p>You are logged in as <strong>{&#39;name2&#39;: &#39;bob&#39;}</strong></p>"
        in response2.text
    )
    # If logged out you get a redirect to /
    response3 = await ds_client.get("/-/logout")
    assert response3.status_code == 302
    # A POST to that page should log the user out
    response4 = await ds_client.post(
        "/-/logout",
        cookies={"ds_actor": ds_client.actor_cookie({"id": "test"})},
    )
    # Should have recorded a logout event
    event = last_event(ds_client.ds)
    assert event.name == "logout"
    assert event.actor == {"id": "test"}
    # The ds_actor cookie should have been unset
    assert cookie_was_deleted(response4, "ds_actor")
    # Should also have set a message
    messages = ds_client.ds.unsign(response4.cookies["ds_messages"], "messages")
    assert messages == [["You are now logged out", 2]]


@pytest.mark.parametrize("path", ["/", "/fixtures", "/fixtures/facetable"])
async def test_logout_button_in_navigation(ds_client, path):
    response = await ds_client.get(
        path, cookies={"ds_actor": ds_client.actor_cookie({"id": "test"})}
    )
    anon_response = await ds_client.get(path)
    for fragment in (
        "<strong>test</strong>",
        '<form class="nav-menu-logout" action="/-/logout" method="post">',
    ):
        assert fragment in response.text
        assert fragment not in anon_response.text


@pytest.mark.parametrize("path", ["/", "/fixtures", "/fixtures/facetable"])
async def test_no_logout_button_in_navigation_if_no_ds_actor_cookie(ds_client, path):
    response = await ds_client.get(path + "?_bot=1")
    assert "<strong>bot</strong>" in response.text
    assert (
        '<form class="nav-menu-logout" action="/-/logout" method="post">'
        not in response.text
    )


@pytest.mark.parametrize(
    "post_data,errors,expected_duration,expected_r",
    (
        ({"expire_type": ""}, [], None, None),
        ({"expire_type": "x"}, ["Invalid expire duration"], None, None),
        ({"expire_type": "minutes"}, ["Invalid expire duration"], None, None),
        (
            {"expire_type": "minutes", "expire_duration": "x"},
            ["Invalid expire duration"],
            None,
            None,
        ),
        (
            {"expire_type": "minutes", "expire_duration": "-1"},
            ["Invalid expire duration"],
            None,
            None,
        ),
        (
            {"expire_type": "minutes", "expire_duration": "\u00b2"},
            ["Invalid expire duration"],
            None,
            None,
        ),
        (
            {"expire_type": "minutes", "expire_duration": "0"},
            ["Invalid expire duration"],
            None,
            None,
        ),
        ({"expire_type": "minutes", "expire_duration": "10"}, [], 600, None),
        ({"expire_type": "hours", "expire_duration": "10"}, [], 10 * 60 * 60, None),
        ({"expire_type": "days", "expire_duration": "3"}, [], 60 * 60 * 24 * 3, None),
        # Token restrictions
        ({"all:view-instance": "on"}, [], None, {"a": ["vi"]}),
        ({"database:fixtures:view-query": "on"}, [], None, {"d": {"fixtures": ["vq"]}}),
        (
            {"resource:fixtures:facetable:insert-row": "on"},
            [],
            None,
            {"r": {"fixtures": {"facetable": ["ir"]}}},
        ),
    ),
)
async def test_auth_create_token(
    ds_client, post_data, errors, expected_duration, expected_r
):
    assert (await ds_client.get("/-/create-token")).status_code == 403
    ds_actor = ds_client.actor_cookie({"id": "test"})
    response = await ds_client.get("/-/create-token", cookies={"ds_actor": ds_actor})
    assert response.status_code == 200
    assert ">Create an API token<" in response.text
    # Confirm some aspects of expected set of checkboxes
    soup = Soup(response.text, "html.parser")
    checkbox_names = {el["name"] for el in soup.select('input[type="checkbox"]')}
    assert checkbox_names.issuperset(
        {
            "all:view-instance",
            "all:view-query",
            "database:fixtures:drop-table",
            "resource:fixtures:foreign_key_references:insert-row",
            "resource:fixtures:facetable:set-column-type",
        }
    )
    # Now try actually creating one
    response2 = await ds_client.post(
        "/-/create-token",
        data=post_data,
        cookies={"ds_actor": ds_actor},
    )
    assert response2.status_code == 200
    if errors:
        for error in errors:
            assert f'<p class="message-error">{error}</p>' in response2.text
    else:
        # Check create-token event
        event = last_event(ds_client.ds)
        assert event.name == "create-token"
        assert event.expires_after == expected_duration
        assert isinstance(event.restrict_all, list)
        assert isinstance(event.restrict_database, dict)
        assert isinstance(event.restrict_resource, dict)
        # Extract token from page
        token = response2.text.split('value="dstok_')[1].split('"')[0]
        details = ds_client.ds.unsign(token, "token")
        if expected_r:
            r = details.pop("_r")
            assert r == expected_r
        assert details.keys() == {"a", "t", "d"} or details.keys() == {"a", "t"}
        assert details["a"] == "test"
        if expected_duration is None:
            assert "d" not in details
        else:
            assert details["d"] == expected_duration
        # And test that token
        response3 = await ds_client.get(
            "/-/actor.json",
            headers={"Authorization": "Bearer {}".format(f"dstok_{token}")},
        )
        assert response3.status_code == 200
        assert response3.json()["actor"]["id"] == "test"


@pytest.mark.parametrize(
    "post_data,expected_duration,expected_r",
    (
        # "Never" wins over a unit left in the form
        (
            {"expires": "never", "expire_type": "days", "expire_duration": "3"},
            None,
            None,
        ),
        (
            {"expires": "after", "expire_type": "days", "expire_duration": "3"},
            60 * 60 * 24 * 3,
            None,
        ),
        # "Everything you can do" ignores checked actions
        ({"access": "all", "all:view-instance": "on"}, None, None),
        ({"access": "only", "all:view-instance": "on"}, None, {"a": ["vi"]}),
        (
            {
                "access": "only",
                "resource:fixtures:neighborhood_search:view-query": "on",
            },
            None,
            {"r": {"fixtures": {"neighborhood_search": ["vq"]}}},
        ),
    ),
)
async def test_auth_create_token_form_choices(
    ds_client, post_data, expected_duration, expected_r
):
    ds_actor = ds_client.actor_cookie({"id": "test"})
    response = await ds_client.post(
        "/-/create-token", data=post_data, cookies={"ds_actor": ds_actor}
    )
    assert response.status_code == 200
    token = response.text.split('value="dstok_')[1].split('"')[0]
    details = ds_client.ds.unsign(token, "token")
    assert details.get("d") == expected_duration
    assert details.get("_r") == expected_r


async def test_auth_create_token_only_requires_an_action(ds_client):
    ds_actor = ds_client.actor_cookie({"id": "test"})
    response = await ds_client.post(
        "/-/create-token",
        data={"access": "only", "expires": "after", "expire_duration": "2"},
        cookies={"ds_actor": ds_actor},
    )
    assert response.status_code == 200
    assert "dstok_" not in response.text
    assert "Choose at least one thing this token can do" in response.text
    # The form is filled in again with what was submitted
    soup = Soup(response.text, "html.parser")
    assert soup.select_one('input[name="access"][value="only"]').has_attr("checked")
    assert soup.select_one('input[name="expires"][value="after"]').has_attr("checked")
    assert soup.select_one('input[name="expire_duration"]')["value"] == "2"


async def test_auth_create_token_form_lists_stored_queries(ds_client):
    ds_actor = ds_client.actor_cookie({"id": "test"})
    response = await ds_client.get("/-/create-token", cookies={"ds_actor": ds_actor})
    soup = Soup(response.text, "html.parser")
    checkbox_names = {el["name"] for el in soup.select('input[type="checkbox"]')}
    assert "resource:fixtures:neighborhood_search:view-query" in checkbox_names
    # Query actions are not offered for tables, or table actions for queries
    assert "resource:fixtures:facetable:view-query" not in checkbox_names
    assert "resource:fixtures:neighborhood_search:insert-row" not in checkbox_names


async def test_auth_create_token_result(ds_client):
    ds_actor = ds_client.actor_cookie({"id": "test"})
    response = await ds_client.post(
        "/-/create-token",
        data={
            "expires": "after",
            "expire_type": "hours",
            "expire_duration": "1",
            "access": "only",
            "all:view-instance": "on",
            "resource:fixtures:facetable:view-table": "on",
            "resource:fixtures:facetable:insert-row": "on",
        },
        cookies={"ds_actor": ds_actor},
    )
    soup = Soup(response.text, "html.parser")
    result = soup.select_one(".token-result")
    token = result.select_one("input.token-value")["value"]
    assert token.startswith("dstok_")
    details = ds_client.ds.unsign(token[len("dstok_") :], "token")
    expires = result.select_one("time")["datetime"]
    assert expires == time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(details["t"] + 3600)
    )
    access = [" ".join(li.text.split()) for li in result.select("dl li")]
    assert access == [
        "View Datasette instance anywhere",
        "View table and insert rows in fixtures / facetable",
    ]
    example = result.select_one("pre.token-example").text
    assert f"Authorization: Bearer {token}" in example
    assert "http://localhost/-/actor.json" in example
    # The form is not shown again
    assert soup.select_one("#create-token-form") is None


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize(
    "restrictions",
    [
        {},
        {"a": ["vi"]},
        {"d": {"db": ["vd"]}},
        {"r": {"db": {"t1": ["vt"]}}},
    ],
    ids=["empty", "instance", "database", "table"],
)
async def test_auth_create_token_not_allowed_for_restricted_actors(
    bare_ds, monkeypatch, method, restrictions
):
    create_token = AsyncMock()
    monkeypatch.setattr(bare_ds, "create_token", create_token)

    response = await bare_ds.client.request(
        method,
        "/-/create-token",
        actor={"id": "test", "_r": restrictions},
    )

    assert response.status_code == 403
    assert "Restricted actors cannot create API tokens" in response.text
    create_token.assert_not_called()


async def test_auth_create_token_not_allowed_for_tokens(ds_client):
    ds_tok = ds_client.ds.sign(
        {"a": "test", "token": "dstok", "t": int(time.time())}, "token"
    )
    response = await ds_client.get(
        "/-/create-token",
        headers={"Authorization": f"Bearer dstok_{ds_tok}"},
    )
    assert response.status_code == 403


async def test_auth_create_token_not_allowed_if_allow_signed_tokens_off(ds_client):
    ds_client.ds._settings["allow_signed_tokens"] = False
    try:
        ds_actor = ds_client.actor_cookie({"id": "test"})
        response = await ds_client.get(
            "/-/create-token", cookies={"ds_actor": ds_actor}
        )
        assert response.status_code == 403
    finally:
        ds_client.ds._settings["allow_signed_tokens"] = True


@pytest.mark.parametrize(
    "actor,allow_signed_tokens,expected",
    (
        (None, True, False),
        ({"id": "test"}, True, True),
        ({"id": "test"}, False, False),
        ({"name": "no-id"}, True, False),
        ({"id": "test", "token": "dstok"}, True, False),
        ({"id": "test", "_r": {"a": ["vi"]}}, True, False),
    ),
)
async def test_create_token_menu_link(ds_client, actor, allow_signed_tokens, expected):
    # The app menu links to the page only for actors who can use it
    ds_client.ds._settings["allow_signed_tokens"] = allow_signed_tokens
    try:
        kwargs = {"actor": actor} if actor else {}
        html = (await ds_client.get("/", **kwargs)).text
        menu = Soup(html, "html.parser").find("details", {"class": "nav-menu"})
        link = menu.find("a", {"href": "/-/create-token"})
        assert (link is not None) == expected
        if link is not None:
            assert link.text == "Create API token"
        page = await ds_client.get("/-/create-token", **kwargs)
        assert page.status_code == (200 if expected else 403)
    finally:
        ds_client.ds._settings["allow_signed_tokens"] = True


@pytest.mark.parametrize(
    "scenario,should_work",
    (
        ("allow_signed_tokens_off", False),
        ("no_token", False),
        ("no_timestamp", False),
        ("invalid_token", False),
        ("expired_token", False),
        ("valid_unlimited_token", True),
        ("valid_expiring_token", True),
    ),
)
async def test_auth_with_dstok_token(ds_client, scenario, should_work):
    token = None
    _time = int(time.time())
    if scenario in ("valid_unlimited_token", "allow_signed_tokens_off"):
        token = ds_client.ds.sign({"a": "test", "t": _time}, "token")
    elif scenario == "valid_expiring_token":
        token = ds_client.ds.sign({"a": "test", "t": _time - 50, "d": 1000}, "token")
    elif scenario == "expired_token":
        token = ds_client.ds.sign({"a": "test", "t": _time - 2000, "d": 1000}, "token")
    elif scenario == "no_timestamp":
        token = ds_client.ds.sign({"a": "test"}, "token")
    elif scenario == "invalid_token":
        token = "invalid"
    if token:
        token = f"dstok_{token}"
    if scenario == "allow_signed_tokens_off":
        ds_client.ds._settings["allow_signed_tokens"] = False
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = await ds_client.get("/-/actor.json", headers=headers)
    try:
        if should_work:
            data = response.json()
            assert data.keys() == {"ok", "actor"}
            actor = data["actor"]
            expected_keys = {"id", "token"}
            if scenario != "valid_unlimited_token":
                expected_keys.add("token_expires")
            assert actor.keys() == expected_keys
            assert actor["id"] == "test"
            assert actor["token"] == "dstok"
            if scenario != "valid_unlimited_token":
                assert isinstance(actor["token_expires"], int)
        elif scenario == "no_token":
            # No credentials presented - request proceeds as anonymous
            assert response.json() == {"ok": True, "actor": None}
        else:
            # Invalid credentials presented - hard 401
            assert response.status_code == 401
            data = response.json()
            assert data["ok"] is False
            assert data["status"] == 401
            assert response.headers["www-authenticate"].startswith("Bearer")
    finally:
        ds_client.ds._settings["allow_signed_tokens"] = True


@pytest.mark.parametrize("expires", (None, 1000, -1000))
def test_cli_create_token(ds_on_disk, expires):
    secret = ds_on_disk._secret
    runner = CliRunner()
    args = ["create-token", "--secret", secret, "test"]
    if expires:
        args += ["--expires-after", str(expires)]
    result = runner.invoke(cli, args)
    assert result.exit_code == 0
    token = result.output.strip()
    assert token.startswith("dstok_")
    details = ds_on_disk.unsign(token[len("dstok_") :], "token")
    expected_keys = {"a", "t"}
    if expires:
        expected_keys.add("d")
    assert details.keys() == expected_keys
    assert details["a"] == "test"
    # Not an async test, because the CLI command above runs its own event loop
    response = asyncio.run(
        ds_on_disk.client.get(
            "/-/actor.json", headers={"Authorization": f"Bearer {token}"}
        )
    )
    if expires is None or expires > 0:
        expected_actor = {
            "id": "test",
            "token": "dstok",
        }
        if expires and expires > 0:
            expected_actor["token_expires"] = details["t"] + expires
        assert response.json() == {"ok": True, "actor": expected_actor}
    else:
        # Expired token - hard 401
        assert response.status_code == 401
        assert response.json()["ok"] is False


async def test_root_with_root_enabled_gets_all_permissions(ds_client):
    """Root user with root_enabled=True gets all permissions"""
    # Ensure catalog tables are populated
    await ds_client.ds.invoke_startup()
    await ds_client.ds._refresh_schemas()

    # Set root_enabled to simulate --root flag
    ds_client.ds.root_enabled = True

    root_actor = {"id": "root"}

    # Test instance-level permissions (no resource)
    assert (
        await ds_client.ds.allowed(action="permissions-debug", actor=root_actor) is True
    )
    assert await ds_client.ds.allowed(action="debug-menu", actor=root_actor) is True

    # Test view permissions using the new ds.allowed() method
    assert await ds_client.ds.allowed(action="view-instance", actor=root_actor) is True

    assert (
        await ds_client.ds.allowed(
            action="view-database",
            resource=DatabaseResource("fixtures"),
            actor=root_actor,
        )
        is True
    )

    assert (
        await ds_client.ds.allowed(
            action="view-table",
            resource=TableResource("fixtures", "facetable"),
            actor=root_actor,
        )
        is True
    )

    # Test write permissions using ds.allowed()
    assert (
        await ds_client.ds.allowed(
            action="insert-row",
            resource=TableResource("fixtures", "facetable"),
            actor=root_actor,
        )
        is True
    )

    assert (
        await ds_client.ds.allowed(
            action="delete-row",
            resource=TableResource("fixtures", "facetable"),
            actor=root_actor,
        )
        is True
    )

    assert (
        await ds_client.ds.allowed(
            action="update-row",
            resource=TableResource("fixtures", "facetable"),
            actor=root_actor,
        )
        is True
    )

    assert (
        await ds_client.ds.allowed(
            action="create-table",
            resource=DatabaseResource("fixtures"),
            actor=root_actor,
        )
        is True
    )

    assert (
        await ds_client.ds.allowed(
            action="alter-table",
            resource=TableResource("fixtures", "facetable"),
            actor=root_actor,
        )
        is True
    )

    assert (
        await ds_client.ds.allowed(
            action="set-column-type",
            resource=TableResource("fixtures", "facetable"),
            actor=root_actor,
        )
        is True
    )

    assert (
        await ds_client.ds.allowed(
            action="drop-table",
            resource=TableResource("fixtures", "facetable"),
            actor=root_actor,
        )
        is True
    )


async def test_root_without_root_enabled_no_special_permissions(ds_client):
    """Root user without root_enabled doesn't get automatic permissions"""
    # Ensure catalog tables are populated
    await ds_client.ds.invoke_startup()
    await ds_client.ds._refresh_schemas()

    # Ensure root_enabled is NOT set (or is False)
    ds_client.ds.root_enabled = False

    root_actor = {"id": "root"}

    # Test permissions that normally require special access
    # Without root_enabled, root should follow normal permission rules

    # View permissions should still work (default=True)
    assert (
        await ds_client.ds.allowed(action="view-instance", actor=root_actor) is True
    )  # Default permission

    assert (
        await ds_client.ds.allowed(
            action="view-database",
            resource=DatabaseResource("fixtures"),
            actor=root_actor,
        )
        is True
    )  # Default permission

    # But restricted permissions should NOT automatically be granted
    # Test with instance-level permission (no resource class)
    result = await ds_client.ds.allowed(action="permissions-debug", actor=root_actor)
    assert (
        result is not True
    ), "Root without root_enabled should not automatically get permissions-debug"

    # Test with resource-based permissions using ds.allowed()
    assert (
        await ds_client.ds.allowed(
            action="create-table",
            resource=DatabaseResource("fixtures"),
            actor=root_actor,
        )
        is not True
    ), "Root without root_enabled should not automatically get create-table"

    assert (
        await ds_client.ds.allowed(
            action="drop-table",
            resource=TableResource("fixtures", "facetable"),
            actor=root_actor,
        )
        is not True
    ), "Root without root_enabled should not automatically get drop-table"

    assert (
        await ds_client.ds.allowed(
            action="set-column-type",
            resource=TableResource("fixtures", "facetable"),
            actor=root_actor,
        )
        is not True
    ), "Root without root_enabled should not automatically get set-column-type"


@pytest.mark.parametrize("expire_after", (1, 300, 3600, 30 * 24 * 60 * 60))
def test_set_actor_cookie_honours_expire_after(expire_after):
    # GHSA-53fc-rhfg-h7qp issue 4: expire_after is documented as a number of
    # seconds, but every value was being replaced with 24 hours.
    from datasette.app import Datasette
    from datasette.utils.asgi import Response

    ds = Datasette(memory=True)
    response = Response.text("")
    before = int(time.time())
    ds.set_actor_cookie(response, {"id": "test"}, expire_after=expire_after)
    after = int(time.time())

    (header,) = response._set_cookie_headers
    assert header.startswith("ds_actor=")
    value = header[len("ds_actor=") :].split(";", 1)[0]
    data = ds.unsign(value, "actor")
    assert data["a"] == {"id": "test"}
    expires_at = baseconv.base62.decode(data["e"])
    assert before + expire_after <= expires_at <= after + expire_after
