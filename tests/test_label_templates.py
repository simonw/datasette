"""
Tests for label templates, which combine several columns into a row's label,
and for setting a table's label column with the set label column API.
"""

import sqlite3

import pytest
import pytest_asyncio

from datasette.app import Datasette
from datasette.labels import (
    LabelTemplateError,
    TableLabel,
    parse_label_spec,
    resolve_label,
)


@pytest.mark.parametrize(
    "spec,expected",
    [
        ("title", (("column", "title"),)),
        ("{title}", (("column", "title"),)),
        (
            "{app_label}: {model}",
            (("column", "app_label"), ("text", ": "), ("column", "model")),
        ),
        (
            "{{{name}}}",
            (("text", "{"), ("column", "name"), ("text", "}")),
        ),
        ("#{id}", (("text", "#"), ("column", "id"))),
        ("{a b}", (("column", "a b"),)),
    ],
)
def test_parse_label_spec(spec, expected):
    assert parse_label_spec(spec) == expected


@pytest.mark.parametrize(
    "spec,error",
    [
        ("{a", "Label template has a { with no closing }, use {{ for a literal {"),
        ("a}", "Label template has a } with no opening {, use }} for a literal }"),
        ("{}", "Label template has an empty {}"),
        ("{{a}}", "Label template must use at least one {column}"),
        ("{a{b}", "Label template has a { inside {a{b}"),
        ("", "A label column must be a column name or template"),
        ("  ", "A label column must be a column name or template"),
        (5, "A label column must be a column name or template"),
        (None, "A label column must be a column name or template"),
        # A list of columns is not a shorthand for a template
        (["a", "b"], "A label column must be a column name or template"),
        ([], "A label column must be a column name or template"),
    ],
)
def test_parse_label_spec_errors(spec, error):
    with pytest.raises(LabelTemplateError) as ex:
        parse_label_spec(spec)
    assert str(ex.value) == error


def test_resolve_label():
    columns = ["id", "App_Label", "model"]
    label = resolve_label("{app_label}: {MODEL}", columns, "configured")
    # Column names are spelled as the table has them
    assert label.template == "{App_Label}: {model}"
    assert label.column is None
    assert label.columns == ["App_Label", "model"]
    assert label.spec == "{App_Label}: {model}"
    assert label.source == "configured"
    assert resolve_label("{model}", columns, "saved").column == "model"
    with pytest.raises(LabelTemplateError) as ex:
        resolve_label("{nope}", columns, "saved")
    assert str(ex.value) == "Column not found: nope"


def test_template_escapes_literal_braces():
    label = resolve_label("{{{a}}} {a}", ["a"], "saved")
    assert label.template == "{{{a}}} {a}"
    assert label.columns == ["a"]
    assert label.render({"a": "x"}) == "{x} x"


def test_sql_and_render_agree():
    label = resolve_label("{a}: {b} [{{x}}]", ["a", "b"], "saved")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("create table t (id integer primary key, a, b)")
    conn.executemany(
        "insert into t (a, b) values (?, ?)",
        [
            ("auth", "user"),
            ("auth", None),
            (None, None),
            ("", None),
            (1, 2),
            (b"\x01\x02", "it's"),
        ],
    )
    rows = conn.execute(f"select *, {label.sql('t')} as label from t t").fetchall()
    for row in rows:
        assert row["label"] == label.render(row)
    assert [row["label"] for row in rows] == [
        "auth: user [{x}]",
        "auth:  [{x}]",
        None,
        None,
        "1: 2 [{x}]",
        "binary 0102: it's [{x}]",
    ]


def test_render_single_column():
    label = TableLabel.for_column("name", "detected")
    assert label.render({"name": "Ada"}) == "Ada"
    assert label.render({"name": ""}) is None
    assert label.render({"name": None}) is None
    assert label.render({"name": b"\x01"}) == "binary 01"
    # A row without the column, such as one from a page with ?_col=
    assert label.render({"id": 1}) is None
    assert label.sql() == "name"
    assert label.sql("t") == "t.name"
    assert TableLabel.for_column("a b", "detected").sql("t") == 't."a b"'
    assert label.template is None


SCHEMA = """
create table django_content_type (
    id integer primary key, app_label text not null, model text not null
);
insert into django_content_type values
    (1, 'auth', 'user'), (2, 'blog', 'entry'), (3, 'blog', 'tag');
create table auth_permission (
    id integer primary key,
    codename text,
    content_type_id integer references django_content_type(id)
);
insert into auth_permission values
    (1, 'add_user', 1), (2, 'add_entry', 2), (3, 'add_tag', 3);
create table people (
    id integer primary key, name text, first_name text, last_name text
);
insert into people values (1, 'Ada L', 'Ada', 'Lovelace');
create view people_view as select * from people;
"""


