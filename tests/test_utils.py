"""
Tests for various datasette helper functions.
"""

import hashlib
import json
import os
import pathlib
from unittest.mock import patch

import pytest

from datasette import utils
from datasette.app import Datasette
from datasette.rows import Row
from datasette.utils.sqlite import (
    sqlite3,
    sqlite_derived_table_dependencies,
    sqlite_hidden_table_names,
    sqlite_table_type,
    supports_returning,
)


@pytest.mark.parametrize(
    "path,expected",
    [
        ("foo", ["foo"]),
        ("foo,bar", ["foo", "bar"]),
        ("123,433,112", ["123", "433", "112"]),
        ("123~2C433,112", ["123,433", "112"]),
        ("123~2F433~2F112", ["123/433/112"]),
    ],
)
def test_urlsafe_components(path, expected):
    assert utils.urlsafe_components(path) == expected


@pytest.mark.parametrize(
    "query_string,kwargs,expected",
    [
        ("", {}, ""),
        ("a=1&b=", {}, "a=1&b="),
        # add keeps existing values, accepts dicts, pairs and list values
        ("a=1", {"add": {"a": 2}}, "a=1&a=2"),
        ("a=1", {"add": [("b", 2), ("b", 3)]}, "a=1&b=2&b=3"),
        ("a=1", {"add": {"b": [2, 3]}}, "a=1&b=2&b=3"),
        ("a=1", {"add": {"b": None}}, "a=1"),
        # replace drops every existing value, None removes the key
        ("a=1&b=2&a=3", {"replace": {"a": 9}}, "b=2&a=9"),
        ("a=1&b=2", {"replace": {"a": None}}, "b=2"),
        ("a=1&b=2", {"replace": {"a": [5, 6]}}, "b=2&a=5&a=6"),
        # remove takes a key, keys, (key, value) pairs or a dictionary
        ("a=1&b=2", {"remove": "a"}, "b=2"),
        ("a=1&b=2&c=3", {"remove": ["a", "c"]}, "b=2"),
        ("a=1&b=2&c=3", {"remove": {"a", "c"}}, "b=2"),
        ("a=1&a=2&b=2", {"remove": [("a", 2)]}, "a=1&b=2"),
        ("a=1&a=2&b=2", {"remove": {"a": "1"}}, "a=2&b=2"),
        ("a=1&a=2&b=2", {"remove": ["b", ("a", "1")]}, "a=2"),
        ("a=&a=2", {"remove": [("a", "")]}, "a=2"),
        # Order is remove, then replace, then add
        (
            "a=1&b=2&c=3",
            {"add": {"a": 4}, "replace": {"b": 5}, "remove": "a"},
            "c=3&b=5&a=4",
        ),
        ("q=a+b%26c", {"add": {"x": "d e"}}, "q=a+b%26c&x=d+e"),
        # Existing arguments are left exactly as they are unless something
        # is removed or replaced, when the whole query string is re-encoded
        ("q=a%20b&n=3,7", {"add": {"x": 1}}, "q=a%20b&n=3,7&x=1"),
        ("q=a%20b&n=3,7", {}, "q=a%20b&n=3,7"),
        ("q=a%20b&n=3,7&z=1", {"remove": "z"}, "q=a+b&n=3%2C7"),
    ],
)
def test_modify_query_string(query_string, kwargs, expected):
    assert utils.modify_query_string(query_string, **kwargs) == expected


@pytest.mark.parametrize(
    "row,pks,expected_path",
    [
        ({"A": "foo", "B": "bar"}, ["A", "B"], "foo,bar"),
        ({"A": "f,o", "B": "bar"}, ["A", "B"], "f~2Co,bar"),
        ({"A": 123}, ["A"], "123"),
        (
            Row.from_dict(
                {"searchable_id": 1, "tag": "feline"}, labels={"tag": "Feline"}
            ),
            ["searchable_id", "tag"],
            "1,feline",
        ),
        (
            # Rows as represented in JSON, with expanded foreign key labels
            {
                "searchable_id": {"value": 1, "label": "1"},
                "tag": {"value": "feline", "label": "feline"},
            },
            ["searchable_id", "tag"],
            "1,feline",
        ),
    ],
)
def test_path_from_row_pks(row, pks, expected_path):
    actual_path = utils.path_from_row_pks(row, pks, False)
    assert actual_path == expected_path


@pytest.mark.parametrize(
    "row,pks,expected",
    [
        ({"A": "foo", "B": "bar"}, ["A", "B"], False),
        ({"A": None}, ["A"], True),
        ({"A": "foo", "B": None}, ["A", "B"], True),
        # Falsey values that are not null still identify a row
        ({"A": ""}, ["A"], False),
        ({"A": 0}, ["A"], False),
        # Only primary key columns count
        ({"A": 1, "B": None}, ["A"], False),
        # Tables with no primary key use rowid, which is never null
        ({"rowid": 1, "A": None}, [], False),
        # Foreign key columns expanded to a label
        ({"A": {"value": None, "label": None}}, ["A"], True),
        ({"A": {"value": 1, "label": "One"}}, ["A"], False),
    ],
)
def test_row_has_null_primary_key(row, pks, expected):
    assert utils.row_has_null_primary_key(row, pks) is expected


