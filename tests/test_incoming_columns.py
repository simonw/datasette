"""
Columns on the table page for tables with a foreign key that points at
the table, see datasette/incoming_columns.py
"""

import json
import re
import types

import pytest
from bs4 import BeautifulSoup as Soup

import datasette.database
import datasette.m2m
from datasette.app import Datasette
from datasette.database import QueryInterrupted
from datasette.utils import encode_key_value
from datasette.utils.sqlite import supports_generated_columns, supports_json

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
    # By position: id, name, author_tags, then books
    response = await ds.client.get("/data/authors")
    assert (
        ".rows-and-columns td:nth-of-type(4):before "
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


@pytest.mark.parametrize("path", ("/data/authors", "/data/authors/2"))
async def test_borrowed_labels_need_view_table(path):
    # reviews has no label column, so its pills are labelled by the book
    # each review is of - but only for an actor who can view books
    ds = await _ds(
        config={"databases": {"data": {"tables": {"books": {"allow": {"id": "root"}}}}}}
    )

    async def review_pills(cookies):
        response = await ds.client.get(path, cookies=cookies)
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")
        pills = soup.select(
            'td[data-incoming="reviews.author_id"] a.m2m-item, '
            '[data-referenced-by="reviews"] a.m2m-item'
        )
        return [(a.text, a["href"]) for a in pills], response.text

    pills, html = await review_pills(
        {"ds_actor": ds.client.actor_cookie({"id": "root"})}
    )
    assert pills == [("One", "/data/reviews/1")]
    pills, html = await review_pills({})
    # Labelled by its own primary key, and the book's title is nowhere
    assert pills == [("1", "/data/reviews/1")]
    assert ">One<" not in html and '"One"' not in html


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


async def _relationship_columns(ds, query):
    soup = await _soup(ds, "/data/authors" + query)
    return [
        (
            ("m2m:" + th["data-m2m"])
            if th.has_attr("data-m2m")
            else ("ref:" + th["data-incoming"])
        )
        for th in soup.select("th[data-m2m], th[data-incoming]")
    ]


@pytest.mark.parametrize(
    "query,expected",
    (
        ("", ["m2m:author_tags", "ref:books.author_id", "ref:reviews.author_id"]),
        # ?_col= lists them, in order
        (
            "?_col=ref:reviews.author_id&_col=ref:books.author_id",
            ["ref:reviews.author_id", "ref:books.author_id"],
        ),
        ("?_col=m2m:author_tags", ["m2m:author_tags"]),
        # The two kinds can be in any order
        (
            "?_col=ref:reviews.author_id&_col=m2m:author_tags",
            ["ref:reviews.author_id", "m2m:author_tags"],
        ),
        # ?_nocol= hides some of the default ones
        (
            "?_nocol=ref:books.author_id",
            ["m2m:author_tags", "ref:reviews.author_id"],
        ),
        # ...or all of them
        (
            (
                "?_nocol=m2m:author_tags&_nocol=ref:books.author_id"
                "&_nocol=ref:reviews.author_id"
            ),
            [],
        ),
        # Duplicates are shown once
        (
            "?_col=ref:books.author_id&_col=ref:books.author_id",
            ["ref:books.author_id"],
        ),
    ),
)
async def test_col_chooses_relationship_columns(ds, query, expected):
    assert await _relationship_columns(ds, query) == expected


async def test_hidden_m2m_junction_is_not_a_column(ds):
    # Hiding the many-to-many column does not turn its junction table into
    # a column for a table that points here
    assert await _relationship_columns(ds, "?_nocol=m2m:author_tags") == [
        "ref:books.author_id",
        "ref:reviews.author_id",
    ]


@pytest.mark.parametrize(
    "query,message",
    (
        # Without a prefix it is a column of the table
        ("?_col=books.author_id", "invalid columns"),
        (
            "?_col=ref:letters.author_id",
            "_col=ref:letters.author_id - invalid relationships",
        ),
        ("?_col=m2m:nope", "_col=m2m:nope - invalid relationships"),
        ("?_col=name&_col=ref:nope.x", "_col=ref:nope.x - invalid relationships"),
        ("?_nocol=ref:nope.x", "_nocol=ref:nope.x - invalid relationships"),
    ),
)
async def test_relationship_column_errors(ds, query, message):
    # letters.author_id is not indexed, so it cannot be shown
    response = await ds.client.get("/data/authors" + query)
    assert response.status_code == 400
    assert message in response.text


async def test_relationship_columns_m2m_extra(ds):
    async def m2m_keys(query):
        response = await ds.client.get("/data/authors.json?_extra=m2m&" + query)
        return list(response.json()["m2m"])

    assert await m2m_keys("_nocol=m2m:author_tags") == []
    assert await m2m_keys("_col=name&_col=ref:books.author_id") == []
    assert await m2m_keys("_nocol=ref:books.author_id") == ["author_tags"]
    # ?_col= is the complete list, for the m2m extra too
    assert await m2m_keys("_col=name") == []
    assert await m2m_keys("_col=name&_col=m2m:author_tags") == ["author_tags"]


async def test_relationship_choices_for_the_dialog(ds):
    response = await ds.client.get(
        "/data/authors?_col=ref:reviews.author_id&_col=m2m:author_tags"
    )
    data = json.loads(
        re.search(r"window._columnChooserData = (.*);", response.text).group(1)
    )
    relationships = data["relationships"]
    # The shown ones first, in order, then the others
    assert relationships["choices"] == [
        {
            "value": "ref:reviews.author_id",
            "label": "reviews",
            "via": "where author_id = this",
            "checked": True,
        },
        {
            "value": "m2m:author_tags",
            "label": "tags",
            "via": "via author_tags",
            "checked": True,
        },
        {
            "value": "ref:books.author_id",
            "label": "books",
            "via": "where author_id = this",
            "checked": False,
        },
    ]
    assert relationships["default"] == [
        "m2m:author_tags",
        "ref:books.author_id",
        "ref:reviews.author_id",
    ]


async def test_rel_cells_follow_headings(ds):
    soup = await _soup(
        ds, "/data/authors?_col=ref:books.author_id&_col=m2m:author_tags"
    )
    first = soup.select("tbody tr")[0]
    cells = [
        td.get("data-m2m") or td.get("data-incoming")
        for td in first.select("td[data-m2m], td[data-incoming]")
    ]
    assert cells == ["books.author_id", "author_tags"]
    assert [a.text for a in first.select('td[data-m2m="author_tags"] a.m2m-item')] == [
        "poetry"
    ]


async def _column_order(ds, query):
    soup = await _soup(ds, "/data/authors" + query)
    order = []
    for th in soup.select("table.rows-and-columns thead th"):
        if th.has_attr("data-m2m"):
            order.append("m2m:" + th["data-m2m"])
        elif th.has_attr("data-incoming"):
            order.append("ref:" + th["data-incoming"])
        else:
            order.append(th["data-column"])
    return order


@pytest.mark.parametrize(
    "query,expected",
    (
        (
            "",
            [
                "id",
                "name",
                "m2m:author_tags",
                "ref:books.author_id",
                "ref:reviews.author_id",
            ],
        ),
        # Relationship columns in ?_col= go where they are listed
        (
            "?_col=ref:books.author_id&_col=name&_col=m2m:author_tags",
            ["id", "ref:books.author_id", "name", "m2m:author_tags"],
        ),
        ("?_col=ref:books.author_id", ["id", "ref:books.author_id"]),
        # ?_col= is the complete list: no relationship columns unless listed
        ("?_col=name", ["id", "name"]),
        # A single empty ?_col= is just the primary key
        ("?_col=", ["id"]),
        # ?_nocol= hides those listed in ?_col= too
        (
            (
                "?_col=m2m:author_tags&_col=name&_col=ref:books.author_id"
                "&_nocol=ref:books.author_id"
            ),
            ["id", "m2m:author_tags", "name"],
        ),
    ),
)
async def test_col_mixes_relationship_columns(ds, query, expected):
    assert await _column_order(ds, query) == expected


async def test_col_mixed_cells_and_mobile_labels(ds):
    query = "?_col=ref:books.author_id&_col=name&_col=m2m:author_tags"
    response = await ds.client.get("/data/authors" + query)
    soup = Soup(response.text, "html.parser")
    first = soup.select("tbody tr")[0]
    cells = [
        td.get("data-incoming")
        or td.get("data-m2m")
        or next(c for c in td["class"] if c.startswith("col-"))
        for td in first.select("td")
    ]
    assert cells == ["col-id", "books.author_id", "col-name", "author_tags"]
    # Stacked cards label the table's own columns by position
    assert 'td:nth-of-type(1):before { content: "id"; }' in response.text
    assert 'td:nth-of-type(3):before { content: "name"; }' in response.text


async def test_col_relationships_ignored_in_json_rows(ds):
    response = await ds.client.get(
        "/data/authors.json?_col=name&_col=ref:books.author_id"
    )
    assert response.status_code == 200
    assert list(response.json()["rows"][0]) == ["id", "name"]


async def test_column_named_like_a_relationship():
    # A column of the table named m2m:x is a column of the table
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_incoming_named_like", name="data")
    await db.execute_write_script(
        'create table t (id integer primary key, "m2m:x" text, other text);'
        "insert into t values (1, 'a', 'b');"
    )
    response = await ds.client.get("/data/t.json?_col=m2m:x")
    assert response.status_code == 200
    assert response.json()["rows"] == [{"id": 1, "m2m:x": "a"}]
    response = await ds.client.get("/data/t.json?_nocol=m2m:x")
    assert response.json()["rows"] == [{"id": 1, "other": "b"}]


async def test_headings_have_their_col_value(ds):
    # data-col-value is what ?_col= takes to show that column. The primary
    # key has one too, though it is always shown
    soup = await _soup(ds, "/data/authors")
    assert [
        th.get("data-col-value") for th in soup.select("table.rows-and-columns th")
    ] == [
        "id",
        "name",
        "m2m:author_tags",
        "ref:books.author_id",
        "ref:reviews.author_id",
    ]
    # The Link column of a table without a primary key is not a column
    await ds.get_database("data").execute_write("create table nopk (a text)")
    await ds.get_database("data").execute_write("insert into nopk values ('x')")
    soup = await _soup(ds, "/data/nopk")
    assert [
        th.get("data-col-value") for th in soup.select("table.rows-and-columns th")
    ] == [None, "rowid", "a"]


async def test_relationship_time_limit_is_shared_by_the_page(ds, monkeypatch):
    # relationship_time_limit_ms (500ms) is one budget for all of a page's
    # relationship queries, from the first of them. With 300ms passing
    # between each: author_tags gets 500ms, books the 200ms left, and
    # reviews none, so it times out without running
    clock = iter([0.0, 0.3, 0.6, 0.9, 1.2])
    monkeypatch.setattr(
        datasette.m2m, "time", types.SimpleNamespace(monotonic=lambda: next(clock))
    )
    original_execute = datasette.database.Database.execute
    limits = {}

    async def recording(self, sql, *args, **kwargs):
        for name in ("author_tags", "books", "reviews"):
            if f"from {name}" in sql and "json_each" in sql:
                limits[name] = kwargs["custom_time_limit"]
        return await original_execute(self, sql, *args, **kwargs)

    monkeypatch.setattr(datasette.database.Database, "execute", recording)
    soup = await _soup(ds, "/data/authors")
    assert limits == {"author_tags": 500, "books": 200}
    ann = soup.select("tbody tr")[0]
    assert ann.select('td[data-m2m="author_tags"] a.m2m-item')
    assert ann.select('td[data-incoming="books.author_id"] a.m2m-item')
    cells = soup.select('td[data-incoming="reviews.author_id"]')
    assert [cell.text.strip() for cell in cells] == ["timed out"] * 3


@pytest.mark.parametrize(
    "parent_type, parent_id, target, child_type",
    [
        ("integer", "1", "id", "integer"),
        ("integer", "1", "code", "integer"),
        ("text", "003a518b-59fc-488e-a4be-72fb75b31810", "id", "text"),
    ],
)
async def test_row_reference_count_and_pills_use_child_index(
    monkeypatch, parent_type, parent_id, target, child_type
):
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_row_reference_index", name="data")
    await db.execute_write_script(f"""
        create table parents (id {parent_type} primary key, code integer unique);
        create table children (
            id integer primary key, parent_id {child_type} references parents({target})
        );
        create index children_parent_id on children(parent_id);
        insert into parents values ('{parent_id}', 101), ('2', 102);
        insert into children select 7, {target} from parents where id = '{parent_id}';
        insert into children select 8, {target} from parents where id = '2';
        """)
    execute = db.execute
    plans = []

    async def inspect_queries(sql, *args, **kwargs):
        if ("parents p" in sql and "children t" in sql) or (
            sql.startswith("select ")
            and "from children where" in sql
            and "fk_parent_0" in sql
        ):
            plan = await execute("explain query plan " + sql, *args, **kwargs)
            plans.append([row[-1] for row in plan.rows])
        return await execute(sql, *args, **kwargs)

    monkeypatch.setattr(db, "execute", inspect_queries)
    try:
        soup = await _soup(ds, f"/data/parents/{parent_id}")
        assert soup.select_one(".row-m2m-reference .row-m2m-total").text == "1 total"
        assert (
            soup.select_one(".row-m2m-reference .m2m-item")["href"]
            == "/data/children/7"
        )
        assert len(plans) == 2, plans
        linked = await _soup(ds, soup.select_one("a.row-m2m-total")["href"])
        assert linked.select_one(".rows-and-columns tbody tr")["data-row"] == "7"
        assert len(plans) > 2, plans
        for plan in plans:
            assert any(
                "SEARCH" in detail and "children_parent_id" in detail for detail in plan
            ), plan
    finally:
        ds.remove_database("data")


async def test_row_references_compare_using_parent_affinity():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_row_reference_affinity", name="data")
    await db.execute_write_script("""
        create table parents (id integer primary key, code text unique);
        create table children (id integer primary key, parent_code integer references parents(code));
        insert into parents values (1, '01'), (2, '1');
        insert into children values (3, 1);
        """)
    try:
        first = await _soup(ds, "/data/parents/1")
        assert first.select_one(".row-m2m-empty-references").text == (
            "No children rows point here"
        )
        second = await _soup(ds, "/data/parents/2")
        assert second.select_one(".row-m2m-reference .row-m2m-total").text == "1 total"
        assert second.select_one(".row-m2m-reference .m2m-item")["href"] == (
            "/data/children/3"
        )
    finally:
        ds.remove_database("data")


@pytest.mark.parametrize(
    "column_type, first, second, parent_id, child_id",
    (("text", "'01'", "'1'", 2, "4"), ("integer", "10", "1", 1, "3")),
)
async def test_row_reference_uses_sqlite_identifier_case(
    column_type, first, second, parent_id, child_id
):
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_row_reference_identifier_case", name="data")
    await db.execute_write_script(f"""
        create table parents ("Ä" integer primary key, "ä" {column_type} unique);
        create table children (
            id integer primary key, parent_code integer references parents("ä")
        );
        insert into parents values (1, {first}), (2, {second});
        insert into children values (3, 10), (4, 1);
        """)
    try:
        if column_type == "text":
            first_parent = await _soup(ds, "/data/parents/1")
            assert not first_parent.select(".row-m2m-reference")
        page = await _soup(ds, f"/data/parents/{parent_id}")
        section = page.select_one(".row-m2m-reference")
        assert section.select_one("a.m2m-item")["href"] == f"/data/children/{child_id}"
        total = section.select_one("a.row-m2m-total")
        assert total.text == "1 total"
        linked = await _soup(ds, total["href"])
        assert [
            row["data-row"] for row in linked.select(".rows-and-columns tbody tr")
        ] == [child_id]
    finally:
        ds.close()


async def test_nonfinite_foreign_key_keeps_reference_links_without_insert():
    ds = Datasette(memory=True, config={"permissions": {"insert-row": True}})
    db = ds.add_memory_database("test_nonfinite_reference", name="data")
    await db.execute_write_script("""
        create table parents (id integer primary key, code real unique);
        create table children (
            id integer primary key, parent_code real references parents(code)
        );
        insert into parents values (1, 1e999), (2, -1e999);
        insert into children values (3, 1e999), (4, -1e999);
        """)
    try:
        for parent_id, child_id in ((1, 3), (2, 4)):
            page = await _soup(ds, f"/data/parents/{parent_id}")
            section = page.select_one(".row-m2m-reference")
            assert (
                section.select_one("a.m2m-item")["href"] == f"/data/children/{child_id}"
            )
            assert not section.select_one("template[data-related-insert-button]")
            total = section.select_one("a.row-m2m-total")
            assert total.text == "1 total"
            linked = await _soup(ds, total["href"])
            assert linked.select_one(".rows-and-columns tbody tr")["data-row"] == str(
                child_id
            )
    finally:
        ds.close()


async def test_row_reference_links_keep_child_row_identities():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_row_reference_identities", name="data")
    await db.execute_write_script("""
        create table parents (id text primary key);
        insert into parents values ('target'), ('other');
        create table nullable_keys (
            rowid integer, _rowid_ integer, code text, slot integer,
            parent_id text references parents(id), label text,
            primary key (code, slot)
        );
        insert into nullable_keys values
            (1, 1, null, 2, 'target', 'nullable-one'),
            (1, 1, null, 2, 'target', 'nullable-two'),
            (1, 1, null, 2, 'other', 'unrelated');
        create table typed_keys (
            code collate nocase, slot integer,
            parent_id text references parents(id), label text,
            primary key (code collate binary, slot)
        ) without rowid;
        insert into typed_keys values
            (1, 2, 'target', 'integer'),
            (1, 3, 'other', 'different-slot'),
            ('1', 2, 'other', 'different-type'),
            (x'01', 2, 'target', 'blob'),
            ('a', 2, 'target', 'lowercase'),
            ('A', 2, 'other', 'uppercase');
        create table shadowed_keys (
            rowid integer, _rowid_ integer, oid integer, code text primary key,
            parent_id text references parents(id), label text
        );
        insert into shadowed_keys values
            (1, 1, 1, null, 'target', 'shadowed'),
            (1, 1, 1, null, 'other', 'unrelated');
        """)
    try:
        parent = await _soup(ds, "/data/parents/target")
        for table, labels in (
            ("nullable_keys", {"nullable-one", "nullable-two"}),
            ("typed_keys", {"integer", "blob", "lowercase"}),
            ("shadowed_keys", {"shadowed"}),
        ):
            section = parent.select_one(f'[data-referenced-by="{table}"]')
            total = section.select_one("a.row-m2m-total")
            assert total.text == f"{len(labels)} total"
            path, args = total["href"].split("?", 1)
            response = await ds.client.get(f"{path}.json?{args}")
            assert response.status_code == 200
            rows = response.json()["rows"]
            assert len(rows) == len(labels)
            assert {row["label"] for row in rows} == labels
    finally:
        ds.remove_database("data")


@pytest.mark.parametrize("private", (False, True))
async def test_row_reference_total_links_to_matching_child_rows(private):
    reader = {"id": "reader"}
    ds = Datasette(
        memory=True,
        config={
            "permissions": {"execute-sql": False},
            "databases": {
                "data": {
                    "tables": {
                        "parent &.+ ": {
                            "permissions": {"view-table": reader if private else True}
                        }
                    }
                }
            },
        },
    )
    db = ds.add_memory_database("test_row_reference_link", name="data")
    await db.execute_write_script("""
        create table "parent &.+ " (id text primary key, code text collate nocase unique);
        create table "child +.?" (
            id integer primary key,
            "parent + code" text references "parent &.+ "(code)
        );
        insert into "parent &.+ " values ('p&+# /?', 'apples'), ('pear', 'pear');
        insert into "child +.?" values (7, 'APPLES'), (8, 'pear'), (9, null);
    """)
    try:
        parent_url = ds.urls.row("data", "parent &.+ ", encode_key_value("p&+# /?"))
        parent_response = await ds.client.get(parent_url, actor=reader)
        assert parent_response.status_code == 200
        parent = Soup(parent_response.text, "html.parser")
        total = parent.select_one("a.row-m2m-total")
        assert total.text == "1 total"
        children_response = await ds.client.get(total["href"], actor=reader)
        assert children_response.status_code == 200
        if private:
            assert children_response.headers["cache-control"] == "private, no-store"
            denied = await ds.client.get(total["href"])
            assert denied.status_code == 400
        children = Soup(children_response.text, "html.parser")
        assert [
            row["data-row"] for row in children.select(".rows-and-columns tbody tr")
        ] == ["7"]
        plain = ds.urls.modify(
            ds.urls.table("data", "child +.?"), add={"parent + code": "apples"}
        )
        unlinked = await _soup(ds, plain)
        assert not unlinked.select(".rows-and-columns tbody tr")
    finally:
        ds.remove_database("data")


@pytest.mark.skipif(
    not supports_generated_columns(), reason="SQLite generated columns require 3.31"
)
async def test_generated_foreign_key_does_not_offer_prepopulated_insert():
    ds = Datasette(
        memory=True,
        config={
            "permissions": {"insert-row": True},
            "settings": {"template_debug": True},
        },
    )
    db = ds.add_memory_database("test_row_reference_generated", name="data")
    await db.execute_write_script("""
        create table parents (id integer primary key);
        create table children (
            id integer primary key,
            source integer default 2,
            parent_id integer generated always as (source) stored references parents(id)
        );
        insert into parents values (1), (2);
        insert into children (id, source) values (7, 1);
    """)
    try:
        page = await _soup(ds, "/data/parents/1")
        section = page.select_one('[data-referenced-by-column="parent_id"]')
        assert not section.select_one("template[data-related-insert-button]")
        total = section.select_one("a.row-m2m-total")
        assert total.text == "1 total"
        linked = await _soup(ds, total["href"])
        assert linked.select_one(".rows-and-columns tbody tr")["data-row"] == "7"
        empty = await _soup(ds, "/data/parents/2")
        assert not empty.select_one("template[data-related-insert-button]")
        assert empty.select_one(".row-m2m-empty-references")
    finally:
        ds.remove_database("data")


async def test_binary_values_do_not_break_the_pages():
    # JSON cannot hold binary values. A binary label falls back to the row's
    # primary key, and a table whose rows have a binary primary key gets no
    # pills, without affecting the other tables
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_incoming_binary", name="data")
    await db.execute_write_script("""
        create table authors (id integer primary key, name text);
        create table photos (
            id integer primary key, name blob,
            author_id integer references authors(id)
        );
        create index photos_author_id on photos(author_id);
        create table files (
            key blob primary key, note text,
            author_id integer references authors(id)
        );
        create index files_author_id on files(author_id);
        create table books (
            id integer primary key, title text,
            author_id integer references authors(id)
        );
        create index books_author_id on books(author_id);
        insert into authors values (1, 'Ann');
        insert into photos values (7, x'0102', 1);
        insert into files values (x'0a0b', 'a note', 1);
        insert into books values (3, 'Three', 1);
        """)
    await ds.invoke_startup()
    try:
        for path in ("/data/authors", "/data/authors/1"):
            soup = await _soup(ds, path)
            links = {
                (a.text, a["href"])
                for a in soup.select(".relationship-col a.m2m-item")
                + soup.select(".row-m2m-reference a.m2m-item")
            }
            assert ("7", "/data/photos/7") in links, path
            assert ("Three", "/data/books/3") in links, path
            assert not any(href.startswith("/data/files/") for _, href in links)
        # The files column and section are still there, linking to its rows
        soup = await _soup(ds, "/data/authors")
        assert soup.select_one('th[data-incoming="files.author_id"]')
        soup = await _soup(ds, "/data/authors/1")
        section = soup.select_one('.row-m2m-reference[data-referenced-by="files"]')
        assert section.select_one("a.row-m2m-total")["href"] == (
            "/data/files?_fk=%5B%22authors%22%2C%22id%22%2C%22author_id%22%2C%22i%3A1%22%5D"
        )
    finally:
        ds.remove_database("data")


async def test_table_with_a_binary_primary_key():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_incoming_binary_pk", name="data")
    await db.execute_write_script("""
        create table things (key blob primary key, name text);
        create table parts (
            id integer primary key, name text,
            thing_key blob references things(key)
        );
        create index parts_thing_key on parts(thing_key);
        insert into things values (x'0a', 'Thing');
        insert into parts values (1, 'Part', x'0a');
        """)
    await ds.invoke_startup()
    try:
        soup = await _soup(ds, "/data/things")
        assert soup.select_one('th[data-incoming="parts.thing_key"]')
        assert not soup.select(".relationship-col a.m2m-item")
    finally:
        ds.remove_database("data")
