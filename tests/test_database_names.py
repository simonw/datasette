import json
import os
import sqlite3
import subprocess
import sys

import pytest
from click.testing import CliRunner

from datasette.app import Datasette
from datasette.cli import cli
from datasette.database import Database


@pytest.fixture
def make(tmp_path):
    def make(path, table="posts", rows=100):
        path = tmp_path / path
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        with conn:
            conn.execute(f"create table {table} (id integer primary key, title text)")
            conn.executemany(
                f"insert into {table} (title) values (?)",
                [(f"Row {i}",) for i in range(rows)],
            )
        conn.close()
        return str(path)

    return make


@pytest.fixture
def start(tmp_path):
    instances = []

    async def start(*files, **kwargs):
        ds = Datasette(files, internal=str(tmp_path / "internal.db"), **kwargs)
        instances.append(ds)
        await ds.invoke_startup()
        return ds

    yield start
    for ds in instances:
        ds.close()


def names(ds):
    return {name: db.path for name, db in ds.databases.items()}


async def table_names(ds):
    response = await ds.client.get("/-/jump.json?q=")
    assert response.status_code == 200
    rows = await ds.get_internal_database().execute(
        "select database_name, table_name from catalog_tables order by 1, 2"
    )
    return [tuple(row) for row in rows.rows]


async def test_names_do_not_depend_on_order_or_what_is_open(make, start):
    a, b = make("a/blog.db"), make("b/blog.db")
    ds = await start(a)
    await ds.add_query("blog", "recent", sql="select * from posts")
    await ds.invoke_shutdown()
    for files, expected in (
        ((b,), {"blog_2": b}),
        ((b, a), {"blog_2": b, "blog": a}),
        ((a, b), {"blog": a, "blog_2": b}),
        ((a,), {"blog": a}),
    ):
        ds = await start(*files)
        assert names(ds) == expected
        for name in expected:
            response = await ds.client.get(f"/{name}/recent.json")
            assert response.status_code == (200 if name == "blog" else 404)
        await ds.invoke_shutdown()


async def test_replaced_file_keeps_its_name(make, start):
    path = make("blog.db")
    await (await start(path)).invoke_shutdown()
    os.replace(make("new.db", table="other"), path)
    ds = await start(path)
    assert names(ds) == {"blog": path}
    assert await table_names(ds) == [("blog", "other")]
    assert ds.database_name_notices == []


async def test_symlinks(make, start, tmp_path):
    first, second = make("v1/data.db"), make("v2/data.db", table="other")
    link = tmp_path / "current.db"
    link.symlink_to(first)
    ds = await start(str(link))
    assert list(ds.databases) == ["current"]
    # The same file using its real path is the same database
    assert list((await start(first)).databases) == ["current"]
    # The link can be pointed at a new version
    link.unlink()
    link.symlink_to(second)
    assert list((await start(str(link))).databases) == ["current"]


async def test_configured_name_always_applies(make, start):
    a, b = make("a/blog.db"), make("b/blog.db")
    await (await start(a)).invoke_shutdown()
    config = {"databases": {"blog": {"allow": {"id": "root"}}}}
    ds = await start(b, config=config)
    assert names(ds) == {"blog": b}
    assert (await ds.client.get("/blog")).status_code == 403
    # Unless its owner is being served as well
    assert names(await start(b, a, config=config)) == {"blog_2": b, "blog": a}
    # That did not change who owns it
    assert names(await start(b)) == {"blog_2": b}


async def test_explicit_name(make, start):
    path = make("blog.db")
    ds = await start()
    ds.add_database(Database(ds, path=path), name="chosen")
    assert list(ds.databases) == ["_memory", "chosen"]
    await ds.invoke_shutdown()
    # Nothing else can be given that name
    assert list((await start(make("chosen.db"))).databases) == ["chosen_2"]


def copy_file(old, new):
    with open(old, "rb") as source, open(new, "wb") as target:
        target.write(source.read())
    return str(new)


@pytest.mark.parametrize("reason", ("file", "contents"))
async def test_moved_file(make, start, tmp_path, reason):
    old = make("old/blog.db", rows=1000)
    ds = await start(old)
    await ds.add_query("blog", "recent", sql="select * from posts")
    await ds.invoke_shutdown()
    new = str(tmp_path / "renamed.db")
    if reason == "file":
        os.rename(old, new)
    else:
        # Moved to a different disk, then edited
        copy_file(old, new)
        os.unlink(old)
        conn = sqlite3.connect(new)
        with conn:
            conn.execute("delete from posts where id <= 40")
        conn.close()
    ds = await start(new)
    (notice,) = ds.database_name_notices
    assert (notice.reason, notice.previous_name, notice.previous_path) == (
        reason,
        "blog",
        old,
    )
    # It is available under a new name until the user confirms
    assert (await ds.client.get("/renamed/recent.json")).status_code == 404
    await ds.invoke_shutdown()
    result = CliRunner().invoke(
        cli,
        ["database-names", str(tmp_path / "internal.db"), "--assign", "blog", new],
    )
    assert result.exit_code == 0, result.output
    assert f"blog: {new}\n" in result.output
    ds = await start(new)
    assert names(ds) == {"blog": new}
    assert (await ds.client.get("/blog/recent.json")).status_code == 200


async def test_copy_does_not_look_moved(make, start, tmp_path):
    old = make("blog.db")
    await (await start(old)).invoke_shutdown()
    ds = await start(copy_file(old, tmp_path / "copy.db"))
    assert ds.database_name_notices == []


