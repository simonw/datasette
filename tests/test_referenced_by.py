"""
Tests for incoming many-to-one foreign key references on the table
page, #3138: the "Referenced by" counts column, promoted reference pill
columns, the ``related`` table configuration key and the
``referenced_by`` extra.
"""

import pytest
import pytest_asyncio
from bs4 import BeautifulSoup as Soup

from datasette.app import Datasette
from datasette.utils.sqlite import supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(),
    reason="Incoming references need SQLite's JSON functions",
)

SCHEMA = """
create table users (id integer primary key, name text);
create table pets (
    id integer primary key,
    name text,
    user_id integer references users(id)
);
create index pets_user_id on pets(user_id);
-- user_id is not indexed: only shown if listed in configuration
create table reviews (
    id integer primary key,
    user_id integer references users(id),
    body text
);
-- Two references to users from one table, both indexed. The third
-- foreign key means messages is not a many-to-many junction candidate
create table channels (id integer primary key, name text);
create table messages (
    id integer primary key,
    sender_id integer references users(id),
    recipient_id integer references users(id),
    body text,
    channel_id integer references channels(id)
);
create index messages_sender on messages(sender_id);
create index messages_recipient on messages(recipient_id);
-- Self-reference
create table categories (
    id integer primary key,
    name text,
    parent_id integer references categories(id)
);
create index categories_parent on categories(parent_id);
-- Many-to-many junction: never shown as an incoming reference
create table tags (id integer primary key, name text);
create table user_tags (
    user_id integer references users(id),
    tag_id integer references tags(id),
    primary key (user_id, tag_id)
);
-- A plain referencing table, hidden by permissions in one test
create table secrets (
    id integer primary key,
    user_id integer references users(id)
);
create index secrets_user on secrets(user_id);
-- Foreign key to a non-primary-key column
create table accounts (
    id integer primary key,
    slug text unique,
    name text
);
create table account_logs (
    id integer primary key,
    account_slug text references accounts(slug)
);
create index account_logs_slug on account_logs(account_slug);
-- Compound primary key table with an incoming reference
create table pairs (a integer, b integer, primary key (a, b));
create unique index pairs_a on pairs(a);
create table pair_notes (
    id integer primary key,
    pair_a integer references pairs(a)
);
create index pair_notes_a on pair_notes(pair_a);
create view users_view as select * from users;

insert into users values (1, 'Sally'), (2, 'Tom'), (3, 'Uma');
insert into pets values
    (1, 'Rex', 1), (2, 'Fido', 1), (3, 'Spot', 1), (4, 'Rover', 1),
    (5, 'Buddy', 1), (6, 'Mittens', 2), (7, 'Stray', null);
insert into reviews values (1, 1, 'Great'), (2, 1, 'Fine'), (3, 2, 'OK');
insert into channels values (1, 'general');
insert into messages values
    (1, 1, 2, 'hi', 1), (2, 1, 2, 'again', 1), (3, 1, 2, 'yo', null),
    (4, 2, 1, 'back', null);
insert into categories values
    (1, 'Root', null), (2, 'Child A', 1), (3, 'Child B', 1), (4, 'Child C', 1);
insert into tags values (1, 'cute'), (2, 'fluffy');
insert into user_tags values (1, 1), (1, 2), (2, 1);
insert into secrets values (1, 2);
insert into accounts values (1, 'acme', 'Acme'), (2, 'globex', 'Globex');
insert into account_logs values (1, 'acme'), (2, 'acme'), (3, 'globex');
insert into pairs values (1, 10), (2, 20);
insert into pair_notes values (1, 1), (2, 1);
"""


async def make_ds(config=None, schema=SCHEMA):
    ds = Datasette(memory=True, config=config)
    db = ds.add_memory_database("referenced_by", name="data")
    await db.execute_write_script(schema)
    await ds.invoke_startup()
    return ds


@pytest_asyncio.fixture
async def rb_ds():
    return await make_ds()


class _Request:
    actor = None

    def __init__(self):
        self.args = {}


async def _reference_keys(ds, table):
    from datasette.referenced_by import incoming_references_for_table

    references = await incoming_references_for_table(ds, _Request(), "data", table)
    return [(r.key, r.promoted, r.label) for r in references]


