import json
import re

import pytest
import pytest_asyncio
from bs4 import BeautifulSoup as Soup

from datasette.utils.asgi import Request
from datasette.views.database import MagicParameters

from .fixtures import make_ds, make_ds_on_disk

# These tests send JSON bodies using the content type of an HTML form
FORM_CONTENT_TYPE = {"content-type": "application/x-www-form-urlencoded"}


@pytest_asyncio.fixture
async def stored_write_client(tmpdir):
    template_dir = tmpdir / "stored_write_templates"
    template_dir.mkdir()
    (template_dir / "query-data-update_name.html").write_text(
        """
    {% extends "query.html" %}
    {% block content %}!!!CUSTOM_UPDATE_NAME_TEMPLATE!!!{{ super() }}{% endblock %}
    """,
        "utf-8",
    )
    ds = await make_ds(
        extra_databases={"data": "create table names (name text)"},
        template_dir=str(template_dir),
        config={
            "databases": {
                "data": {
                    "queries": {
                        "stored_read": {"sql": "select * from names"},
                        "add_name": {
                            "sql": "insert into names (name) values (:name)",
                            "write": True,
                            "on_success_redirect": "/data/add_name?success",
                        },
                        "add_name_specify_id": {
                            "sql": "insert into names (rowid, name) values (:rowid, :name)",
                            "on_success_message_sql": "select 'Name added: ' || :name || ' with rowid ' || :rowid",
                            "write": True,
                            "on_error_redirect": "/data/add_name_specify_id?error",
                        },
                        "add_name_specify_id_with_error_in_on_success_message_sql": {
                            "sql": "insert into names (rowid, name) values (:rowid, :name)",
                            "on_success_message_sql": "select this is bad SQL",
                            "write": True,
                        },
                        "delete_name": {
                            "sql": "delete from names where rowid = :rowid",
                            "write": True,
                            "on_success_message": "Name deleted",
                            "allow": {"id": "root"},
                        },
                        "update_name": {
                            "sql": "update names set name = :name where rowid = :rowid",
                            "params": ["rowid", "name", "extra"],
                            "write": True,
                        },
                    }
                }
            }
        },
    )
    return ds.client


@pytest.fixture
def stored_write_immutable_client():
    with make_ds_on_disk(
        is_immutable=True,
        config={
            "databases": {
                "fixtures": {
                    "queries": {
                        "add": {
                            "sql": "insert into sortable (text) values (:text)",
                            "write": True,
                        },
                    }
                }
            }
        },
    ) as ds:
        # Immutable databases need a file on disk
        yield ds.client


@pytest.mark.parametrize(
    "path,expected",
    [
        ("/fixtures/pragma_cache_size", "fixtures: pragma_cache_size"),
        ("/fixtures/neighborhood_search", "fixtures: Search neighborhoods"),
        (
            "/fixtures/neighborhood_search?text=A%26B&_hide_sql=1",
            "fixtures: Search neighborhoods, text = A&B",
        ),
        ("/fixtures/-/query?sql=select+1", "fixtures: select 1"),
    ],
)
async def test_query_page_title(ds_client, path, expected):
    response = await ds_client.get(path)
    assert response.status_code == 200
    assert Soup(response.text, "html.parser").title.text == expected


async def test_stored_query_with_named_parameter(ds_client):
    response = await ds_client.get(
        "/fixtures/neighborhood_search.json?text=town&_shape=arrays"
    )
    assert response.json()["rows"] == [
        ["Corktown", "Detroit", "MI"],
        ["Downtown", "Los Angeles", "CA"],
        ["Downtown", "Detroit", "MI"],
        ["Greektown", "Detroit", "MI"],
        ["Koreatown", "Los Angeles", "CA"],
        ["Mexicantown", "Detroit", "MI"],
    ]


async def test_insert(stored_write_client):
    response = await stored_write_client.post(
        "/data/add_name",
        data={"name": "Hello"},
        cookies={"foo": "bar"},
    )
    messages = stored_write_client.ds.unsign(
        response.cookies["ds_messages"], "messages"
    )
    assert messages == [["Query executed, 1 row affected", 1]]
    assert response.status_code == 302
    assert response.headers["Location"] == "/data/add_name?success"


async def test_insert_blocked_cross_site(stored_write_client):
    # A cross-site POST (browser-originated) must be blocked
    response = await stored_write_client.post(
        "/data/add_name",
        data={"name": "Hello"},
        headers={"sec-fetch-site": "cross-site"},
    )
    assert response.status_code == 403


async def test_insert_no_cookies_no_csrf(stored_write_client):
    response = await stored_write_client.post("/data/add_name", data={"name": "Hello"})
    assert response.status_code == 302
    assert response.headers["Location"] == "/data/add_name?success"