async def test_reused_inode_does_not_look_moved(make, start, tmp_path):
    old = make("old.db")
    await (await start(old)).invoke_shutdown()
    os.rename(old, tmp_path / "different.db")
    conn = sqlite3.connect(tmp_path / "different.db")
    conn.execute("alter table posts rename to something_else")
    conn.close()
    ds = await start(str(tmp_path / "different.db"))
    assert ds.database_name_notices == []


@pytest.mark.parametrize("table,rows", (("posts", 900), ("other", 1000)))
async def test_different_contents_do_not_look_moved(make, start, table, rows):
    old = make("old/blog.db", rows=1000)
    await (await start(old)).invoke_shutdown()
    different = make("different.db", table=table, rows=rows)
    os.unlink(old)
    assert (await start(different)).database_name_notices == []


async def test_assign_refuses_if_owner_exists(make, start, tmp_path):
    a, b = make("a.db"), make("b.db")
    await (await start(a, b)).invoke_shutdown()
    result = CliRunner().invoke(
        cli, ["database-names", str(tmp_path / "internal.db"), "--assign", "a", b]
    )
    assert result.exit_code == 1
    assert "still exists" in result.output


async def test_instances_share_internal_database(make, start):
    a, b = make("a.db", table="one"), make("b.db", table="two")
    ds_a, ds_b = await start(a), await start(b)
    for _ in range(2):
        for ds in (ds_a, ds_b):
            await ds.refresh_schemas(force=True)
        assert await table_names(ds_a) == [("a", "one")]
        assert await table_names(ds_b) == [("b", "two")]
        assert (await ds_a.client.get("/b")).status_code == 404
    full = await ds_a.get_internal_database().execute(
        "select database_name, table_name from main.catalog_tables order by 1"
    )
    assert [tuple(row) for row in full.rows] == [("a", "one"), ("b", "two")]
    # Saved data is shared as soon as both have the file open
    await ds_a.add_query("a", "q", sql="select 1")
    ds_b.add_database(Database(ds_b, path=a))
    assert (await ds_b.client.get("/a/q.json")).status_code == 200


async def test_memory_databases_with_the_same_name(start):
    instances = [await start(), await start()]
    for i, ds in enumerate(instances):
        db = ds.add_database(Database(ds, memory_name=f"names_{i}"), name="shared")
        await db.execute_write(f"create table t{i} (id integer)")
    for _ in range(2):
        for i, ds in enumerate(instances):
            await ds.refresh_schemas(force=True)
            assert await table_names(ds) == [("shared", f"t{i}")]


async def test_same_name_for_different_files(make, start):
    # Configuration makes the second instance use a name it does not own
    a, b = make("a/blog.db", table="one"), make("b/blog.db", table="two")
    ds_a = await start(a)
    ds_b = await start(b, config={"databases": {"blog": {"title": "B"}}})
    assert list(ds_a.databases) == list(ds_b.databases) == ["blog"]
    for _ in range(2):
        for ds, table in ((ds_a, "one"), (ds_b, "two")):
            # Neither of them needs to refresh to see the correct tables
            for other in (ds_a, ds_b):
                rows = await other.get_internal_database().execute(
                    "select table_name from catalog_tables"
                )
                expected = "one" if other is ds_a else "two"
                assert [row[0] for row in rows.rows] == [expected]
            await ds.refresh_schemas(force=True)
    full = await ds_b.get_internal_database().execute(
        "select database_name, table_name from main.catalog_tables"
    )
    assert [tuple(row) for row in full.rows] == [("blog", "one")]


async def test_temporary_catalog_is_deleted(make, start):
    ds = await start(make("a.db"))
    path = ds._database_names._private_path
    assert os.path.exists(path)
    await ds.invoke_shutdown()
    assert not os.path.exists(path)


async def test_config_queries_of_other_instance_are_kept(make, start):
    a, b = make("a.db"), make("b.db")
    ds_a = await start(
        a, config={"databases": {"a": {"queries": {"q": {"sql": "select 1"}}}}}
    )
    await start(b)
    assert (await ds_a.client.get("/a/q.json")).status_code == 200


async def test_upgrade_uses_recorded_paths(make, start, tmp_path):
    a, b = make("a/blog.db"), make("b/blog.db")
    ds = await start(a)
    await ds.invoke_shutdown()
    conn = sqlite3.connect(tmp_path / "internal.db")
    with conn:
        conn.execute("drop table database_names")
        conn.execute("delete from _sqlite_migrations where name='0004_database_names'")
    conn.close()
    assert names(await start(b)) == {"blog_2": b}


SCRIPT = """
import asyncio, json, sys
from datasette.app import Datasette

async def main():
    internal, path, name = sys.argv[1:]
    ds = Datasette([path], internal=internal)
    await ds.invoke_startup()
    for i in range(25):
        await ds.add_query(list(ds.databases)[0], f"{name}{i}", sql="select 1")
        await ds.refresh_schemas(force=True)
        assert (await ds.client.get("/")).status_code == 200
    print(json.dumps(list(ds.databases)))
    await ds.invoke_shutdown()

asyncio.run(main())
"""


def test_concurrent_processes(make, tmp_path):
    # Every process starts at once with a new internal database
    paths = [make(f"{i}/blog.db") for i in range(6)]
    internal = str(tmp_path / "internal.db")
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", SCRIPT, internal, path, f"p{i}_"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i, path in enumerate(paths)
    ]
    found = set()
    for process in processes:
        stdout, stderr = process.communicate(timeout=90)
        assert process.returncode == 0, stderr
        found.update(json.loads(stdout.splitlines()[-1]))
    assert found == {"blog"} | {f"blog_{i}" for i in range(2, 7)}
    conn = sqlite3.connect(internal)
    assert conn.execute("select count(*) from queries").fetchone()[0] == 150
    assert conn.execute("pragma integrity_check").fetchone()[0] == "ok"
    conn.close()