# ---------------------------------------------------------------------------
# Detection and eligibility
# ---------------------------------------------------------------------------


async def test_references_detection(rb_ds):
    # Sorted by referencing table then column: the unindexed reviews.user_id
    # is missing, and the user_tags junction is shown as many-to-many, not
    # as an incoming reference
    assert await _reference_keys(rb_ds, "users") == [
        ("messages.recipient_id", False, "messages"),
        ("messages.sender_id", False, "messages"),
        ("pets.user_id", False, "pets"),
        ("secrets.user_id", False, "secrets"),
    ]


async def test_references_self_reference(rb_ds):
    assert await _reference_keys(rb_ds, "categories") == [
        ("categories.parent_id", False, "categories")
    ]


async def test_references_to_non_primary_key_column(rb_ds):
    references = await _reference_keys(rb_ds, "accounts")
    assert references == [("account_logs.account_slug", False, "account_logs")]


async def test_references_compound_primary_key_table(rb_ds):
    assert await _reference_keys(rb_ds, "pairs") == []


async def test_references_view(rb_ds):
    assert await _reference_keys(rb_ds, "users_view") == []


async def test_references_permissions():
    ds = await make_ds(
        config={
            "databases": {"data": {"tables": {"secrets": {"allow": False}}}}
        }
    )
    keys = [key for key, _, _ in await _reference_keys(ds, "users")]
    assert "secrets.user_id" not in keys
    assert "pets.user_id" in keys


async def test_references_config_promotes_and_shows_unindexed():
    ds = await make_ds(
        config={
            "databases": {
                "data": {
                    "tables": {
                        "users": {
                            "related": [
                                "pets.user_id",
                                {"name": "reviews.user_id", "label": "reviews written"},
                            ]
                        }
                    }
                }
            }
        }
    )
    assert await _reference_keys(ds, "users") == [
        ("messages.recipient_id", False, "messages"),
        ("messages.sender_id", False, "messages"),
        ("pets.user_id", True, "pets"),
        ("reviews.user_id", True, "reviews written"),
        ("secrets.user_id", False, "secrets"),
    ]


async def test_references_config_false():
    ds = await make_ds(
        config={"databases": {"data": {"tables": {"users": {"related": False}}}}}
    )
    assert await _reference_keys(ds, "users") == []


async def test_references_config_table_only_entry():
    ds = await make_ds(
        config={
            "databases": {
                "data": {"tables": {"users": {"related": ["pets"]}}}
            }
        }
    )
    by_key = {key: promoted for key, promoted, _ in await _reference_keys(ds, "users")}
    assert by_key["pets.user_id"] is True


async def test_references_config_table_only_entry_ambiguous():
    # messages has two references to users, so "messages" alone promotes
    # neither of them - and does not break the others
    ds = await make_ds(
        config={
            "databases": {
                "data": {"tables": {"users": {"related": ["messages"]}}}
            }
        }
    )
    by_key = {key: promoted for key, promoted, _ in await _reference_keys(ds, "users")}
    assert by_key["messages.sender_id"] is False
    assert by_key["messages.recipient_id"] is False


async def test_references_config_unknown_entry_ignored():
    ds = await make_ds(
        config={
            "databases": {
                "data": {
                    "tables": {"users": {"related": ["nope.user_id", "pets.user_id"]}}
                }
            }
        }
    )
    by_key = {key: promoted for key, promoted, _ in await _reference_keys(ds, "users")}
    assert by_key["pets.user_id"] is True


# ---------------------------------------------------------------------------
# JSON extras
# ---------------------------------------------------------------------------


async def _rows(ds, path):
    response = await ds.client.get(path)
    assert response.status_code == 200, response.text
    return response.json()["rows"]


async def test_referenced_by_metadata_extra(rb_ds):
    response = await rb_ds.client.get("/data/users.json?_extra=referenced_by")
    assert response.status_code == 200, response.text
    metadata = response.json()["referenced_by"]
    by_name = {item["name"]: item for item in metadata}
    assert set(by_name) == {
        "messages.recipient_id",
        "messages.sender_id",
        "pets.user_id",
        "secrets.user_id",
    }
    pets = by_name["pets.user_id"]
    assert pets["table"] == "pets"
    assert pets["column"] == "user_id"
    assert pets["label"] == "pets"
    assert pets["promoted"] is False
    assert pets["url_template"] == "/data/pets?user_id={value}"
    assert by_name["messages.sender_id"]["url_template"] == (
        "/data/messages?sender_id={value}"
    )


