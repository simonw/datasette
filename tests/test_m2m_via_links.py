"""
The "via <junction>" text in a relationship's heading links to the junction
table: on the row page filtered to that row's links, on the table page the
whole table. The m2m extra has the same URLs, as ``junction_url`` and each
row's ``junction_rows_url``.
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
create table movies (id integer primary key, title text);
create table people (id integer primary key, name text);
create table movie_actors (
    movie_id integer not null references movies(id),
    person_id integer not null references people(id),
    role text,
    primary key (movie_id, person_id)
);
create index movie_actors_person on movie_actors(person_id);
-- Self-referential: two relationships, each filtering on its own column
create table related_movies (
    movie_id integer not null references movies(id),
    related_id integer not null references movies(id),
    primary key (movie_id, related_id)
);
create index related_movies_related on related_movies(related_id);
-- A text primary key whose values need encoding in a URL
create table genres (slug text primary key, name text);
create table genre_movies (
    genre_slug text not null references genres(slug),
    movie_id integer not null references movies(id),
    primary key (genre_slug, movie_id)
);
create index genre_movies_movie on genre_movies(movie_id);
-- The near column references a unique column that is not the primary key
create table posts (id integer primary key, slug text unique, title text);
create table tags (id integer primary key, name text);
create table slug_tags (
    post_slug text not null references posts(slug),
    tag_id integer not null references tags(id),
    primary key (post_slug, tag_id)
);
create index slug_tags_tag on slug_tags(tag_id);
-- A near column whose name would be read as a special argument or lookup
create table _things (id integer primary key, name text);
create table thing_tags (
    _thing_id integer not null references _things(id),
    tag_id integer not null references tags(id),
    primary key (_thing_id, tag_id)
);
insert into movies values (1, 'Alpha'), (2, 'Beta');
insert into people values (1, 'Ann'), (2, 'Bo');
insert into movie_actors values (1, 1, 'Lead'), (1, 2, null), (2, 2, 'Cameo');
insert into related_movies values (1, 2);
insert into genres values ('sci fi & más/2', 'Sci-fi'), ('drama', 'Drama');
insert into genre_movies values ('sci fi & más/2', 1), ('drama', 1);
insert into posts values (10, 'hello world', 'Hello'), (11, 'two', 'Two');
insert into tags values (1, 'red'), (2, 'blue');
insert into slug_tags values ('hello world', 1), ('hello world', 2);
insert into _things values (1, 'one');
insert into thing_tags values (1, 1);
"""


