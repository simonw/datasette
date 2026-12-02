"""
A junction table can reference a unique column that is not the primary key,
such as a slug. Hiding that column with ?_col= or ?_nocol= must not make
the relationship look empty.
"""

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
create table posts (id integer primary key, slug text unique, title text);
create table tags (id integer primary key, name text);
create table slug_tags (
    post_slug text not null references posts(slug),
    tag_id integer not null references tags(id),
    primary key (post_slug, tag_id)
);
insert into posts values (1, 'one', 'One'), (2, 'two', 'Two'), (3, null, 'Three');
insert into tags values (1, 'red'), (2, 'blue');
insert into slug_tags values ('one', 1), ('one', 2), ('two', 2);
"""


@pytest_asyncio.fixture
async def ds():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_m2m_hidden_linking_column", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


# ?_col= is the complete list of columns, so it lists the relationship too
QUERIES = (
    "",
    "&_nocol=slug",
    "&_col=title&_col=m2m:slug_tags",
    "&_col=id&_col=m2m:slug_tags",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("qs", QUERIES)
async def test_m2m_extra_with_hidden_linking_column(ds, qs):
    response = await ds.client.get("/data/posts.json?_extra=m2m" + qs)
    assert response.status_code == 200, response.text
    data = response.json()
    if qs:
        assert "slug" not in data["rows"][0]
    rows = data["m2m"]["slug_tags"]["rows"]
    assert rows["1"]["total"] == 2
    assert rows["2"]["total"] == 1
    assert sorted(i["label"] for i in rows["1"]["items"]) == ["blue", "red"]
    # A null slug cannot have links
    assert "3" not in rows


@pytest.mark.asyncio
@pytest.mark.parametrize("qs", QUERIES)
async def test_m2m_through_with_hidden_linking_column(ds, qs):
    await ds.get_database("data").execute_write_script("""
        alter table slug_tags add column note text;
        update slug_tags set note = post_slug || '-' || tag_id;
    """)
    response = await ds.client.get(
        "/data/posts.json?_m2m.slug_tags=2&_extra=m2m_through" + qs
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert sorted(row["id"] for row in data["rows"]) == [1, 2]
    rows = data["m2m_through"]["rows"]
    assert {
        path: [link["through"] for link in rows[path]["links"]] for path in rows
    } == {
        "1": [{"note": "one-2"}],
        "2": [{"note": "two-2"}],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("qs", QUERIES)
async def test_html_with_hidden_linking_column(ds, qs):
    response = await ds.client.get("/data/posts?" + qs.lstrip("&"))
    soup = Soup(response.text, "html.parser")
    cell = soup.select_one('tr[data-row="1"] td[data-m2m="slug_tags"]')
    assert sorted(a.get_text() for a in cell.select(".m2m-item")) == ["blue", "red"]
