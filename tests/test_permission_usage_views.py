"""Which successful checks does each view actually use?"""

import pytest
import pytest_asyncio

ROOT = {"id": "root"}


@pytest_asyncio.fixture
async def ds(bare_ds):
    bare_ds.root_enabled = True
    db = bare_ds.add_memory_database("permission_usage_views", name="data")
    await db.execute_write_script("""
        create table items (id integer primary key, name text);
        insert into items values (1, 'one');
    """)
    await bare_ds.invoke_startup()
    try:
        yield bare_ds
    finally:
        bare_ds.close()


def used(ds):
    return {
        (check.action, check.child)
        for check in ds._permission_checks
        if check.actor == ROOT and check.used
    }


@pytest.mark.parametrize(
    "path, expected, menu_check",
    (
        ("/data", {("view-database", None)}, "create-table"),
        ("/data.json", {("view-database", None)}, "create-table"),
        ("/data/items", {("view-table", "items")}, "drop-table"),
        ("/data/items.json", {("view-table", "items")}, None),
        ("/data/items/1", {("view-table", "items")}, "delete-row"),
        (
            "/-/api.json?database=data&table=items&action=delete-row",
            set(),
            "delete-row",
        ),
        (
            "/data/-/execute-write",
            {("execute-write-sql", None), ("view-database", None)},
            "insert-row",
        ),
        (
            "/data/-/query?sql=select+1",
            {("execute-sql", None), ("view-database", None)},
            "store-query",
        ),
        (
            "/data/-/queries/store",
            {("view-database", None), ("execute-sql", None), ("store-query", None)},
            "trust-query",
        ),
    ),
)
async def test_menu_checks_are_speculative(ds, path, expected, menu_check):
    response = await ds.client.get(path, actor=ROOT)
    assert response.status_code == 200
    assert used(ds) == expected
    if menu_check:
        assert any(
            c.actor == ROOT and c.action == menu_check and c.result and not c.used
            for c in ds._permission_checks
        )


@pytest.mark.parametrize("return_row", (False, True))
async def test_returning_the_updated_row_uses_view_table(ds, return_row):
    response = await ds.client.post(
        "/data/items/1/-/update",
        actor=ROOT,
        json={"update": {"name": "two"}, "return": return_row},
    )
    assert response.status_code == 200
    assert ("rows" in response.json()) is return_row
    expected = {("update-row", "items")}
    if return_row:
        expected.add(("view-table", "items"))
    assert used(ds) == expected


@pytest.mark.parametrize(
    "item, expected",
    (
        (1, {("insert-row", "item_tags")}),
        (
            {"create": {"name": "blue"}},
            {("insert-row", "item_tags"), ("insert-row", "tags")},
        ),
    ),
)
async def test_linking_rows_only_uses_the_requested_write(ds, item, expected):
    await ds.get_database("data").execute_write_script("""
        create table tags (id integer primary key, name text);
        insert into tags values (1, 'red');
        create table item_tags (
            item integer references items(id), tag integer references tags(id),
            primary key (item, tag)
        );
    """)
    response = await ds.client.post(
        "/data/items/1/-/m2m/item_tags", actor=ROOT, json={"add": [item]}
    )
    assert response.status_code == 200
    assert {
        (action, table) for action, table in used(ds) if action != "view-table"
    } == expected


async def test_foreign_key_targets_uses_the_narrower_permission(ds):
    response = await ds.client.get(
        "/data/-/foreign-key-targets?table=items", actor=ROOT
    )
    assert response.status_code == 200
    assert used(ds) == {("alter-table", "items")}


async def test_only_selected_references_need_updating(ds):
    await ds.get_database("data").execute_write_script("""
        create table notes (id integer primary key, item integer references items(id));
        create table tags (id integer primary key, item integer references items(id));
        insert into notes values (1, 1);
    """)
    response = await ds.client.post(
        "/data/items/1/-/delete",
        actor=ROOT,
        json={"clear_references": ["notes.item"]},
    )
    assert response.status_code == 200
    assert used(ds) == {
        ("delete-row", "items"),
        ("view-table", "notes"),
        ("update-row", "notes"),
    }
