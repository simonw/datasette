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


@pytest.mark.parametrize(
    "path, action",
    (("/.json", "view-instance"), ("/data/items.json?_extra=private", "view-table")),
)
@pytest.mark.parametrize("actor", (None, ROOT))
async def test_visibility_only_checks_anonymous_access_once(ds, path, action, actor):
    response = await ds.client.get(path, actor=actor)
    assert response.status_code == 200
    assert response.json()["private"] is False
    checks = [(c.actor, c.used) for c in ds._permission_checks if c.action == action]
    expected = [(actor, True)]
    if actor is not None:
        expected.append((None, False))
    assert checks == expected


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


@pytest_asyncio.fixture
async def tagged_ds(ds):
    await ds.get_database("data").execute_write_script("""
        create table tags (id integer primary key, name text);
        insert into tags values (1, 'red'), (2, 'green');
        create table item_tags (
            item integer references items(id), tag integer references tags(id),
            note text, primary key (item, tag)
        );
        insert into item_tags values (1, 1, null);
        create table other_tags (
            item integer references items(id), tag integer references tags(id),
            primary key (item, tag)
        );
        insert into other_tags values (1, 2);
    """)
    return ds


def checks_for(ds, action, table):
    return [
        (c.result, c.used)
        for c in ds._permission_checks
        if c.action == action and c.child == table
    ]


async def test_table_html_reuses_the_action_batches(ds):
    response = await ds.client.get("/data/items", actor=ROOT)
    assert response.status_code == 200
    # The row buttons, edit dialogs and action menu share the same previews.
    for action in ("update-row", "delete-row", "drop-table"):
        assert checks_for(ds, action, "items") == [(True, False)]
    assert checks_for(ds, "execute-sql", None) == [(True, False)]


@pytest.mark.parametrize(
    "body, expected",
    (
        ({"add": [2]}, {("insert-row", "item_tags")}),
        ({"remove": [1]}, {("delete-row", "item_tags")}),
        (
            {"update": [{"value": 1, "through": {"note": "first"}}]},
            {("update-row", "item_tags")},
        ),
        (
            {"add": [{"create": {"name": "blue"}}]},
            {("insert-row", "item_tags"), ("insert-row", "tags")},
        ),
    ),
)
async def test_linking_rows_only_uses_the_requested_write(tagged_ds, body, expected):
    response = await tagged_ds.client.post(
        "/data/items/1/-/m2m/item_tags", actor=ROOT, json=body
    )
    assert response.status_code == 200
    assert {
        (action, table) for action, table in used(tagged_ds) if action != "view-table"
    } == expected
    for action, table in expected:
        assert checks_for(tagged_ds, action, table) == [(True, True)]


@pytest.mark.parametrize(
    "path, body, denied",
    (
        ("m2m/item_tags", {"add": [2], "remove": [1]}, ("delete-row", "item_tags")),
        (
            "m2m/item_tags",
            {"add": [{"create": {"name": "blue"}}]},
            ("insert-row", "tags"),
        ),
        (
            "update",
            {"m2m": {"item_tags": {"add": [2]}, "other_tags": {"add": [1]}}},
            ("insert-row", "other_tags"),
        ),
    ),
)
async def test_denied_link_change_does_not_mark_other_changes_used(
    tagged_ds, path, body, denied
):
    actor = dict(
        ROOT, _r={"a": ["view-table"], "r": {"data": {"item_tags": ["insert-row"]}}}
    )
    response = await tagged_ds.client.post(
        f"/data/items/1/-/{path}", actor=actor, json=body
    )
    assert response.status_code == 403
    assert checks_for(tagged_ds, "insert-row", "item_tags") == [(True, False)]
    assert checks_for(tagged_ds, *denied) == [(False, False)]


@pytest.mark.parametrize("allowed", [True, False])
async def test_delete_m2m_reuses_checks_after_all_relations_pass(tagged_ds, allowed):
    actor = ROOT
    if not allowed:
        tables = {"items": ["delete-row"], "item_tags": ["delete-row"]}
        actor = dict(ROOT, _r={"a": ["view-table"], "r": {"data": tables}})
    response = await tagged_ds.client.post(
        "/data/items/1/-/delete",
        actor=actor,
        json={"delete_m2m": ["item_tags", "other_tags"]},
    )
    assert response.status_code == (200 if allowed else 403)
    assert checks_for(tagged_ds, "delete-row", "item_tags") == [(True, allowed)]
    assert checks_for(tagged_ds, "delete-row", "other_tags") == [(allowed, allowed)]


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