@pytest.mark.parametrize(
    "obj,expected",
    [
        (
            {
                "Description": "Soft drinks",
                "Picture": b"\x15\x1c\x02\xc7\xad\x05\xfe",
                "CategoryID": 1,
            },
            """
        {"CategoryID": 1, "Description": "Soft drinks", "Picture": {"$base64": true, "encoded": "FRwCx60F/g=="}}
    """.strip(),
        ),
        (
            {"message": b"hello"},
            '{"message": {"$base64": true, "encoded": "aGVsbG8="}}',
        ),
    ],
)
def test_custom_json_encoder(obj, expected):
    actual = json.dumps(obj, cls=utils.CustomJSONEncoder, sort_keys=True)
    assert actual == expected


@pytest.mark.parametrize(
    "bad_sql",
    [
        "update blah;",
        "-- sql comment to skip\nupdate blah;",
        "update blah set some_column='# Hello there\n\n* This is a list\n* of items\n--\n[And a link](https://github.com/simonw/datasette-render-markdown).'\nas demo_markdown",
        "PRAGMA case_sensitive_like = true",
        "SELECT * FROM pragma_not_on_allow_list('idx52')",
        "/* This comment is not valid. select 1",
        "/**/\nupdate foo set bar = 1\n/* test */ select 1",
        # EXPLAIN only makes the write statement directly after it safe
        "insert into foo values (1)",
        "delete from foo",
        "replace into foo values (1)",
        "explainupdate foo set bar = 1",
        "explain updated",
        "explain create table foo (id)",
        "explain drop table foo",
        "explain attach database 'x.db' as x",
        "explain vacuum",
        "explain query plan pragma foo",
        "explain update foo set bar = (select * from pragma_not_on_allow_list('x'))",
    ],
)
def test_validate_sql_select_bad(bad_sql):
    with pytest.raises(utils.InvalidSql):
        utils.validate_sql_select(bad_sql)


@pytest.mark.parametrize(
    "good_sql",
    [
        "select count(*) from airports",
        "select foo from bar",
        "--sql comment to skip\nselect foo from bar",
        "select '# Hello there\n\n* This is a list\n* of items\n--\n[And a link](https://github.com/simonw/datasette-render-markdown).'\nas demo_markdown",
        "select 1 + 1",
        "explain select 1 + 1",
        "explain\nselect 1 + 1",
        "explain query plan select 1 + 1",
        "explain  query  plan\nselect 1 + 1",
        "SELECT\nblah FROM foo",
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt LIMIT 10) SELECT x FROM cnt;",
        "explain WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt LIMIT 10) SELECT x FROM cnt;",
        "explain query plan WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt LIMIT 10) SELECT x FROM cnt;",
        "SELECT * FROM pragma_index_info('idx52')",
        "select * from pragma_table_xinfo('table')",
        # Various types of comment
        "-- comment\nselect 1",
        "-- one line\n  -- two line\nselect 1",
        "  /* comment */\nselect 1",
        "  /* comment */select 1",
        "/* comment */\n -- another\n /* one more */ select 1",
        "/* This comment \n has multiple lines */\nselect 1",
        # EXPLAIN of a write statement compiles it without running it
        "explain update counters set value = value - 1 where name = 'counter_b'",
        "EXPLAIN UPDATE foo SET bar = 1",
        "explain query plan update foo set bar = 1",
        "explain insert into foo (bar) values (1)",
        "explain insert or replace into foo values (1)",
        "explain replace into foo values (1)",
        "explain delete from foo",
        "explain\n  query plan\n  delete from foo",
        "-- comment\nexplain delete from foo",
    ],
)
def test_validate_sql_select_good(good_sql):
    utils.validate_sql_select(good_sql)


@pytest.mark.parametrize(
    "open_quote,close_quote",
    [('"', '"'), ("[", "]"), ("'", "'"), ("`", "`"), ("", "")],
)
def test_detect_fts(open_quote, close_quote):
    sql = f"""
    CREATE TABLE "Dumb_Table" (
      "TreeID" INTEGER,
      "qSpecies" TEXT
    );
    CREATE TABLE "Street_Tree_List" (
      "TreeID" INTEGER,
      "qSpecies" TEXT,
      "qAddress" TEXT,
      "SiteOrder" INTEGER,
      "qSiteInfo" TEXT,
      "PlantType" TEXT,
      "qCaretaker" TEXT
    );
    CREATE VIEW Test_View AS SELECT * FROM Dumb_Table;
    CREATE VIRTUAL TABLE {open_quote}Street_Tree_List_fts{close_quote} USING FTS4 ("qAddress", "qCaretaker", "qSpecies", content={open_quote}Street_Tree_List{close_quote});
    CREATE VIRTUAL TABLE r USING rtree(a, b, c);
    """
    conn = utils.sqlite3.connect(":memory:")
    conn.executescript(sql)
    assert None is utils.detect_fts(conn, "Dumb_Table")
    assert None is utils.detect_fts(conn, "Test_View")
    assert None is utils.detect_fts(conn, "r")
    assert None is utils.detect_fts(conn, "Street_Tree")
    assert utils.detect_fts(conn, "Street_Tree_List") == "Street_Tree_List_fts"
    conn.close()


@pytest.mark.parametrize(
    "identifier,expected",
    (
        ("plain", "plain"),
        ("plain\n", '"plain\n"'),
        ("select\n", '"select\n"'),
        ("select", '"select"'),
        ("has space", '"has space"'),
        ("has'quote", '"has\'quote"'),
        ('has"dquote', '"has""dquote"'),
        ("has]bracket", '"has]bracket"'),
        ('has"dquote]', '"has""dquote]"'),
    ),
)
def test_escape_sqlite(identifier, expected):
    assert utils.escape_sqlite(identifier) == expected


