"""
Columns on the table page for tables with a foreign key that points at
the table, see datasette/incoming_columns.py
"""

import re

import pytest
from bs4 import BeautifulSoup as Soup

import datasette.database
from datasette.app import Datasette
from datasette.database import QueryInterrupted
from datasette.utils.sqlite import supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(), reason="Needs SQLite's JSON functions"
)

SCHEMA = """
create table authors (id integer primary key, name text);
create table books (
    id integer primary key,
    title text,
    author_id integer references authors(id)
);
create index books_author_id on books(author_id);
-- Not indexed, so no column
create table letters (
    id integer primary key,
    subject text,
    author_id integer references authors(id)
);
-- A junction table, shown as a many-to-many column instead
create table tags (id integer primary key, tag text);
create table author_tags (
    author_id integer references authors(id),
    tag_id integer references tags(id),
    primary key (author_id, tag_id)
);
-- No label column: its rows borrow the label of the book
create table reviews (
    id integer primary key,
    author_id integer references authors(id),
    book_id integer references books(id),
    stars integer,
    body text,
    reviewed text,
    source text
);
create index reviews_author_id on reviews(author_id);
insert into authors values (1, 'Ann'), (2, 'Bo'), (3, 'Cy');
insert into books values
    (1, 'One', 1), (2, 'Two', 1), (3, 'Three', 1), (4, 'Four', 1),
    (5, 'Five', 1), (6, 'Six', 1), (7, 'Seven', 2);
insert into letters values (1, 'Hello', 1);
insert into tags values (1, 'poetry');
insert into author_tags values (1, 1);
insert into reviews values (1, 2, 1, 5, 'Good', '2026', 'web');
"""


async def _ds(config=None):
    ds = Datasette(memory=True, config=config)
    db = ds.add_memory_database("test_incoming_columns", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


def _text(element):
    return re.sub(r"\s+", " ", element.text).strip()


async def _soup(ds, path):
    response = await ds.client.get(path)
    assert response.status_code == 200
    return Soup(response.text, "html.parser")


@pytest.fixture
async def ds():
    ds = await _ds()
    yield ds
    ds.remove_database("data")


async def test_incoming_columns_headings(ds):
    soup = await _soup(ds, "/data/authors")
    headings = soup.select("th[data-incoming]")
    # letters.author_id is not indexed, and author_tags is a many-to-many
    # column, so neither gets one
    assert [th["data-incoming"] for th in headings] == [
        "books.author_id",
        "reviews.author_id",
    ]
    assert _text(headings[0]) == "books where author_id = this"
    assert [th["data-m2m"] for th in soup.select("th[data-m2m]")] == ["author_tags"]


async def test_incoming_columns_pills(ds):
    soup = await _soup(ds, "/data/authors")
    rows = soup.select("tbody tr")
    ann = rows[0].select_one('td[data-incoming="books.author_id"]')
    # The five most recent, by primary key, then "6 total"
    assert [(a.text, a["href"]) for a in ann.select("a.m2m-item")] == [
        ("Six", "/data/books/6"),
        ("Five", "/data/books/5"),
        ("Four", "/data/books/4"),
        ("Three", "/data/books/3"),
        ("Two", "/data/books/2"),
    ]
    total = ann.select_one("a.m2m-total")
    assert (total.text, total["href"]) == ("6 total", "/data/books?author_id=1")
    assert ann["data-incoming-total"] == "6"
    # All of Bo's books fit, so there is no total link
    bo = rows[1].select_one('td[data-incoming="books.author_id"]')
    assert [a.text for a in bo.select("a.m2m-item")] == ["Seven"]
    assert not bo.select("a.m2m-total")
    # Cy has none
    cy = rows[2].select_one('td[data-incoming="books.author_id"]')
    assert cy.text.strip() == ""


async def test_incoming_columns_borrowed_label(ds):
    # reviews has no label column: its pills show the book's title, and
    # link to the review
    soup = await _soup(ds, "/data/authors")
    bo = soup.select("tbody tr")[1].select_one('td[data-incoming="reviews.author_id"]')
    assert [(a.text, a["href"]) for a in bo.select("a.m2m-item")] == [
        ("One", "/data/reviews/1")
    ]


async def test_incoming_columns_mobile_labels(ds):
    response = await ds.client.get("/data/authors")
    assert (
        '.rows-and-columns td[data-incoming="books.author_id"]:before '
        '{ content: "books (where author_id = this)"; }'
    ) in response.text


async def test_incoming_columns_not_in_json(ds):
    data = (await ds.client.get("/data/authors.json?_extra=m2m")).json()
    assert "incoming_columns" not in data
    assert set(data["m2m"]) == {"author_tags"}


async def test_incoming_columns_permissions():
    ds = await _ds(
        config={"databases": {"data": {"tables": {"books": {"allow": {"id": "root"}}}}}}
    )
    soup = await _soup(ds, "/data/authors")
    assert [th["data-incoming"] for th in soup.select("th[data-incoming]")] == [
        "reviews.author_id"
    ]


async def test_incoming_columns_one_query_each(ds, monkeypatch):
    original_execute = datasette.database.Database.execute
    queries = []

    async def recording(self, sql, *args, **kwargs):
        if "json_each(:ids)" in sql:
            queries.append(sql)
        return await original_execute(self, sql, *args, **kwargs)

    monkeypatch.setattr(datasette.database.Database, "execute", recording)
    await ds.client.get("/data/authors")
    # One for each column, for the whole page
    assert len(queries) == 2


async def test_incoming_columns_timeout(ds, monkeypatch):
    original_execute = datasette.database.Database.execute

    async def interrupted(self, sql, *args, **kwargs):
        if "json_each(:ids)" in sql and "from books t" in sql:
            raise QueryInterrupted(None, sql, {})
        return await original_execute(self, sql, *args, **kwargs)

    monkeypatch.setattr(datasette.database.Database, "execute", interrupted)
    soup = await _soup(ds, "/data/authors")
    cells = soup.select('td[data-incoming="books.author_id"]')
    assert [cell.text.strip() for cell in cells] == ["timed out"] * 3
    # The other column is unaffected
    bo = soup.select("tbody tr")[1].select_one('td[data-incoming="reviews.author_id"]')
    assert bo.select("a.m2m-item")


async def test_incoming_columns_not_on_views(ds):
    await ds.get_database("data").execute_write(
        "create view author_names as select id, name from authors"
    )
    soup = await _soup(ds, "/data/author_names")
    assert not soup.select("[data-incoming]")
