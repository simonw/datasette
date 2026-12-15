from contextlib import closing

import pytest

from datasette.app import Datasette
from datasette.utils.sqlite import sqlite3
from datasette.views.table_extract import GROUP_SAMPLE_ROWS, suggest_extract_groups

from .test_api_write import _headers, write_token


def test_extract_groups():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript("""
            create table sightings (
                id integer primary key, observer_id integer, observer_login text,
                observer_name text, observer_note text, other_id integer,
                guess text, latin_name text, common_name text,
                iconic_taxon_name text, taxon_id integer
            );
            insert into sightings values
                (1, 8, 'ale', '', 'first', 1, 'Blue', 'A', 'a', 'Bird', 100),
                (2, 9, 'bob', 'Bob', 'second', 2, 'Red', 'B', 'b', 'Bird', 200),
                (3, 8, 'ale', '', 'third', 3, 'Azul', 'A', 'a', 'Bird', 100),
                (4, 10, 'kim', 'Kim', 'fourth', 4, 'Red', 'B', 'b', 'Bird', 200);
        """)
        statements = []
        conn.set_trace_callback(statements.append)
        assert suggest_extract_groups(conn, "sightings") == (
            [
                {
                    "pk": "observer_id",
                    "columns": ["observer_id", "observer_login", "observer_name"],
                },
                {
                    "pk": "taxon_id",
                    "columns": [
                        "latin_name",
                        "common_name",
                        "iconic_taxon_name",
                        "taxon_id",
                    ],
                },
            ],
            4,
        )
        reads = [sql for sql in statements if 'from "sightings"' in sql.lower()]
        assert len(reads) == 1
        # other_id is close enough to several names to be sampled, but its
        # values are unique. There is no reason to fetch the free text.
        assert "other_id" in reads[0] and "guess" not in reads[0]
        assert f"limit {GROUP_SAMPLE_ROWS}" in reads[0].lower()
        assert not any(
            "TEMP B-TREE" in row[3]
            for row in conn.execute("explain query plan " + reads[0])
        )


@pytest.mark.parametrize(
    "rows",
    [
        [(1, "a"), (2, "b"), (3, "c")],
        [(1, "a"), (1, "a"), (1, "a")],
        [(1, "a"), (1, "A"), (2, "b")],
        [(1, "a"), (1, None), (2, "b")],
        [(1, "a"), (1, "a"), (2, "b"), (None, "c")],
        [(1, "a"), (1, "a"), (2, "a")],
        [(1, "x" * 513), (1, "x" * 513), (2, "b")],
        [(1, b"a"), (1, b"a"), (2, b"b")],
        [(1, 1), (1, 1.0), (2, 2)],
    ],
)
def test_skip_unreliable_groups(rows):
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute('create table "two words" (thing_id integer, thing_name)')
        conn.executemany('insert into "two words" values (?, ?)', rows)
        assert suggest_extract_groups(conn, "two words")[0] == []


@pytest.mark.parametrize(
    "schema",
    [
        "thing_id integer primary key, thing_name text",
        "thing_id integer references t, thing_name text",
        "no_key integer, no_name text",
    ],
)
def test_no_data_read_without_candidates(schema):
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute(f"create table items ({schema})")
        statements = []
        conn.set_trace_callback(statements.append)
        assert suggest_extract_groups(conn, "items") == ([], 0)
        assert not any('from "items"' in sql.lower() for sql in statements)


async def test_suggestions_are_opt_in_and_cannot_bypass_confirmation(tmp_path):
    path = tmp_path / "data.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            "create table books (id integer primary key, author_id integer, author_name text)"
        )
        db.executemany(
            "insert into books (author_id, author_name) values (?, ?)",
            [(8, "John"), (9, "Maya")] * (GROUP_SAMPLE_ROWS // 2) + [(9, "May")],
        )
        db.commit()
    ds = Datasette([str(path)])
    ds.root_enabled = True
    try:
        client = ds.client
        url = "/data/books/-/extract-columns"
        actor = {"id": "root"}
        assert "suggested_groups" not in (await client.get(url, actor=actor)).json()
        assert (await client.get(url + "?suggest=1")).status_code == 403
        limited = _headers(write_token(ds, permissions=["vt", "at", "ct"]))
        assert (
            "suggested_groups"
            not in (await client.get(url + "?suggest=1", headers=limited)).json()
        )
        data = (await client.get(url + "?suggest=1", actor=actor)).json()
        assert data["sampled_rows"] == GROUP_SAMPLE_ROWS
        assert data["suggested_groups"] == [
            {"pk": "author_id", "columns": ["author_id", "author_name"]}
        ]
        body = dict(data["suggested_groups"][0], table="authors", confirm=True)
        result = await client.post(url, json=body, actor=actor)
        assert result.status_code == 400
        assert "author_id" in result.json()["error"]
        with closing(sqlite3.connect(path)) as db:
            assert (
                db.execute("select count(*) from books").fetchone()[0]
                == GROUP_SAMPLE_ROWS + 1
            )
            assert db.execute(
                "select name from sqlite_master where type='table'"
            ).fetchall() == [("books",)]
    finally:
        ds.close()