def test_escape_sqlite_double_quotes_work_in_query():
    conn = utils.sqlite3.connect(":memory:")
    table = 'table with "double quotes"'
    column = "select"
    escaped_table = utils.escape_sqlite(table)
    escaped_column = utils.escape_sqlite(column)
    conn.execute(f"CREATE TABLE {escaped_table} ({escaped_column} TEXT)")
    create_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()[0]
    assert create_sql == 'CREATE TABLE "table with ""double quotes""" ("select" TEXT)'
    conn.execute(
        f"INSERT INTO {escaped_table} ({escaped_column}) VALUES (?)", ("hello",)
    )
    results = conn.execute(f"SELECT {escaped_column} FROM {escaped_table}").fetchall()
    conn.close()
    assert results == [("hello",)]


def test_escape_sqlite_prevents_injection():
    # https://github.com/simonw/datasette/issues/2677
    conn = utils.sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE users (id INTEGER, password TEXT)")
    conn.execute("INSERT INTO users VALUES (1, 'super_secret_password')")
    malicious = "users] UNION SELECT password FROM users--"
    conn.execute(f'CREATE TABLE "{malicious}" (id INTEGER)')
    sql = f"select count(*) from {utils.escape_sqlite(malicious)}"
    results = conn.execute(sql).fetchall()
    conn.close()
    # The injected UNION must not execute - only the empty malicious table
    # is queried, so we get a single count row and no leaked password
    assert results == [(0,)]


@pytest.mark.parametrize("table", ("regular", "has'single quote"))
def test_detect_fts_different_table_names(table):
    sql = f"""
    CREATE TABLE [{table}] (
      "TreeID" INTEGER,
      "qSpecies" TEXT
    );
    CREATE VIRTUAL TABLE [{table}_fts] USING FTS4 ("qSpecies", content="{table}");
    """
    conn = utils.sqlite3.connect(":memory:")
    conn.executescript(sql)
    assert f"{table}_fts" == utils.detect_fts(conn, table)
    conn.close()


def test_supports_returning():
    conn = utils.sqlite3.connect(":memory:")
    try:
        conn.execute("create table t (id integer primary key)")
        conn.execute("insert into t default values returning id").fetchone()
        expected = True
    except sqlite3.DatabaseError:
        expected = False
    finally:
        conn.close()

    assert supports_returning() is expected


@pytest.mark.parametrize("use_fallback", (False, True))
def test_sqlite_table_type_detects_virtual_and_shadow_tables(monkeypatch, use_fallback):
    if use_fallback:
        monkeypatch.setattr("datasette.utils.sqlite.sqlite_version", lambda: (3, 25, 0))
    conn = utils.sqlite3.connect(":memory:")
    try:
        conn.executescript("""
            create table dogs(id integer primary key, name text);
            create view dog_names as select name from dogs;
            create virtual table search_index using fts5(title, body);
            create virtual table boxes using rtree(id, minx, maxx, miny, maxy);
        """)

        assert sqlite_table_type(conn, "dogs") == "table"
        assert sqlite_table_type(conn, "dog_names") == "view"
        assert sqlite_table_type(conn, "search_index") == "virtual"
        assert sqlite_table_type(conn, "search_index_config") == "shadow"
        assert sqlite_table_type(conn, "boxes") == "virtual"
        assert sqlite_table_type(conn, "boxes_node") == "shadow"
        assert sqlite_table_type(conn, "missing") is None
        assert sqlite_hidden_table_names(conn) == [
            "boxes_node",
            "boxes_parent",
            "boxes_rowid",
            "search_index_config",
            "search_index_content",
            "search_index_data",
            "search_index_docsize",
            "search_index_idx",
        ]
    finally:
        conn.close()


@pytest.mark.parametrize("use_fallback", (False, True))
def test_sqlite_table_type_detects_attached_database_tables(monkeypatch, use_fallback):
    if use_fallback:
        monkeypatch.setattr("datasette.utils.sqlite.sqlite_version", lambda: (3, 25, 0))
    conn = utils.sqlite3.connect(":memory:")
    try:
        conn.executescript("""
            attach database ':memory:' as extra;
            create table extra.cats(id integer primary key, name text);
            create virtual table extra.cat_search using fts5(name);
        """)

        assert sqlite_table_type(conn, "cats", schema="extra") == "table"
        assert sqlite_table_type(conn, "cat_search", schema="extra") == "virtual"
        assert sqlite_table_type(conn, "cat_search_data", schema="extra") == "shadow"
    finally:
        conn.close()


@pytest.mark.parametrize("use_fallback", (False, True))
def test_sqlite_hidden_table_names_reads_schema_once(monkeypatch, use_fallback):
    # https://github.com/simonw/datasette/issues/3148
    if use_fallback:
        monkeypatch.setattr("datasette.utils.sqlite.sqlite_version", lambda: (3, 25, 0))
    conn = utils.sqlite3.connect(":memory:")
    try:
        conn.executescript(
            "".join(f"create table t{i}(id integer primary key);" for i in range(50))
            + "create virtual table search_index using fts5(title);"
        )
        statements = []
        conn.set_trace_callback(statements.append)
        hidden = sqlite_hidden_table_names(conn)
        conn.set_trace_callback(None)

        assert hidden == [
            "search_index_config",
            "search_index_content",
            "search_index_data",
            "search_index_docsize",
            "search_index_idx",
        ]
        # Should not grow with the number of tables
        assert len(statements) <= 2
    finally:
        conn.close()


