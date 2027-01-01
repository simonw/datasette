import pytest

from datasette.app import Datasette
from datasette.cors import OriginPattern, parse_cors_config
from datasette.utils import StartupError

CORS_HEADERS = (
    "Access-Control-Allow-Origin",
    "Access-Control-Allow-Headers",
    "Access-Control-Expose-Headers",
    "Access-Control-Allow-Methods",
    "Access-Control-Max-Age",
)

QUERY_PATH = "/_memory/-/query.json?sql=select+1"


def vary(response):
    return [part.strip() for part in response.headers.get("vary", "").split(",")]


@pytest.mark.parametrize(
    "pattern,origin,expected",
    (
        ("https://example.com", "https://example.com", True),
        ("https://example.com", "https://EXAMPLE.com", True),
        ("https://example.com", "https://example.com:443", True),
        ("https://example.com:443", "https://example.com", True),
        ("https://example.com/", "https://example.com", True),
        ("https://example.com", "http://example.com", False),
        ("https://example.com", "https://example.com:8443", False),
        ("https://example.com", "https://www.example.com", False),
        ("https://example.com", "https://example.com.evil.com", False),
        # A bare host means https
        ("example.com", "https://example.com", True),
        ("example.com", "http://example.com", False),
        # Subdomain wildcards
        ("https://*.example.com", "https://www.example.com", True),
        ("https://*.example.com", "https://a.b.example.com", True),
        ("https://*.example.com", "https://example.com", False),
        ("https://*.example.com", "https://evilexample.com", False),
        ("https://*.example.com", "http://www.example.com", False),
        # Port wildcards
        ("http://localhost:*", "http://localhost:8001", True),
        ("http://localhost:*", "http://localhost", True),
        ("http://localhost:*", "https://localhost:8001", False),
        ("http://localhost:8001", "http://localhost:8001", True),
        ("http://localhost:8001", "http://localhost:8002", False),
        ("http://127.0.0.1:*", "http://127.0.0.1:3000", True),
        ("http://[::1]:*", "http://[::1]:3000", True),
        # Other schemes, such as browser extensions
        (
            "chrome-extension://abcdefghijklmnop",
            "chrome-extension://abcdefghijklmnop",
            True,
        ),
        # Origin headers that are not a single origin never match
        ("https://example.com", "null", False),
        ("https://example.com", "https://example.com/path", False),
        ("https://example.com", "https://example.com?x=1", False),
        ("https://example.com", "https://user@example.com", False),
        ("https://example.com", "https://example.com:99999", False),
        ("https://example.com", "https://example.com, https://other.com", False),
        ("https://example.com", "", False),
    ),
)
def test_origin_matching(pattern, origin, expected):
    config = parse_cors_config({"origins": [pattern]})
    assert config.origin_allowed(origin) is expected


@pytest.mark.parametrize(
    "value",
    (
        "null",
        "NULL",
        "https://",
        "https://example.com/path",
        "https://*.*.example.com",
        "https://www.*.example.com",
        "https://example.*",
        "https://example.com:0",
        "https://example.com:65536",
        "https://example.com:abc",
        "*://example.com",
        "https://exa mple.com",
    ),
)
def test_invalid_origin_patterns(value):
    with pytest.raises(ValueError):
        OriginPattern.parse(value)


@pytest.mark.parametrize(
    "cors_config,message",
    (
        ("https://example.com", "cors in the config file should be an object"),
        ({"origin": ["https://example.com"]}, "Invalid key in cors config: origin"),
        ({"origins": "https://example.com"}, "should be a list of strings"),
        ({"origins": [1]}, "should be a list of strings"),
        ({"origins": ["null"]}, '"null" cannot be allowed'),
        ({"origins": ["https://example.com/api"]}, "is not a valid origin"),
    ),
)
def test_invalid_cors_config(cors_config, message):
    with pytest.raises(StartupError) as ex:
        Datasette(config={"cors": cors_config})
    assert message in str(ex.value)


@pytest.mark.asyncio
async def test_allowed_origin():
    ds = Datasette(config={"cors": {"origins": ["https://example.com"]}})
    assert ds.cors is False
    response = await ds.client.get(
        QUERY_PATH, headers={"Origin": "https://example.com"}
    )
    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == "https://example.com"
    assert (
        response.headers["Access-Control-Allow-Headers"]
        == "Authorization, Content-Type"
    )
    assert (
        response.headers["Access-Control-Expose-Headers"]
        == "Link, Datasette-Truncated, Datasette-Max-Returned-Rows"
    )
    assert (
        response.headers["Access-Control-Allow-Methods"] == "GET, POST, HEAD, OPTIONS"
    )
    assert response.headers["Access-Control-Max-Age"] == "3600"
    assert "Origin" in vary(response)