async def test_referenced_by_not_merged_into_json_rows(rb_ds):
    rows = await _rows(rb_ds, "/data/users.json")
    assert all("referenced_by" not in row for row in rows)


async def test_referenced_by_nom2m(rb_ds):
    response = await rb_ds.client.get(
        "/data/users.json?_extra=referenced_by&_nom2m=1"
    )
    assert response.json()["referenced_by"] == []


async def test_referenced_by_count_cap():
    ds = await make_ds(
        schema="""
        create table users (id integer primary key, name text);
        create table bulk (
            id integer primary key,
            user_id integer references users(id)
        );
        create index bulk_user on bulk(user_id);
        insert into users values (1, 'Sally');
        insert into bulk (user_id)
        with recursive cnt(x) as (
            select 1 union all select x + 1 from cnt where x < 10001
        )
        select 1 from cnt;
        """
    )
    from datasette.referenced_by import referenced_by_data_for_rows

    db = ds.get_database("data")
    rows = [dict(row) for row in (await db.execute("select * from users")).rows]
    data = await referenced_by_data_for_rows(
        ds, _Request(), db, "users", rows, ["id"], 5
    )
    entry = data["1"]["bulk.user_id"]
    assert entry["total"] == 10000
    assert entry["truncated"] is True
    response = await ds.client.get("/data/users")
    assert "10,000+ bulk rows" in response.text


async def test_referenced_by_timeout(rb_ds, monkeypatch):
    import datasette.referenced_by
    from datasette.database import QueryInterrupted

    async def fake_fetch(*args, **kwargs):
        raise QueryInterrupted(None, "select 1", {})

    monkeypatch.setattr(
        datasette.referenced_by, "fetch_reference_data", fake_fetch
    )
    # The table page still renders, showing "timed out"
    response = await rb_ds.client.get("/data/users")
    assert response.status_code == 200
    assert "timed out" in response.text


async def test_no_fetch_queries_without_references(rb_ds, monkeypatch):
    import datasette.referenced_by

    def fake_fetch(*args, **kwargs):
        raise AssertionError("fetch_reference_data should not be called")

    monkeypatch.setattr(
        datasette.referenced_by, "fetch_reference_data", fake_fetch
    )
    # tags is only referenced by the user_tags junction, which is displayed
    # as many-to-many, so it has no incoming references to fetch
    response = await rb_ds.client.get("/data/tags")
    assert response.status_code == 200
    response = await rb_ds.client.get("/data/tags.json?_extra=referenced_by")
    assert response.json()["referenced_by"] == []


# ---------------------------------------------------------------------------
# Table page HTML
# ---------------------------------------------------------------------------


def _row_cells(soup, row_index=0):
    rows = soup.select("table.rows-and-columns tbody tr")
    return rows[row_index].select("td")


async def test_table_page_counts_column(rb_ds):
    response = await rb_ds.client.get("/data/users?_sort=id")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    headers = [th.text.strip() for th in soup.select("table.rows-and-columns th")]
    assert "Referenced by" in headers
    # The counts column comes before any many-to-many column
    m2m_index = next(i for i, h in enumerate(headers) if h.startswith("tags"))
    assert headers.index("Referenced by") < m2m_index
    counts_cell = soup.select_one('td[data-referenced-by="referenced_by"]')
    assert counts_cell is not None
    text = counts_cell.get_text(" ", strip=True)
    assert "5 pets rows" in text
    assert "3 messages rows (sender_id)" in text
    assert "1 messages row (recipient_id)" in text
    links = {a.get_text(" ", strip=True): a["href"] for a in counts_cell.select("a")}
    assert links["5 pets rows"] == "/data/pets?user_id=1"
    assert links["3 messages rows (sender_id)"] == "/data/messages?sender_id=1"