def test_sqlite_hidden_table_names_hides_multiline_content_fts_table():
    conn = utils.sqlite3.connect(":memory:")
    try:
        conn.executescript("""
            create table searchable(id integer primary key, body text);
            create virtual table searchable_fts
                using fts5(body, content='searchable', content_rowid='id');
        """)

        assert "searchable_fts" in sqlite_hidden_table_names(conn)
    finally:
        conn.close()


def test_sqlite_derived_table_dependencies():
    conn = utils.sqlite3.connect(":memory:")
    try:
        conn.executescript("""
            create table docs(id integer primary key, body text);
            create virtual table external_fts5 using fts5(
                body, content='docs', content_rowid='id'
            );
            create virtual table internal_fts5 using fts5(body);
            create virtual table contentless_fts5 using fts5(body, content='');
            create virtual table external_fts4 using fts4(body, content="docs");
            create virtual table internal_fts4 using fts4(body);
            create virtual table contentless_fts4 using fts4(body, content="");
            create table [docs, archive](body text);
            create virtual table commented_fts5 using fts5(
                body, tokenize='porter unicode61',
                /* Comments and commas in quoted values must not confuse parsing. */
                content='docs, archive'
            );
            create virtual table boxes using rtree(id, minx, maxx, miny, maxy);
        """)

        dependencies = sqlite_derived_table_dependencies(conn)

        assert dependencies["external_fts5"] == "docs"
        assert dependencies["external_fts4"] == "docs"
        assert dependencies["commented_fts5"] == "docs, archive"
        assert "contentless_fts5" not in dependencies
        assert "contentless_fts4" not in dependencies
        assert dependencies["internal_fts5_content"] == "internal_fts5"
        assert dependencies["internal_fts4_content"] == "internal_fts4"
        assert dependencies["external_fts5_data"] == "external_fts5"
        assert dependencies["external_fts4_segments"] == "external_fts4"
        assert dependencies["boxes_node"] == "boxes"
        assert dependencies["boxes_parent"] == "boxes"
        assert dependencies["boxes_rowid"] == "boxes"
    finally:
        conn.close()


@pytest.mark.parametrize(
    "url,expected",
    [
        ("http://www.google.com/", True),
        ("https://example.com/", True),
        ("www.google.com", False),
        ("http://www.google.com/ is a search engine", False),
    ],
)
def test_is_url(url, expected):
    assert utils.is_url(url) == expected


@pytest.mark.parametrize(
    "s,expected",
    [
        ("simple", "simple"),
        ("MixedCase", "MixedCase"),
        ("-no-leading-hyphens", "no-leading-hyphens-65bea6"),
        ("_no-leading-underscores", "no-leading-underscores-b921bc"),
        ("no spaces", "no-spaces-7088d7"),
        ("-", "336d5e"),
        ("no $ characters", "no--characters-59e024"),
    ],
)
def test_to_css_class(s, expected):
    assert utils.to_css_class(s) == expected


