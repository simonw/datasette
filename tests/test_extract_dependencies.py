"""Extracting columns must not invalidate views or incoming foreign keys."""

from contextlib import closing

import pytest

from datasette.app import Datasette
from datasette.utils.sqlite import sqlite3

from .test_table_extract import _extract


@pytest.fixture
def dependency_db(tmp_path):
    path = tmp_path / "data.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            create table trees (
                id integer primary key,
                code integer unique,
                name text unique,
                note text
            );
            insert into trees values (1, 10, 'Ada', 'east');
            create view all_trees as select * from trees;
            create view tree_notes as select note from trees;
            create table notes(tree_id integer references trees(id));
            insert into notes values (1);
        """)
        ds = Datasette([str(path)])
        ds.root_enabled = True
        try:
            yield ds, conn
        finally:
            ds.close()


@pytest.mark.parametrize("chosen", [False, True], ids=["automatic", "chosen"])
@pytest.mark.parametrize(
    "dependency,sql",
    [
        (
            "a foreign key",
            """
            create table "my refs" (who text references TREES(NAME));
            insert into "my refs" values ('Ada');
            """,
        ),
        ("a view", 'create view "my labels" as select name from all_trees;'),
    ],
)
async def test_extract_rejects_broken_dependency(
    dependency_db, dependency, sql, chosen
):
    ds, conn = dependency_db
    conn.executescript(sql)
    before = list(conn.iterdump())
    body = {"columns": ["code", "name"], "table": "people"}
    if chosen:
        body["pk"] = "code"
    response = await _extract(ds, body)
    assert response.status_code == 400, response.text
    if (
        dependency == "a view"
        and not conn.execute("pragma legacy_alter_table").fetchone()
    ):
        # SQLite 3.25.0 refuses the intermediate RENAME itself.
        assert "error in view" in response.json()["errors"][0]
    else:
        assert f"would break {dependency}" in response.json()["errors"][0]
    assert list(conn.iterdump()) == before
    assert not conn.execute("pragma foreign_key_check").fetchall()
    assert conn.execute("select * from all_trees").fetchall() == [
        (1, 10, "Ada", "east")
    ]


@pytest.mark.parametrize("chosen", [False, True], ids=["automatic", "chosen"])
async def test_extract_preserves_working_dependencies(dependency_db, chosen):
    ds, conn = dependency_db
    conn.executescript("""
        create view already_broken as select missing from trees;
        create table unrelated (id integer references missing_table(id));
        insert into unrelated values (1);
    """)
    body = {"columns": ["code", "name"], "table": "people"}
    if chosen:
        conn.executescript("""
            create table codes (code integer references trees(code));
            insert into codes values (10);
        """)
        body["pk"] = "code"
    before = list(conn.iterdump())
    response = await _extract(ds, body)
    if not conn.execute("pragma legacy_alter_table").fetchone():
        assert response.status_code == 400
        assert "error in view" in response.json()["errors"][0]
        assert list(conn.iterdump()) == before
        return
    assert response.status_code == 200, response.text
    assert conn.execute("select * from all_trees").fetchall() == [
        (1, 10 if chosen else 1, "east")
    ]
    assert conn.execute("select * from tree_notes").fetchall() == [("east",)]
    assert not conn.execute("pragma foreign_key_check(notes)").fetchall()
    if chosen:
        assert not conn.execute("pragma foreign_key_check(codes)").fetchall()