def _ds(config=None, **kwargs):
    config = config or {}
    config.setdefault("permissions", {"set-label-column": {"id": "root"}})
    ds = Datasette(config=config, **kwargs)
    return ds


async def _ready(ds):
    db = ds.add_memory_database("label_templates_" + str(id(ds)), name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return db


@pytest_asyncio.fixture
async def ds():
    ds = _ds()
    await _ready(ds)
    return ds


def root_cookies(ds):
    return {"ds_actor": ds.client.actor_cookie({"id": "root"})}


async def post_label(ds, table, value, cookies=None):
    return await ds.client.post(
        f"/data/{table}/-/set-label-column",
        json={"label_column": value},
        cookies=root_cookies(ds) if cookies is None else cookies,
    )


async def test_configured_label_template():
    ds = _ds(
        {
            "databases": {
                "data": {
                    "tables": {
                        "django_content_type": {"label_column": "{app_label}: {model}"}
                    }
                }
            }
        }
    )
    db = await _ready(ds)
    label = await db.table_label("django_content_type")
    assert label.template == "{app_label}: {model}"
    assert label.source == "configured"
    # There is no single label column
    assert await db.label_column_for_table("django_content_type") is None
    response = await ds.client.get("/data/auth_permission.json?_labels=on")
    assert [row["content_type_id"] for row in response.json()["rows"]] == [
        {"value": 1, "label": "auth: user"},
        {"value": 2, "label": "blog: entry"},
        {"value": 3, "label": "blog: tag"},
    ]


async def test_configured_label_column_list_is_ignored(caplog):
    ds = _ds(
        {
            "databases": {
                "data": {
                    "tables": {"people": {"label_column": ["first_name", "last_name"]}}
                }
            }
        }
    )
    db = await _ready(ds)
    with caplog.at_level("WARNING", logger="datasette.database"):
        label = await db.table_label("people")
    assert (label.column, label.source) == ("name", "detected")
    expected = (
        "configured label_column ['first_name', 'last_name'] for table 'people' "
        "in database 'data' is being ignored: A label column must be a column "
        "name or template"
    )
    assert caplog.messages == [expected]


async def test_saved_label_takes_priority(ds):
    db = ds.get_database("data")
    ds.config = {
        "databases": {"data": {"tables": {"people": {"label_column": "first_name"}}}}
    }
    assert (await db.table_label("people")).source == "configured"
    await ds.set_label_column("data", "people", "{first_name} {LAST_NAME}")
    label = await db.table_label("people")
    assert (label.template, label.source) == ("{first_name} {last_name}", "saved")
    assert await ds.get_label_column("data", "people") == "{first_name} {last_name}"
    # Removing it goes back to the configured label column
    await ds.set_label_column("data", "people", None)
    assert await ds.get_label_column("data", "people") is None
    assert (await db.table_label("people")).column == "first_name"
    ds.config = {}
    label = await db.table_label("people")
    assert (label.column, label.source) == ("name", "detected")
    assert await db.detected_label_column("people") == "name"


async def test_saved_label_for_removed_column_is_ignored(ds, caplog):
    db = ds.get_database("data")
    await db.execute_write(
        "create table pets (id integer primary key, name text, nick text)"
    )
    await ds.set_label_column("data", "pets", "{name} ({nick})")
    # The table without its nick column, without needing DROP COLUMN
    await db.execute_write("drop table pets")
    await db.execute_write("create table pets (id integer primary key, name text)")
    with caplog.at_level("WARNING", logger="datasette.database"):
        assert (await db.table_label("pets")).column == "name"
    expected = (
        "saved label_column '{name} ({nick})' for table 'pets' in "
        "database 'data' is being ignored: Column not found: nick"
    )
    assert caplog.messages == [expected]


async def test_set_label_column_errors(ds):
    with pytest.raises(LabelTemplateError):
        await ds.set_label_column("data", "people", "{nope}")
    with pytest.raises(LabelTemplateError) as ex:
        await ds.set_label_column("data", "no_such_table", "name")
    assert str(ex.value) == "Table not found: no_such_table"
    assert await ds.get_label_column("data", "people") is None


async def test_saved_label_persists_in_internal_database(tmp_path):
    internal = str(tmp_path / "internal.db")
    data = str(tmp_path / "data.db")
    conn = sqlite3.connect(data)
    conn.executescript(SCHEMA)
    conn.close()
    ds = Datasette([data], internal=internal)
    await ds.invoke_startup()
    await ds.set_label_column("data", "django_content_type", "{app_label}.{model}")
    ds.close()
    ds2 = Datasette([data], internal=internal)
    await ds2.invoke_startup()
    label = await ds2.get_database("data").table_label("django_content_type")
    assert label.template == "{app_label}.{model}"
    ds2.close()


async def test_set_label_column_api(ds):
    response = await post_label(ds, "django_content_type", "{app_label}: {Model}")
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "database": "data",
        "table": "django_content_type",
        "label_column": "{app_label}: {model}",
        "label": {
            "label_column": None,
            "label_template": "{app_label}: {model}",
            "source": "saved",
        },
    }
    response = await post_label(ds, "django_content_type", "model")
    assert response.json()["label"]["label_column"] == "model"
    response = await post_label(ds, "django_content_type", None)
    assert response.json()["label_column"] is None
    # No label column can be detected for django_content_type
    assert response.json()["label"] is None