def test_temporary_docker_directory_uses_hard_link(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with open("hello", "w") as fp:
        fp.write("world")
    # Default usage of this should use symlink
    with utils.temporary_docker_directory(
        files=["hello"],
        name="t",
        metadata=None,
        extra_options=None,
        branch=None,
        template_dir=None,
        plugins_dir=None,
        static=[],
        install=[],
        spatialite=False,
        version_note=None,
        secret="secret",
    ) as temp_docker:
        hello = os.path.join(temp_docker, "hello")
        with open(hello) as fp:
            assert fp.read() == "world"
        # It should be a hard link
        assert os.stat(hello).st_nlink == 2


@patch("os.link")
def test_temporary_docker_directory_uses_copy_if_hard_link_fails(
    mock_link, tmp_path, monkeypatch
):
    # Copy instead if os.link raises OSError (normally due to different device)
    mock_link.side_effect = OSError
    monkeypatch.chdir(tmp_path)
    with open("hello", "w") as fp:
        fp.write("world")
    # Default usage of this should use symlink
    with utils.temporary_docker_directory(
        files=["hello"],
        name="t",
        metadata=None,
        extra_options=None,
        branch=None,
        template_dir=None,
        plugins_dir=None,
        static=[],
        install=[],
        spatialite=False,
        version_note=None,
        secret=None,
    ) as temp_docker:
        hello = os.path.join(temp_docker, "hello")
        with open(hello) as fp:
            assert fp.read() == "world"
        # It should be a copy, not a hard link
        assert os.stat(hello).st_nlink == 1


def test_temporary_docker_directory_quotes_args(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with open("hello", "w") as fp:
        fp.write("world")
    with utils.temporary_docker_directory(
        files=["hello"],
        name="t",
        metadata=None,
        extra_options="--$HOME",
        branch=None,
        template_dir=None,
        plugins_dir=None,
        static=[],
        install=[],
        spatialite=False,
        version_note="$PWD",
        secret="secret",
    ) as temp_docker:
        df = os.path.join(temp_docker, "Dockerfile")
        with open(df) as fp:
            df_contents = fp.read()
        assert "'$PWD'" in df_contents
        assert "'--$HOME'" in df_contents
        assert "ENV DATASETTE_SECRET 'secret'" in df_contents


def test_compound_keys_after_sql():
    assert utils.compound_keys_after_sql(["a"]) == "((a > :p0))"
    assert """
((a > :p0)
  or
(a = :p0 and b > :p1))
    """.strip() == utils.compound_keys_after_sql(["a", "b"])
    assert """
((a > :p0)
  or
(a = :p0 and b > :p1)
  or
(a = :p0 and b = :p1 and c > :p2))
    """.strip() == utils.compound_keys_after_sql(["a", "b", "c"])


def test_compound_keys_at_or_before_sql():
    assert utils.compound_keys_at_or_before_sql(["a"]) == "((a <= :p0))"
    assert """
((a < :p0)
  or
(a = :p0 and b <= :p1))
    """.strip() == utils.compound_keys_at_or_before_sql(["a", "b"])
    assert """
((a < :p3)
  or
(a = :p3 and b < :p4)
  or
(a = :p3 and b = :p4 and c <= :p5))
    """.strip() == utils.compound_keys_at_or_before_sql(["a", "b", "c"], 3)


def test_table_columns():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
    create table places (id integer primary key, name text, bob integer)
    """)
    assert utils.table_columns(conn, "places") == ["id", "name", "bob"]
    conn.close()


def test_introspection_sees_table_created_by_another_connection(tmp_path):
    # A connection that has already loaded the schema must still see tables
    # that are created afterwards by a different connection
    # https://github.com/simonw/datasette/issues/2356
    path = str(tmp_path / "data.db")
    writer = sqlite3.connect(path)
    writer.execute("create table docs (id integer primary key, title text)")
    writer.commit()
    reader = sqlite3.connect(path)
    # Cause the reader to load and cache the schema
    assert reader.execute("select count(*) from docs").fetchone()[0] == 0
    writer.execute(
        "create table notes (type text, key text, "
        "doc_id integer references docs(id), primary key (type, key))"
    )
    writer.commit()
    try:
        assert utils.get_outbound_foreign_keys(reader, "notes") == [
            {"column": "doc_id", "other_table": "docs", "other_column": "id"}
        ]
    finally:
        reader.close()
    # Fresh stale reader for each check, since any check refreshes the schema
    for fn, expected in (
        (utils.detect_primary_keys, ["type", "key"]),
        (utils.table_columns, ["type", "key", "doc_id"]),
    ):
        writer.execute("drop table notes")
        writer.commit()
        reader = sqlite3.connect(path)
        assert reader.execute("select count(*) from docs").fetchone()[0] == 0
        writer.execute(
            "create table notes (type text, key text, "
            "doc_id integer references docs(id), primary key (type, key))"
        )
        writer.commit()
        try:
            assert fn(reader, "notes") == expected
        finally:
            reader.close()
    writer.close()


@pytest.mark.parametrize(
    "query,expected",
    [
        ("dog", '"dog"'),
        ("cat,", '"cat,"'),
        ("cat dog", '"cat" "dog"'),
        # If a phrase is already double quoted, leave it so
        ('"cat dog"', '"cat dog"'),
        ('"cat dog" fish', '"cat dog" "fish"'),
        # Sensibly handle unbalanced double quotes
        ('cat"', '"cat"'),
        ('"cat dog" "fish', '"cat dog" "fish"'),
        # Queries with no usable terms return an empty quoted phrase,
        # which is valid FTS5 syntax that matches nothing
        ("", '""'),
        ('"', '""'),
        ('""', '""'),
        ('"" ""', '""'),
        ("   ", '""'),
    ],
)
def test_escape_fts(query, expected):
    assert utils.escape_fts(query) == expected


def test_escape_fts_output_is_valid_fts5_syntax():
    # Every escaped query must be accepted by FTS5 without a syntax error
    conn = sqlite3.connect(":memory:")
    conn.execute("create virtual table t using fts5(x)")
    conn.execute("insert into t (x) values ('hello world')")
    for query in ("dog", '"', '""', "   ", 'cat"', '"unbalanced', "hello world"):
        conn.execute(
            "select * from t where t match ?", (utils.escape_fts(query),)
        ).fetchall()
    conn.close()


@pytest.mark.parametrize(
    "input,expected",
    [
        ("dog", "dog"),
        ('dateutil_parse("1/2/2020")', r"dateutil_parse(\0000221/2/2020\000022)"),
        ("this\r\nand\r\nthat", r"this\00000Aand\00000Athat"),
    ],
)
def test_escape_css_string(input, expected):
    assert utils.escape_css_string(input) == expected


def test_check_connection_spatialite_raises():
    path = str(pathlib.Path(__file__).parent / "spatialite.db")
    conn = sqlite3.connect(path)
    with pytest.raises(utils.SpatialiteConnectionProblem):
        utils.check_connection(conn)
    conn.close()


def test_check_connection_passes():
    conn = sqlite3.connect(":memory:")
    utils.check_connection(conn)
    conn.close()


def test_call_with_supported_arguments():
    def foo(a, b):
        return f"{a}+{b}"

    assert utils.call_with_supported_arguments(foo, a=1, b=2) == "1+2"
    assert utils.call_with_supported_arguments(foo, a=1, b=2, c=3) == "1+2"

    with pytest.raises(TypeError):
        utils.call_with_supported_arguments(foo, a=1)


@pytest.mark.parametrize(
    "data,should_raise",
    [
        ([["foo", "bar"], ["foo", "baz"]], False),
        ([("foo", "bar"), ("foo", "baz")], False),
        ((["foo", "bar"], ["foo", "baz"]), False),
        ([["foo", "bar"], ["foo", "baz", "bax"]], True),
        ({"foo": ["bar", "baz"]}, False),
        ({"foo": ("bar", "baz")}, False),
        ({"foo": "bar"}, True),
    ],
)
def test_multi_params(data, should_raise):
    if should_raise:
        with pytest.raises(AssertionError):
            utils.MultiParams(data)
        return
    p1 = utils.MultiParams(data)
    assert p1["foo"] == "bar"
    assert list(p1.getlist("foo")) == ["bar", "baz"]


@pytest.mark.parametrize(
    "actor,allow,expected",
    [
        # Default is to allow:
        (None, None, True),
        # {} means deny-all:
        (None, {}, False),
        ({"id": "root"}, {}, False),
        # true means allow-all
        ({"id": "root"}, True, True),
        (None, True, True),
        # false means deny-all
        ({"id": "root"}, False, False),
        (None, False, False),
        # Special case for "unauthenticated": true
        (None, {"unauthenticated": True}, True),
        (None, {"unauthenticated": False}, False),
        # Match on just one property:
        (None, {"id": "root"}, False),
        ({"id": "root"}, None, True),
        ({"id": "simon", "staff": True}, {"staff": True}, True),
        ({"id": "simon", "staff": False}, {"staff": True}, False),
        # Special "*" value for any key:
        ({"id": "root"}, {"id": "*"}, True),
        ({}, {"id": "*"}, False),
        ({"name": "root"}, {"id": "*"}, False),
        # Supports single strings or list of values:
        ({"id": "root"}, {"id": "bob"}, False),
        ({"id": "root"}, {"id": ["bob"]}, False),
        ({"id": "root"}, {"id": "root"}, True),
        ({"id": "root"}, {"id": ["root"]}, True),
        # Any matching role will work:
        ({"id": "garry", "roles": ["staff", "dev"]}, {"roles": ["staff"]}, True),
        ({"id": "garry", "roles": ["staff", "dev"]}, {"roles": ["dev"]}, True),
        ({"id": "garry", "roles": ["staff", "dev"]}, {"roles": ["otter"]}, False),
        ({"id": "garry", "roles": ["staff", "dev"]}, {"roles": ["dev", "otter"]}, True),
        ({"id": "garry", "roles": []}, {"roles": ["staff"]}, False),
        ({"id": "garry"}, {"roles": ["staff"]}, False),
        # Any single matching key works:
        ({"id": "root"}, {"bot_id": "my-bot", "id": ["root"]}, True),
    ],
)
def test_actor_matches_allow(actor, allow, expected):
    assert utils.actor_matches_allow(actor, allow) == expected


@pytest.mark.parametrize(
    "config,expected",
    [
        ({"foo": "bar"}, {"foo": "bar"}),
        ({"$env": "FOO"}, "x"),
        ({"k": {"$env": "FOO"}}, {"k": "x"}),
        ([{"k": {"$env": "FOO"}}, {"z": {"$env": "FOO"}}], [{"k": "x"}, {"z": "x"}]),
        ({"k": [{"in_a_list": {"$env": "FOO"}}]}, {"k": [{"in_a_list": "x"}]}),
    ],
)
def test_resolve_env_secrets(config, expected):
    assert utils.resolve_env_secrets(config, {"FOO": "x"}) == expected


@pytest.mark.parametrize(
    "actor,expected",
    [
        ({"id": "blah"}, "blah"),
        ({"id": "blah", "login": "l"}, "l"),
        ({"id": "blah", "login": "l", "username": "u"}, "u"),
        ({"login": "l", "name": "n"}, "n"),
        (
            {"id": "blah", "login": "l", "username": "u", "name": "n", "display": "d"},
            "d",
        ),
        ({"weird": "shape"}, "{'weird': 'shape'}"),
    ],
)
def test_display_actor(actor, expected):
    assert utils.display_actor(actor) == expected


@pytest.mark.parametrize(
    "dbs,expected_path",
    [
        (["one_table"], "/one/one"),
        (["two_tables"], "/two"),
        (["one_table", "two_tables"], "/"),
    ],
)
async def test_initial_path_for_datasette(tmp_path_factory, dbs, expected_path):
    db_dir = tmp_path_factory.mktemp("dbs")
    one_table = str(db_dir / "one.db")
    conn1 = sqlite3.connect(one_table)
    conn1.execute("create table one (id integer primary key)")
    conn1.close()
    two_tables = str(db_dir / "two.db")
    conn2 = sqlite3.connect(two_tables)
    conn2.execute("create table two (id integer primary key)")
    conn2.execute("create table three (id integer primary key)")
    conn2.close()
    datasette = Datasette(
        [{"one_table": one_table, "two_tables": two_tables}[db] for db in dbs]
    )
    path = await utils.initial_path_for_datasette(datasette)
    assert path == expected_path


@pytest.mark.parametrize(
    "content,expected",
    (
        ("title: Hello", {"title": "Hello"}),
        ('{"title": "Hello"}', {"title": "Hello"}),
        ("{{ this }} is {{ bad }}", None),
    ),
)
def test_parse_metadata(content, expected):
    if expected is None:
        with pytest.raises(utils.BadMetadataError):
            utils.parse_metadata(content)
    else:
        assert utils.parse_metadata(content) == expected


@pytest.mark.parametrize(
    "sql,expected",
    (
        ("select 1", []),
        ("select 1 + :one", ["one"]),
        ("select 1 + :one + :two", ["one", "two"]),
        ("select 'bob' || '0:00' || :cat", ["cat"]),
        ("select this is invalid :one, :two, :three", ["one", "two", "three"]),
        # A string literal containing a comment marker should not hide
        # parameters that come after it
        ("select * from t where note = '-- TODO' and id = :id", ["id"]),
        ("select '--' || :y", ["y"]),
        ("select * from t where note = '/* x */' and id = :id", ["id"]),
        # Parameters that live inside a comment should be ignored
        ("select :x -- and :ignored", ["x"]),
        ("select :x /* and :ignored */ from t", ["x"]),
        ("select :x /* and :ignored", ["x"]),
        # Parameters inside quoted identifiers should be ignored
        ("select [a:b] from t where id = :id", ["id"]),
        ("select `a:b` from t where id = :id", ["id"]),
        ("select `a``:b` from t where id = :id", ["id"]),
        # Parameters inside a string literal should be ignored
        ("select ':ignored' || :real", ["real"]),
    ),
)
@pytest.mark.parametrize("use_async_version", (False, True))
async def test_named_parameters(sql, expected, use_async_version):
    ds = Datasette([], memory=True)
    db = ds.get_database("_memory")
    if use_async_version:
        params = await utils.derive_named_parameters(db, sql)
    else:
        params = utils.named_parameters(sql)
    assert params == expected


@pytest.mark.parametrize(
    "original,expected",
    (
        ("abc", "abc"),
        ("/foo/bar", "~2Ffoo~2Fbar"),
        ("/-/bar", "~2F-~2Fbar"),
        ("-/db-/table.csv", "-~2Fdb-~2Ftable~2Ecsv"),
        (r"%~-/", "~25~7E-~2F"),
        ("~25~7E~2D~2F", "~7E25~7E7E~7E2D~7E2F"),
        ("with space", "with+space"),
    ),
)
def test_tilde_encoding(original, expected):
    actual = utils.tilde_encode(original)
    assert actual == expected
    # And test round-trip
    assert original == utils.tilde_decode(actual)


@pytest.mark.parametrize(
    "url,length,expected",
    (
        ("https://example.com/", 5, "http…"),
        ("https://example.com/foo/bar", 15, "https://exampl…"),
        ("https://example.com/foo/bar/baz.jpg", 30, "https://example.com/foo/ba….jpg"),
        # Extensions longer than 4 characters are not treated specially:
        ("https://example.com/foo/bar/baz.jpeg2", 30, "https://example.com/foo/bar/b…"),
        (
            "https://example.com/foo/bar/baz.jpeg2",
            None,
            "https://example.com/foo/bar/baz.jpeg2",
        ),
    ),
)
def test_truncate_url(url, length, expected):
    actual = utils.truncate_url(url, length)
    assert actual == expected


@pytest.mark.parametrize(
    "pairs,expected",
    (
        # Simple nested objects
        ([("a", "b")], {"a": "b"}),
        ([("a.b", "c")], {"a": {"b": "c"}}),
        # JSON literals
        ([("a.b", "true")], {"a": {"b": True}}),
        ([("a.b", "false")], {"a": {"b": False}}),
        ([("a.b", "null")], {"a": {"b": None}}),
        ([("a.b", "1")], {"a": {"b": 1}}),
        ([("a.b", "1.1")], {"a": {"b": 1.1}}),
        # Nested JSON literals
        ([("a.b", '{"foo": "bar"}')], {"a": {"b": {"foo": "bar"}}}),
        ([("a.b", "[1, 2, 3]")], {"a": {"b": [1, 2, 3]}}),
        # JSON strings are preserved
        ([("a.b", '"true"')], {"a": {"b": "true"}}),
        ([("a.b", '"[1, 2, 3]"')], {"a": {"b": "[1, 2, 3]"}}),
        # Later keys over-ride the previous
        (
            [
                ("a", "b"),
                ("a.b", "c"),
            ],
            {"a": {"b": "c"}},
        ),
        (
            [
                ("settings.trace_debug", "true"),
                ("plugins.datasette-ripgrep.path", "/etc"),
                ("settings.trace_debug", "false"),
            ],
            {
                "settings": {
                    "trace_debug": False,
                },
                "plugins": {
                    "datasette-ripgrep": {
                        "path": "/etc",
                    }
                },
            },
        ),
    ),
)
def test_pairs_to_nested_config(pairs, expected):
    actual = utils.pairs_to_nested_config(pairs)
    assert actual == expected


def test_sha256_file(tmp_path):
    path = tmp_path / "test.txt"
    path.write_text("hello")
    assert utils.sha256_file(path, chunk_size=2) == hashlib.sha256(b"hello").hexdigest()


def test_sha256_file_cached(tmp_path):
    path = tmp_path / "test.txt"
    path.write_text("hello")
    assert utils.sha256_file_cached(path) == hashlib.sha256(b"hello").hexdigest()
    key, _ = utils._file_hash_cache[str(path)]
    # A stale cache entry is reused while the file's stat matches
    utils._file_hash_cache[str(path)] = (key, "cached")
    assert utils.sha256_file_cached(path) == "cached"
    # Changing the modification time invalidates it
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert utils.sha256_file_cached(path) == hashlib.sha256(b"hello").hexdigest()
    # So does changing the size
    path.write_text("hello!")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert utils.sha256_file_cached(path) == hashlib.sha256(b"hello!").hexdigest()
    with pytest.raises(FileNotFoundError):
        utils.sha256_file_cached(tmp_path / "missing.txt")


async def test_calculate_etag(tmp_path):
    path = tmp_path / "test.txt"
    path.write_text("hello")
    etag = '"{}"'.format(hashlib.sha256(b"hello").hexdigest())
    assert etag == await utils.calculate_etag(path)
    path.write_text("world")
    os.utime(path, ns=(0, 1_000_000_000))
    assert await utils.calculate_etag(path) == '"{}"'.format(
        hashlib.sha256(b"world").hexdigest()
    )


@pytest.mark.parametrize(
    "dict1,dict2,expected",
    [
        # Basic update
        ({"a": 1, "b": 2}, {"b": 3, "c": 4}, {"a": 1, "b": 3, "c": 4}),
        # Nested dictionary update
        (
            {"a": 1, "b": {"x": 10, "y": 20}},
            {"b": {"y": 30, "z": 40}},
            {"a": 1, "b": {"x": 10, "y": 30, "z": 40}},
        ),
        # Deep nested update
        (
            {"a": {"b": {"c": 1}}},
            {"a": {"b": {"d": 2}}},
            {"a": {"b": {"c": 1, "d": 2}}},
        ),
        # Update with mixed types
        (
            {"a": 1, "b": {"x": 10}},
            {"b": {"y": 20}, "c": [1, 2, 3]},
            {"a": 1, "b": {"x": 10, "y": 20}, "c": [1, 2, 3]},
        ),
    ],
)
def test_deep_dict_update(dict1, dict2, expected):
    result = utils.deep_dict_update(dict1, dict2)
    assert result == expected
    # Check that the original dict1 was modified
    assert dict1 == expected


@pytest.mark.parametrize(
    "install,branch,expected",
    [
        # Defaults to the version of Datasette running the command
        ([], None, ["datasette==VERSION"]),
        (["datasette-vega"], None, ["datasette==VERSION", "datasette-vega"]),
        # --branch installs from GitHub instead
        (
            ["datasette-vega"],
            "main",
            ["https://github.com/simonw/datasette/archive/main.zip", "datasette-vega"],
        ),
        # A requirement for Datasette in --install replaces the default
        (["datasette==0.65.5"], None, ["datasette==0.65.5"]),
        (["datasette>=1.0a0", "datasette-vega"], None, None),
        (["Datasette[rich]"], None, None),
        (["datasette @ https://example.com/d.zip"], None, None),
        (["/app/plugins/datasette-1.0a42-py3-none-any.whl"], None, None),
        (["https://example.com/datasette-1.0a42.tar.gz"], None, None),
        # Plugins that merely start with datasette do not
        (
            ["datasette-vega==0.6", "/tmp/datasette-vega-0.6.whl"],
            None,
            [
                "datasette==VERSION",
                "datasette-vega==0.6",
                "/tmp/datasette-vega-0.6.whl",
            ],
        ),
    ],
)
def test_datasette_install_requirements(install, branch, expected):
    from datasette.version import __version__

    if expected is None:
        expected = install
    expected = [item.replace("VERSION", __version__) for item in expected]
    assert utils.datasette_install_requirements(install, branch) == expected


@pytest.mark.parametrize(
    "value,typed,expected",
    [
        ("foo", False, "foo"),
        ("f,o/o", False, "f~2Co~2Fo"),
        (None, False, "$null"),
        ("", False, "$empty"),
        (b"\x00\xff", False, "b:00ff"),
        (b"", False, "b:"),
        # Text that looks like a marker is tilde-encoded, so it stays text
        ("$null", False, "~24null"),
        ("$empty", False, "~24empty"),
        ("i:2", False, "i~3A2"),
        ("b:ff", False, "b~3Aff"),
        # Numbers are text unless the column needs their type
        (345, False, "345"),
        (1.5, False, "1~2E5"),
        (345, True, "i:345"),
        (-345, True, "i:-345"),
        # No "." or "+", which mean other things in a URL
        (1.5, True, "f:0x1~2E8000000000000p0"),
        (1e100, True, "f:0x1~2E249ad2594c37dp332"),
    ],
)
def test_encode_key_value(value, typed, expected):
    encoded = utils.encode_key_value(value, typed)
    assert encoded == expected
    decoded = utils.decode_key_value(encoded)
    if isinstance(value, (int, float)) and not typed:
        # SQLite converts this back to a number for a typed column
        assert decoded == str(value)
    else:
        assert decoded == value
        assert type(decoded) is type(value)


@pytest.mark.parametrize(
    "component,expected",
    [
        # Paths and cursors from before $empty existed
        ("", ""),
        # float.hex() as written by Datasette 1.0a43 cursors
        ("f:0x1.8p+0", 1.5),
        ("f:0x1.8p0", 1.5),
    ],
)
def test_decode_key_value_accepts_older_forms(component, expected):
    assert utils.decode_key_value(component) == expected


@pytest.mark.parametrize(
    "component", ["i:no", "i:9223372036854775808", "f:no", "f:nan", "b:zz"]
)
def test_decode_key_value_invalid(component):
    with pytest.raises(ValueError):
        utils.decode_key_value(component)


def test_path_from_row_pks_typed_columns():
    row = {"a": 1, "b": 1, "c": "", "d": b"\x01"}
    assert (
        utils.path_from_row_pks(row, ["a", "b", "c", "d"], False, typed_columns={"b"})
        == "1,i:1,$empty,b:01"
    )
    assert utils.decode_key_path("1,i:1,$empty,b:01") == ["1", 1, "", b"\x01"]
