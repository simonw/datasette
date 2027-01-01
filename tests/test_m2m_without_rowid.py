"""
Many-to-many relationships through WITHOUT ROWID junction tables, which
have no rowid to order or identify their rows by.
"""

import time

import pytest
import pytest_asyncio

from datasette.app import Datasette
from datasette.utils.sqlite import supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(),
    reason="Many-to-many relationships, and Datasette's permission checks, need SQLite's JSON functions",
)

SCHEMA = """
create table movies (id integer primary key, title text);
create table people (id integer primary key, name text);
create table users (id integer primary key, name text);
-- Unique on the pair, with an extra column
create table movie_actors (
    movie_id integer not null references movies(id),
    person_id integer not null references people(id),
    role text,
    primary key (movie_id, person_id)
) without rowid;
-- Can link a pair more than once
create table reviews (
    code text primary key,
    movie_id integer references movies(id),
    user_id integer references users(id),
    stars integer
) without rowid;
create index reviews_movie on reviews(movie_id);
insert into movies values (1, 'Alien'), (2, 'Brazil');
insert into people values (1, 'Ann'), (2, 'Bo'), (3, 'Cy');
insert into users values (1, 'u1');
insert into movie_actors values (1, 1, 'Lead'), (1, 2, null), (2, 1, 'Cameo');
insert into reviews values ('b', 1, 1, 5), ('a', 1, 1, 2);
"""


@pytest_asyncio.fixture
async def ds():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {"tables": {"movies": {"m2m": ["movie_actors", "reviews"]}}}
            }
        },
    )
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_without_rowid", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


def _headers(ds):
    token = "dstok_{}".format(
        ds.sign({"a": "root", "token": "dstok", "t": int(time.time())}, "token")
    )
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _through(item):
    (link,) = item["links"]
    return link["through"]


async def _links(ds, movie_id=1):
    return [
        tuple(r)
        for r in (
            await ds.get_database("data").execute(
                "select person_id, role from movie_actors where movie_id = ? "
                "order by person_id",
                [movie_id],
            )
        ).rows
    ]


async def test_m2m_extra(ds):
    data = (await ds.client.get("/data/movies.json?_extra=m2m")).json()["m2m"]
    actors = data["movie_actors"]
    assert actors["error"] is None
    assert actors["timed_out"] is False
    assert actors["unique_pair"] is True
    assert [(i["label"], _through(i)) for i in actors["rows"]["1"]["items"]] == [
        ("Bo", {"role": None}),
        ("Ann", {"role": "Lead"}),
    ]
    # Each link has the path and URL of its junction row
    assert [i["links"][0]["url"] for i in actors["rows"]["1"]["items"]] == [
        "/data/movie_actors/1,2",
        "/data/movie_actors/1,1",
    ]
    reviews = data["reviews"]
    assert reviews["error"] is None
    assert reviews["unique_pair"] is False
    item = reviews["rows"]["1"]["items"][0]
    # Ordered by the junction's primary key, a text column
    assert item["links"] == [
        {
            "path": "a",
            "url": "/data/reviews/a",
            "through": {"code": "a", "stars": 2},
        },
        {
            "path": "b",
            "url": "/data/reviews/b",
            "through": {"code": "b", "stars": 5},
        },
    ]
    # The links lead to the junction rows
    for link in item["links"]:
        response = await ds.client.get(link["url"] + ".json")
        assert response.status_code == 200, link


async def test_m2m_through_extra(ds):
    response = await ds.client.get(
        "/data/people.json?_m2m.movie_actors=1&_extra=m2m_through"
    )
    assert response.status_code == 200, response.text
    data = response.json()
    rows = data["m2m_through"]["rows"]
    assert [row["id"] for row in data["rows"]] == [1, 2]
    assert [rows[str(row["id"])]["links"] for row in data["rows"]] == [
        [
            {
                "path": "1,1",
                "url": "/data/movie_actors/1,1",
                "through": {"role": "Lead"},
            }
        ],
        [{"path": "1,2", "url": "/data/movie_actors/1,2", "through": {"role": None}}],
    ]


async def test_table_page_html(ds):
    response = await ds.client.get("/data/movies")
    assert response.status_code == 200
    assert "timed out" not in response.text
    assert (
        '<a class="m2m-item-extra" href="/data/movie_actors/1,1" '
        'title="movie_actors row: role: Lead" '
        'aria-label="movie_actors row: role: Lead">'
        '<span class="m2m-item-values">Lead</span></a>'
    ) in response.text


async def test_write_api(ds):
    response = await ds.client.post(
        "/data/movies/1/-/m2m/movie_actors",
        json={
            "add": [{"value": 3, "through": {"role": "Extra"}}],
            "update": [{"value": 2, "through": {"role": "Narrator"}}],
            "remove": [1],
        },
        headers=_headers(ds),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["added"], data["updated"], data["removed"]) == (1, 1, 1)
    assert [(i["label"], _through(i)) for i in data["items"]] == [
        ("Cy", {"role": "Extra"}),
        ("Bo", {"role": "Narrator"}),
    ]
    assert await _links(ds) == [(2, "Narrator"), (3, "Extra")]


async def test_row_update_with_m2m(ds):
    response = await ds.client.post(
        "/data/movies/1/-/update",
        json={
            "update": {"title": "Alien (1979)"},
            "m2m": {"movie_actors": {"remove": [2]}},
        },
        headers=_headers(ds),
    )
    assert response.status_code == 200, response.text
    assert await _links(ds) == [(1, "Lead")]


async def test_row_delete_with_delete_m2m(ds):
    response = await ds.client.post(
        "/data/movies/1/-/delete",
        json={"delete_m2m": ["movie_actors", "reviews"]},
        headers=_headers(ds),
    )
    assert response.status_code == 200, response.text
    assert response.json()["m2m_deleted"] == {"movie_actors": 2, "reviews": 2}
    assert await _links(ds) == []
    assert await _links(ds, 2) == [(1, "Cameo")]


async def test_relationships_list_and_drop_preview(ds):
    response = await ds.client.get("/data/movies/-/m2m", headers=_headers(ds))
    assert response.status_code == 200, response.text
    links = {j["junction"]: j["links"] for j in response.json()["junctions"]}
    assert links["movie_actors"] == 3
    # The alter table dialog counts the rows it would delete with the drop
    # table API, without confirm
    response = await ds.client.post(
        "/data/movie_actors/-/drop",
        json={},
        headers=_headers(ds),
    )
    assert response.status_code == 200, response.text
    assert response.json()["row_count"] == 3
