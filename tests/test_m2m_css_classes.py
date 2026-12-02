"""
Relationship cells must not share CSS classes with real columns called
m2m or m2m-NAME: ordinary cells are col-<column>, so relationship cells use
m2m-col and m2m-col-NAME, and styles key off data-m2m.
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
create table posts (
    id integer primary key, title text, m2m text, [m2m-post_tags] text
);
create table tags (id integer primary key, name text);
create table post_tags (
    post_id integer references posts(id),
    tag_id integer references tags(id),
    primary key (post_id, tag_id)
);
insert into posts values (1, 'One', 'real m2m value', 'real m2m-post_tags value');
insert into tags values (1, 'red');
insert into post_tags values (1, 1);
"""


@pytest_asyncio.fixture
async def ds():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_m2m_css_classes", name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return ds


@pytest.mark.asyncio
async def test_table_classes_do_not_collide(ds):
    html = (await ds.client.get("/data/posts")).text
    soup = Soup(html, "html.parser")
    real = soup.select_one('tr[data-row="1"] td.col-m2m')
    assert real.get_text() == "real m2m value"
    assert "data-m2m" not in real.attrs
    assert "m2m-col" not in real["class"]
    real2 = soup.select_one('tr[data-row="1"] td.col-m2m-post_tags')
    assert real2.get_text() == "real m2m-post_tags value"
    assert "data-m2m" not in real2.attrs
    relationship = soup.select_one('tr[data-row="1"] td[data-m2m="post_tags"]')
    assert relationship["class"] == ["relationship-col", "m2m-col", "m2m-col-post_tags"]
    header = soup.select_one('th[data-m2m="post_tags"]')
    assert header["class"] == ["relationship-col", "m2m-col", "m2m-col-post_tags"]
    # No relationship element has a real column's class
    assert not soup.select("[data-m2m].col-m2m")
    # The mobile card labels are by position: the relationship's is its own,
    # and the real column called m2m-post_tags keeps its name
    style = "".join(s.get_text() for s in soup.select("style"))
    position = [
        th.get("data-m2m") or th.get("data-column") for th in soup.select("thead th")
    ]
    relationship = position.index("post_tags") + 1
    real = position.index("m2m-post_tags") + 1
    assert (
        f'td:nth-of-type({relationship}):before {{ content: "tags (via post_tags)"; }}'
        in style
    )
    assert f'td:nth-of-type({real}):before {{ content: "m2m-post_tags"; }}' in style
    assert "td.col-m2m" not in style


@pytest.mark.asyncio
async def test_row_page_classes(ds):
    soup = Soup((await ds.client.get("/data/posts/1")).text, "html.parser")
    items = soup.select_one('.row-m2m-items[data-m2m="post_tags"]')
    assert "m2m-col" in items["class"]
    assert "col-m2m" not in items["class"]