async def test_table_page_counts_cell_empty_for_unreferenced_row(rb_ds):
    response = await rb_ds.client.get("/data/users?_sort=id")
    soup = Soup(response.text, "html.parser")
    cells = soup.select('td[data-referenced-by="referenced_by"]')
    assert len(cells) == 3
    assert cells[2].get_text(strip=True) == ""


async def test_table_page_no_counts_column_without_references(rb_ds):
    response = await rb_ds.client.get("/data/tags")
    assert response.status_code == 200
    assert "Referenced by" not in response.text


async def test_table_page_mobile_card_label(rb_ds):
    response = await rb_ds.client.get("/data/users")
    # The mobile card layout labels the cell with a CSS :before rule
    assert 'td[data-referenced-by="referenced_by"]:before' in response.text
    assert 'content: "Referenced by"' in response.text


async def test_table_page_promoted_column():
    ds = await make_ds(
        config={
            "databases": {
                "data": {"tables": {"users": {"related": ["pets.user_id"]}}}
            }
        }
    )
    response = await ds.client.get("/data/users?_sort=id")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    header = soup.select_one('th[data-referenced-by="pets.user_id"]')
    assert header is not None
    assert "pets" in header.get_text()
    assert "via user_id" in header.get_text()
    cell = soup.select_one('td[data-referenced-by="pets.user_id"]')
    pills = cell.select("a.m2m-item")
    assert [pill.get_text(strip=True) for pill in pills] == [
        "Buddy",
        "Rover",
        "Spot",
        "Fido",
        "Rex",
    ]
    assert pills[0]["href"] == "/data/pets/5"
    # With a smaller ?_m2m_size= the cell is truncated and gains the
    # "5 total" link, exactly as a many-to-many cell does
    response = await ds.client.get("/data/users?_sort=id&_m2m_size=2")
    soup = Soup(response.text, "html.parser")
    cell = soup.select_one('td[data-referenced-by="pets.user_id"]')
    assert [
        pill.get_text(strip=True) for pill in cell.select("a.m2m-item")
    ] == ["Buddy", "Rover"]
    total_link = cell.select_one("a.m2m-total")
    assert total_link.get_text(strip=True) == "5 total"
    assert total_link["href"] == "/data/pets?user_id=1"
    # The promoted reference is not repeated in the counts column
    counts_cell = soup.select_one('td[data-referenced-by="referenced_by"]')
    assert "pets" not in counts_cell.get_text()


async def test_table_page_nom2m_hides_columns(rb_ds):
    response = await rb_ds.client.get("/data/users?_nom2m=1")
    assert response.status_code == 200
    assert "Referenced by" not in response.text
    assert 'data-referenced-by=' not in response.text


async def test_table_page_counts_cell_caps_at_eight():
    tables = "\n".join(
        f"""
        create table ref{i} (
            id integer primary key,
            user_id integer references users(id)
        );
        create index ref{i}_user on ref{i}(user_id);
        insert into ref{i} values (1, 1);
        """
        for i in range(10)
    )
    ds = await make_ds(
        schema=f"""
        create table users (id integer primary key, name text);
        insert into users values (1, 'Sally');
        {tables}
        """
    )
    response = await ds.client.get("/data/users")
    soup = Soup(response.text, "html.parser")
    counts_cell = soup.select_one('td[data-referenced-by="referenced_by"]')
    text = counts_cell.get_text(" ", strip=True)
    assert text.count(" row") == 8
    more = counts_cell.find("a", string=lambda s: s and "more" in s)
    assert more is not None
    assert more.get_text(strip=True) == "and 2 more"
    assert more["href"] == "/data/users/1"


async def test_table_page_counts_self_reference(rb_ds):
    response = await rb_ds.client.get("/data/categories?_sort=id")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    cells = soup.select('td[data-referenced-by="referenced_by"]')
    assert "3 categories rows" in cells[0].get_text(" ", strip=True)
    assert cells[1].get_text(strip=True) == ""


async def test_table_page_counts_for_non_pk_reference(rb_ds):
    # account_logs references accounts by its slug, not its primary key
    response = await rb_ds.client.get("/data/accounts?_sort=id")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    cells = soup.select('td[data-referenced-by="referenced_by"]')
    assert "2 account_logs rows" in cells[0].get_text(" ", strip=True)
    assert "1 account_logs row" in cells[1].get_text(" ", strip=True)