async def test_custom_success_message(stored_write_client):
    response = await stored_write_client.post(
        "/data/delete_name",
        data={"rowid": 1},
        cookies={"ds_actor": stored_write_client.actor_cookie({"id": "root"})},
    )
    assert response.status_code == 302
    messages = stored_write_client.ds.unsign(
        response.cookies["ds_messages"], "messages"
    )
    assert messages == [["Name deleted", 1]]


async def test_insert_error(stored_write_client):
    await stored_write_client.post("/data/add_name", data={"name": "Hello"})
    response = await stored_write_client.post(
        "/data/add_name_specify_id",
        data={"rowid": 1, "name": "Should fail"},
    )
    assert response.status_code == 302
    assert response.headers["Location"] == "/data/add_name_specify_id?error"
    messages = stored_write_client.ds.unsign(
        response.cookies["ds_messages"], "messages"
    )
    assert messages == [["UNIQUE constraint failed: names.rowid", 3]]
    # How about with a custom error message?
    await stored_write_client.ds.update_query(
        "data", "add_name_specify_id", on_error_message="ERROR"
    )
    response = await stored_write_client.post(
        "/data/add_name_specify_id",
        data={"rowid": 1, "name": "Should fail"},
    )
    assert stored_write_client.ds.unsign(
        response.cookies["ds_messages"], "messages"
    ) == [["ERROR", 3]]


async def test_on_success_message_sql(stored_write_client):
    response = await stored_write_client.post(
        "/data/add_name_specify_id",
        data={"rowid": 5, "name": "Should be OK"},
    )
    assert response.status_code == 302
    assert response.headers["Location"] == "/data/add_name_specify_id"
    messages = stored_write_client.ds.unsign(
        response.cookies["ds_messages"], "messages"
    )
    assert messages == [["Name added: Should be OK with rowid 5", 1]]


async def test_error_in_on_success_message_sql(stored_write_client):
    response = await stored_write_client.post(
        "/data/add_name_specify_id_with_error_in_on_success_message_sql",
        data={"rowid": 1, "name": "Should fail"},
    )
    messages = stored_write_client.ds.unsign(
        response.cookies["ds_messages"], "messages"
    )
    assert messages == [
        ["Error running on_success_message_sql: no such column: bad", 3]
    ]


async def test_custom_params(stored_write_client):
    response = await stored_write_client.get("/data/update_name?extra=foo")
    assert (
        '<input type="text" id="qp3" name="extra" value="foo" data-parameter-control data-parameter-name="extra">'
        in response.text
    )


async def test_stored_query_pages_vary_by_credentials(stored_write_client):
    # Even without per-cookie CSRF tokens, anonymous pages must not be reused
    # for authenticated users whose permissions or navigation can differ.
    for path in ("/data", "/data/update_name"):
        response = await stored_write_client.get(path)
        assert response.headers["vary"] == "Cookie, Authorization"


async def test_json_post_body(stored_write_client):
    response = await stored_write_client.post(
        "/data/add_name",
        content=json.dumps({"name": ["Hello", "there"]}),
        headers=FORM_CONTENT_TYPE,
    )
    assert response.status_code == 302
    assert response.headers["Location"] == "/data/add_name?success"
    rows = (await stored_write_client.get("/data/names.json?_shape=array")).json()
    assert rows == [{"rowid": 1, "name": "['Hello', 'there']"}]