@pytest.mark.parametrize(
    "body,status,error",
    [
        ({"label_column": "{nope}"}, 400, "Column not found: nope"),
        ({"label_column": "nope"}, 400, "Column not found: nope"),
        (
            {"label_column": "{a"},
            400,
            "Label template has a { with no closing }, use {{ for a literal {",
        ),
        (
            {"label_column": 5},
            400,
            "A label column must be a column name or template",
        ),
        (
            {"label_column": ["app_label", "model"]},
            400,
            "A label column must be a column name or template",
        ),
        ({}, 400, '"label_column" is required'),
        ({"label_column": "id", "x": 1}, 400, 'Invalid parameter: "x"'),
        ([], 400, "JSON must be a dictionary"),
    ],
)
async def test_set_label_column_api_errors(ds, body, status, error):
    response = await ds.client.post(
        "/data/people/-/set-label-column", json=body, cookies=root_cookies(ds)
    )
    assert response.status_code == status
    assert response.json()["errors"] == [error]


async def test_set_label_column_api_permissions_and_views(ds):
    response = await post_label(ds, "people", "first_name", cookies={})
    assert response.status_code == 403
    assert await ds.get_label_column("data", "people") is None
    response = await post_label(ds, "people_view", "first_name")
    assert response.status_code == 400
    assert response.json()["errors"] == ["A label column can only be set for a table"]
    response = await post_label(ds, "no_such_table", "first_name")
    assert response.status_code == 404


async def test_set_label_column_ui_extra(ds):
    path = "/data/people.json?_extra=set_label_column_ui"
    response = await ds.client.get(path)
    assert response.json()["set_label_column_ui"] is None
    ds.config["databases"] = {
        "data": {"tables": {"people": {"label_column": "first_name"}}}
    }
    await ds.set_label_column("data", "people", "{first_name} {last_name}")
    response = await ds.client.get(path, cookies=root_cookies(ds))
    assert response.json()["set_label_column_ui"] == {
        "path": "/data/people/-/set-label-column",
        "saved": "{first_name} {last_name}",
        "configured": "first_name",
        "detected": "name",
        "default": {
            "label_column": "first_name",
            "label_template": None,
            "source": "configured",
        },
        "current": {
            "label_column": None,
            "label_template": "{first_name} {last_name}",
            "source": "saved",
        },
        "columns": ["id", "name", "first_name", "last_name"],
    }
    response = await ds.client.get(
        "/data/people_view.json?_extra=set_label_column_ui", cookies=root_cookies(ds)
    )
    assert response.json()["set_label_column_ui"] is None


async def test_set_label_column_table_action(ds):
    response = await ds.client.get("/data/people")
    assert 'data-table-action="set-label-column"' not in response.text
    response = await ds.client.get("/data/people", cookies=root_cookies(ds))
    assert 'data-table-action="set-label-column"' in response.text
    assert 'data-ds-module="datasette/set-label-column.js"' in response.text
    assert "window._setLabelColumnData" in response.text


async def test_set_label_column_table_action_immutable_database(tmp_path):
    path = str(tmp_path / "immutable.db")
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.close()
    ds = Datasette(
        immutables=[path],
        config={"permissions": {"set-label-column": {"id": "root"}}},
    )
    await ds.invoke_startup()
    response = await ds.client.get("/immutable/people", cookies=root_cookies(ds))
    # The label is stored in the internal database, so this still works
    assert 'data-table-action="set-label-column"' in response.text
    response = await ds.client.post(
        "/immutable/people/-/set-label-column",
        json={"label_column": "first_name"},
        cookies=root_cookies(ds),
    )
    assert response.status_code == 200
    ds.close()


