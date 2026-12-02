"""
Tests for label templates, which combine several columns into a row's label
"""

import sqlite3

import pytest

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
        (
            ["first_name", "last_name"],
            (("column", "first_name"), ("text", " "), ("column", "last_name")),
        ),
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
        ([], "A list of label columns cannot be empty"),
        (["a", 5], "A list of label columns must contain column names"),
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
    assert resolve_label(["app_label", "model"], columns, "saved").template == (
        "{App_Label} {model}"
    )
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
    return Datasette(config=config or {}, **kwargs)


async def _ready(ds):
    db = ds.add_memory_database("label_templates_" + str(id(ds)), name="data")
    await db.execute_write_script(SCHEMA)
    await ds.invoke_startup()
    return db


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


async def test_configured_label_column_list():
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
    assert (await db.table_label("people")).template == "{first_name} {last_name}"
