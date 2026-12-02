import sqlite3

import pytest

from datasette.app import Datasette
from datasette.database import Database


@pytest.mark.parametrize(
    "create_sql,table_name,config,expected_label_column",
    [
        # Explicit label_column
        (
            "create table t1 (id integer primary key, name text, title text);",
            "t1",
            {"t1": {"label_column": "title"}},
            "title",
        ),
        # Single unique text column
        (
            "create table t2 (id integer primary key, name2 text unique, other text);",
            "t2",
            {},
            "name2",
        ),
        # A name or title column wins over a unique text column, so a
        # users table is not labelled by its email addresses
        (
            "create table t3 (id integer primary key, title2 text unique, name text);",
            "t3",
            {},
            "name",
        ),
        (
            "create table users (id integer primary key, email text unique, name text);",
            "users",
            {},
            "name",
        ),
        # Two unique text columns means it cannot decide on one
        (
            "create table t3x (id integer primary key, name2 text unique, title2 text unique);",
            "t3x",
            {},
            None,
        ),
        # Name or title column
        (
            "create table t4 (id integer primary key, name text);",
            "t4",
            {},
            "name",
        ),
        (
            "create table t5 (id integer primary key, title text);",
            "t5",
            {},
            "title",
        ),
        # But not if there are multiple non-unique text that are not called title
        (
            "create table t5x (id integer primary key, other1 text, other2 text);",
            "t5x",
            {},
            None,
        ),
        (
            "create table t6 (id integer primary key, Name text);",
            "t6",
            {},
            "Name",
        ),
        (
            "create table t7 (id integer primary key, Title text);",
            "t7",
            {},
            "Title",
        ),
        # Two columns, one of which is id
        (
            "create table t8 (id integer primary key, content text);",
            "t8",
            {},
            "content",
        ),
        (
            "create table t9 (pk integer primary key, content text);",
            "t9",
            {},
            "content",
        ),
        # Two columns, one of which is the primary key, whatever it is called
        (
            "create table t10 (code integer primary key, content text);",
            "t10",
            {},
            "content",
        ),
        (
            "create table t11 (ID integer primary key, content text);",
            "t11",
            {},
            "content",
        ),
        # A rowid table with an id column
        (
            "create table t12 (id text, content text);",
            "t12",
            {},
            "content",
        ),
        # A text primary key is unique, but is not used as the label
        # when there is a better one
        (
            "create table t13 (slug text primary key, name text);",
            "t13",
            {},
            "name",
        ),
        (
            "create table t14 (slug text primary key, isbn text unique, n integer);",
            "t14",
            {},
            "isbn",
        ),
        # ... and is used when there is not
        (
            "create table t15 (slug text primary key, body text, n integer);",
            "t15",
            {},
            "slug",
        ),
        (
            "create table t16 (tag text primary key);",
            "t16",
            {},
            "tag",
        ),
        (
            "create table t17 (id integer primary key, n integer, m integer);",
            "t17",
            {},
            None,
        ),
        # Configured label_column with a different case
        (
            "create table t18 (id integer primary key, Headline text, name text);",
            "t18",
            {"t18": {"label_column": "headline"}},
            "Headline",
        ),
        # Configured label_column that is not a column is ignored
        (
            "create table t19 (id integer primary key, name text);",
            "t19",
            {"t19": {"label_column": "nope"}},
            "name",
        ),
    ],
)
async def test_label_column_for_table(
    create_sql, table_name, config, expected_label_column
):
    """Test cases for label_column_for_table method"""
    ds = Datasette()
    db = ds.add_database(Database(ds, memory_name="test_label_column_for_table"))
    await db.execute_write_script(create_sql)
    if config:
        ds.config = {"databases": {"test_label_column_for_table": {"tables": config}}}
    actual_label_column = await db.label_column_for_table(table_name)
    if expected_label_column is None:
        assert actual_label_column is None
    else:
        assert actual_label_column == expected_label_column


@pytest.mark.asyncio
async def test_label_column_for_table_created_after_read_connection_opened(tmp_path):
    # The unique index on slug must be detected even though the read
    # connection cached the schema before the table existed
    # https://github.com/simonw/datasette/issues/2356
    path = str(tmp_path / "data.db")
    conn = sqlite3.connect(path)
    conn.execute("create table docs (id integer primary key)")
    conn.close()
    ds = Datasette([path], settings={"num_sql_threads": 1})
    db = ds.get_database("data")
    try:
        await db.execute("select count(*) from docs")
        await db.execute_write(
            "create table things (id integer primary key, slug text unique, other text)"
        )
        assert await db.label_column_for_table("things") == "slug"
        await db.execute_write(
            "create table links (id integer primary key, thing_id integer references things(id))"
        )
        assert await db.foreign_keys_for_table("links") == [
            {"column": "thing_id", "other_table": "things", "other_column": "id"}
        ]
    finally:
        ds.close()


@pytest.mark.asyncio
async def test_missing_configured_label_column_is_ignored(caplog):
    # A label_column that is not a column must not break the pages of the
    # table, or of the tables that link to it
    ds = Datasette(
        config={
            "databases": {
                "data": {
                    "tables": {
                        "authors": {"label_column": "nope"},
                        "books": {"label_column": "nope"},
                    }
                }
            }
        }
    )
    db = ds.add_memory_database("data")
    await db.execute_write_script("""
        create table authors (id integer primary key, name text);
        insert into authors values (1, 'Ada');
        create table books (
            id integer primary key,
            title text,
            author_id integer references authors(id)
        );
        insert into books values (1, 'Notes', 1);
    """)
    with caplog.at_level("WARNING", logger="datasette.database"):
        for path in (
            "/data/books",
            "/data/books.json?_labels=on",
            "/data/books.csv?_labels=on",
            "/data/books?_facet=author_id",
            "/data/books/1",
            "/data/authors/1",
            "/data/authors/-/autocomplete?q=A",
        ):
            response = await ds.client.get(path)
            assert response.status_code == 200, path
    response = await ds.client.get("/data/books.json?_labels=on")
    assert response.json()["rows"][0]["author_id"] == {"value": 1, "label": "Ada"}
    # Warned about once for each table, not for every page
    warnings = [
        r.getMessage() for r in caplog.records if r.name == "datasette.database"
    ]
    assert warnings == [
        "label_column 'nope' for table 'authors' in database 'data' is not a "
        "column of that table, so it is being ignored",
        "label_column 'nope' for table 'books' in database 'data' is not a "
        "column of that table, so it is being ignored",
    ]