async def test_template_label_everywhere(ds):
    await ds.set_label_column("data", "django_content_type", "{app_label}: {model}")
    # Foreign key links on the table page
    response = await ds.client.get("/data/auth_permission")
    assert ">auth: user</a>" in response.text
    # Facets on the foreign key
    response = await ds.client.get(
        "/data/auth_permission.json?_facet=content_type_id&_extra=facet_results"
    )
    facet = response.json()["facet_results"]["results"]["content_type_id"]
    assert [value["label"] for value in facet["results"]] == [
        "auth: user",
        "blog: entry",
        "blog: tag",
    ]
    # Autocomplete searches and returns the label
    response = await ds.client.get("/data/django_content_type/-/autocomplete?q=blog: t")
    assert response.json()["rows"] == [
        {"pks": {"id": 3}, "path": "3", "label": "blog: tag"}
    ]
    # expandable_columns names the template
    response = await ds.client.get(
        "/data/auth_permission.json?_extra=expandable_columns"
    )
    assert response.json()["expandable_columns"][0][1] == "{app_label}: {model}"
    # Row labels on the row page and in row action buttons
    response = await ds.client.get(
        "/data/django_content_type", cookies=root_cookies(ds)
    )
    assert response.status_code == 200
    response = await ds.client.get("/data/django_content_type/1")
    assert "auth: user" in response.text


async def test_template_label_related_rows_pills(ds):
    await ds.set_label_column("data", "auth_permission", "{codename} #{id}")
    response = await ds.client.get("/data/django_content_type/2")
    assert "add_entry #2" in response.text


async def test_template_label_m2m():
    ds = Datasette(
        config={"permissions": {"insert-row": {"id": "root"}}},
    )
    ds.root_enabled = True
    db = ds.add_memory_database("label_templates_m2m", name="data")
    await db.execute_write_script("""
        create table people (id integer primary key, first text, last text);
        create table teams (id integer primary key, name text);
        create table people_teams (
            person_id integer references people(id),
            team_id integer references teams(id),
            primary key (person_id, team_id)
        );
        insert into people values (1, 'Ada', 'Lovelace');
        insert into teams values (1, 'Engines');
        insert into people_teams values (1, 1);
    """)
    await ds.invoke_startup()
    await ds.set_label_column("data", "people", "{first} {last}")
    cookies = root_cookies(ds)
    response = await ds.client.get("/data/teams/1.json?_extra=m2m", cookies=cookies)
    info = response.json()["m2m"]["people_teams"]
    assert info["label_column"] is None
    assert info["label_template"] == "{first} {last}"
    # A row cannot be created from a label made of several columns
    assert info["can_create"] is False
    assert info["create_label_column"] is None
    assert [item["label"] for item in info["rows"]["1"]["items"]] == ["Ada Lovelace"]


async def test_label_sql_for_table(ds):
    db = ds.get_database("data")
    # people has a detected label column
    assert await db.label_sql_for_table("people") == "name"
    assert await db.label_sql_for_table("people", alias="p") == "p.name"
    # django_content_type has no label until one is saved
    assert await db.label_sql_for_table("django_content_type") is None
    await ds.set_label_column("data", "django_content_type", "{app_label}: {model}")
    label_sql = await db.label_sql_for_table("django_content_type", alias="t")
    results = await db.execute(
        f"select t.id, {label_sql} as label from django_content_type t order by t.id"
    )
    assert [tuple(row) for row in results.rows] == [
        (1, "auth: user"),
        (2, "blog: entry"),
        (3, "blog: tag"),
    ]


async def test_label_template_cannot_inject_sql():
    # Literal text and column names in a template are escaped in the label's
    # SQL, so neither can break out of it. The text is shown as it is.
    ds = Datasette()
    db = ds.add_memory_database("label_templates_injection", name="data")
    await db.execute_write_script("""
        create table "we""ird] name" (
            id integer primary key, "a""b" text, "c]d" text
        );
        insert into "we""ird] name" values (1, 'x', 'y');
        create table canary (id integer primary key);
    """)
    await ds.invoke_startup()
    template = "{a\"b}') ; drop table canary; -- \" ] {c]d} 'quoted'"
    await ds.set_label_column("data", 'we"ird] name', template)
    label_sql = await db.label_sql_for_table('we"ird] name', alias="t")
    results = await db.execute(f'select {label_sql} from "we""ird] name" t')
    expected = "x') ; drop table canary; -- \" ] y 'quoted'"
    assert results.single_value() == expected
    # The same label through autocomplete, where the search text is a
    # parameter and the label expression is used in where and order by
    response = await ds.client.get(
        "/data/we~22ird~5D~20name/-/autocomplete?q=drop table"
    )
    assert response.json()["rows"] == [
        {"pks": {"id": 1}, "path": "1", "label": expected}
    ]
    assert await db.table_exists("canary")
