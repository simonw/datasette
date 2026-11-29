"""
Junction tables and far columns whose names end in a lookup suffix such as
__in or __not: every ?_m2m. URL Datasette generates for them has to say
__exact explicitly, and the parser has to accept it.
"""

import urllib.parse

import pytest
import pytest_asyncio
from bs4 import BeautifulSoup as Soup

from datasette.app import Datasette
from datasette.utils.sqlite import supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(),
    reason="Many-to-many relationships, and Datasette's permission checks, need SQLite's JSON functions",
)

SCHEMA = """
create table posts (id integer primary key, title text);
create table tags (id integer primary key, name text);
create table "tags__in" (
    post_id integer references posts(id),
    tag_id integer references tags(id),
    primary key (post_id, tag_id)
);
-- Self-referential, so each relationship names its far column
create table related (
    "tag__not" integer references posts(id),
    post_id integer references posts(id),
    primary key ("tag__not", post_id)
);
insert into posts values (1, 'One'), (2, 'Two');
insert into tags values (1, 'red'), (2, 'blue');
insert into "tags__in" values (1, 1), (1, 2), (2, 2);
insert into related values (1, 2);
"""


@pytest_asyncio.fixture
async def ds():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_m2m_lookup_suffix", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


@pytest.mark.parametrize(
    "name,lookup,expected",
    (
        ("tags", "exact", "_m2m.tags"),
        ("tags", "not", "_m2m.tags__not"),
        ("tags__in", "exact", "_m2m.tags__in__exact"),
        ("tags__in", "not", "_m2m.tags__in__not"),
        ("tags__in", "in", "_m2m.tags__in__in"),
        ("related.tag__not", "exact", "_m2m.related.tag__not__exact"),
        ("x__exact", "exact", "_m2m.x__exact__exact"),
    ),
)
def test_m2m_filter_key(name, lookup, expected):
    from datasette.m2m import m2m_filter_key, parse_m2m_key

    key = m2m_filter_key(name, lookup)
    assert key == expected
    assert parse_m2m_key(key)[2] == lookup


def _ids(response):
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["rows"]]


@pytest.mark.asyncio
async def test_filter_with_exact_suffix(ds):
    assert _ids(await ds.client.get("/data/posts.json?_m2m.tags__in__exact=1")) == [1]
    assert _ids(await ds.client.get("/data/posts.json?_m2m.tags__in__not=1")) == [2]
    assert _ids(
        await ds.client.get("/data/posts.json?_m2m.related.tag__not__exact=1")
    ) == [2]


@pytest.mark.asyncio
async def test_see_all_links_work(ds):
    # The "N total" link of each tag, on the tags page, points at posts
    response = await ds.client.get("/data/tags.json?_extra=m2m")
    rows = response.json()["m2m"]["tags__in"]["rows"]
    for tag_id, entry in rows.items():
        url = entry["url"]
        assert "_m2m.tags__in__exact=" in url
        ids = _ids(
            await ds.client.get(url.replace("/data/posts?", "/data/posts.json?"))
        )
        assert ids == [1] if tag_id == "1" else [1, 2]
    # For related.post_id the "see all" link filters the other way, by
    # related.tag__not
    response = await ds.client.get("/data/posts.json?_extra=m2m")
    rows = response.json()["m2m"]["related.post_id"]["rows"]
    url = rows["1"]["url"]
    assert "_m2m.related.tag__not__exact=1" in url
    assert _ids(
        await ds.client.get(url.replace("/data/posts?", "/data/posts.json?"))
    ) == [2]


@pytest.mark.asyncio
async def test_html_total_link(ds):
    response = await ds.client.get("/data/tags?_m2m_size=1")
    soup = Soup(response.text, "html.parser")
    hrefs = [a["href"] for a in soup.select("a") if "_m2m." in a.get("href", "")]
    assert hrefs
    for href in hrefs:
        assert "_m2m.tags__in__exact=" in href, href
        assert (await ds.client.get(href)).status_code == 200


@pytest.mark.asyncio
async def test_facet_toggle_urls(ds):
    response = await ds.client.get("/data/posts.json?_facet_m2m=tags__in")
    facet = response.json()["facet_results"]["results"]["tags__in"]
    for result in facet["results"]:
        toggle = result["toggle_url"]
        assert "_m2m.tags__in__exact=" in toggle
        selected = await ds.client.get(toggle.replace("http://localhost", ""))
        assert selected.status_code == 200, selected.text
        selected_facet = selected.json()["facet_results"]["results"]["tags__in"]
        chosen = [r for r in selected_facet["results"] if r["selected"]]
        assert [r["value"] for r in chosen] == [result["value"]]
        # Toggling it off again removes the filter
        off = urllib.parse.urlparse(chosen[0]["toggle_url"]).query
        assert "_m2m." not in off


@pytest.mark.asyncio
async def test_filter_form_redirect(ds):
    response = await ds.client.get(
        "/data/posts?_filter_column=_m2m.tags__in&_filter_op=exact&_filter_value=1"
    )
    assert response.status_code == 302
    assert "_m2m.tags__in__exact=1" in response.headers["location"]
    response = await ds.client.get(
        "/data/posts?_filter_column=_m2m.tags__in&_filter_op=not&_filter_value=1"
    )
    assert "_m2m.tags__in__not=1" in response.headers["location"]


@pytest.mark.asyncio
async def test_filter_form_shows_exact_suffix_filter(ds):
    response = await ds.client.get("/data/posts?_m2m.tags__in__exact=1")
    soup = Soup(response.text, "html.parser")
    selects = [
        s
        for s in soup.select("select")
        if s.get("name", "").startswith("_filter_column")
    ]
    assert any(
        option.get("selected") is not None and option["value"] == "_m2m.tags__in"
        for select in selects
        for option in select.select("option")
    )


@pytest.mark.asyncio
async def test_through_redirect(ds):
    response = await ds.client.get(
        "/data/posts.json?_through="
        + urllib.parse.quote('{"table": "tags__in", "column": "tag_id", "value": 1}')
    )
    assert response.status_code == 302
    location = response.headers["location"]
    assert "_m2m.tags__in.tag_id=1" in urllib.parse.unquote(location)