@pytest.mark.asyncio
async def test_allowed_origin_is_echoed_as_sent():
    ds = Datasette(config={"cors": {"origins": ["https://*.example.com"]}})
    response = await ds.client.get(
        QUERY_PATH, headers={"Origin": "https://www.example.com"}
    )
    assert response.headers["Access-Control-Allow-Origin"] == "https://www.example.com"


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ("https://evil.com", "http://example.com", None))
async def test_other_origins_get_no_cors_headers(origin):
    ds = Datasette(config={"cors": {"origins": ["https://example.com"]}})
    headers = {"Origin": origin} if origin else {}
    response = await ds.client.get(QUERY_PATH, headers=headers)
    assert response.status_code == 200
    for header in CORS_HEADERS:
        assert header not in response.headers
    # The response still varies by Origin, so caches must not reuse it for
    # an origin that is allowed
    assert "Origin" in vary(response)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,status",
    (
        ("/.json", 200),
        ("/_memory.json", 200),
        ("/-/versions.json", 200),
        ("/_memory/-/query.json?sql=select+blah", 400),
        ("/_memory/-/query.csv?sql=select+1", 200),
        ("/missing.json", 404),
        ("/_memory?sql=select+1", 302),
    ),
)
async def test_allowed_origin_on_other_responses(path, status):
    ds = Datasette(config={"cors": {"origins": ["https://example.com"]}})
    response = await ds.client.get(path, headers={"Origin": "https://example.com"})
    assert response.status_code == status
    assert response.headers["Access-Control-Allow-Origin"] == "https://example.com"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    (
        "/.json",
        "/_memory.json",
        "/_memory/-/query.json",
        "/_memory/-/create",
        "/_memory/-/execute-write",
    ),
)
@pytest.mark.parametrize(
    "kwargs,expected",
    (
        ({"cors": True}, "*"),
        (
            {"config": {"cors": {"origins": ["https://example.com"]}}},
            "https://example.com",
        ),
    ),
)
async def test_preflight_request(path, kwargs, expected):
    # A cross-origin request with an Authorization header is preceded by an
    # OPTIONS request, which needs the CORS headers for the browser to go on
    ds = Datasette(**kwargs)
    response = await ds.client.request(
        "OPTIONS",
        path,
        headers={
            "Origin": "https://example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == expected
    assert "POST" in response.headers["Access-Control-Allow-Methods"]
    assert "Authorization" in response.headers["Access-Control-Allow-Headers"]


@pytest.mark.asyncio
async def test_cors_config_takes_precedence_over_cors_option():
    # The more specific list of origins wins over --cors
    ds = Datasette(cors=True, config={"cors": {"origins": ["https://example.com"]}})
    assert ds.cors is False
    response = await ds.client.get(QUERY_PATH, headers={"Origin": "https://evil.com"})
    assert "Access-Control-Allow-Origin" not in response.headers
    response = await ds.client.get(
        QUERY_PATH, headers={"Origin": "https://example.com"}
    )
    assert response.headers["Access-Control-Allow-Origin"] == "https://example.com"


@pytest.mark.asyncio
@pytest.mark.parametrize("cors_option", (False, True))
async def test_star_in_origins_allows_all(cors_option):
    ds = Datasette(
        cors=cors_option, config={"cors": {"origins": ["https://example.com", "*"]}}
    )
    assert ds.cors is True
    response = await ds.client.get(QUERY_PATH, headers={"Origin": "https://evil.com"})
    assert response.headers["Access-Control-Allow-Origin"] == "*"
    assert "Origin" not in vary(response)


@pytest.mark.asyncio
@pytest.mark.parametrize("cors_config", (None, {}, {"origins": []}))
async def test_empty_cors_config_leaves_cors_option_alone(cors_config):
    for cors_option in (False, True):
        ds = Datasette(cors=cors_option, config={"cors": cors_config})
        assert ds.cors is cors_option
        response = await ds.client.get(
            QUERY_PATH, headers={"Origin": "https://example.com"}
        )
        if cors_option:
            assert response.headers["Access-Control-Allow-Origin"] == "*"
        else:
            assert "Access-Control-Allow-Origin" not in response.headers
        assert "Origin" not in vary(response)