async def _ds(config=None):
    ds = Datasette(memory=True, config=config)
    db = ds.add_memory_database("test_m2m_via_links", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


@pytest_asyncio.fixture
async def ds():
    return await _ds()


def _row_via_links(html):
    "{relationship name: href of its 'via' link} on a row page"
    soup = Soup(html, "html.parser")
    return {
        section["data-m2m"]: section.select_one("h3 a.row-m2m-via")["href"]
        for section in soup.select(".row-m2m-relationship")
    }


def _table_via_links(html):
    "{relationship name: href of its 'via' link} on a table page"
    soup = Soup(html, "html.parser")
    return {
        th["data-m2m"]: th.select_one("a.m2m-via")["href"]
        for th in soup.select("th[data-m2m]")
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,expected",
    (
        (
            "/data/movies/1",
            {
                # Integer keys
                "movie_actors": "/data/movie_actors?movie_id=1",
                "genre_movies": "/data/genre_movies?movie_id=1",
                # Self-referential: each direction filters on its own near
                # column
                "related_movies.related_id": "/data/related_movies?movie_id=1",
                "related_movies.movie_id": "/data/related_movies?related_id=1",
            },
        ),
        # A text key that needs encoding
        (
            "/data/genres/sci~20fi~20~26~20m~C3~A1s~2F2",
            {
                "genre_movies": "/data/genre_movies?genre_slug="
                + urllib.parse.quote_plus("sci fi & más/2")
            },
        ),
        # A near column that references a unique column, not the primary
        # key: filtered by the row's slug, not its id
        (
            "/data/posts/10",
            {"slug_tags": "/data/slug_tags?post_slug=hello+world"},
        ),
        # A column name starting with an underscore needs __exact
        ("/data/_things/1", {"thing_tags": "/data/thing_tags?_thing_id__exact=1"}),
    ),
)
async def test_row_page_via_links(ds, path, expected):
    response = await ds.client.get(path)
    assert response.status_code == 200, response.text
    links = _row_via_links(response.text)
    assert {name: links[name] for name in expected} == expected
    for href in expected.values():
        assert (await ds.client.get(href)).status_code == 200


@pytest.mark.asyncio
async def test_row_page_via_link_filters_to_the_rows_links(ds):
    html = (await ds.client.get("/data/genres/sci~20fi~20~26~20m~C3~A1s~2F2")).text
    href = _row_via_links(html)["genre_movies"]
    path, _, query = href.partition("?")
    data = (await ds.client.get(f"{path}.json?{query}&_shape=objects")).json()
    assert data["rows"] == [{"genre_slug": "sci fi & más/2", "movie_id": 1}]
    html = (await ds.client.get("/data/posts/10")).text
    path, _, query = _row_via_links(html)["slug_tags"].partition("?")
    data = (await ds.client.get(f"{path}.json?{query}&_shape=objects")).json()
    assert data["rows"] == [
        {"post_slug": "hello world", "tag_id": 1},
        {"post_slug": "hello world", "tag_id": 2},
    ]
    # A row with no links still links to its (empty) junction rows
    html = (await ds.client.get("/data/movies/2")).text
    assert _row_via_links(html)["related_movies.related_id"] == (
        "/data/related_movies?movie_id=2"
    )


@pytest.mark.asyncio
async def test_row_page_via_link_markup(ds):
    html = (await ds.client.get("/data/movies/1")).text
    soup = Soup(html, "html.parser")
    h3 = soup.select_one('.row-m2m-relationship[data-m2m="movie_actors"] h3')
    links = h3.select("a")
    # "through movie_actors" and "2 total" are separate links
    assert [(a["class"], a.get_text()) for a in links] == [
        (["row-m2m-via"], "through movie_actors"),
        (["row-m2m-total"], "2 total"),
    ]
    assert links[1]["href"] == "/data/people?_m2m.movie_actors=1"


@pytest.mark.asyncio
async def test_table_page_via_links(ds):
    response = await ds.client.get("/data/movies")
    assert response.status_code == 200
    assert _table_via_links(response.text) == {
        "movie_actors": "/data/movie_actors",
        "related_movies.related_id": "/data/related_movies",
        "related_movies.movie_id": "/data/related_movies",
        "genre_movies": "/data/genre_movies",
    }
    soup = Soup(response.text, "html.parser")
    th = soup.select_one('th[data-m2m="movie_actors"]')
    assert th.select_one(".m2m-header-label").get_text() == "people"
    assert th.select_one("a.m2m-via").get_text() == "via movie_actors"
    # The narrow card layout labels each value with generated CSS content,
    # which cannot be a link, so it keeps the plain text
    position = [
        th.get("data-m2m") or th.get("data-column")
        for th in Soup(response.text, "html.parser").select("thead th")
    ].index("movie_actors") + 1
    assert (
        f".rows-and-columns td:nth-of-type({position}):before "
        '{ content: "people (via movie_actors)"; }'
    ) in response.text


@pytest.mark.asyncio
async def test_m2m_extra_urls(ds):
    data = (await ds.client.get("/data/movies.json?_extra=m2m")).json()
    m2m = data["m2m"]
    assert m2m["movie_actors"]["junction_url"] == "/data/movie_actors"
    assert m2m["movie_actors"]["rows"]["1"]["junction_rows_url"] == (
        "/data/movie_actors?movie_id=1"
    )
    assert m2m["related_movies.movie_id"]["rows"]["2"]["junction_rows_url"] == (
        "/data/related_movies?related_id=2"
    )
    # Every URL in the m2m extra is a path
    assert m2m["movie_actors"]["rows"]["1"]["url"] == (
        "/data/people?_m2m.movie_actors=1"
    )
    data = (await ds.client.get("/data/posts/10.json?_extra=m2m")).json()
    assert data["m2m"]["slug_tags"]["rows"]["10"]["junction_rows_url"] == (
        "/data/slug_tags?post_slug=hello+world"
    )
    assert data["m2m"]["slug_tags"]["junction_url"] == "/data/slug_tags"


@pytest.mark.asyncio
async def test_urls_use_base_url():
    ds = await _ds()
    ds._settings["base_url"] = "/prefix/"
    data = (await ds.client.get("/data/movies/1.json?_extra=m2m")).json()
    info = data["m2m"]["movie_actors"]
    assert info["junction_url"] == "/prefix/data/movie_actors"
    assert (
        info["rows"]["1"]["junction_rows_url"] == "/prefix/data/movie_actors?movie_id=1"
    )


@pytest.mark.asyncio
async def test_hidden_junction_has_no_relationship_and_no_link():
    # The link is always one the actor can follow, because a relationship is
    # only shown to actors who can view its junction table
    ds = await _ds(
        {
            "databases": {
                "data": {"tables": {"movie_actors": {"allow": {"id": "admin"}}}}
            }
        }
    )
    for path in ("/data/movies/1", "/data/movies"):
        html = (await ds.client.get(path)).text
        assert "movie_actors" not in html
    data = (await ds.client.get("/data/movies.json?_extra=m2m")).json()
    assert "movie_actors" not in data["m2m"]
    assert (await ds.client.get("/data/movie_actors")).status_code == 403
    # An actor who can view it gets the relationship, and the link works
    cookies = {"ds_actor": ds.client.actor_cookie({"id": "admin"})}
    html = (await ds.client.get("/data/movies/1", cookies=cookies)).text
    href = _row_via_links(html)["movie_actors"]
    assert href == "/data/movie_actors?movie_id=1"
    assert (await ds.client.get(href, cookies=cookies)).status_code == 200