@pytest.mark.parametrize(
    "headers,body,querystring",
    (
        (None, "name=NameGoesHere", "?_json=1"),
        ({"Accept": "application/json"}, "name=NameGoesHere", None),
        (None, "name=NameGoesHere&_json=1", None),
        (None, '{"name": "NameGoesHere", "_json": 1}', None),
    ),
)
async def test_json_response(stored_write_client, headers, body, querystring):
    response = await stored_write_client.post(
        "/data/add_name" + (querystring or ""),
        content=body,
        headers={**FORM_CONTENT_TYPE, **(headers or {})},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert response.json() == {
        "ok": True,
        "message": "Query executed, 1 row affected",
        "redirect": "/data/add_name?success",
    }
    rows = (await stored_write_client.get("/data/names.json?_shape=array")).json()
    assert rows == [{"rowid": 1, "name": "NameGoesHere"}]


async def test_stored_query_permissions_on_database_page(stored_write_client):
    # Without auth shows the five public queries
    anon_response = await stored_write_client.get("/data.json")
    query_names = {q["name"] for q in anon_response.json()["queries"]}
    assert query_names == {
        "add_name_specify_id_with_error_in_on_success_message_sql",
        "update_name",
        "add_name_specify_id",
        "stored_read",
        "add_name",
    }
    assert anon_response.json()["queries_more"] is False

    # With auth the database page preview shows the first five queries
    response = await stored_write_client.get(
        "/data.json",
        cookies={"ds_actor": stored_write_client.actor_cookie({"id": "root"})},
    )
    assert response.status_code == 200
    query_names_and_private = sorted(
        [
            {"name": q["name"], "private": q["private"]}
            for q in response.json()["queries"]
        ],
        key=lambda q: q["name"],
    )
    assert query_names_and_private == [
        {"name": "add_name", "private": False},
        {"name": "add_name_specify_id", "private": False},
        {
            "name": "add_name_specify_id_with_error_in_on_success_message_sql",
            "private": False,
        },
        {"name": "delete_name", "private": True},
        {"name": "stored_read", "private": False},
    ]
    assert response.json()["queries_more"] is True

    # The full query list endpoint includes the remaining query
    response = await stored_write_client.get(
        "/data/-/queries.json?_size=10",
        cookies={"ds_actor": stored_write_client.actor_cookie({"id": "root"})},
    )
    assert response.status_code == 200
    query_names_and_private = sorted(
        [
            {"name": q["name"], "private": q["private"]}
            for q in response.json()["queries"]
        ],
        key=lambda q: q["name"],
    )
    assert query_names_and_private == [
        {"name": "add_name", "private": False},
        {"name": "add_name_specify_id", "private": False},
        {
            "name": "add_name_specify_id_with_error_in_on_success_message_sql",
            "private": False,
        },
        {"name": "delete_name", "private": True},
        {"name": "stored_read", "private": False},
        {"name": "update_name", "private": False},
    ]


async def test_stored_query_permissions(stored_write_client):
    assert (await stored_write_client.get("/data/delete_name")).status_code == 403
    assert (await stored_write_client.get("/data/update_name")).status_code == 200
    cookies = {"ds_actor": stored_write_client.actor_cookie({"id": "root"})}
    assert (
        await stored_write_client.get("/data/delete_name", cookies=cookies)
    ).status_code == 200
    assert (
        await stored_write_client.get("/data/update_name", cookies=cookies)
    ).status_code == 200


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def magic_parameters_client():
    ds = await make_ds(
        extra_databases={"data": "create table logs (line text)"},
        config={
            "databases": {
                "data": {
                    "queries": {
                        "runme_post": {"sql": "", "write": True},
                        "runme_get": {"sql": ""},
                    }
                }
            }
        },
    )
    yield ds.client
    ds.close()


@pytest.mark.parametrize(
    "actor,key",
    [
        (None, "id"),
        (None, "name"),
        ({}, "id"),
        ({"id": "root"}, "name"),
    ],
)
async def test_magic_actor_missing_key(bare_ds, actor, key):
    request = Request.fake("/")
    request.scope["actor"] = actor
    parameters = MagicParameters(f"select :_actor_{key}", {}, request, bare_ds)

    with pytest.raises(KeyError) as exc_info:
        await parameters.execute_params()

    assert exc_info.value.args == (key,)


@pytest.mark.parametrize(
    "magic_parameter,expected_re",
    [
        ("_actor_id", "root"),
        ("_header_host", "localhost"),
        ("_header_not_a_thing", ""),
        ("_cookie_foo", "bar"),
        ("_now_epoch", r"^\d+$"),
        ("_now_date_utc", r"^\d{4}-\d{2}-\d{2}$"),
        ("_now_datetime_utc", r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"),
        ("_random_chars_1", r"^\w$"),
        ("_random_chars_10", r"^\w{10}$"),
    ],
)
async def test_magic_parameters(magic_parameters_client, magic_parameter, expected_re):
    await magic_parameters_client.ds.update_query(
        "data",
        "runme_post",
        sql=f"insert into logs (line) values (:{magic_parameter})",
    )
    await magic_parameters_client.ds.update_query(
        "data",
        "runme_get",
        sql=f"select :{magic_parameter} as result",
    )
    cookies = {
        "ds_actor": magic_parameters_client.actor_cookie({"id": "root"}),
        "foo": "bar",
    }
    # Test the GET version
    get_response = await magic_parameters_client.get(
        "/data/runme_get.json?_shape=array", cookies=cookies
    )
    get_actual = get_response.json()[0]["result"]
    assert re.match(expected_re, str(get_actual))
    # Test the form
    form_response = await magic_parameters_client.get("/data/runme_post")
    soup = Soup(form_response.content, "html.parser")
    # The magic parameter should not be represented as a form field
    assert None is soup.find("input", {"name": magic_parameter})
    # Submit the form to create a log line
    response = await magic_parameters_client.post(
        "/data/runme_post?_json=1", data={}, cookies=cookies
    )
    assert response.json() == {
        "ok": True,
        "message": "Query executed, 1 row affected",
        "redirect": None,
    }
    post_actual = (
        await magic_parameters_client.get(
            "/data/logs.json?_sort_desc=rowid&_shape=array"
        )
    ).json()[0]["line"]
    assert re.match(expected_re, post_actual)


@pytest.mark.parametrize("use_csrf", [True, False])
@pytest.mark.parametrize("return_json", [True, False])
async def test_magic_parameters_csrf_json(
    magic_parameters_client, use_csrf, return_json
):
    await magic_parameters_client.ds.update_query(
        "data",
        "runme_post",
        sql="insert into logs (line) values (:_header_host)",
    )
    qs = ""
    if return_json:
        qs = "?_json=1"
    response = await magic_parameters_client.post(
        f"/data/runme_post{qs}",
        data={},
    )
    if return_json:
        assert response.status_code == 200
        assert response.json()["ok"], response.json()
    else:
        assert response.status_code == 302
        messages = magic_parameters_client.ds.unsign(
            response.cookies["ds_messages"], "messages"
        )
        assert messages == [["Query executed, 1 row affected", 1]]
    post_actual = (
        await magic_parameters_client.get(
            "/data/logs.json?_sort_desc=rowid&_shape=array"
        )
    ).json()[0]["line"]
    assert post_actual == "localhost"


async def test_magic_parameters_cannot_be_used_in_arbitrary_queries(
    magic_parameters_client,
):
    response = await magic_parameters_client.get(
        "/data/-/query.json?sql=select+:_header_host&_shape=array"
    )
    assert response.status_code == 400
    assert response.json()["error"].startswith("You did not supply a value for binding")


async def test_stored_write_custom_template(stored_write_client):
    response = await stored_write_client.get("/data/update_name")
    assert response.status_code == 200
    assert "!!!CUSTOM_UPDATE_NAME_TEMPLATE!!!" in response.text
    assert (
        "<!-- Templates considered: *query-data-update_name.html, query-data.html, query.html -->"
        in response.text
    )
    # And test for link rel=alternate while we're here:
    assert (
        '<link rel="alternate" type="application/json+datasette" href="http://localhost/data/update_name.json">'
        in response.text
    )
    assert (
        response.headers["link"]
        == '<http://localhost/data/update_name.json>; rel="alternate"; type="application/json+datasette"'
    )


async def test_post_to_read_only_stored_query_is_forbidden(stored_write_client):
    # https://github.com/simonw/datasette/issues/3172
    response = await stored_write_client.post(
        "/data/stored_read",
        data={"name": "Hello"},
        cookies={"ds_actor": stored_write_client.actor_cookie({"id": "root"})},
    )
    assert response.status_code == 403
    assert "not a write query" in response.text
    response = await stored_write_client.post(
        "/data/stored_read.json",
        json={"name": "Hello"},
        cookies={"ds_actor": stored_write_client.actor_cookie({"id": "root"})},
    )
    assert response.status_code == 403
    assert (await stored_write_client.get("/data/names.json?_shape=array")).json() == []


@pytest.mark.parametrize(
    "path,kwargs",
    (
        ("/data/insert_not_write", {"data": {"name": "Hello"}}),
        ("/data/insert_not_write", {"json": {"name": "Hello"}}),
        (
            "/data/insert_not_write",
            {
                "data": {"name": "Hello"},
                "headers": {"accept": "application/json"},
            },
        ),
        ("/data/insert_not_write.json", {"json": {"name": "Hello"}}),
    ),
)
@pytest.mark.parametrize("actor", (None, {"id": "root"}))
async def test_post_to_insert_query_marked_not_write_is_forbidden(path, kwargs, actor):
    # https://github.com/simonw/datasette/issues/3172
    # A stored query with write SQL but "write": false must not write on POST
    ds = await make_ds(
        extra_databases={"data": "create table names (name text)"},
        config={
            "databases": {
                "data": {
                    "queries": {
                        "insert_not_write": {
                            "sql": "insert into names (name) values (:name)",
                            "write": False,
                        },
                    }
                }
            }
        },
    )
    cookies = {"ds_actor": ds.client.actor_cookie(actor)} if actor else {}
    response = await ds.client.post(path, cookies=cookies, **kwargs)
    assert response.status_code == 403
    assert "not a write query" in response.text
    rows = (await ds.get_database("data").execute("select * from names")).rows
    assert rows == []


async def test_stored_write_query_disabled_for_immutable_database(
    stored_write_immutable_client,
):
    response = await stored_write_immutable_client.get("/fixtures/add")
    assert response.status_code == 200
    assert (
        "This query cannot be executed because the database is immutable."
        in response.text
    )
    assert '<input type="submit" value="Run SQL" disabled>' in response.text
    # Submitting form should get a forbidden error
    response = await stored_write_immutable_client.post(
        "/fixtures/add",
        data={"text": "text"},
    )
    assert response.status_code == 403
    assert "Database is immutable" in response.text
