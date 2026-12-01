"""
Tests for ?_m2m. filters and the ?_facet_m2m= facet, which filter and facet
a table by a many-to-many relationship through a junction table.
"""

import json
import sqlite3
import time
import urllib.parse
import uuid

import pytest
import pytest_asyncio
from bs4 import BeautifulSoup as Soup

import datasette.database
import datasette.m2m
from datasette.app import Datasette
from datasette.database import QueryInterrupted
from datasette.m2m import displayed_m2m_relations_for_table
from datasette.m2m_html import m2m_items_html
from datasette.utils.sqlite import supports_generated_columns, supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(),
    reason="Many-to-many relationships, and Datasette's permission checks, need SQLite's JSON functions",
)

M2M = "_m2m.roadside_attraction_characteristics"
TABLE = "/fixtures/roadside_attractions.json?_extra=human_description_en"


def _path(url):
    # Facet toggle URLs are absolute
    return url.removeprefix("http://localhost")


async def _pks_and_description(ds_client, qs):
    response = await ds_client.get(TABLE + qs)
    assert response.status_code == 200, response.text
    data = response.json()
    return [row["pk"] for row in data["rows"]], data["human_description_en"]


@pytest.mark.parametrize(
    "qs,expected_pks,expected_description",
    (
        (f"&{M2M}=1", [3, 4], 'where attraction_characteristic has "Museum"'),
        (
            f"&{M2M}__exact=1",
            [3, 4],
            'where attraction_characteristic has "Museum"',
        ),
        (
            f"&{M2M}__not=1",
            [1, 2],
            'where attraction_characteristic does not have "Museum"',
        ),
        (
            f"&{M2M}__in=1,2",
            [1, 2, 3, 4],
            'where attraction_characteristic has any of ["Museum", "Paranormal"]',
        ),
        (
            f"&{M2M}__in=[1]",
            [3, 4],
            'where attraction_characteristic has any of ["Museum"]',
        ),
        (
            f"&{M2M}__notin=1,2",
            [],
            'where attraction_characteristic has none of ["Museum", "Paranormal"]',
        ),
        # Repeating the key means "has both"
        (
            f"&{M2M}=1&{M2M}=2",
            [4],
            (
                'where attraction_characteristic has "Museum" and '
                'attraction_characteristic has "Paranormal"'
            ),
        ),
        # Naming the foreign key column explicitly
        (
            f"&{M2M}.characteristic_id=2",
            [1, 2, 4],
            'where attraction_characteristic has "Paranormal"',
        ),
        # A value with no matching rows
        (f"&{M2M}=999", [], 'where attraction_characteristic has "999"'),
    ),
)
async def test_m2m_filters(ds_client, qs, expected_pks, expected_description):
    pks, description = await _pks_and_description(ds_client, qs)
    assert pks == expected_pks
    assert description == expected_description


async def test_m2m_negative_filters_include_null_linking_values():
    # A NULL value in the table column used to join to the junction table
    # is not a match for a related row. Negative filters should keep it.
    ds = Datasette(memory=True)
    db = ds.add_memory_database("m2m_null_" + uuid.uuid4().hex, name="data")
    await db.execute_write_script("""
        create table posts(id integer primary key, slug text unique);
        create table tags(id integer primary key, name text);
        create table post_tags(
            post_slug text references posts(slug),
            tag_id integer references tags(id),
            primary key(post_slug, tag_id)
        );
        insert into posts values
            (1, 'linked'), (2, 'unlinked'), (3, null);
        insert into tags values (1, 'one');
        insert into post_tags values ('linked', 1);
        """)
    await ds.invoke_startup()
    cases = (
        ("_m2m.post_tags=1", [1]),
        ("_m2m.post_tags__not=1", [2, 3]),
        ("_m2m.post_tags__notin=1", [2, 3]),
        ("_m2m.post_tags__not=999", [1, 2, 3]),
    )
    for query, expected_ids in cases:
        response = await ds.client.get("/data/posts.json?" + query + "&_sort=id")
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()["rows"]] == expected_ids, query


async def test_m2m_filter_combined_with_column_filter(ds_client):
    # The m2m filter's parameters must not clash with the column filter's :p0
    response = await ds_client.get(
        f"/fixtures/roadside_attractions.json?name__contains=Museum&{M2M}=2"
        "&_extra=query"
    )
    data = response.json()
    assert [row["pk"] for row in data["rows"]] == [4]
    assert data["query"]["params"] == {"p0": "%Museum%", "m2m_0": "2"}


@pytest.mark.parametrize(
    "qs,expected_error",
    (
        (
            "_m2m.nope=1",
            "Invalid _m2m: nope is not a many-to-many table for roadside_attractions",
        ),
        (
            # A real table, but with no foreign key to this one
            "_m2m.facetable=1",
            (
                "Invalid _m2m: facetable is not a many-to-many table for "
                "roadside_attractions"
            ),
        ),
        (
            f"{M2M}.nope=1",
            (
                "Invalid _m2m: roadside_attraction_characteristics.nope is not a "
                "foreign key"
            ),
        ),
        (
            "_m2m.a.b.c=1",
            (
                "Invalid _m2m relationship 'a.b.c': use <table> or <table>.<column>, "
                "with any full stops in names tilde-encoded as ~2E"
            ),
        ),
        (f"{M2M}__in=[", "Invalid _m2m: value is not a valid JSON list"),
    ),
)
async def test_m2m_filter_errors(ds_client, qs, expected_error):
    response = await ds_client.get(f"/fixtures/roadside_attractions.json?{qs}")
    assert response.status_code == 400
    assert response.json()["error"] == expected_error


async def test_m2m_filter_on_html_page(ds_client):
    response = await ds_client.get(
        f"/fixtures/roadside_attractions?{M2M}__not=2&name__contains=u"
    )
    assert response.status_code == 200
    assert (
        "attraction_characteristic does not have &#34;Paranormal&#34;" in response.text
    )
    # The column filter is row 1 and the m2m filter is row 2
    rows = _filter_form_rows(response.text)
    assert rows == [
        ("_filter_column_1", "name", "contains", "u", None),
        ("_filter_column_2", f"{M2M}", "not", "2", "Paranormal"),
        ("_filter_column", "", "exact", "", None),
    ]


def _filter_form(html):
    return Soup(html, "html.parser").select_one("form.filters")


def _filter_form_rows(html):
    """
    ``(column select name, column, op, value, data-m2m-label)`` for each
    filter row in the table page filter form
    """
    rows = []
    for row in _filter_form(html).select(".filter-row.filter-controls-row"):
        column = row.select_one("select")
        op = row.select_one(".filter-op select")
        value = row.select_one("input.filter-value")

        def selected(select):
            option = select.select_one("option[selected]")
            if option is None:
                option = select.select_one("option")
            return option.get("value", option.string)

        rows.append(
            (
                column["name"],
                selected(column) or "",
                selected(op),
                value.get("value", ""),
                value.get("data-m2m-label"),
            )
        )
    return rows


def _form_submission(html):
    """
    The query string arguments a browser would submit for the filter form,
    without JavaScript
    """
    args = []
    for element in _filter_form(html).select("input[name], select[name]"):
        if element.name == "select":
            option = element.select_one("option[selected]") or element.select_one(
                "option"
            )
            args.append((element["name"], option.get("value", option.string)))
        elif element.get("type") == "checkbox":
            if element.has_attr("checked"):
                args.append((element["name"], "on"))
        elif element.get("type") != "submit":
            args.append((element["name"], element.get("value", "")))
    return args


@pytest.mark.parametrize(
    "lookup,op,value,label,display",
    (
        ("", "exact", "2", "Paranormal", "has"),
        ("__not", "not", "2", "Paranormal", "does not have"),
        ("__exact", "exact", "1", "Museum", "has"),
        ("__in", "in", "1,2", None, "has any of"),
        ("__notin", "notin", "1,2", None, "has none of"),
        ("__in", "in", "[1, 2]", None, "has any of"),
    ),
)
async def test_m2m_filter_form_rows(ds_client, lookup, op, value, label, display):
    response = await ds_client.get(
        "/fixtures/roadside_attractions?"
        + urllib.parse.urlencode({f"{M2M}{lookup}": value})
    )
    assert response.status_code == 200
    rows = _filter_form_rows(response.text)
    assert rows[0] == ("_filter_column_1", M2M, op, value, label)
    # The label says which key it is for, see test_m2m_filter_form_label_follows_key
    value_input = _filter_form(response.text).select_one(
        ".filter-row-m2m input.filter-value"
    )
    assert value_input.get("data-m2m-label-for") == (value if label else None)
    # The blank row stays a column row
    assert rows[1] == ("_filter_column", "", "exact", "", None)
    form = _filter_form(response.text)
    m2m_row = form.select_one(".filter-row-m2m")
    assert m2m_row.select_one(".filter-op option[selected]").string == display
    assert [o.string for o in m2m_row.select(".filter-op option")] == [
        "has",
        "does not have",
        "has any of",
        "has none of",
    ]
    # The relationship is selected in a "Related tables" group, labelled
    # like the m2m display column
    selected = m2m_row.select_one("select optgroup option[selected]")
    assert selected.parent["label"] == "Related tables"
    assert selected.string == (
        "attraction_characteristic (via roadside_attraction_characteristics)"
    )
    assert selected["data-m2m-table"] == "attraction_characteristic"
    assert selected["data-m2m-autocomplete"] == (
        "/fixtures/attraction_characteristic/-/autocomplete"
    )
    # Every control is labelled
    for control in form.select(
        ".filter-controls-row select, .filter-controls-row input"
    ):
        assert control.get("aria-label"), control
    # Never submitted twice: no hidden input for the m2m filter
    assert not [
        i for i in form.select("input[type=hidden]") if i["name"].startswith("_m2m.")
    ]


async def test_m2m_filter_form_multiple_filters_round_trip(ds_client):
    qs = f"_facet=name&{M2M}=1&{M2M}=2&name__contains=u&{M2M}__not=3&_sort=name"
    response = await ds_client.get(f"/fixtures/roadside_attractions?{qs}")
    assert response.status_code == 200
    rows = _filter_form_rows(response.text)
    assert rows == [
        ("_filter_column_1", "name", "contains", "u", None),
        ("_filter_column_2", M2M, "exact", "1", "Museum"),
        ("_filter_column_3", M2M, "exact", "2", "Paranormal"),
        ("_filter_column_4", M2M, "not", "3", None),
        ("_filter_column", "", "exact", "", None),
    ]
    # Submitting the form unchanged redirects back to the same filters
    submitted = await ds_client.get(
        "/fixtures/roadside_attractions?"
        + urllib.parse.urlencode(_form_submission(response.text))
    )
    assert submitted.status_code == 302
    location = submitted.headers["Location"]
    assert sorted(urllib.parse.parse_qsl(location.split("?", 1)[1])) == sorted(
        urllib.parse.parse_qsl(qs)
    )


@pytest.mark.parametrize(
    "form_args,expected",
    (
        # The blank "add a filter" row
        (
            {"_filter_column": M2M, "_filter_op": "exact", "_filter_value": "2"},
            [(M2M, "2")],
        ),
        (
            {"_filter_column": M2M, "_filter_op": "not", "_filter_value": "2"},
            [(f"{M2M}__not", "2")],
        ),
        (
            {"_filter_column": M2M, "_filter_op": "in", "_filter_value": "1,2"},
            [(f"{M2M}__in", "1,2")],
        ),
        (
            {"_filter_column": M2M, "_filter_op": "notin", "_filter_value": "1"},
            [(f"{M2M}__notin", "1")],
        ),
        # Numbered rows for existing filters
        (
            {
                "_filter_column_1": "name",
                "_filter_op_1": "contains",
                "_filter_value_1": "u",
                "_filter_column_2": M2M,
                "_filter_op_2": "exact",
                "_filter_value_2": "1",
                "_filter_column_3": M2M,
                "_filter_op_3": "not",
                "_filter_value_3": "2",
                "_filter_column": "",
                "_filter_op": "exact",
                "_filter_value": "",
            },
            [("name__contains", "u"), (M2M, "1"), (f"{M2M}__not", "2")],
        ),
        # "- remove filter -" drops the row, as it does for columns
        (
            {
                "_filter_column_1": "",
                "_filter_op_1": "exact",
                "_filter_value_1": "1",
                "_filter_column_2": M2M,
                "_filter_op_2": "exact",
                "_filter_value_2": "2",
            },
            [(M2M, "2")],
        ),
    ),
)
async def test_m2m_filter_form_redirects(ds_client, form_args, expected):
    response = await ds_client.get(
        "/fixtures/roadside_attractions?_facet=name&_size=5&"
        + urllib.parse.urlencode(form_args)
    )
    assert response.status_code == 302
    location = response.headers["Location"]
    assert location.startswith("/fixtures/roadside_attractions?")
    args = urllib.parse.parse_qsl(location.split("?", 1)[1])
    # Other arguments are preserved
    assert args[:2] == [("_facet", "name"), ("_size", "5")]
    assert sorted(args[2:]) == sorted(expected)
    assert (await ds_client.get(location)).status_code == 200


@pytest.mark.parametrize("op", ("contains", "isnull__1", "gt"))
async def test_m2m_filter_form_redirect_bad_operator(ds_client, op):
    response = await ds_client.get(
        "/fixtures/roadside_attractions?"
        + urllib.parse.urlencode(
            {"_filter_column": M2M, "_filter_op": op, "_filter_value": "1"}
        )
    )
    assert response.status_code == 400
    assert "cannot be used with a related table" in response.text


async def test_m2m_filter_form_hidden_args_json(ds_client):
    response = await ds_client.get(
        f"/fixtures/roadside_attractions.json?{M2M}=1&_facet=name"
        "&_extra=form_hidden_args"
    )
    assert response.json()["form_hidden_args"] == [
        ["_facet", "name"],
        ["_extra", "form_hidden_args"],
    ]


def _relation_options(html):
    form = _filter_form(html)
    select = form.select_one("select[name=_filter_column]")
    group = select.select_one("optgroup")
    if group is None:
        return []
    return [
        (o["value"], o.string, o.get("data-m2m-autocomplete"))
        for o in group.select("option")
    ]


async def test_m2m_filter_form_relationship_options(m2m_ds):
    response = await m2m_ds.client.get("/data/people")
    assert response.status_code == 200
    # Displayed relationships first, then the others the filter accepts.
    # secret_tags cannot be seen, so it is not offered.
    assert _relation_options(response.text) == [
        (
            "_m2m.follows.followed_id",
            "people (followed_id) (via follows)",
            "/data/people/-/autocomplete",
        ),
        (
            "_m2m.follows.follower_id",
            "people (follower_id) (via follows)",
            "/data/people/-/autocomplete",
        ),
        ("_m2m.people_tags", "tags (via people_tags)", "/data/tags/-/autocomplete"),
        ("_m2m.credits.role_id", "roles (via credits)", "/data/roles/-/autocomplete"),
        ("_m2m.credits.tag_id", "tags (via credits)", "/data/tags/-/autocomplete"),
    ]
    # Each of these works as a filter
    for value, _, _ in _relation_options(response.text):
        filtered = await m2m_ds.client.get(f"/data/people.json?{value}=1")
        assert filtered.status_code == 200, value
    # Labels come from the other table
    response = await m2m_ds.client.get(
        "/data/people?_m2m.people_tags=2&_m2m.credits.role_id=1"
    )
    assert [row[1:] for row in _filter_form_rows(response.text)] == [
        ("_m2m.people_tags", "exact", "2", "blue"),
        ("_m2m.credits.role_id", "exact", "1", "writer"),
        ("", "exact", "", None),
    ]


async def test_m2m_filter_form_permissions():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "tables": {
                        "movie_actors": {"allow": False},
                        "studios": {"allow": False},
                    }
                }
            }
        },
    )
    db = ds.add_memory_database("test_m2m_filter_form_perms", name="data")
    await db.execute_write_script(DISPLAY_SCHEMA)
    await ds.invoke_startup()
    response = await ds.client.get("/data/movies")
    options = {value: url for value, _, url in _relation_options(response.text)}
    # No view-table on the junction: not offered, and not accepted
    assert "_m2m.movie_actors" not in options
    assert (await ds.client.get("/data/movies?_m2m.movie_actors=1")).status_code == 400
    # The junction can be seen but the other table cannot: the filter still
    # works, so it is offered, but without a search of the hidden table
    assert "_m2m.movie_studios" in options
    assert options["_m2m.movie_studios"] is None
    assert options["_m2m.movie_genres"] == "/data/genres/-/autocomplete"
    response = await ds.client.get("/data/movies?_m2m.movie_studios=1")
    assert response.status_code == 200
    # No label is leaked for the hidden table
    assert _filter_form_rows(response.text)[0][1:] == (
        "_m2m.movie_studios",
        "exact",
        "1",
        None,
    )
    assert "Fox" not in response.text


async def test_m2m_filter_form_views_and_no_relationships(movies_ds):
    for path in ("/data/movies_view", "/data/reviews"):
        response = await movies_ds.client.get(path)
        assert response.status_code == 200
        assert _relation_options(response.text) == []
        assert "filter-op-options" not in response.text


@pytest_asyncio.fixture
async def m2m_ds():
    ds = Datasette(
        memory=True,
        config={"databases": {"data": {"tables": {"secret_tags": {"allow": False}}}}},
    )
    db = ds.add_memory_database("test_m2m", name="data")
    await db.execute_write_script("""
        create table people (id integer primary key, name text);
        create table tags (id integer primary key, name text);
        create table roles (id integer primary key, name text);
        -- A junction table with no declared column types
        create table people_tags (
            person_id references people(id),
            tag_id references tags(id)
        );
        -- A junction table with two foreign keys to other tables
        create table credits (
            person_id integer references people(id),
            tag_id integer references tags(id),
            role_id integer references roles(id)
        );
        -- A junction table connecting people to people
        create table follows (
            follower_id integer references people(id),
            followed_id integer references people(id)
        );
        create table secret_tags (
            person_id integer references people(id),
            tag_id integer references tags(id)
        );
        insert into people values (1, 'alice'), (2, 'bob'), (3, 'carol');
        insert into tags values (1, 'red'), (2, 'blue');
        insert into roles values (1, 'writer'), (2, 'editor');
        insert into people_tags values (1, 1), (2, 1), (2, 2), (3, '2');
        insert into credits values (1, 1, 1), (2, 1, 2), (3, 2, 2);
        insert into follows values (1, 2), (3, 2), (2, 1);
        insert into secret_tags values (1, 2);
    """)
    await ds.invoke_startup()
    return ds


async def _names(ds, qs):
    response = await ds.client.get(f"/data/people.json?_sort=id&{qs}")
    assert response.status_code == 200, response.text
    return [row["name"] for row in response.json()["rows"]]


async def test_m2m_untyped_junction_columns(m2m_ds):
    # tag_id has no affinity and holds both 2 and '2'
    assert await _names(m2m_ds, "_m2m.people_tags=1") == ["alice", "bob"]
    assert await _names(m2m_ds, "_m2m.people_tags=2") == ["bob", "carol"]
    assert await _names(m2m_ds, "_m2m.people_tags__not=2") == ["alice"]
    assert await _names(m2m_ds, "_m2m.people_tags__in=2") == ["bob", "carol"]


async def test_m2m_junction_with_several_other_foreign_keys(m2m_ds):
    response = await m2m_ds.client.get("/data/people.json?_m2m.credits=1")
    assert response.status_code == 400
    assert response.json()["error"] == (
        "Invalid _m2m: credits has 2 foreign keys to other tables, specify "
        "which one to use: _m2m.credits.role_id, _m2m.credits.tag_id"
    )
    assert await _names(m2m_ds, "_m2m.credits.role_id=2") == ["bob", "carol"]
    assert await _names(m2m_ds, "_m2m.credits.tag_id=1") == ["alice", "bob"]


async def test_m2m_self_referential_junction(m2m_ds):
    # Needs the column, because both foreign keys point at people
    response = await m2m_ds.client.get("/data/people.json?_m2m.follows=2")
    assert response.status_code == 400
    # People who follow bob
    assert await _names(m2m_ds, "_m2m.follows.followed_id=2") == ["alice", "carol"]
    # People bob follows
    assert await _names(m2m_ds, "_m2m.follows.follower_id=2") == ["alice"]


def _through_qs(**kwargs):
    return "_through=" + urllib.parse.quote(json.dumps(kwargs))


@pytest.mark.parametrize("format_", ("", ".json", ".csv"))
async def test_through_redirects_to_m2m(ds_client, format_):
    # ?_through= is rewritten to the ?_m2m. filter, keeping the other
    # arguments in order
    path = f"/fixtures/roadside_attractions{format_}"
    response = await ds_client.get(
        f"{path}?_sort=name&"
        + _through_qs(
            table="roadside_attraction_characteristics",
            column="characteristic_id",
            value="1",
        )
        + "&_size=1"
    )
    assert response.status_code == 302
    assert response.headers["location"] == (
        f"{path}?_sort=name"
        "&_m2m.roadside_attraction_characteristics.characteristic_id=1&_size=1"
    )
    # Which gives the same rows as before
    response = await ds_client.get(
        response.headers["location"].replace("_size=1", "_size=10")
    )
    assert response.status_code == 200
    if format_ == ".json":
        # Sorted by name
        assert [row["pk"] for row in response.json()["rows"]] == [4, 3]


async def test_through_redirect_values_and_repeats(ds_client):
    junction = "roadside_attraction_characteristics"
    response = await ds_client.get(
        "/fixtures/roadside_attractions.json?"
        + _through_qs(table=junction, column="characteristic_id", value=1)
        + "&"
        + _through_qs(table=junction, column="characteristic_id", value=2.5)
    )
    assert response.status_code == 302
    assert response.headers["location"] == (
        "/fixtures/roadside_attractions.json"
        f"?_m2m.{junction}.characteristic_id=1"
        f"&_m2m.{junction}.characteristic_id=2.5"
    )


@pytest.mark.parametrize(
    "value,reason",
    (
        ("{", "it is not valid JSON"),
        ("[]", "it is not a JSON object"),
        ('"x"', "it is not a JSON object"),
        ('{"table": "t", "column": "c"}', "it needs table, column and value keys"),
        ('{"table": "t", "value": "1"}', "it needs table, column and value keys"),
        ('{"table": 1, "column": "c", "value": "1"}', "table must be a string"),
        ('{"table": "t", "column": "", "value": "1"}', "column must be a string"),
        (
            '{"table": "t", "column": "c", "value": null}',
            "value must be a string or a number",
        ),
        (
            '{"table": "t", "column": "c", "value": true}',
            "value must be a string or a number",
        ),
        (
            '{"table": "t", "column": "c", "value": [1]}',
            "value must be a string or a number",
        ),
    ),
)
async def test_through_redirect_errors(ds_client, value, reason):
    for path in (
        "/fixtures/roadside_attractions.json",
        # Syntactic: the same for a table that does not exist
        "/fixtures/no_such_table.json",
    ):
        response = await ds_client.get(path + "?_through=" + urllib.parse.quote(value))
        assert response.status_code == 400
        assert response.json()["error"] == (
            f"Invalid ?_through={value}: {reason}. ?_through= has been "
            "replaced by ?_m2m.<table>.<column>=<value>"
        )


async def test_through_redirect_awkward_names():
    ds = Datasette(memory=True)
    db = ds.add_memory_database(f"through_{uuid.uuid4().hex}", name="data")
    await db.execute_write_script("""
        create table posts (id integer primary key, title text);
        create table tags (id integer primary key, name text);
        create table [post.tags] (
            post_id integer references posts(id),
            tag_id integer references tags(id)
        );
        create table [post tags/%] (
            post_id integer references posts(id),
            [tag.id] integer references tags(id)
        );
        create table post_tags (
            post_id integer references posts(id),
            tag__in integer references tags(id)
        );
        insert into posts values (1, 'One'), (2, 'Two');
        insert into tags values (1, 'red'), (2, 'blue');
        insert into [post.tags] values (1, 1), (2, 2);
        insert into [post tags/%] values (1, 2), (2, 1);
        insert into post_tags values (1, 1), (2, 2);
    """)
    await ds.invoke_startup()
    for table, column, expected_key, expected_pks in (
        # Full stops are tilde-encoded, as ?_m2m. expects
        ("post.tags", "tag_id", "_m2m.post~2Etags.tag_id", [2]),
        ("post tags/%", "tag.id", "_m2m.post+tags~2F~25.tag~2Eid", [1]),
        # A column that ends in a lookup suffix gets an explicit __exact
        ("post_tags", "tag__in", "_m2m.post_tags.tag__in__exact", [2]),
    ):
        response = await ds.client.get(
            "/data/posts.json?" + _through_qs(table=table, column=column, value="2")
        )
        assert response.status_code == 302, response.text
        location = response.headers["location"]
        query = urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query)
        assert query == [(expected_key, "2")]
        response = await ds.client.get(location)
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()["rows"]] == expected_pks


async def test_through_redirect_reveals_nothing(m2m_ds):
    # The rewrite does not look at the schema or permissions: a denied
    # junction table, a missing one and a missing table all redirect, and
    # the ?_m2m. filter then gives its usual errors
    for table in ("secret_tags", "no_such_table"):
        response = await m2m_ds.client.get(
            "/data/people.json?" + _through_qs(table=table, column="tag_id", value="2")
        )
        assert response.status_code == 302
        assert response.headers["location"] == (
            f"/data/people.json?_m2m.{table}.tag_id=2"
        )
    denied = await m2m_ds.client.get("/data/people.json?_m2m.secret_tags.tag_id=2")
    missing = await m2m_ds.client.get("/data/people.json?_m2m.no_such_table.tag_id=2")
    assert denied.status_code == missing.status_code == 400
    assert denied.json()["error"] == missing.json()["error"].replace(
        "no_such_table", "secret_tags"
    )
    response = await m2m_ds.client.get(
        "/data/no_such_table.json?" + _through_qs(table="t", column="c", value="1")
    )
    assert response.status_code == 302


async def test_m2m_denied_junction_table_looks_like_missing_table(m2m_ds):
    # GHSA-53fc-rhfg-h7qp issue 3 was an oracle over a denied table through
    # ?_through=. A denied junction table must give exactly the same error
    # as one that does not exist.
    assert (await m2m_ds.client.get("/data/secret_tags.json")).status_code == 403
    denied = await m2m_ds.client.get("/data/people.json?_m2m.secret_tags=2")
    missing = await m2m_ds.client.get("/data/people.json?_m2m.no_such_table=2")
    assert denied.status_code == missing.status_code == 400
    assert denied.json()["error"] == missing.json()["error"].replace(
        "no_such_table", "secret_tags"
    )
    # And it is never offered as a facet
    response = await m2m_ds.client.get("/data/people.json?_extra=suggested_facets")
    names = [f["name"] for f in response.json()["suggested_facets"]]
    assert "secret_tags" not in names
    facet = await m2m_ds.client.get("/data/people.json?_facet_m2m=secret_tags")
    assert facet.status_code == 400


async def test_m2m_facet(ds_client):
    response = await ds_client.get(
        "/fixtures/roadside_attractions.json?_facet_m2m=roadside_attraction_characteristics"
        "&_extra=facet_results"
    )
    facet = response.json()["facet_results"]["results"][
        "roadside_attraction_characteristics"
    ]
    assert facet["type"] == "m2m"
    assert facet["truncated"] is False
    assert (
        facet["toggle_url"]
        == "/fixtures/roadside_attractions.json?_extra=facet_results"
    )
    assert [
        (v["value"], v["label"], v["count"], v["selected"]) for v in facet["results"]
    ] == [(2, "Paranormal", 3, False), (1, "Museum", 2, False)]
    assert facet["results"][1]["toggle_url"].endswith(f"&{M2M}=1")

    # Follow the Museum link: the facet now shows it as selected
    response = await ds_client.get(_path(facet["results"][1]["toggle_url"]))
    data = response.json()
    assert [row["pk"] for row in data["rows"]] == [3, 4]
    facet = data["facet_results"]["results"]["roadside_attraction_characteristics"]
    assert [(v["label"], v["count"], v["selected"]) for v in facet["results"]] == [
        ("Museum", 2, True),
        ("Paranormal", 1, False),
    ]
    # And the selected value's link removes the filter again
    assert M2M not in facet["results"][0]["toggle_url"]


async def test_m2m_facet_explicit_column_and_untyped(m2m_ds):
    response = await m2m_ds.client.get(
        "/data/people.json?_facet_m2m=credits.role_id&_facet_m2m=people_tags"
        "&_extra=facet_results"
    )
    results = response.json()["facet_results"]["results"]
    assert [
        (v["label"], v["count"]) for v in results["credits.role_id"]["results"]
    ] == [
        ("editor", 2),
        ("writer", 1),
    ]
    # The '2' stored as text is a separate value in an untyped column, but
    # each link still finds every matching row
    people_tags = results["people_tags"]["results"]
    assert [(v["value"], v["count"]) for v in people_tags] == [(1, 2), (2, 1), ("2", 1)]
    for value in people_tags:
        linked = await m2m_ds.client.get(_path(value["toggle_url"]))
        assert len(linked.json()["rows"]) >= value["count"]


async def test_m2m_facet_from_config():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "tables": {
                        "people": {
                            "facets": [{"m2m": "people_tags"}],
                        }
                    }
                }
            }
        },
    )
    db = ds.add_memory_database("test_m2m_config", name="data")
    await db.execute_write_script("""
        create table people (id integer primary key, name text);
        create table tags (id integer primary key, name text);
        create table people_tags (
            person_id integer references people(id),
            tag_id integer references tags(id)
        );
        insert into people values (1, 'alice'), (2, 'bob');
        insert into tags values (1, 'red');
        insert into people_tags values (1, 1), (2, 1);
    """)
    await ds.invoke_startup()
    response = await ds.client.get("/data/people.json?_extra=facet_results")
    facet = response.json()["facet_results"]["results"]["people_tags"]
    assert facet["hideable"] is False
    assert [(v["label"], v["count"]) for v in facet["results"]] == [("red", 2)]


async def _restricted_junction_ds(facets):
    # A public posts table whose configured facet goes through a junction
    # table that only root can view
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "tables": {
                        "posts": {"facets": facets},
                        "post_tags": {"allow": {"id": "root"}},
                    }
                }
            }
        },
    )
    db = ds.add_memory_database(f"restricted_{uuid.uuid4().hex}", name="data")
    await db.execute_write_script("""
        create table posts (id integer primary key, title text);
        create table tags (id integer primary key, name text);
        create table post_tags (
            post_id integer not null references posts(id),
            tag_id integer not null references tags(id),
            primary key (post_id, tag_id)
        );
        insert into posts values (1, 'One'), (2, 'Two');
        insert into tags values (1, 'red'), (2, 'green');
        insert into post_tags values (1, 1), (1, 2), (2, 1);
    """)
    await ds.invoke_startup()
    return ds


async def test_m2m_configured_facet_through_junction_actor_cannot_view():
    ds = await _restricted_junction_ds([{"m2m": "post_tags"}, {"m2m": "no_such_table"}])
    root = {"ds_actor": ds.client.actor_cookie({"id": "root"})}
    # Root sees the facet. The one through a missing table is left out.
    response = await ds.client.get(
        "/data/posts.json?_extra=facet_results", cookies=root
    )
    assert response.status_code == 200
    assert list(response.json()["facet_results"]["results"]) == ["post_tags"]
    # Anonymous visitors get the page, without the facet or any mention of
    # the junction table
    for path in (
        "/data/posts.json?_extra=facet_results,suggested_facets,facets_timed_out",
        "/data/posts",
    ):
        response = await ds.client.get(path)
        assert response.status_code == 200, response.text
        assert "post_tags" not in response.text
        assert "no_such_table" not in response.text
    data = (
        await ds.client.get("/data/posts.json?_extra=facet_results,suggested_facets")
    ).json()
    assert data["facet_results"]["results"] == {}
    assert data["suggested_facets"] == []
    # Asking for it in the query string is exactly like asking for a table
    # that does not exist
    denied = await ds.client.get("/data/posts.json?_facet_m2m=post_tags")
    missing = await ds.client.get("/data/posts.json?_facet_m2m=no_such_table")
    assert denied.status_code == missing.status_code == 400
    assert denied.json()["error"] == missing.json()["error"].replace(
        "no_such_table", "post_tags"
    )
    # ?_m2m. filters keep their existing behaviour: the same 400 as a
    # missing table
    denied = await ds.client.get("/data/posts.json?_m2m.post_tags=1")
    missing = await ds.client.get("/data/posts.json?_m2m.no_such_table=1")
    assert denied.status_code == missing.status_code == 400
    assert denied.json()["error"] == missing.json()["error"].replace(
        "no_such_table", "post_tags"
    )


@pytest.mark.parametrize(
    "config_facets,qs,expected_name",
    (
        ([{"m2m": "post_tags"}], "", "post_tags"),
        ([{"m2m": {"table": "post_tags"}}], "", "post_tags"),
        (
            [{"m2m": {"table": "post_tags", "column": "tag_id"}}],
            "",
            "post_tags.tag_id",
        ),
        ([], "&_facet_m2m=post_tags", "post_tags"),
        ([], "&_facet_m2m=post_tags.tag_id", "post_tags.tag_id"),
        (
            [],
            "&_facet_m2m=" + urllib.parse.quote(json.dumps({"table": "post_tags"})),
            "post_tags",
        ),
    ),
)
async def test_m2m_facet_config_forms(config_facets, qs, expected_name):
    # suggest() and facet_results() accept the same forms
    ds = await _restricted_junction_ds(config_facets)
    root = {"ds_actor": ds.client.actor_cookie({"id": "root"})}
    response = await ds.client.get(
        "/data/posts.json?_extra=facet_results,suggested_facets" + qs,
        cookies=root,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    facet = data["facet_results"]["results"][expected_name]
    assert [(v["label"], v["count"]) for v in facet["results"]] == [
        ("red", 2),
        ("green", 1),
    ]
    # Not suggested, since it is already shown
    assert [f for f in data["suggested_facets"] if f["type"] == "m2m"] == []
    response = await ds.client.get("/data/posts?" + qs.lstrip("&"), cookies=root)
    assert response.status_code == 200


async def test_m2m_facet_suggested(ds_client):
    response = await ds_client.get(
        "/fixtures/roadside_attractions.json?_extra=suggested_facets"
    )
    assert {
        "name": "roadside_attraction_characteristics",
        "type": "m2m",
        "toggle_url": "http://localhost/fixtures/roadside_attractions.json"
        "?_extra=suggested_facets&_facet_m2m=roadside_attraction_characteristics",
    } in response.json()["suggested_facets"]
    # Not suggested once it is enabled
    response = await ds_client.get(
        "/fixtures/roadside_attractions.json?_extra=suggested_facets"
        "&_facet_m2m=roadside_attraction_characteristics"
    )
    assert "m2m" not in [f.get("type") for f in response.json()["suggested_facets"]]


async def test_m2m_facet_html(ds_client):
    response = await ds_client.get(
        "/fixtures/roadside_attractions?_facet_m2m=roadside_attraction_characteristics"
    )
    assert response.status_code == 200
    assert '<span class="facet-info-type">m2m</span>' in response.text
    assert ">Paranormal</a>" in response.text


def _m2m_suggestions(data):
    return [f["name"] for f in data["suggested_facets"] if f["type"] == "m2m"]


@pytest.mark.parametrize("timed_out", (True, False))
async def test_m2m_facet_timeout(movies_ds, monkeypatch, timed_out):
    extras = "_extra=facet_results,facets_timed_out,suggested_facets"
    # genre 1 is shared by two movies, so movie_genres is suggested
    data = (await movies_ds.client.get("/data/movies.json?" + extras)).json()
    assert "movie_genres" in _m2m_suggestions(data)
    original_execute = movies_ds.execute
    m2m_facet_sql = []

    async def execute(db_name, sql, *args, **kwargs):
        # The SQL of the m2m facet and of its suggestions
        if "count(distinct j." in sql:
            m2m_facet_sql.append(sql)
            if timed_out:
                raise QueryInterrupted(None, sql, {})
            raise sqlite3.OperationalError("no such thing")
        return await original_execute(db_name, sql, *args, **kwargs)

    monkeypatch.setattr(movies_ds, "execute", execute)
    # A suggestion that times out or fails is left out
    data = (await movies_ds.client.get("/data/movies.json?" + extras)).json()
    assert m2m_facet_sql
    assert _m2m_suggestions(data) == []
    if timed_out:
        # A facet that times out is listed in facets_timed_out
        response = await movies_ds.client.get(
            "/data/movies.json?_facet_m2m=movie_genres&" + extras
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["facets_timed_out"] == ["movie_genres"]
        assert "movie_genres" not in data["facet_results"]["results"]
        assert _m2m_suggestions(data) == []
        html = (await movies_ds.client.get("/data/movies?_facet_m2m=movie_genres")).text
        assert "These facets timed out: movie_genres" in html


# ---------------------------------------------------------------------------
# Displaying many-to-many relationships on table and row pages
# ---------------------------------------------------------------------------


def _write_token(ds, actor_id="root", permissions=None):
    to_sign = {"a": actor_id, "token": "dstok", "t": int(time.time())}
    if permissions:
        to_sign["_r"] = {"a": permissions}
    return "dstok_{}".format(ds.sign(to_sign, namespace="token"))


def _headers(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


DISPLAY_SCHEMA = """
    create table movies (id integer primary key, title text);
    create table actors (id integer primary key, name text);
    create table genres (id integer primary key, name text);
    create table studios (id integer primary key, name text);
    -- Composite primary key with a payload column
    create table movie_actors (
        movie_id integer references movies(id),
        actor_id integer references actors(id),
        role text,
        primary key (movie_id, actor_id)
    );
    -- Two columns and nothing else, a rowid table
    create table movie_genres (
        movie_id integer references movies(id),
        genre_id integer references genres(id)
    );
    -- Two columns plus an integer primary key
    create table movie_studios (
        id integer primary key,
        movie_id integer references movies(id),
        studio_id integer references studios(id)
    );
    -- Not a junction table: it has a body
    create table reviews (
        id integer primary key,
        movie_id integer references movies(id),
        actor_id integer references actors(id),
        body text
    );
    -- Not a junction table: three foreign keys
    create table credits (
        movie_id integer references movies(id),
        actor_id integer references actors(id),
        studio_id integer references studios(id)
    );
    -- Self-referential
    create table related_movies (
        movie_id integer references movies(id),
        related_id integer references movies(id),
        primary key (movie_id, related_id)
    );
    -- A junction with a NOT NULL payload column
    create table movie_awards (
        movie_id integer references movies(id),
        genre_id integer references genres(id),
        year integer not null,
        primary key (movie_id, genre_id)
    );
    create view movies_view as select * from movies;
    insert into movies values (1, 'Alien'), (2, 'Brazil'), (3, 'Cube');
    insert into actors values (1, 'Ann'), (2, 'Bo'), (3, 'Cy'), (4, 'Di'),
        (5, 'Ed'), (6, 'Flo'), (7, 'Gus');
    insert into genres values (1, 'Horror'), (2, 'Comedy');
    insert into studios values (1, 'Fox');
    insert into movie_actors values (1, 1, 'lead'), (1, 2, null), (1, 3, null),
        (1, 4, null), (1, 5, null), (1, 6, null), (1, 7, null), (2, 1, null);
    insert into movie_genres values (1, 1), (2, 2), (2, 1);
    insert into movie_studios values (1, 1, 1);
    insert into reviews values (1, 1, 1, 'Great');
    insert into credits values (1, 1, 1);
    insert into related_movies values (1, 2), (1, 3), (3, 1);
"""


@pytest_asyncio.fixture
async def movies_ds():
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_display", name="data")
    await db.execute_write_script(DISPLAY_SCHEMA)
    await ds.invoke_startup()
    return ds


class _Request:
    actor = None

    def __init__(self):
        self.args = {}


async def _displayed_names(ds, table):
    return [
        d.name
        for d in await displayed_m2m_relations_for_table(ds, _Request(), "data", table)
    ]


async def test_m2m_detection_heuristic(movies_ds):
    assert await _displayed_names(movies_ds, "movies") == [
        "movie_actors",
        "movie_awards",
        "movie_genres",
        "movie_studios",
        "related_movies.related_id",
        "related_movies.movie_id",
    ]
    # The other direction works too
    assert await _displayed_names(movies_ds, "actors") == ["movie_actors"]
    # Views and tables with no relationships
    assert await _displayed_names(movies_ds, "movies_view") == []
    assert await _displayed_names(movies_ds, "reviews") == []


EXTRA_COLUMNS_SCHEMA = """
create table people (id integer primary key, name text);
create table releases (id integer primary key, name text);
-- Three extra columns: still a junction table
create table credits (
    id integer primary key,
    person_id integer references people(id),
    release_id integer references releases(id),
    job text, department text, credited integer
);
-- Four: a table of assets in its own right, with an uploader and a release
create table assets (
    id integer primary key,
    uploader integer references people(id),
    release integer references releases(id),
    name text, url text, size integer, content_type text
);
create unique index credits_pair on credits (person_id, release_id);
create unique index assets_pair on assets (uploader, release);
insert into people values (1, 'Ada');
insert into releases values (1, 'v1.0');
insert into credits values (1, 1, 1, 'Author', 'Code', 1);
insert into assets values (1, 1, 1, 'app.tar.gz', 'https://example.com/a', 10, 'x');
"""


async def test_m2m_detection_skips_tables_with_four_extra_columns():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_m2m_extra_columns_cutoff", name="data")
    await db.execute_write_script(EXTRA_COLUMNS_SCHEMA)
    await ds.invoke_startup()
    assert await _displayed_names(ds, "people") == ["credits"]
    assert await _displayed_names(ds, "releases") == ["credits"]
    # On the row page assets is a table that points at the row instead
    soup = Soup((await ds.client.get("/data/people/1")).text, "html.parser")
    assert [d["data-m2m"] for d in soup.select("[data-m2m-junction]")] == ["credits"]
    assets = soup.select_one('.row-m2m-reference[data-referenced-by="assets"]')
    assert " ".join(assets.h3.text.split()) == "assets where uploader = this 1 total"
    assert [a.text for a in assets.select("a.m2m-item")] == ["app.tar.gz"]


async def test_m2m_configured_table_with_four_extra_columns():
    # Configuration can still name a table with more extra columns
    ds = Datasette(
        memory=True,
        config={"databases": {"data": {"tables": {"people": {"m2m": ["assets"]}}}}},
    )
    db = ds.add_memory_database("test_m2m_extra_columns_configured", name="data")
    await db.execute_write_script(EXTRA_COLUMNS_SCHEMA)
    await ds.invoke_startup()
    assert await _displayed_names(ds, "people") == ["assets"]


async def test_m2m_detection_config():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "tables": {
                        "movies": {
                            "m2m": [
                                {"name": "reviews.actor_id", "label": "Reviewers"},
                                "movie_genres",
                                "nope",
                            ]
                        },
                        "actors": {"m2m": False},
                    }
                }
            }
        },
    )
    db = ds.add_memory_database("test_m2m_display_config", name="data")
    await db.execute_write_script(DISPLAY_SCHEMA)
    await ds.invoke_startup()
    displayed = await displayed_m2m_relations_for_table(
        ds, _Request(), "data", "movies"
    )
    assert [(d.name, d.label) for d in displayed] == [
        ("reviews.actor_id", "Reviewers"),
        ("movie_genres", "genres"),
    ]
    assert await _displayed_names(ds, "actors") == []


async def test_m2m_detection_permissions():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "tables": {
                        "movie_actors": {"allow": False},
                        "studios": {"allow": False},
                    }
                }
            }
        },
    )
    db = ds.add_memory_database("test_m2m_display_perms", name="data")
    await db.execute_write_script(DISPLAY_SCHEMA)
    await ds.invoke_startup()
    names = await _displayed_names(ds, "movies")
    # No view-table on the junction, or on the other table
    assert "movie_actors" not in names
    assert "movie_studios" not in names
    assert "movie_genres" in names


LOOSE_SCHEMA = """
    create table movies (id integer primary key, title text);
    create table users (id integer primary key, name text);
    create table genres (id integer primary key, name text);
    create table movie_genres (
        movie_id integer references movies(id),
        genre_id integer references genres(id),
        primary key (movie_id, genre_id)
    );
    -- Two foreign keys, but rows with data of their own
    create table reviews (
        id integer primary key,
        movie_id integer references movies(id),
        user_id integer references users(id),
        stars integer
    );
    create index reviews_movie on reviews(movie_id);
    create index reviews_user on reviews(user_id);
    -- The same, with no index on its foreign keys
    create table ratings (
        id integer primary key,
        movie_id integer references movies(id),
        user_id integer references users(id),
        score integer
    );
    -- A tree: a foreign key to itself is not a link
    create table categories (
        id integer primary key,
        parent_id integer references categories(id),
        movie_id integer references movies(id),
        name text
    );
    create index categories_movie on categories(movie_id);
    insert into movies values (1, 'Alien'), (2, 'Brazil');
    insert into users values (1, 'Ann'), (2, 'Bo');
    insert into genres values (1, 'Horror');
    insert into movie_genres values (1, 1);
    insert into reviews values (1, 1, 1, 4), (2, 1, 2, 5), (3, 2, 1, 1);
    insert into ratings values (1, 1, 1, 3);
"""


async def _loose_ds(config=None):
    ds = Datasette(memory=True, config=config)
    ds.root_enabled = True
    db = ds.add_memory_database(f"test_m2m_loose_{time.monotonic_ns()}", name="data")
    await db.execute_write_script(LOOSE_SCHEMA)
    await ds.invoke_startup()
    return ds


async def _count(ds, table):
    return (
        await ds.get_database("data").execute(f"select count(*) from {table}")
    ).first()[0]


async def test_m2m_detection_repeatable_junction_has_no_link_editing():
    ds = await _loose_ds()
    root = _write_token(ds)
    # reviews is detected, ratings (no index) and categories (a tree) are not
    response = await ds.client.get(
        "/data/movies/1.json?_extra=m2m", headers=_headers(root)
    )
    m2m = response.json()["m2m"]
    assert list(m2m) == ["movie_genres", "reviews"]
    reviews = m2m["reviews"]
    assert reviews["junction_kind"] == "repeatable"
    assert (reviews["can_add"], reviews["can_remove"], reviews["can_update"]) == (
        False,
        False,
        False,
    )
    assert reviews["rows"]["1"]["total"] == 2
    genres = m2m["movie_genres"]
    assert genres["junction_kind"] == "plain"
    assert genres["can_add"] and genres["can_remove"]
    # The other direction
    response = await ds.client.get("/data/users.json?_extra=m2m")
    assert list(response.json()["m2m"]) == ["reviews"]
    # Filtering works for all of them
    for qs in ("_m2m.reviews=2", "_m2m.ratings=1"):
        response = await ds.client.get(f"/data/movies.json?{qs}&_shape=array")
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()] == [1]
    # The table page shows the column, with no editing
    html = (await ds.client.get("/data/movies", headers=_headers(root))).text
    soup = Soup(html, "html.parser")
    th = soup.select_one('th[data-m2m="reviews"]')
    assert th["data-m2m-can-add"] == "0"
    assert th["data-m2m-can-remove"] == "0"
    columns = json.loads(soup.select_one("script.datasette-m2m-columns").string)
    reviews_column = next(c for c in columns if c["name"] == "reviews")
    assert reviews_column["junction_kind"] == "repeatable"
    assert not reviews_column["can_add"]


async def test_m2m_write_refuses_repeatable_junction_relationship():
    ds = await _loose_ds()
    for name in ("reviews", "ratings"):
        response = await _post_m2m(ds, f"/data/movies/1/-/m2m/{name}", {"add": [2]})
        assert response.status_code == 400, response.text
        error = response.json()["errors"][0]
        assert error.startswith(
            f"Cannot edit links through {name}: it is a repeatable junction table"
        )
        assert f"list {name} in the m2m configuration for movies" in error
    assert await _count(ds, "reviews") == 3
    # Deleting a row cannot delete its reviews either
    response = await _delete(ds, "/data/movies/1/-/delete", {"delete_m2m": ["reviews"]})
    assert response.status_code == 400
    assert response.json()["errors"][0].startswith(
        "Cannot delete links through reviews: it is a repeatable junction table"
    )
    assert await _count(ds, "reviews") == 3


async def test_m2m_configured_repeatable_junction_relationship_is_editable():
    ds = await _loose_ds(
        {"databases": {"data": {"tables": {"movies": {"m2m": ["reviews"]}}}}}
    )
    root = _headers(_write_token(ds))
    response = await ds.client.get("/data/movies/1.json?_extra=m2m", headers=root)
    reviews = response.json()["m2m"]["reviews"]
    assert reviews["junction_kind"] == "repeatable"
    assert reviews["can_add"] and reviews["can_remove"] and reviews["can_update"]
    response = await _post_m2m(ds, "/data/movies/2/-/m2m/reviews", {"add": [2]})
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 1
    # Still read-only on users, where it is not configured
    response = await ds.client.get("/data/users/1.json?_extra=m2m", headers=root)
    assert response.json()["m2m"]["reviews"]["can_add"] is False
    response = await _post_m2m(ds, "/data/users/1/-/m2m/reviews", {"remove": [1]})
    assert response.status_code == 400


async def _m2m_extra(ds, path):
    response = await ds.client.get(path)
    assert response.status_code == 200, response.text
    return response.json()["m2m"]


async def test_m2m_extra_table_json(movies_ds):
    m2m = await _m2m_extra(movies_ds, "/data/movies.json?_extra=m2m")
    actors = m2m["movie_actors"]
    assert {k: v for k, v in actors.items() if k != "rows"} == {
        "name": "movie_actors",
        "label": "actors",
        "junction": "movie_actors",
        "junction_url": "/data/movie_actors",
        "table": "actors",
        "column": "actor_id",
        "other_column": "id",
        "near_column": "movie_id",
        "label_column": "name",
        "label_template": None,
        "can_add": False,
        "can_remove": False,
        "can_update": False,
        "can_create": False,
        "create_label_column": None,
        "other_column_is_pk": True,
        "autocomplete_url": "/data/actors/-/autocomplete",
        "extra_columns": [
            {
                "name": "role",
                "type": "TEXT",
                "notnull": False,
                "has_default": False,
                "default": None,
                "sqlite_type": "TEXT",
                "column_type": None,
                "autocomplete_url": None,
            }
        ],
        "unique_pair": True,
        "junction_kind": "extra_columns",
        "pill_columns": ["role"],
        "pill_columns_more": 0,
        "pill_columns_error": None,
        "timed_out": False,
        "error": None,
    }
    # Movie 1 has seven actors: five shown, highest key first, each with
    # the junction table's extra columns
    assert actors["rows"]["1"] == {
        "total": 7,
        "total_capped": False,
        "truncated": True,
        "items": [
            {
                "value": i,
                "label": label,
                "url": f"/data/actors/{i}",
                "links": [
                    {
                        "path": f"1,{i}",
                        "url": f"/data/movie_actors/1,{i}",
                        "through": {"role": None},
                    }
                ],
            }
            for i, label in ((7, "Gus"), (6, "Flo"), (5, "Ed"), (4, "Di"), (3, "Cy"))
        ],
        "url": "/data/actors?_m2m.movie_actors=1",
        "junction_rows_url": "/data/movie_actors?movie_id=1",
    }
    assert actors["rows"]["2"]["items"] == [
        {
            "value": 1,
            "label": "Ann",
            "url": "/data/actors/1",
            "links": [
                {
                    "path": "2,1",
                    "url": "/data/movie_actors/2,1",
                    "through": {"role": None},
                }
            ],
        }
    ]
    # A junction table with no extra columns: links have no "through"
    genres = m2m["movie_genres"]
    assert genres["extra_columns"] == []
    assert genres["unique_pair"] is False
    assert [
        (i["value"], i["label"], i["url"], [set(link) for link in i["links"]])
        for i in genres["rows"]["2"]["items"]
    ] == [
        (2, "Comedy", "/data/genres/2", [{"path", "url"}]),
        (1, "Horror", "/data/genres/1", [{"path", "url"}]),
    ]
    assert actors["rows"]["3"] == {
        "total": 0,
        "total_capped": False,
        "truncated": False,
        "items": [],
        "url": "/data/actors?_m2m.movie_actors=3",
        "junction_rows_url": "/data/movie_actors?movie_id=3",
    }
    # The "see all" link lists exactly those rows
    response = await movies_ds.client.get("/data/actors.json?_m2m.movie_actors=1")
    assert len(response.json()["rows"]) == 7

    # ?_m2m_size=
    m2m = await _m2m_extra(movies_ds, "/data/movies.json?_extra=m2m&_m2m_size=2")
    assert [i["value"] for i in m2m["movie_actors"]["rows"]["1"]["items"]] == [7, 6]
    # ?_nom2m=1
    assert await _m2m_extra(movies_ds, "/data/movies.json?_extra=m2m&_nom2m=1") == {}
    # ?_nom2m=0 and values that are not booleans leave them on
    for value in ("0", "false", "banana", ""):
        assert await _m2m_extra(
            movies_ds, f"/data/movies.json?_extra=m2m&_nom2m={value}"
        ), value
    # Not included unless asked for
    response = await movies_ds.client.get("/data/movies.json")
    assert "m2m" not in response.json()


async def test_m2m_self_referential_display(movies_ds):
    m2m = await _m2m_extra(movies_ds, "/data/movies.json?_extra=m2m")
    related = m2m["related_movies.related_id"]
    # Movie 1 lists movies 2 and 3 as related
    assert [i["label"] for i in related["rows"]["1"]["items"]] == ["Cube", "Brazil"]
    url = related["rows"]["1"]["url"]
    assert url == "/data/movies?_m2m.related_movies.movie_id=1"
    response = await movies_ds.client.get(url.replace("movies?", "movies.json?"))
    assert [r["id"] for r in response.json()["rows"]] == [2, 3]
    # The other direction: movies that list movie 1 as related
    reverse = m2m["related_movies.movie_id"]
    assert [i["label"] for i in reverse["rows"]["1"]["items"]] == ["Cube"]


async def test_m2m_count_cap(movies_ds, monkeypatch):
    monkeypatch.setattr(datasette.m2m, "M2M_COUNT_CAP", 3)
    m2m = await _m2m_extra(movies_ds, "/data/movies.json?_extra=m2m")
    entry = m2m["movie_actors"]["rows"]["1"]
    assert entry["total"] == 3
    assert entry["total_capped"] is True
    assert entry["truncated"] is True
    response = await movies_ds.client.get("/data/movies")
    assert ">3+ total</a>" in response.text


async def test_m2m_text_primary_keys():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_m2m_text_pks", name="data")
    await db.execute_write_script("""
        create table posts (slug text primary key, title text);
        create table tags (tag text primary key);
        create table post_tags (
            post_slug text references posts(slug),
            tag text references tags(tag),
            primary key (post_slug, tag)
        );
        insert into posts values ('1', 'One'), ('hello', 'Hello');
        insert into tags values ('a'), ('b'), ('10');
        insert into post_tags values ('1', 'a'), ('1', '10'), ('hello', 'b');
    """)
    await ds.invoke_startup()
    m2m = await _m2m_extra(ds, "/data/posts.json?_extra=m2m")
    rows = m2m["post_tags"]["rows"]
    assert [i["value"] for i in rows["1"]["items"]] == ["a", "10"]
    assert rows["1"]["items"][0]["url"] == "/data/tags/a"
    assert [i["value"] for i in rows["hello"]["items"]] == ["b"]
    # And from the other side
    m2m = await _m2m_extra(ds, "/data/tags.json?_extra=m2m")
    assert [i["value"] for i in m2m["post_tags"]["rows"]["10"]["items"]] == ["1"]


async def test_m2m_extra_row_json(movies_ds):
    m2m = await _m2m_extra(movies_ds, "/data/movies/1.json?_extra=m2m")
    entry = m2m["movie_actors"]["rows"]["1"]
    # Row pages show up to 20
    assert len(entry["items"]) == 7
    assert entry["truncated"] is False


async def test_m2m_timeout_does_not_break_page(movies_ds, monkeypatch):
    async def fake_fetch(*args, **kwargs):
        raise QueryInterrupted(None, "select 1", {})

    monkeypatch.setattr(datasette.m2m, "fetch_m2m_items", fake_fetch)
    response = await movies_ds.client.get("/data/movies")
    assert response.status_code == 200
    assert "timed out" in response.text
    m2m = await _m2m_extra(movies_ds, "/data/movies.json?_extra=m2m")
    assert m2m["movie_actors"]["timed_out"] is True
    assert m2m["movie_actors"]["rows"] == {}


@pytest.mark.parametrize(
    "path", ("/data/movies.json?_extra=m2m", "/data/movies/1.json?_extra=m2m")
)
@pytest.mark.parametrize(
    "size,error",
    (
        ("ten", "_m2m_size must be an integer"),
        ("1.5", "_m2m_size must be an integer"),
        ("-1", "_m2m_size must be a positive integer"),
    ),
)
async def test_m2m_size_errors(movies_ds, path, size, error):
    response = await movies_ds.client.get(f"{path}&_m2m_size={size}")
    assert response.status_code == 400, response.text
    assert response.json()["error"] == error


async def test_m2m_query_error_does_not_break_page(movies_ds, monkeypatch):
    async def fake_fetch(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(datasette.m2m, "fetch_m2m_items", fake_fetch)
    for path in ("/data/movies.json?_extra=m2m", "/data/movies/1.json?_extra=m2m"):
        m2m = await _m2m_extra(movies_ds, path)
        actors = m2m["movie_actors"]
        assert (actors["timed_out"], actors["error"], actors["rows"]) == (
            False,
            "database is locked",
            {},
        )
    # The pages show the error as the title of "timed out"
    expected = '<span class="m2m-timed-out" title="database is locked">timed out</span>'
    for path in ("/data/movies", "/data/movies/1"):
        response = await movies_ds.client.get(path)
        assert response.status_code == 200
        assert expected in response.text, path


async def test_m2m_underscore_column_names():
    ds = Datasette(memory=True)
    db = ds.add_memory_database(f"test_m2m_underscore_{uuid.uuid4().hex}", name="data")
    await db.execute_write_script("""
        -- A column whose name starts with _m2m. is an ordinary column
        create table posts (
            id integer primary key,
            title text,
            [_m2m.post_tags.through] text
        );
        -- The junction table points at a unique column that is not the
        -- primary key, and whose name starts with an underscore
        create table tags (id integer primary key, _slug text unique, name text);
        create table post_tags (
            post_id integer references posts(id),
            tag_slug text references tags(_slug),
            note text,
            primary key (post_id, tag_slug)
        );
        insert into posts values (1, 'One', 'mine');
        insert into tags values (1, 'red', 'Red');
        insert into post_tags values (1, 'red', 'hi');
    """)
    await ds.invoke_startup()
    m2m = await _m2m_extra(ds, "/data/posts/1.json?_extra=m2m")
    (item,) = m2m["post_tags"]["rows"]["1"]["items"]
    # A column starting with _ needs __exact, or it would be taken for a
    # special argument such as _sort
    assert (item["value"], item["url"]) == ("red", "/data/tags?_slug__exact=red")
    data = (await ds.client.get(item["url"].replace("?", ".json?"))).json()
    assert [row["name"] for row in data["rows"]] == ["Red"]
    response = await ds.client.get(
        "/data/posts.json?_m2m.post_tags=red&_extra=m2m_through&_nom2m=1"
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["rows"] == [{"id": 1, "title": "One", "_m2m.post_tags.through": "mine"}]
    assert data["m2m_through"] == {
        "relationship": "post_tags",
        "rows": {
            "1": {
                "links": [
                    {
                        "path": "1,red",
                        "url": "/data/post_tags/1,red",
                        "through": {"note": "hi"},
                    }
                ],
                "links_truncated": False,
            }
        },
    }


async def test_m2m_table_html(movies_ds):
    response = await movies_ds.client.get("/data/movies")
    assert response.status_code == 200
    html = response.text
    assert (
        '<th class="m2m-col m2m-col-movie_actors" scope="col" '
        'data-col-value="m2m:movie_actors" data-m2m="movie_actors"' in html
    )
    assert '<a class="m2m-via" href="/data/movie_actors">via movie_actors</a>' in html
    assert (
        '<td class="m2m-col m2m-col-movie_actors" data-m2m="movie_actors" '
        'data-row-path="1" data-m2m-total="7">'
    ) in html
    assert '<a class="m2m-item" href="/data/actors/7" data-value="7">Gus</a>' in html
    assert (
        '<a class="m2m-total" href="/data/actors?_m2m.movie_actors=1">7 total</a>'
        in html
    )
    assert 'class="datasette-m2m-columns"' in html
    # Not for views, or with ?_nom2m=1
    response = await movies_ds.client.get("/data/movies_view")
    assert "m2m-col" not in response.text
    response = await movies_ds.client.get("/data/movies?_nom2m=1")
    assert "m2m-col" not in response.text
    # CSV is unchanged
    response = await movies_ds.client.get("/data/movies.csv")
    assert response.text.splitlines()[0] == "id,title"


@pytest.mark.parametrize(
    "path",
    (
        "/data/movies.csv",
        "/data/movies.tsv",
        "/data/movies.csv?_extra=m2m",
        "/data/movies.csv?_extra=m2m&_stream=on",
        "/data/movies.tsv?_extra=m2m&_stream=on",
        "/data/movies.csv?_m2m.movie_actors=1&_extra=m2m_through",
        "/data/movies.csv?_m2m.movie_actors=1&_extra=m2m_through&_stream=on",
        "/data/movies.csv?_labels=on&_extra=m2m",
    ),
)
async def test_m2m_never_in_csv_or_tsv(movies_ds, path):
    # Many-to-many data is never included in CSV or TSV exports
    response = await movies_ds.client.get(path)
    assert response.status_code == 200, response.text
    lines = response.text.splitlines()
    assert lines[0].replace("\t", ",") == "id,title"
    for line in lines[1:]:
        assert len(line.replace("\t", ",").split(",")) == 2
    for name in (
        "movie_actors",
        "movie_genres",
        "related_movies",
        "_m2m",
        "Ann",
        "Horror",
    ):
        assert name not in response.text


async def test_m2m_row_html(movies_ds):
    response = await movies_ds.client.get("/data/movies/1")
    assert response.status_code == 200
    html = response.text
    assert '<section class="row-m2m">' in html
    assert 'data-m2m-write-path="/data/movies/1/-/m2m/movie_actors"' in html
    # role is the junction table's only extra column, so its pill shows it
    assert (
        '<span class="m2m-item m2m-item-split" data-value="1">'
        '<a class="m2m-item-label" href="/data/actors/1" title="Ann">Ann</a>'
        '<a class="m2m-item-extra" href="/data/movie_actors/1,1" '
        'title="movie_actors row: role: lead" '
        'aria-label="movie_actors row: role: lead">'
        '<span class="m2m-item-values">lead</span></a></span>'
    ) in html
    # Actors with no role get a plain pill
    assert '<a class="m2m-item" href="/data/actors/2" data-value="2">Bo</a>' in html
    assert (
        '<a class="row-m2m-total" href="/data/actors?_m2m.movie_actors=1">'
        "7 total</a>"
    ) in html


async def _post_m2m(ds, path, body, token=None):
    token = token or _write_token(ds)
    return await ds.client.post(path, json=body, headers=_headers(token))


async def test_m2m_write_add_remove(movies_ds):
    path = "/data/movies/3/-/m2m/movie_genres"
    response = await _post_m2m(movies_ds, path, {"add": [1, "2"]})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["added"] == 2
    assert data["total"] == 2
    assert [i["label"] for i in data["items"]] == ["Comedy", "Horror"]
    assert data["url"] == "/data/genres?_m2m.movie_genres=3"
    assert data["can_add"] is True and data["can_remove"] is True
    # Adding again does not create duplicates
    response = await _post_m2m(movies_ds, path, {"add": [1]})
    assert response.json()["added"] == 0
    db = movies_ds.get_database("data")
    count = (
        await db.execute("select count(*) from movie_genres where movie_id = 3")
    ).first()[0]
    assert count == 2
    # Stored with the other table's type
    types = [
        r[0]
        for r in await db.execute(
            "select typeof(genre_id) from movie_genres where movie_id = 3"
        )
    ]
    assert types == ["integer", "integer"]
    # Remove
    response = await _post_m2m(movies_ds, path, {"remove": [1]})
    assert response.json()["removed"] == 1
    assert [i["value"] for i in response.json()["items"]] == [2]
    # Self-referential relationships can be edited too
    response = await _post_m2m(
        movies_ds, "/data/movies/2/-/m2m/related_movies.related_id", {"add": [3]}
    )
    assert response.status_code == 200, response.text
    assert [i["value"] for i in response.json()["items"]] == [3]


@pytest.mark.parametrize(
    "path,body,status,error",
    (
        (
            "/data/movies/1/-/m2m/movie_genres",
            {"add": [99]},
            400,
            "Values not found in genres.id: 99",
        ),
        (
            "/data/movies/1/-/m2m/movie_genres",
            {"add": "1"},
            400,
            "add must be a list",
        ),
        (
            "/data/movies/1/-/m2m/movie_genres",
            {"nope": [1]},
            400,
            "Invalid keys: nope",
        ),
        (
            "/data/movies/1/-/m2m/movie_genres",
            [{"add": [1]}],
            400,
            "JSON must be a dictionary",
        ),
        # At most M2M_MAX_WRITE_ITEMS items in all
        (
            "/data/movies/1/-/m2m/movie_genres",
            {"add": [1] * 1001},
            400,
            (
                "A request can have at most 1000 add, update and remove items "
                "in all, got 1001"
            ),
        ),
        (
            "/data/movies/1/-/m2m/movie_genres",
            {"remove": [1] * 1001},
            400,
            (
                "A request can have at most 1000 add, update and remove items "
                "in all, got 1001"
            ),
        ),
        (
            "/data/movies/1/-/m2m/movie_actors",
            {"update": [{"value": 1, "through": {"role": "x"}}] * 1001},
            400,
            (
                "A request can have at most 1000 add, update and remove items "
                "in all, got 1001"
            ),
        ),
        # Under 1000 in each list, but over 1000 together
        (
            "/data/movies/1/-/m2m/movie_actors",
            {
                "add": [1] * 400,
                "remove": [2] * 400,
                "update": [{"value": 3, "through": {"role": "x"}}] * 201,
            },
            400,
            (
                "A request can have at most 1000 add, update and remove items "
                "in all, got 1001"
            ),
        ),
        (
            "/data/movies/1/-/m2m/movie_genres",
            {"remove": [1, [2]]},
            400,
            "remove must be a list of strings or numbers",
        ),
        (
            "/data/movies/1/-/m2m/movie_genres",
            {"remove": [True]},
            400,
            "remove must be a list of strings or numbers",
        ),
        (
            "/data/movies/1/-/m2m/movie_genres",
            {"add": [1, None]},
            400,
            "add must be a list of strings or numbers",
        ),
        (
            "/data/movies/1/-/m2m/movie_genres",
            {"add": [False]},
            400,
            "add must be a list of strings or numbers",
        ),
        (
            "/data/movies/1/-/m2m/movie_actors",
            {"add": [{"through": {"role": "lead"}}]},
            400,
            "Each add item needs a value that is a string or number",
        ),
        (
            "/data/movies/1/-/m2m/movie_actors",
            {"add": [{"value": 3, "through": "lead"}]},
            400,
            "through must be an object, in add item 3",
        ),
        (
            "/data/movies/1/-/m2m/movie_actors",
            {"update": [{"value": "1", "through": ["lead"]}]},
            400,
            'through must be an object, in update item "1"',
        ),
        (
            "/data/movies/1/-/m2m/no_such_table",
            {"add": [1]},
            404,
            "Invalid _m2m: no_such_table is not a many-to-many table for movies",
        ),
        (
            "/data/movies/99/-/m2m/movie_genres",
            {"add": [1]},
            404,
            "Record not found: ['99']",
        ),
        (
            "/data/movies/1/-/m2m/movie_awards",
            {"add": [1]},
            400,
            (
                "Cannot add 1 through movie_awards: column year must be set, "
                'for example {"value": 1, "through": {"year": ...}}'
            ),
        ),
    ),
)
async def test_m2m_write_errors(movies_ds, path, body, status, error):
    response = await _post_m2m(movies_ds, path, body)
    assert response.status_code == status, response.text
    assert response.json()["errors"] == [error]


async def test_m2m_write_permissions(movies_ds):
    path = "/data/movies/3/-/m2m/movie_genres"
    # Anonymous
    response = await movies_ds.client.post(
        path, json={"add": [1]}, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 403
    # Token that can insert but not delete
    token = _write_token(movies_ds, permissions=["vt", "ir"])
    response = await _post_m2m(movies_ds, path, {"add": [1]}, token=token)
    assert response.status_code == 200, response.text
    assert response.json()["can_remove"] is False
    response = await _post_m2m(movies_ds, path, {"remove": [1]}, token=token)
    assert response.status_code == 403
    assert response.json()["errors"] == [
        "Permission denied: need delete-row on movie_genres"
    ]
    # And the other way round
    token = _write_token(movies_ds, permissions=["vt", "dr"])
    response = await _post_m2m(movies_ds, path, {"add": [2]}, token=token)
    assert response.status_code == 403
    response = await _post_m2m(movies_ds, path, {"remove": [1]}, token=token)
    assert response.status_code == 200


async def test_m2m_write_immutable(movies_ds):
    db = movies_ds.get_database("data")
    db.is_mutable = False
    try:
        for body in ({"add": [1]}, {"remove": [1]}):
            response = await _post_m2m(
                movies_ds, "/data/movies/1/-/m2m/movie_genres", body
            )
            assert response.status_code == 403
            assert response.json()["errors"] == ["Database is immutable"]
    finally:
        db.is_mutable = True
    assert await _junction_rows(
        movies_ds, "select genre_id from movie_genres where movie_id = 1"
    ) == [{"genre_id": 1}]


async def test_m2m_write_other_table_actor_cannot_view(movies_ds):
    # The junction table can be viewed, but not the table it links to: the
    # relationship is not shown, and its links cannot be edited
    movies_ds.config = {"databases": {"data": {"tables": {"genres": {"allow": False}}}}}
    m2m = await _m2m_extra(movies_ds, "/data/movies/1.json?_extra=m2m")
    assert "movie_genres" not in m2m
    response = await _post_m2m(
        movies_ds, "/data/movies/1/-/m2m/movie_genres", {"add": [2]}
    )
    assert response.status_code == 404
    assert response.json()["errors"] == ["Invalid m2m relationship: movie_genres"]


async def test_m2m_can_add_can_remove_exposed(movies_ds):
    cookies = {"ds_actor": movies_ds.client.actor_cookie({"id": "root"})}
    response = await movies_ds.client.get(
        "/data/movies.json?_extra=m2m", cookies=cookies
    )
    actors = response.json()["m2m"]["movie_actors"]
    assert actors["can_add"] is True
    assert actors["can_remove"] is True
    response = await movies_ds.client.get("/data/movies", cookies=cookies)
    assert 'data-m2m-can-add="1" data-m2m-can-remove="1"' in response.text


async def test_m2m_extra_total_capped(movies_ds, monkeypatch):
    monkeypatch.setattr(datasette.m2m, "M2M_COUNT_CAP", 3)
    m2m = await _m2m_extra(movies_ds, "/data/movies/1.json?_extra=m2m")
    actors = m2m["movie_actors"]["rows"]["1"]
    assert (actors["total"], actors["total_capped"]) == (3, True)
    assert m2m["movie_genres"]["rows"]["1"]["total_capped"] is False


async def test_m2m_extra_rowid_junction_link_path():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_m2m_rowid_junction", name="data")
    await db.execute_write_script("""
        create table posts (id integer primary key, title text);
        create table tags (id integer primary key, name text);
        create table post_tags (
            post_id integer references posts(id),
            tag_id integer references tags(id)
        );
        insert into posts values (1, 'One');
        insert into tags values (1, 'red');
        insert into post_tags values (1, 1);
    """)
    await ds.invoke_startup()
    m2m = await _m2m_extra(ds, "/data/posts.json?_extra=m2m")
    # A rowid junction table: the path is the rowid
    (item,) = m2m["post_tags"]["rows"]["1"]["items"]
    assert item["links"] == [{"path": "1", "url": "/data/post_tags/1"}]


async def test_m2m_through_extra(movies_ds):
    response = await movies_ds.client.get(
        "/data/actors.json?_m2m.movie_actors=1&_extra=m2m_through&_sort=id&_size=2"
    )
    data = response.json()
    # The rows have the table's own columns only
    assert data["rows"] == [{"id": 1, "name": "Ann"}, {"id": 2, "name": "Bo"}]
    assert data["m2m_through"] == {
        "relationship": "movie_actors",
        "rows": {
            "1": {
                "links": [
                    {
                        "path": "1,1",
                        "url": "/data/movie_actors/1,1",
                        "through": {"role": "lead"},
                    }
                ],
                "links_truncated": False,
            },
            "2": {
                "links": [
                    {
                        "path": "1,2",
                        "url": "/data/movie_actors/1,2",
                        "through": {"role": None},
                    }
                ],
                "links_truncated": False,
            },
        },
    }
    assert "m2m_through_error" not in data
    # null without exactly one exact _m2m. filter
    for qs in (
        "",
        "&_m2m.movie_actors__not=1",
        "&_m2m.movie_actors=1&_m2m.movie_actors=2",
    ):
        response = await movies_ds.client.get(
            "/data/actors.json?_extra=m2m_through&_size=1" + qs
        )
        assert response.status_code == 200, (qs, response.text)
        data = response.json()
        assert data["m2m_through"] is None, qs
        assert all(list(row) == ["id", "name"] for row in data["rows"])
    # Or for a junction with no payload columns
    response = await movies_ds.client.get(
        "/data/genres.json?_m2m.movie_genres=1&_extra=m2m_through&_size=1"
    )
    data = response.json()
    assert data["m2m_through"] is None
    assert list(data["rows"][0]) == ["id", "name"]


@pytest.mark.parametrize("shape", ("array", "objects", "object", "arrays"))
async def test_m2m_through_extra_shapes(movies_ds, shape):
    # The rows are the same with or without ?_extra=m2m_through
    base = f"/data/actors.json?_m2m.movie_actors=1&_sort=id&_shape={shape}"
    without = (await movies_ds.client.get(base)).json()
    response = await movies_ds.client.get(base + "&_extra=m2m_through")
    assert response.status_code == 200, response.text
    data = response.json()
    if shape in ("array", "object"):
        assert data == without
    else:
        assert data["rows"] == without["rows"]
        assert data["m2m_through"]["relationship"] == "movie_actors"


async def test_m2m_editing_scripts_only_for_editors(movies_ds):
    # Anonymous visitors can see links but not edit them, so the editing
    # scripts are not loaded
    for path in ("/data/movies", "/data/movies/1"):
        response = await movies_ds.client.get(path)
        assert "edit-tools-loader.js" not in response.text
    # The table page filter form searches related tables with autocomplete
    response = await movies_ds.client.get("/data/movies")
    assert "autocomplete.js" in response.text
    response = await movies_ds.client.get("/data/movies/1")
    assert "autocomplete.js" not in response.text
    # root edits links in the row edit and insert dialogs, which use the
    # autocomplete component to search the other table
    cookies = {"ds_actor": movies_ds.client.actor_cookie({"id": "root"})}
    response = await movies_ds.client.get("/data/movies", cookies=cookies)
    html = response.text
    assert "edit-tools-loader.js" in html
    assert "autocomplete.js" in html
    columns = json.loads(
        html.split('class="datasette-m2m-columns">')[1].split("</script>")[0]
    )
    by_name = {c["name"]: c for c in columns}
    assert by_name["movie_actors"]["autocomplete_url"] == "/data/actors/-/autocomplete"
    assert by_name["movie_actors"]["other_column_is_pk"] is True
    response = await movies_ds.client.get("/data/movies/1", cookies=cookies)
    assert "edit-tools-loader.js" in response.text
    assert "autocomplete.js" in response.text
    # The row edit dialog gets the first page of each relationship
    response = await movies_ds.client.get(
        "/data/movies/1.json?_extra=m2m&_m2m_size=20", cookies=cookies
    )
    actors = response.json()["m2m"]["movie_actors"]
    assert actors["autocomplete_url"] == "/data/actors/-/autocomplete"
    assert actors["rows"]["1"]["total"] == 7


# ---------------------------------------------------------------------------
# Junction tables with extra columns
# ---------------------------------------------------------------------------

EXTRA_SCHEMA = """
    create table films (id integer primary key, title text);
    create table people (id integer primary key, name text);
    create table users (id integer primary key, name text);
    -- One optional extra column, unique on the pair through the primary key
    create table film_actors (
        film_id integer references films(id),
        person_id integer references people(id),
        role text,
        primary key (film_id, person_id)
    );
    -- Several extra columns, one required, one with a default
    create table film_crew (
        film_id integer references films(id),
        person_id integer references people(id),
        job text not null,
        department text,
        credited integer not null default 1,
        primary key (film_id, person_id)
    );
    -- Not unique on the pair
    create table reviews (
        id integer primary key,
        film_id integer references films(id),
        user_id integer references users(id),
        stars integer,
        body text
    );
    -- Unique through an index on the pair, declared in the other order
    create table film_fans (
        id integer primary key,
        film_id integer references films(id),
        user_id integer references users(id),
        since text
    );
    create unique index film_fans_pair on film_fans(user_id, film_id);
    -- A partial unique index does not make the pair unique
    create table film_critics (
        id integer primary key,
        film_id integer references films(id),
        user_id integer references users(id),
        outlet text
    );
    create unique index film_critics_pair on film_critics(film_id, user_id)
        where outlet is not null;
    -- Three foreign keys, configured: the third is an extra column
    create table categories (id integer primary key, name text);
    create table film_awards (
        film_id integer references films(id),
        person_id integer references people(id),
        category_id integer references categories(id),
        primary key (film_id, person_id)
    );
    insert into films values (1, 'Alien'), (2, 'Brazil');
    insert into people values (1, 'Ada'), (2, 'Grace'), (3, 'Hedy');
    insert into users values (1, 'u1'), (2, 'u2');
    insert into film_actors values (1, 1, 'Lead'), (1, 2, null), (2, 1, 'Cameo');
    insert into film_crew values (1, 2, 'Editor', 'Editorial', 1),
        (1, 3, 'Gaffer', null, 0);
    insert into reviews values (1, 1, 1, 2, 'First impression'),
        (2, 1, 1, 5, 'Second viewing'), (3, 1, 2, 4, null);
    insert into film_fans values (1, 1, 2, '2020');
    insert into film_critics values (1, 1, 1, 'Times');
"""


@pytest_asyncio.fixture
async def extra_ds():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "tables": {
                        "films": {
                            "m2m": [
                                "film_actors",
                                "film_crew",
                                "film_fans",
                                "film_critics",
                                {"name": "reviews", "label": "reviewers"},
                                "film_awards.person_id",
                            ]
                        }
                    }
                }
            }
        },
    )
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_extra_columns", name="data")
    await db.execute_write_script(EXTRA_SCHEMA)
    await ds.invoke_startup()
    return ds


def _extra(name, type, notnull=False, default=None, autocomplete_url=None):
    return {
        "name": name,
        "type": type,
        "notnull": notnull,
        "has_default": default is not None,
        "default": default,
        "sqlite_type": type,
        "column_type": None,
        "autocomplete_url": autocomplete_url,
    }


async def test_m2m_extra_columns_metadata(extra_ds):
    m2m = await _m2m_extra(extra_ds, "/data/films/1.json?_extra=m2m")
    assert m2m["film_actors"]["extra_columns"] == [_extra("role", "TEXT")]
    assert m2m["film_actors"]["unique_pair"] is True
    assert m2m["film_crew"]["extra_columns"] == [
        _extra("job", "TEXT", notnull=True),
        _extra("department", "TEXT"),
        _extra("credited", "INTEGER", notnull=True, default="1"),
    ]
    # An extra column that is a foreign key can be searched
    assert m2m["film_awards.person_id"]["extra_columns"] == [
        _extra(
            "category_id",
            "INTEGER",
            autocomplete_url="/data/categories/-/autocomplete",
        )
    ]
    assert m2m["film_crew"]["unique_pair"] is True
    # The integer primary key is not an extra column
    assert [c["name"] for c in m2m["reviews"]["extra_columns"]] == ["stars", "body"]
    assert m2m["reviews"]["unique_pair"] is False
    assert m2m["film_fans"]["unique_pair"] is True
    assert m2m["film_critics"]["unique_pair"] is False
    # The insert dialog gets the same keys from the table page
    cookies = {"ds_actor": extra_ds.client.actor_cookie({"id": "root"})}
    response = await extra_ds.client.get("/data/films", cookies=cookies)
    columns = json.loads(
        response.text.split('class="datasette-m2m-columns">')[1].split("</script>")[0]
    )
    by_name = {c["name"]: c for c in columns}
    assert by_name["film_crew"]["extra_columns"] == m2m["film_crew"]["extra_columns"]
    assert by_name["reviews"]["unique_pair"] is False


def _through(item):
    "The through of an item with exactly one link"
    (link,) = item["links"]
    return link.get("through")


def _throughs(item):
    "The through of each of an item's links"
    return [link.get("through") for link in item["links"]]


async def test_m2m_extra_columns_items(extra_ds):
    m2m = await _m2m_extra(extra_ds, "/data/films/1.json?_extra=m2m")
    actors = m2m["film_actors"]["rows"]["1"]["items"]
    assert [(i["label"], i["links"]) for i in actors] == [
        (
            "Grace",
            [
                {
                    "path": "1,2",
                    "url": "/data/film_actors/1,2",
                    "through": {"role": None},
                }
            ],
        ),
        (
            "Ada",
            [
                {
                    "path": "1,1",
                    "url": "/data/film_actors/1,1",
                    "through": {"role": "Lead"},
                }
            ],
        ),
    ]
    assert "links_truncated" not in actors[0]
    crew = m2m["film_crew"]["rows"]["1"]["items"]
    assert [(i["label"], _through(i)) for i in crew] == [
        ("Hedy", {"job": "Gaffer", "department": None, "credited": 0}),
        ("Grace", {"job": "Editor", "department": "Editorial", "credited": 1}),
    ]
    # Unique through an index: the path is the junction's integer id
    fans = m2m["film_fans"]["rows"]["1"]["items"]
    assert fans[0]["links"] == [
        {"path": "1", "url": "/data/film_fans/1", "through": {"since": "2020"}}
    ]
    # Not unique: a link for every junction row for the pair, in primary
    # key order. total counts related rows, not links
    reviews = m2m["reviews"]["rows"]["1"]
    assert reviews["total"] == 2
    assert reviews["truncated"] is False
    assert [(i["label"], i["links"]) for i in reviews["items"]] == [
        (
            "u2",
            [
                {
                    "path": "3",
                    "url": "/data/reviews/3",
                    "through": {"stars": 4, "body": None},
                }
            ],
        ),
        (
            "u1",
            [
                {
                    "path": "1",
                    "url": "/data/reviews/1",
                    "through": {"stars": 2, "body": "First impression"},
                },
                {
                    "path": "2",
                    "url": "/data/reviews/2",
                    "through": {"stars": 5, "body": "Second viewing"},
                },
            ],
        ),
    ]
    # ?_m2m_size= counts related rows, not links
    m2m = await _m2m_extra(extra_ds, "/data/films/1.json?_extra=m2m&_m2m_size=1")
    reviews = m2m["reviews"]["rows"]["1"]
    assert [len(i["links"]) for i in reviews["items"]] == [1]
    assert (reviews["total"], reviews["truncated"]) == (2, True)
    m2m = await _m2m_extra(extra_ds, "/data/films/1.json?_extra=m2m&_m2m_size=2")
    reviews = m2m["reviews"]["rows"]["1"]
    assert [len(i["links"]) for i in reviews["items"]] == [1, 2]
    assert reviews["truncated"] is False
    # Table page JSON has the same items
    response = await extra_ds.client.get("/data/films.json?_extra=m2m&_shape=objects")
    data = response.json()
    assert data["m2m"]["film_actors"]["rows"]["1"]["items"] == actors


async def test_m2m_extra_columns_links_limit(extra_ds, monkeypatch):
    monkeypatch.setattr(datasette.m2m, "M2M_LINKS_LIMIT", 1)
    data = (await extra_ds.client.get("/data/films/1.json?_extra=m2m")).json()
    u2, u1 = data["m2m"]["reviews"]["rows"]["1"]["items"]
    assert "links_truncated" not in u2
    assert u1["links_truncated"] is True
    assert _throughs(u1) == [{"stars": 2, "body": "First impression"}]
    # The related row is still counted once
    assert data["m2m"]["reviews"]["rows"]["1"]["total"] == 2


async def test_m2m_extra_columns_editor_paging(extra_ds):
    # The URL the row edit dialog uses for "Show more" and "Filter linked",
    # from the other table's side, with ?_nom2m=1
    response = await extra_ds.client.get(
        "/data/people.json?_m2m.film_crew=1&_extra=m2m_through&_shape=objects"
        "&_sort_desc=id&_col=id&_col=name&_nom2m=1&_nocount=1&_size=1"
    )
    data = response.json()
    assert data["rows"] == [{"id": 3, "name": "Hedy"}]
    assert data["m2m_through"] == {
        "relationship": "film_crew",
        "rows": {
            "3": {
                "links": [
                    {
                        "path": "1,3",
                        "url": "/data/film_crew/1,3",
                        "through": {
                            "job": "Gaffer",
                            "department": None,
                            "credited": 0,
                        },
                    }
                ],
                "links_truncated": False,
            }
        },
    }
    response = await extra_ds.client.get(_path(data["next_url"]))
    (entry,) = response.json()["m2m_through"]["rows"].values()
    assert entry["links"][0]["through"]["job"] == "Editor"
    # Not unique: a link for each junction row
    response = await extra_ds.client.get(
        "/data/users.json?_m2m.reviews=1&_extra=m2m_through&_shape=objects"
        "&_sort_desc=id&_col=id&_nom2m=1&_nocount=1&name__contains=u1"
    )
    data = response.json()
    assert data["rows"] == [{"id": 1}]
    assert data["m2m_through"]["rows"] == {
        "1": {
            "links": [
                {
                    "path": "1",
                    "url": "/data/reviews/1",
                    "through": {"stars": 2, "body": "First impression"},
                },
                {
                    "path": "2",
                    "url": "/data/reviews/2",
                    "through": {"stars": 5, "body": "Second viewing"},
                },
            ],
            # Up to 10 junction rows per row: true if there were more
            "links_truncated": False,
        }
    }


async def test_m2m_extra_columns_write_api(extra_ds):
    token = _write_token(extra_ds)
    # Removing a link that is not unique deletes every junction row, and the
    # response has the remaining items with their extra columns
    response = await extra_ds.client.post(
        "/data/films/1/-/m2m/reviews",
        json={"remove": [1]},
        headers=_headers(token),
    )
    data = response.json()
    assert data["removed"] == 2
    assert data["items"] == [
        {
            "value": 2,
            "label": "u2",
            "url": "/data/users/2",
            "links": [
                {
                    "path": "3",
                    "url": "/data/reviews/3",
                    "through": {"stars": 4, "body": None},
                }
            ],
        }
    ]


async def _junction_rows(ds, sql):
    return [dict(row) for row in (await ds.get_database("data").execute(sql)).rows]


async def test_m2m_write_add_with_extra_columns(extra_ds):
    # A bare value with a required extra column is refused, naming it
    response = await _post_m2m(extra_ds, "/data/films/2/-/m2m/film_crew", {"add": [1]})
    assert response.status_code == 400
    assert response.json()["errors"] == [
        (
            "Cannot add 1 through film_crew: column job must be set, for example "
            '{"value": 1, "through": {"job": ...}}'
        )
    ]
    # So is null
    response = await _post_m2m(
        extra_ds,
        "/data/films/2/-/m2m/film_crew",
        {"add": [{"value": 1, "through": {"job": None}}]},
    )
    assert response.status_code == 400
    # With the required column it works; columns that are not given keep
    # their defaults (credited) or are null (department)
    response = await _post_m2m(
        extra_ds,
        "/data/films/2/-/m2m/film_crew",
        {
            "add": [
                {"value": 1, "through": {"job": "Writer"}},
                {"value": "2", "through": {"job": "Grip", "credited": 0}},
            ]
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["added"] == 2
    assert [(i["value"], _through(i)) for i in data["items"]] == [
        (2, {"job": "Grip", "department": None, "credited": 0}),
        (1, {"job": "Writer", "department": None, "credited": 1}),
    ]
    # Adding a value that is already linked does nothing, even with values
    response = await _post_m2m(
        extra_ds,
        "/data/films/2/-/m2m/film_crew",
        {"add": [{"value": 1, "through": {"job": "Director"}}]},
    )
    assert response.json()["added"] == 0
    assert await _junction_rows(
        extra_ds, "select job from film_crew where film_id = 2 and person_id = 1"
    ) == [{"job": "Writer"}]
    # Optional extra column
    response = await _post_m2m(
        extra_ds,
        "/data/films/2/-/m2m/film_actors",
        {"add": [{"value": 2, "through": {"role": "Lead"}}, 3]},
    )
    assert [(i["value"], _through(i)) for i in response.json()["items"]] == [
        (3, {"role": None}),
        (2, {"role": "Lead"}),
        (1, {"role": "Cameo"}),
    ]


@pytest.mark.parametrize(
    "path,body,error",
    (
        (
            "/data/films/1/-/m2m/film_actors",
            {"add": [{"value": 3, "through": {"rol": "Lead"}}]},
            "Unknown column for film_actors: rol. Its extra columns are: role",
        ),
        (
            "/data/films/1/-/m2m/film_actors",
            {"update": [{"value": 1, "through": {"film_id": 2}}]},
            "Unknown column for film_actors: film_id. Its extra columns are: role",
        ),
        (
            "/data/films/1/-/m2m/film_actors",
            {"add": [{"value": 3, "extra": 1}]},
            "Invalid keys in add item: extra",
        ),
        (
            "/data/films/1/-/m2m/film_actors",
            {"add": [{"value": 3, "through": {"role": [1]}}]},
            "Invalid value for role: must be a string, number or null",
        ),
        (
            "/data/films/1/-/m2m/film_actors",
            {"update": [1]},
            (
                'update items must be objects like {"value": 1, "through": '
                '{"column": "value"}}'
            ),
        ),
        (
            "/data/films/1/-/m2m/film_actors",
            {"update": [{"value": 1}]},
            "update item 1 needs a through object with at least one column",
        ),
        (
            "/data/films/1/-/m2m/film_actors",
            {"update": [{"value": 3, "through": {"role": "Lead"}}]},
            "Cannot update 3: it is not linked to this row",
        ),
        (
            "/data/films/1/-/m2m/reviews",
            {"update": [{"value": 1, "through": {"stars": 3}}]},
            (
                "Cannot update links through reviews: it can link the same pair of "
                "rows more than once, so a value does not identify one row. Update "
                "rows in the reviews table directly"
            ),
        ),
    ),
)
async def test_m2m_write_extra_column_errors(extra_ds, path, body, error):
    response = await _post_m2m(extra_ds, path, body)
    assert response.status_code == 400, response.text
    assert response.json()["errors"] == [error]


async def test_m2m_write_update(extra_ds):
    response = await _post_m2m(
        extra_ds,
        "/data/films/1/-/m2m/film_crew",
        {"update": [{"value": 2, "through": {"job": "Colorist", "department": None}}]},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["updated"] == 1
    assert data["can_update"] is True
    assert await _junction_rows(
        extra_ds, "select * from film_crew where film_id = 1 order by person_id"
    ) == [
        {
            "film_id": 1,
            "person_id": 2,
            "job": "Colorist",
            "department": None,
            "credited": 1,
        },
        {
            "film_id": 1,
            "person_id": 3,
            "job": "Gaffer",
            "department": None,
            "credited": 0,
        },
    ]
    # A required column cannot be set to null
    response = await _post_m2m(
        extra_ds,
        "/data/films/1/-/m2m/film_crew",
        {"update": [{"value": 2, "through": {"job": None}}]},
    )
    assert response.status_code == 400
    assert "NOT NULL" in response.json()["errors"][0]
    # A unique index on the pair, rather than the primary key, also works
    response = await _post_m2m(
        extra_ds,
        "/data/films/1/-/m2m/film_fans",
        {"update": [{"value": 2, "through": {"since": "2019"}}]},
    )
    assert response.json()["updated"] == 1


async def test_m2m_write_update_event(extra_ds):
    from datasette.events import UpdateRowEvent

    events = []

    async def track(event):
        events.append(event)

    extra_ds.track_event = track
    await _post_m2m(
        extra_ds,
        "/data/films/1/-/m2m/film_actors",
        {"update": [{"value": 1, "through": {"role": "Narrator"}}]},
    )
    assert [(type(e), e.table, e.pks) for e in events] == [
        (UpdateRowEvent, "film_actors", [1, 1])
    ]


async def test_m2m_write_is_one_transaction(extra_ds):
    # remove, then update, then add: an update of a value that the same
    # request removed fails, and nothing is written
    before = await _junction_rows(extra_ds, "select * from film_actors order by 1, 2")
    response = await _post_m2m(
        extra_ds,
        "/data/films/1/-/m2m/film_actors",
        {
            "remove": [2],
            "update": [{"value": 2, "through": {"role": "Lead"}}],
            "add": [3],
        },
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "Cannot update 2: it is not linked to this row"
    ]
    assert (
        await _junction_rows(extra_ds, "select * from film_actors order by 1, 2")
        == before
    )
    # All three together
    response = await _post_m2m(
        extra_ds,
        "/data/films/1/-/m2m/film_actors",
        {
            "remove": [2],
            "update": [{"value": 1, "through": {"role": "Narrator"}}],
            "add": [{"value": 3, "through": {"role": "Cameo"}}],
        },
    )
    data = response.json()
    assert (data["removed"], data["updated"], data["added"]) == (1, 1, 1)
    assert [(i["value"], _through(i)) for i in data["items"]] == [
        (3, {"role": "Cameo"}),
        (1, {"role": "Narrator"}),
    ]


async def test_m2m_write_update_permission(extra_ds):
    path = "/data/films/1/-/m2m/film_actors"
    body = {"update": [{"value": 1, "through": {"role": "Narrator"}}]}
    # Can insert and delete, but not update
    token = _write_token(extra_ds, permissions=["vt", "ir", "dr"])
    response = await _post_m2m(extra_ds, path, body, token=token)
    assert response.status_code == 403
    assert response.json()["errors"] == [
        "Permission denied: need update-row on film_actors"
    ]
    response = await _post_m2m(extra_ds, path, {"add": [3]}, token=token)
    assert response.json()["can_update"] is False
    # can_update is in the m2m extra and on the table and row pages
    cookies = {"ds_actor": extra_ds.client.actor_cookie({"id": "root"})}
    response = await extra_ds.client.get(
        "/data/films/1.json?_extra=m2m", cookies=cookies
    )
    assert response.json()["m2m"]["film_actors"]["can_update"] is True
    response = await extra_ds.client.get("/data/films/1.json?_extra=m2m")
    assert response.json()["m2m"]["film_actors"]["can_update"] is False
    response = await extra_ds.client.get("/data/films", cookies=cookies)
    assert 'data-m2m-can-update="1"' in response.text
    columns = json.loads(
        response.text.split('class="datasette-m2m-columns">')[1].split("</script>")[0]
    )
    assert columns[0]["can_update"] is True
    response = await extra_ds.client.get("/data/films/1", cookies=cookies)
    assert 'data-m2m-can-update="1"' in response.text


# ---------------------------------------------------------------------------
# Creating a row of the other table and linking it in one request:
# POST .../-/m2m/NAME {"add": [{"create": {label_column: "label"}}]}
# ---------------------------------------------------------------------------

CREATE_SCHEMA = """
    create table posts (id integer primary key, title text);
    -- Can be created from a label: integer primary key, nothing required
    create table tags (id integer primary key, name text);
    -- The label is the text primary key
    -- More than two columns, so the text primary key is the label column
    create table genres (
        slug text primary key, description text, sort_order integer
    );
    -- Labels are unique, and a column has a default
    create table topics (
        id integer primary key, name text unique, weight integer default 1
    );
    -- Cannot be created from a label: weight is required
    create table locked (id integer primary key, name text, weight integer not null);
    create table post_tags (
        post_id integer not null references posts(id),
        tag_id integer not null references tags(id),
        primary key (post_id, tag_id)
    );
    create table post_genres (
        post_id integer not null references posts(id),
        genre_slug text not null references genres(slug),
        primary key (post_id, genre_slug)
    );
    create table post_topics (
        post_id integer not null references posts(id),
        topic_id integer not null references topics(id),
        note text check (note is null or note != 'bad'),
        primary key (post_id, topic_id)
    );
    create table post_locked (
        post_id integer not null references posts(id),
        locked_id integer not null references locked(id),
        primary key (post_id, locked_id)
    );
    -- A required extra column
    create table post_roles (
        post_id integer not null references posts(id),
        tag_id integer not null references tags(id),
        job text not null,
        primary key (post_id, tag_id)
    );
    insert into posts values (1, 'First'), (2, 'Second');
    insert into tags values (1, 'python'), (2, 'sqlite');
    insert into genres values ('noir', null, null);
    insert into topics (id, name) values (1, 'Databases');
    insert into locked values (1, 'Locked', 1);
    insert into post_tags values (1, 1);
"""


@pytest_asyncio.fixture
async def create_ds():
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_create", name="data")
    await db.execute_write_script(CREATE_SCHEMA)
    await ds.invoke_startup()
    return ds


async def _rows(ds, sql):
    return [list(r) for r in (await ds.get_database("data").execute(sql)).rows]


async def test_m2m_create_metadata(create_ds):
    cookies = {"ds_actor": create_ds.client.actor_cookie({"id": "root"})}
    response = await create_ds.client.get(
        "/data/posts/1.json?_extra=m2m", cookies=cookies
    )
    m2m = response.json()["m2m"]
    flags = {
        name: (info["can_create"], info["create_label_column"])
        for name, info in m2m.items()
    }
    assert flags == {
        "post_tags": (True, "name"),
        # The text primary key is the label column
        "post_genres": (True, "slug"),
        "post_topics": (True, "name"),
        # locked.weight is required
        "post_locked": (False, None),
        # A required extra column is filled in when adding, as for links to
        # rows that exist already
        "post_roles": (True, "name"),
    }
    # The insert dialog gets the same keys from the table page
    response = await create_ds.client.get("/data/posts", cookies=cookies)
    columns = json.loads(
        response.text.split('class="datasette-m2m-columns">')[1].split("</script>")[0]
    )
    assert {
        c["name"]: (c["can_create"], c["create_label_column"]) for c in columns
    } == (flags)
    # Without insert-row on the other table, or on the junction table
    for tables in (
        {"post_tags": ["ir"]},
        {"tags": ["ir"]},
    ):
        token = _restricted_token(create_ds, ["vt"], tables)
        response = await create_ds.client.get(
            "/data/posts/1.json?_extra=m2m",
            headers={"Authorization": f"Bearer {token}"},
        )
        info = response.json()["m2m"]["post_tags"]
        assert (info["can_create"], info["create_label_column"]) == (False, None)
    token = _restricted_token(create_ds, ["vt"], {"post_tags": ["ir"], "tags": ["ir"]})
    response = await create_ds.client.get(
        "/data/posts/1.json?_extra=m2m", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.json()["m2m"]["post_tags"]["can_create"] is True
    # Anonymous
    response = await create_ds.client.get("/data/posts/1.json?_extra=m2m")
    assert response.json()["m2m"]["post_tags"]["can_create"] is False


@pytest.mark.parametrize(
    "schema,can_create",
    (
        ("create table o (id integer primary key, name text)", True),
        # Not an integer primary key that SQLite assigns
        ("create table o (id int primary key, name text)", False),
        ("create table o (id text primary key, name text unique)", False),
        ("create table o (id integer primary key, name text) without rowid", False),
        # No label column
        ("create table o (id integer primary key, a text, b text)", False),
        # Required columns
        ("create table o (id integer primary key, name text, n int not null)", False),
        # ...unless they have a default, or are generated
        (
            (
                "create table o (id integer primary key, name text, "
                "n int not null default 0)"
            ),
            True,
        ),
        pytest.param(
            (
                "create table o (id integer primary key, name text, "
                "n int generated always as (length(name)))"
            ),
            True,
            marks=pytest.mark.skipif(
                not supports_generated_columns(),
                reason="Generated columns need SQLite 3.31.0 or later",
            ),
        ),
        # The label column is the text primary key
        ("create table o (code text primary key)", True),
    ),
)
async def test_m2m_create_rule(schema, can_create):
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database(f"test_m2m_create_rule_{uuid.uuid4().hex}", name="data")
    await db.execute_write_script(schema + """;
        create table posts (id integer primary key);
        create table post_o (
            post_id integer references posts(id),
            o_id references o,
            primary key (post_id, o_id)
        );
        insert into posts values (1);
        """)
    await ds.invoke_startup()
    cookies = {"ds_actor": ds.client.actor_cookie({"id": "root"})}
    response = await ds.client.get("/data/posts/1.json?_extra=m2m", cookies=cookies)
    assert response.json()["m2m"]["post_o"]["can_create"] is can_create


@pytest.mark.parametrize(
    "schema,far_key,label_column,reason",
    (
        pytest.param(
            (
                "create table o (id integer primary key, a text, "
                "name text generated always as (upper(a)))"
            ),
            "references o(id)",
            "name",
            "its label column name is a generated column",
            marks=pytest.mark.skipif(
                not supports_generated_columns(),
                reason="Generated columns need SQLite 3.31.0 or later",
            ),
        ),
        # A rowid table, linked by a unique column
        (
            "create table o (code text unique, name text)",
            "references o(code)",
            "name",
            "o does not have a single-column primary key",
        ),
        (
            "create table o (a integer, b integer, name text, primary key (a, b))",
            "references o(a)",
            "name",
            "o does not have a single-column primary key",
        ),
        (
            "create table o (id integer primary key, name text)",
            "references o(id)",
            "id",
            "its label column id is an integer primary key",
        ),
    ),
)
async def test_m2m_create_rule_reasons(schema, far_key, label_column, reason):
    ds = Datasette(
        memory=True,
        config={
            "databases": {"data": {"tables": {"o": {"label_column": label_column}}}}
        },
    )
    ds.root_enabled = True
    db = ds.add_memory_database(
        f"test_m2m_create_rule_reasons_{uuid.uuid4().hex}", name="data"
    )
    await db.execute_write_script(schema + f""";
        create table posts (id integer primary key);
        create table post_o (
            post_id integer references posts(id),
            o_id {far_key},
            primary key (post_id, o_id)
        );
        insert into posts values (1);
        """)
    await ds.invoke_startup()
    cookies = {"ds_actor": ds.client.actor_cookie({"id": "root"})}
    response = await ds.client.get("/data/posts/1.json?_extra=m2m", cookies=cookies)
    info = response.json()["m2m"]["post_o"]
    assert (info["can_create"], info["create_label_column"]) == (False, None)
    # The link API says why
    response = await _post_m2m(
        ds,
        "/data/posts/1/-/m2m/post_o",
        {"add": [{"create": {label_column: "New"}}]},
    )
    assert response.status_code == 400, response.text
    assert response.json()["errors"] == [
        f"Cannot create o rows through post_o: {reason}"
    ]


async def test_m2m_create_and_link(create_ds):
    from datasette.events import InsertRowsEvent

    events = []

    async def track(event):
        events.append(event)

    create_ds.track_event = track
    response = await _post_m2m(
        create_ds,
        "/data/posts/1/-/m2m/post_tags",
        {
            "add": [
                2,
                {"create": {"name": "No-match"}},
                {"create": {"name": "No-match"}},
            ]
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    # The same label twice creates one row
    assert data["created"] == [{"value": 3, "label": "No-match"}]
    assert data["added"] == 2
    assert data["can_create"] is True
    assert [i["label"] for i in data["items"]] == ["No-match", "sqlite", "python"]
    assert await _rows(create_ds, "select * from tags order by id") == [
        [1, "python"],
        [2, "sqlite"],
        [3, "No-match"],
    ]
    assert [(type(e), e.table, e.num_rows) for e in events] == [
        (InsertRowsEvent, "tags", 1),
        (InsertRowsEvent, "post_tags", 2),
    ]
    # tags.name is not unique, so the same label creates another row
    response = await _post_m2m(
        create_ds,
        "/data/posts/2/-/m2m/post_tags",
        {"add": [{"create": {"name": "No-match"}}]},
    )
    assert response.json()["created"] == [{"value": 4, "label": "No-match"}]
    # Nothing created: "created" is an empty list
    response = await _post_m2m(
        create_ds, "/data/posts/2/-/m2m/post_tags", {"remove": [4]}
    )
    assert response.json()["created"] == []


async def test_m2m_create_existing_unique_label_links_it(create_ds):
    # topics.name is unique: an existing row with that label is linked
    response = await _post_m2m(
        create_ds,
        "/data/posts/1/-/m2m/post_topics",
        {"add": [{"create": {"name": "Databases"}}, {"create": {"name": "Python"}}]},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["created"] == [{"value": 2, "label": "Python"}]
    assert data["added"] == 2
    assert await _rows(create_ds, "select * from topics order by id") == [
        [1, "Databases", 1],
        [2, "Python", 1],
    ]


async def test_m2m_create_text_primary_key(create_ds):
    path = "/data/posts/1/-/m2m/post_genres"
    response = await _post_m2m(create_ds, path, {"add": [{"create": {"slug": "pulp"}}]})
    assert response.status_code == 200, response.text
    assert response.json()["created"] == [{"value": "pulp", "label": "pulp"}]
    # The primary key is unique, so an existing one is linked
    response = await _post_m2m(create_ds, path, {"add": [{"create": {"slug": "noir"}}]})
    assert response.json()["created"] == []
    assert await _rows(create_ds, "select * from post_genres order by 2") == [
        [1, "noir"],
        [1, "pulp"],
    ]
    assert await _rows(create_ds, "select slug from genres order by 1") == [
        ["noir"],
        ["pulp"],
    ]


async def test_m2m_create_with_required_extra_column(create_ds):
    path = "/data/posts/1/-/m2m/post_roles"
    response = await _post_m2m(create_ds, path, {"add": [{"create": {"name": "Ed"}}]})
    assert response.status_code == 400
    assert response.json()["errors"] == [
        (
            'Cannot add {"name": "Ed"} through post_roles: column job must be set, '
            'for example {"create": {"name": "Ed"}, "through": {"job": ...}}'
        )
    ]
    assert await _rows(create_ds, "select count(*) from tags") == [[2]]
    response = await _post_m2m(
        create_ds,
        path,
        {"add": [{"create": {"name": "Ed"}, "through": {"job": "Editor"}}]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] == [{"value": 3, "label": "Ed"}]
    assert await _rows(create_ds, "select * from post_roles") == [[1, 3, "Editor"]]


async def test_m2m_create_is_one_transaction(create_ds):
    # The second link breaks a check constraint after the first new row
    # was created: nothing is written, not even the removal
    response = await _post_m2m(
        create_ds,
        "/data/posts/1/-/m2m/post_topics",
        {
            "add": [
                {"create": {"name": "Fine"}},
                {"create": {"name": "Broken"}, "through": {"note": "bad"}},
            ]
        },
    )
    assert response.status_code == 400
    assert "CHECK constraint failed" in response.json()["errors"][0]
    assert await _rows(create_ds, "select name from topics") == [["Databases"]]
    assert await _rows(create_ds, "select count(*) from post_topics") == [[0]]
    response = await _post_m2m(
        create_ds,
        "/data/posts/1/-/m2m/post_tags",
        {"remove": [1], "add": [{"create": {"name": 'x"y'}}, 99]},
    )
    assert response.status_code == 400
    assert await _rows(create_ds, "select * from post_tags") == [[1, 1]]
    assert await _rows(create_ds, "select count(*) from tags") == [[2]]


@pytest.mark.parametrize(
    "path,body,status,error",
    (
        (
            "/data/posts/1/-/m2m/post_tags",
            {"add": [{"create": {"name": "x", "id": 5}}]},
            400,
            "create can only set name, the label column of tags: got id, name",
        ),
        (
            "/data/posts/1/-/m2m/post_tags",
            {"add": [{"create": {"title": "x"}}]},
            400,
            "create can only set name, the label column of tags: got title",
        ),
        (
            "/data/posts/1/-/m2m/post_tags",
            {"add": [{"create": {}}]},
            400,
            "create can only set name, the label column of tags: got nothing",
        ),
        (
            "/data/posts/1/-/m2m/post_tags",
            {"add": [{"create": {"name": "  "}}]},
            400,
            "create name must be a string that is not blank",
        ),
        (
            "/data/posts/1/-/m2m/post_tags",
            {"add": [{"create": {"name": 5}}]},
            400,
            "create name must be a string that is not blank",
        ),
        (
            "/data/posts/1/-/m2m/post_tags",
            {"add": [{"create": "x"}]},
            400,
            'create must be an object like {"create": {"name": "New tag"}}',
        ),
        (
            "/data/posts/1/-/m2m/post_tags",
            {"add": [{"value": 2, "create": {"name": "x"}}]},
            400,
            (
                'An add item can have a value or create, not both: {"value": 2, '
                '"create": {"name": "x"}}'
            ),
        ),
        (
            "/data/posts/1/-/m2m/post_tags",
            {"update": [{"create": {"name": "x"}, "through": {}}]},
            400,
            "Invalid keys in update item: create",
        ),
        (
            "/data/posts/1/-/m2m/post_locked",
            {"add": [{"create": {"name": "x"}}]},
            400,
            "Cannot create locked rows through post_locked: column weight is required",
        ),
    ),
)
async def test_m2m_create_errors(create_ds, path, body, status, error):
    response = await _post_m2m(create_ds, path, body)
    assert response.status_code == status, response.text
    assert response.json()["errors"] == [error]
    assert await _rows(create_ds, "select count(*) from tags") == [[2]]
    assert await _rows(create_ds, "select count(*) from locked") == [[1]]


async def test_m2m_create_permission(create_ds):
    path = "/data/posts/1/-/m2m/post_tags"
    body = {"add": [{"create": {"name": "New"}}]}
    # insert-row on the junction table, but not on tags
    token = _restricted_token(create_ds, ["vt"], {"post_tags": ["ir"]})
    response = await _post_m2m(create_ds, path, body, token=token)
    assert response.status_code == 403
    assert response.json()["errors"] == ["Permission denied: need insert-row on tags"]
    # insert-row on tags, but not on the junction table
    token = _restricted_token(create_ds, ["vt"], {"tags": ["ir"]})
    response = await _post_m2m(create_ds, path, body, token=token)
    assert response.status_code == 403
    assert response.json()["errors"] == [
        "Permission denied: need insert-row on post_tags"
    ]
    assert await _rows(create_ds, "select count(*) from tags") == [[2]]
    # Both
    token = _restricted_token(create_ds, ["vt"], {"tags": ["ir"], "post_tags": ["ir"]})
    response = await _post_m2m(create_ds, path, body, token=token)
    assert response.status_code == 200, response.text
    assert response.json()["created"] == [{"value": 3, "label": "New"}]


# ---------------------------------------------------------------------------
# Deleting a row along with its links: POST .../-/delete {"delete_m2m": ...}
# ---------------------------------------------------------------------------


def _restricted_token(ds, everywhere, tables):
    "A token for root that can do ``everywhere`` anywhere, plus per-table actions"
    to_sign = {
        "a": "root",
        "token": "dstok",
        "t": int(time.time()),
        "_r": {"a": everywhere, "r": {"data": tables}},
    }
    return "dstok_{}".format(ds.sign(to_sign, namespace="token"))


async def _counts(ds, movie_id=1):
    "Junction and referencing rows for a movie, by table"
    db = ds.get_database("data")
    sql = """
    select
      (select count(*) from movies where id = :id) as movies,
      (select count(*) from movie_actors where movie_id = :id) as movie_actors,
      (select count(*) from movie_genres where movie_id = :id) as movie_genres,
      (select count(*) from movie_studios where movie_id = :id) as movie_studios,
      (select count(*) from related_movies
         where movie_id = :id or related_id = :id) as related_movies,
      (select count(*) from reviews where movie_id = :id) as reviews,
      (select count(*) from credits where movie_id = :id) as credits
    """
    return dict((await db.execute(sql, {"id": movie_id})).dicts()[0])


MOVIE_1 = {
    "movies": 1,
    "movie_actors": 7,
    "movie_genres": 1,
    "movie_studios": 1,
    "related_movies": 3,
    "reviews": 1,
    "credits": 1,
}


MOVIE_RELATIONSHIPS = "movie_actors, movie_awards, movie_genres, movie_studios, related_movies.related_id, related_movies.movie_id"


async def _delete(ds, path, body=None, token=None):
    token = token or _write_token(ds)
    if body is None:
        return await ds.client.post(path, headers={"Authorization": f"Bearer {token}"})
    return await ds.client.post(path, json=body, headers=_headers(token))


async def test_row_delete_without_delete_m2m_leaves_links(movies_ds):
    assert await _counts(movies_ds) == MOVIE_1
    response = await _delete(movies_ds, "/data/movies/1/-/delete")
    assert response.status_code == 200
    # Exactly the existing response
    assert response.json() == {"ok": True}
    # Datasette does not enforce foreign keys: the links are left behind
    assert await _counts(movies_ds) == {**MOVIE_1, "movies": 0}


async def test_row_delete_empty_json_body_is_the_default(movies_ds):
    response = await _delete(movies_ds, "/data/movies/1/-/delete", {})
    assert response.json() == {"ok": True}
    assert await _counts(movies_ds) == {**MOVIE_1, "movies": 0}


async def test_row_delete_m2m_list(movies_ds):
    response = await _delete(
        movies_ds,
        "/data/movies/1/-/delete",
        {
            "delete_m2m": [
                "movie_actors",
                "related_movies.related_id",
                "related_movies.movie_id",
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        # Self-referential: both directions, when both are named
        "m2m_deleted": {
            "movie_actors": 7,
            "related_movies.related_id": 2,
            "related_movies.movie_id": 1,
        },
    }
    assert await _counts(movies_ds) == {
        **MOVIE_1,
        "movies": 0,
        "movie_actors": 0,
        "related_movies": 0,
    }
    # Other rows' links are untouched
    assert (await _counts(movies_ds, 2))["movie_actors"] == 1


async def test_row_delete_m2m_one_direction(movies_ds):
    response = await _delete(
        movies_ds,
        "/data/movies/1/-/delete",
        {"delete_m2m": ["related_movies.movie_id"]},
    )
    assert response.json()["m2m_deleted"] == {"related_movies.movie_id": 1}
    db = movies_ds.get_database("data")
    rows = [
        tuple(r) for r in await db.execute("select * from related_movies order by 1, 2")
    ]
    # (3, 1) is gone, the movie_id = 1 rows are still there
    assert rows == [(1, 2), (1, 3)]


async def test_row_delete_m2m_empty_list(movies_ds):
    response = await _delete(movies_ds, "/data/movies/1/-/delete", {"delete_m2m": []})
    assert response.json() == {"ok": True, "m2m_deleted": {}}
    assert await _counts(movies_ds) == {**MOVIE_1, "movies": 0}


@pytest.mark.parametrize("m2m_config", (False, ["movie_genres"]))
async def test_row_delete_m2m_relationship_hidden_by_configuration(m2m_config):
    # Configuration decides what is shown, not what can be cleaned up
    ds = Datasette(
        memory=True,
        config={"databases": {"data": {"tables": {"movies": {"m2m": m2m_config}}}}},
    )
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_delete_hidden", name="data")
    await db.execute_write_script(DISPLAY_SCHEMA)
    await ds.invoke_startup()
    assert "movie_actors" not in await _displayed_names(ds, "movies")
    response = await _delete(
        ds, "/data/movies/1/-/delete", {"delete_m2m": ["movie_actors"]}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "m2m_deleted": {"movie_actors": 7}}
    # Still needs delete-row on the junction table
    token = _restricted_token(ds, ["vt"], {"movies": ["dr"]})
    response = await _delete(
        ds, "/data/movies/2/-/delete", {"delete_m2m": ["movie_actors"]}, token=token
    )
    assert response.status_code == 403
    assert response.json()["errors"] == [
        "Permission denied: need delete-row on movie_actors"
    ]


async def test_row_delete_m2m_every_relationship(movies_ds):
    response = await _delete(
        movies_ds,
        "/data/movies/1/-/delete",
        {"delete_m2m": MOVIE_RELATIONSHIPS.split(", ")},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "m2m_deleted": {
            "movie_actors": 7,
            "movie_awards": 0,
            "movie_genres": 1,
            "movie_studios": 1,
            "related_movies.related_id": 2,
            "related_movies.movie_id": 1,
        },
    }
    # Tables that are not junction tables are never touched
    assert await _counts(movies_ds) == {
        "movies": 0,
        "movie_actors": 0,
        "movie_genres": 0,
        "movie_studios": 0,
        "related_movies": 0,
        "reviews": 1,
        "credits": 1,
    }


async def test_row_delete_m2m_permission_denied(movies_ds):
    token = _restricted_token(
        movies_ds, ["vt"], {"movies": ["dr"], "movie_actors": ["dr"]}
    )
    response = await _delete(
        movies_ds,
        "/data/movies/1/-/delete",
        {"delete_m2m": ["movie_actors", "movie_genres"]},
        token=token,
    )
    assert response.status_code == 403
    assert response.json()["errors"] == [
        "Permission denied: need delete-row on movie_genres"
    ]
    # Nothing was deleted, not even the row
    assert await _counts(movies_ds) == MOVIE_1


@pytest.mark.parametrize(
    "body,error",
    (
        (
            {"delete_m2m": ["movie_actors", "nope"]},
            "Not a many-to-many relationship of movies: nope. Use one of: "
            + MOVIE_RELATIONSHIPS,
        ),
        (
            # ?_m2m.reviews= works, but links cannot be deleted through it
            {"delete_m2m": ["reviews"]},
            (
                "Cannot delete links through reviews: it is a repeatable junction "
                "table. Delete those rows on the junction table, or list the "
                "relationship in the m2m configuration for movies"
            ),
        ),
        (
            {"delete_m2m": "movie_actors"},
            "delete_m2m must be a list of relationship names",
        ),
        (
            {"delete_m2m": [1]},
            "delete_m2m must be a list of relationship names",
        ),
        ({"delete_m2m": True}, "delete_m2m must be a list of relationship names"),
        ({"delete_m2m": False}, "delete_m2m must be a list of relationship names"),
        ({"delete_m2m": None}, "delete_m2m must be a list of relationship names"),
        ({"delete_m2m": [], "other": 1}, "Invalid keys: other"),
        ([], "JSON must be a dictionary"),
    ),
)
async def test_row_delete_m2m_errors(movies_ds, body, error):
    response = await _delete(movies_ds, "/data/movies/1/-/delete", body)
    assert response.status_code == 400
    assert response.json()["errors"] == [error]
    assert await _counts(movies_ds) == MOVIE_1


async def test_row_delete_m2m_invalid_json(movies_ds):
    response = await movies_ds.client.post(
        "/data/movies/1/-/delete",
        content=b"{nope",
        headers=_headers(_write_token(movies_ds)),
    )
    assert response.status_code == 400
    assert response.json()["errors"][0].startswith("Invalid JSON")
    assert await _counts(movies_ds) == MOVIE_1


async def test_row_delete_m2m_is_one_transaction(movies_ds):
    db = movies_ds.get_database("data")
    await db.execute_write("""
        create trigger keep_alien before delete on movies when old.id = 1
        begin select raise(abort, 'Alien stays'); end
    """)
    response = await _delete(
        movies_ds,
        "/data/movies/1/-/delete",
        {"delete_m2m": MOVIE_RELATIONSHIPS.split(", ")},
    )
    assert response.status_code == 400
    assert response.json()["errors"] == ["Alien stays"]
    # The links were deleted first, and rolled back
    assert await _counts(movies_ds) == MOVIE_1


async def test_row_delete_m2m_events_and_redirect(movies_ds):
    from datasette.events import DeleteRowEvent

    events = []

    async def track(event):
        events.append(event)

    movies_ds.track_event = track
    response = await _delete(
        movies_ds,
        "/data/movies/1/-/delete?_redirect_to_table=1",
        {"delete_m2m": ["movie_actors", "movie_awards", "movie_genres"]},
    )
    assert response.json() == {
        "ok": True,
        "m2m_deleted": {"movie_actors": 7, "movie_awards": 0, "movie_genres": 1},
        "redirect": "/data/movies",
    }
    # One event per junction row deleted, with its own primary key: both
    # columns for movie_actors, the rowid for movie_genres, which has no
    # primary key. Then the row's own event
    assert [(type(e), e.table, e.pks) for e in events] == [
        *[(DeleteRowEvent, "movie_actors", [1, actor]) for actor in range(1, 8)],
        (DeleteRowEvent, "movie_genres", [1]),
        (DeleteRowEvent, "movies", [1]),
    ]
    messages = movies_ds.unsign(response.cookies["ds_messages"], "messages")
    assert messages == [["Deleted row 1 (Alien) and 8 links", 1]]


async def test_row_delete_m2m_with_extra_columns(extra_ds):
    db = extra_ds.get_database("data")
    before = (
        await db.execute("select count(*) from film_crew where film_id = 1")
    ).first()[0]
    assert before
    response = await _delete(
        extra_ds, "/data/films/1/-/delete", {"delete_m2m": ["film_crew"]}
    )
    assert response.json()["m2m_deleted"] == {"film_crew": before}
    assert (
        await db.execute("select count(*) from film_crew where film_id = 1")
    ).first()[0] == 0


async def test_row_delete_m2m_configured_non_unique_relationship(extra_ds):
    # reviews is configured as a relationship and can link a pair twice:
    # every junction row is deleted, and counted
    db = extra_ds.get_database("data")
    before = (
        await db.execute("select count(*) from reviews where film_id = 1")
    ).first()[0]
    response = await _delete(
        extra_ds, "/data/films/1/-/delete", {"delete_m2m": ["reviews"]}
    )
    assert response.json()["m2m_deleted"] == {"reviews": before}


async def test_row_delete_m2m_many_rows(movies_ds):
    db = movies_ds.get_database("data")
    await db.execute_write_fn(
        lambda conn: conn.executemany(
            "insert into actors (id, name) values (?, ?)",
            [(i, f"Extra {i}") for i in range(100, 3100)],
        )
    )
    await db.execute_write(
        "insert into movie_actors (movie_id, actor_id) select 2, id from actors "
        "where id >= 100"
    )
    response = await _delete(
        movies_ds, "/data/movies/2/-/delete", {"delete_m2m": ["movie_actors"]}
    )
    assert response.json()["m2m_deleted"] == {"movie_actors": 3001}


async def test_row_delete_m2m_immutable(movies_ds):
    db = movies_ds.get_database("data")
    db.is_mutable = False
    try:
        response = await _delete(
            movies_ds, "/data/movies/1/-/delete", {"delete_m2m": ["movie_actors"]}
        )
    finally:
        db.is_mutable = True
    assert response.status_code == 403
    assert response.json()["errors"] == ["Database is immutable"]


# The lookup the delete dialog uses:
# /db/table/pk.json?_extra=m2m,foreign_key_tables,foreign_key_details&_m2m_size=0

FOREIGN_KEY_DETAILS_KEYS = {
    "other_table",
    "column",
    "other_column",
    "reference",
    "on_delete",
    "can_clear",
    "cannot_clear_reason",
    "junction",
    "m2m",
    "m2m_table",
    "m2m_column",
    "junction_kind",
    "can_remove",
    "junction_unknown",
}


async def test_foreign_key_tables_and_details_extras(movies_ds):
    response = await movies_ds.client.get(
        "/data/movies/1.json?_extra=m2m,foreign_key_tables,foreign_key_details"
        "&_m2m_size=0"
    )
    data = response.json()
    foreign_key_tables = data["foreign_key_tables"]
    assert {
        (item["other_table"], item["other_column"]): (
            item["count"],
            item["count_capped"],
            item["link"],
        )
        for item in foreign_key_tables
    } == {
        ("credits", "movie_id"): (1, False, "/data/credits?movie_id=1"),
        ("movie_actors", "movie_id"): (7, False, "/data/movie_actors?movie_id=1"),
        ("movie_awards", "movie_id"): (0, False, "/data/movie_awards?movie_id=1"),
        ("movie_genres", "movie_id"): (1, False, "/data/movie_genres?movie_id=1"),
        ("movie_studios", "movie_id"): (1, False, "/data/movie_studios?movie_id=1"),
        ("related_movies", "movie_id"): (2, False, "/data/related_movies?movie_id=1"),
        ("related_movies", "related_id"): (
            1,
            False,
            "/data/related_movies?related_id=1",
        ),
        ("reviews", "movie_id"): (1, False, "/data/reviews?movie_id=1"),
    }
    # foreign_key_tables items have the foreign key and its counts, and none
    # of the foreign_key_details keys
    assert {frozenset(item) for item in foreign_key_tables} == {
        frozenset(
            {"other_table", "column", "other_column", "count", "count_capped", "link"}
        )
    }
    # foreign_key_details: the same foreign keys in the same order, with no
    # counts
    details = data["foreign_key_details"]
    assert [
        (item["other_table"], item["column"], item["other_column"]) for item in details
    ] == [
        (item["other_table"], item["column"], item["other_column"])
        for item in foreign_key_tables
    ]
    assert {frozenset(item) for item in details} == {
        frozenset(FOREIGN_KEY_DETAILS_KEYS)
    }
    actors_details = next(
        item for item in details if item["other_table"] == "movie_actors"
    )
    assert actors_details == {
        "other_table": "movie_actors",
        "column": "id",
        "other_column": "movie_id",
        "reference": "movie_actors.movie_id",
        "on_delete": "NO ACTION",
        "can_clear": False,
        "cannot_clear_reason": "part of primary key",
        "junction": True,
        "m2m": "movie_actors",
        "m2m_table": "actors",
        "m2m_column": "actor_id",
        "junction_kind": "extra_columns",
        "can_remove": False,
        "junction_unknown": False,
    }
    # The m2m extra with _m2m_size=0 has the counts and no items
    actors = data["m2m"]["movie_actors"]
    assert actors["rows"]["1"]["total"] == 7
    assert actors["rows"]["1"]["items"] == []
    assert actors["near_column"] == "movie_id"


async def test_foreign_key_tables_count_cap(movies_ds, monkeypatch):
    import datasette.views.row

    monkeypatch.setattr(datasette.views.row, "FOREIGN_KEY_TABLES_COUNT_CAP", 3)
    response = await movies_ds.client.get(
        "/data/movies/1.json?_extra=foreign_key_tables"
    )
    counts = {
        (item["other_table"], item["other_column"]): (
            item["count"],
            item["count_capped"],
        )
        for item in response.json()["foreign_key_tables"]
    }
    # 7 movie_actors rows: stops at 3
    assert counts[("movie_actors", "movie_id")] == (3, True)
    # Exactly the cap is not capped
    assert counts[("related_movies", "movie_id")] == (2, False)
    assert counts[("credits", "movie_id")] == (1, False)
    # The row page says 3+: with ?_nom2m=1, so that movie_actors is shown
    # as a table that points at the row, not as a many-to-many relationship
    response = await movies_ds.client.get("/data/movies/1?_nom2m=1")
    section = Soup(response.text, "html.parser").select_one(".row-m2m")
    totals = {
        block["data-referenced-by"]: block.select_one("a.row-m2m-total").text
        for block in section.select(".row-m2m-reference")
        if block["data-referenced-by-column"] == "movie_id"
    }
    assert totals["movie_actors"] == "3+ total"
    assert totals["credits"] == "1 total"
    assert totals["related_movies"] == "2 total"
    actors = section.select_one('.row-m2m-reference[data-referenced-by="movie_actors"]')
    assert str(actors.select_one("a.row-m2m-total")) == (
        '<a class="row-m2m-total" href="/data/movie_actors?movie_id=1">3+ total</a>'
    )


def _interrupt_foreign_key_counts(monkeypatch):
    original_execute = datasette.database.Database.execute

    async def interrupted(self, sql, *args, **kwargs):
        if "limit :count_limit" in sql:
            raise QueryInterrupted(None, sql, {})
        return await original_execute(self, sql, *args, **kwargs)

    monkeypatch.setattr(datasette.database.Database, "execute", interrupted)


async def test_foreign_key_tables_timeout(movies_ds, monkeypatch):
    _interrupt_foreign_key_counts(monkeypatch)
    response = await movies_ds.client.get(
        "/data/movies/1.json?_extra=foreign_key_tables,foreign_key_details"
    )
    assert response.status_code == 200
    data = response.json()
    items = data["foreign_key_tables"]
    # Every foreign key is still listed, with its link, but no count
    assert len(items) == 8
    assert all(
        item["count"] is None and item["count_capped"] is False for item in items
    )
    assert items[0]["link"] == "/data/credits?movie_id=1"
    # foreign_key_details does not count, so it is unaffected
    assert [
        (item["other_table"], item["other_column"])
        for item in data["foreign_key_details"]
    ] == [(item["other_table"], item["other_column"]) for item in items]
    # The row page lists the tables, with no number
    response = await movies_ds.client.get("/data/movies/1?_nom2m=1")
    section = Soup(response.text, "html.parser").select_one(".row-m2m")
    assert len(section.select(".row-m2m-reference")) == 8
    actors = section.select_one('.row-m2m-reference[data-referenced-by="movie_actors"]')
    assert str(actors.select_one("a.row-m2m-total")) == (
        '<a class="row-m2m-total" href="/data/movie_actors?movie_id=1">all rows</a>'
    )
    assert (
        " ".join(actors.h3.text.split())
        == "movie_actors where movie_id = this all rows"
    )


async def test_foreign_key_details_runs_no_data_queries(movies_ds, monkeypatch):
    # Schema and permission checks only: no query reads the referencing tables
    original_execute = datasette.database.Database.execute
    queries = []

    async def recording(self, sql, *args, **kwargs):
        queries.append(sql)
        return await original_execute(self, sql, *args, **kwargs)

    monkeypatch.setattr(datasette.database.Database, "execute", recording)
    response = await movies_ds.client.get(
        "/data/movies/1.json?_extra=foreign_key_details"
    )
    assert response.status_code == 200
    assert len(response.json()["foreign_key_details"]) == 8
    referencing = (
        "credits",
        "movie_actors",
        "movie_awards",
        "movie_genres",
        "movie_studios",
        "related_movies",
        "reviews",
    )
    assert [
        sql
        for sql in queries
        if any(
            f"from {table}" in sql.lower() or f"from [{table}]" in sql.lower()
            for table in referencing
        )
    ] == []
    # The same check catches the foreign_key_tables counts
    queries.clear()
    await movies_ds.client.get("/data/movies/1.json?_extra=foreign_key_tables")
    assert any("from movie_actors" in sql for sql in queries)


# clear_references: set the foreign key columns that point at a deleted row
# to null, instead of leaving them pointing at its old id

REFERENCES_SCHEMA = """
    create table users (id integer primary key, name text);
    -- Two nullable references from one table
    create table posts (
        id integer primary key,
        author_id integer references users(id),
        editor_id integer references users(id),
        body text
    );
    create table badges (
        id integer primary key,
        user_id integer not null references users(id),
        name text
    );
    create table memberships (
        user_id integer references users(id),
        team text,
        primary key (user_id, team)
    );
    create table notes (
        id integer primary key,
        user_id integer references users(id) on delete set null,
        body text
    );
    insert into users values (1, 'ada'), (2, 'grace');
    insert into posts values (1, 1, 2, 'a'), (2, 1, 1, 'b'), (3, 2, 2, 'c'),
        (4, 1, null, 'd'), (5, 1, 2, 'e');
    insert into badges values (1, 1, 'early'), (2, 2, 'early');
    insert into memberships values (1, 'red'), (2, 'blue');
    insert into notes values (1, 1, 'x'), (2, 2, 'y');
"""


@pytest_asyncio.fixture
async def refs_ds():
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_clear_references", name="data")
    await db.execute_write_script(REFERENCES_SCHEMA)
    await ds.invoke_startup()
    return ds


async def _references(ds, user_id=1):
    db = ds.get_database("data")
    sql = """
    select
      (select count(*) from users where id = :id) as users,
      (select count(*) from posts where author_id = :id) as author_id,
      (select count(*) from posts where editor_id = :id) as editor_id,
      (select count(*) from badges where user_id = :id) as badges,
      (select count(*) from memberships where user_id = :id) as memberships,
      (select count(*) from notes where user_id = :id) as notes
    """
    return dict((await db.execute(sql, {"id": user_id})).dicts()[0])


USER_1 = {
    "users": 1,
    "author_id": 4,
    "editor_id": 1,
    "badges": 1,
    "memberships": 1,
    "notes": 1,
}

USER_REFERENCES = (
    "badges.user_id, memberships.user_id, notes.user_id, posts.author_id, "
    "posts.editor_id"
)


async def test_foreign_key_details_extra_says_what_can_be_cleared(refs_ds):
    response = await refs_ds.client.get(
        "/data/users/1.json?_extra=foreign_key_details",
        cookies={"ds_actor": refs_ds.client.actor_cookie({"id": "root"})},
    )
    items = {
        item["reference"]: {
            key: item[key]
            for key in (
                "other_table",
                "other_column",
                "column",
                "on_delete",
                "can_clear",
                "cannot_clear_reason",
            )
        }
        for item in response.json()["foreign_key_details"]
    }
    assert items == {
        "badges.user_id": {
            "other_table": "badges",
            "other_column": "user_id",
            "column": "id",
            "on_delete": "NO ACTION",
            "can_clear": False,
            "cannot_clear_reason": "not nullable",
        },
        "memberships.user_id": {
            "other_table": "memberships",
            "other_column": "user_id",
            "column": "id",
            "on_delete": "NO ACTION",
            "can_clear": False,
            "cannot_clear_reason": "part of primary key",
        },
        "notes.user_id": {
            "other_table": "notes",
            "other_column": "user_id",
            "column": "id",
            "on_delete": "SET NULL",
            "can_clear": True,
            "cannot_clear_reason": None,
        },
        "posts.author_id": {
            "other_table": "posts",
            "other_column": "author_id",
            "column": "id",
            "on_delete": "NO ACTION",
            "can_clear": True,
            "cannot_clear_reason": None,
        },
        "posts.editor_id": {
            "other_table": "posts",
            "other_column": "editor_id",
            "column": "id",
            "on_delete": "NO ACTION",
            "can_clear": True,
            "cannot_clear_reason": None,
        },
    }


async def test_foreign_key_details_extra_permission_to_clear(refs_ds):
    # Without update-row on posts, its references cannot be cleared
    refs_ds.config = {
        "databases": {
            "data": {
                "permissions": {"update-row": {"id": "root"}},
                "tables": {"posts": {"permissions": {"update-row": False}}},
            }
        }
    }
    response = await refs_ds.client.get(
        "/data/users/1.json?_extra=foreign_key_details",
        cookies={"ds_actor": refs_ds.client.actor_cookie({"id": "root"})},
    )
    reasons = {
        item["reference"]: item["cannot_clear_reason"]
        for item in response.json()["foreign_key_details"]
    }
    assert reasons["notes.user_id"] is None
    assert reasons["posts.author_id"] == "permission"


async def test_foreign_key_details_extra_immutable_database(refs_ds):
    db = refs_ds.get_database("data")
    db.is_mutable = False
    try:
        response = await refs_ds.client.get(
            "/data/users/1.json?_extra=foreign_key_details",
            cookies={"ds_actor": refs_ds.client.actor_cookie({"id": "root"})},
        )
    finally:
        db.is_mutable = True
    assert response.status_code == 200, response.text
    reasons = {
        item["reference"]: (item["can_clear"], item["cannot_clear_reason"])
        for item in response.json()["foreign_key_details"]
    }
    # Columns that could never be cleared keep their own reason
    assert reasons == {
        "badges.user_id": (False, "not nullable"),
        "memberships.user_id": (False, "part of primary key"),
        "notes.user_id": (False, "immutable"),
        "posts.author_id": (False, "immutable"),
        "posts.editor_id": (False, "immutable"),
    }


JUNCTION_REFERENCES_SCHEMA = """
    create table posts (id integer primary key, title text);
    create table tags (id integer primary key, name text);
    create table cats (id integer primary key, name text);
    create table places (id integer primary key, name text);
    -- A plain junction table, and one with extra columns
    create table post_tags (
        id integer primary key,
        post_id integer references posts(id),
        tag_id integer references tags(id)
    );
    create table post_cats (
        post_id integer references posts(id),
        cat_id integer references cats(id),
        primary key (post_id, cat_id)
    );
    -- A repeatable junction table: links only editable if configured
    create table post_places (
        id integer primary key,
        post_id integer references posts(id),
        place_id integer references places(id),
        note text
    );
    create index post_places_post on post_places(post_id);
    -- Not a junction table
    create table comments (
        id integer primary key,
        post_id integer references posts(id),
        body text
    );
    insert into posts values (1, 'One');
    insert into tags values (1, 'a'), (2, 'b');
    insert into cats values (1, 'x');
    insert into places values (1, 'here');
    insert into post_tags (post_id, tag_id) values (1, 1), (1, 2);
    insert into post_cats values (1, 1);
    insert into post_places (post_id, place_id, note) values (1, 1, 'n');
    insert into comments (post_id, body) values (1, 'Hi');
"""

JUNCTION_KEYS = (
    "junction",
    "m2m",
    "m2m_table",
    "m2m_column",
    "junction_kind",
    "can_remove",
)


async def _junction_references_ds(tables_config):
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "permissions": {
                        "update-row": {"id": "root"},
                        "delete-row": {"id": "root"},
                    },
                    "tables": tables_config,
                }
            }
        },
    )
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_junction_references", name="data")
    await db.execute_write_script(JUNCTION_REFERENCES_SCHEMA)
    await ds.invoke_startup()
    return ds


async def _junction_details(ds):
    response = await ds.client.get(
        "/data/posts/1.json?_extra=m2m,foreign_key_details&_m2m_size=0",
        cookies={"ds_actor": ds.client.actor_cookie({"id": "root"})},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    return set(data["m2m"]), {
        item["other_table"]: tuple(item[key] for key in JUNCTION_KEYS)
        for item in data["foreign_key_details"]
    }


@pytest.mark.parametrize(
    "m2m_config,shown",
    (
        (None, {"post_tags", "post_cats", "post_places"}),
        (["post_cats"], {"post_cats"}),
        (False, set()),
    ),
)
async def test_foreign_key_details_extra_marks_junction_tables(m2m_config, shown):
    # Whether or not the m2m configuration shows a relationship, its
    # junction table's reference says it is one, with the delete_m2m name
    tables = {} if m2m_config is None else {"posts": {"m2m": m2m_config}}
    ds = await _junction_references_ds(tables)
    m2m, details = await _junction_details(ds)
    assert m2m == shown
    assert details["post_tags"] == (
        True,
        "post_tags",
        "tags",
        "tag_id",
        "plain",
        True,
    )
    assert details["post_cats"] == (
        True,
        "post_cats",
        "cats",
        "cat_id",
        "plain",
        True,
    )
    # A repeatable junction table, so not a relationship whose links delete_m2m
    # deletes unless configured; and
    # an ordinary reference: unchanged
    not_a_junction = (False, None, None, None, None, None)
    assert details["post_places"] == not_a_junction
    assert details["comments"] == not_a_junction


async def test_foreign_key_details_extra_configured_junction_with_data():
    # A configured relationship through a table with data of its own
    ds = await _junction_references_ds({"posts": {"m2m": ["post_places", "post_cats"]}})
    _, details = await _junction_details(ds)
    assert details["post_places"] == (
        True,
        "post_places",
        "places",
        "place_id",
        "repeatable",
        True,
    )
    assert details["post_tags"][:2] == (True, "post_tags")


async def test_foreign_key_details_extra_junction_permission_denied():
    # No delete-row on the junction: still a junction table, which the
    # dialog warns about rather than offering to clear
    ds = await _junction_references_ds(
        {
            "posts": {"m2m": False},
            "post_tags": {"permissions": {"delete-row": False}},
        }
    )
    _, details = await _junction_details(ds)
    assert details["post_tags"] == (
        True,
        "post_tags",
        "tags",
        "tag_id",
        "plain",
        False,
    )
    assert details["post_cats"][-1] is True


async def test_row_delete_deletes_hidden_junction_rows():
    # What the dialog sends for a relationship hidden by the m2m configuration
    ds = await _junction_references_ds({"posts": {"m2m": ["post_cats"]}})
    response = await _delete(
        ds,
        "/data/posts/1/-/delete",
        {"delete_m2m": ["post_tags"], "clear_references": ["comments.post_id"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["m2m_deleted"] == {"post_tags": 2}
    db = ds.get_database("data")
    assert (await db.execute("select count(*) from post_tags")).single_value() == 0


async def test_row_delete_clear_references_list(refs_ds):
    response = await _delete(
        refs_ds,
        "/data/users/1/-/delete",
        {"clear_references": ["posts.author_id", "posts.editor_id"]},
    )
    assert response.status_code == 200, response.text
    # Two columns of one table, each cleared and counted on its own
    assert response.json() == {
        "ok": True,
        "references_cleared": {"posts.author_id": 4, "posts.editor_id": 1},
    }
    assert await _references(refs_ds) == {
        **USER_1,
        "users": 0,
        "author_id": 0,
        "editor_id": 0,
    }
    db = refs_ds.get_database("data")
    rows = [
        tuple(r) for r in await db.execute("select id, author_id, editor_id from posts")
    ]
    # The rows are kept, and other users' references are untouched
    assert rows == [
        (1, None, 2),
        (2, None, None),
        (3, 2, 2),
        (4, None, None),
        (5, None, 2),
    ]


async def test_row_delete_clear_references_every_clearable(refs_ds):
    response = await _delete(
        refs_ds,
        "/data/users/1/-/delete",
        {"clear_references": ["notes.user_id", "posts.author_id", "posts.editor_id"]},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "references_cleared": {
            "notes.user_id": 1,
            "posts.author_id": 4,
            "posts.editor_id": 1,
        },
    }
    assert await _references(refs_ds) == {
        "users": 0,
        "author_id": 0,
        "editor_id": 0,
        "badges": 1,
        "memberships": 1,
        "notes": 0,
    }


async def test_row_delete_clear_references_names_with_dots(refs_ds):
    # A reference is matched as a whole string, never split on its dots
    db = refs_ds.get_database("data")
    await db.execute_write_script("""
        create table [old.posts] (
            id integer primary key,
            user_id integer references users(id)
        );
        create table logs (
            id integer primary key,
            [by.user] integer references users(id)
        );
        insert into [old.posts] values (1, 1), (2, 2);
        insert into logs values (1, 1), (2, 1), (3, 2);
        """)
    response = await refs_ds.client.get(
        "/data/users/1.json?_extra=foreign_key_details",
        cookies={"ds_actor": refs_ds.client.actor_cookie({"id": "root"})},
    )
    references = {
        item["reference"]: item["can_clear"]
        for item in response.json()["foreign_key_details"]
    }
    assert references["old.posts.user_id"] is True
    assert references["logs.by.user"] is True
    response = await _delete(
        refs_ds,
        "/data/users/1/-/delete",
        {"clear_references": ["old.posts.user_id", "logs.by.user"]},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "references_cleared": {"old.posts.user_id": 1, "logs.by.user": 2},
    }
    assert [tuple(r) for r in await db.execute("select * from [old.posts]")] == [
        (1, None),
        (2, 2),
    ]
    assert [tuple(r) for r in await db.execute("select * from logs")] == [
        (1, None),
        (2, None),
        (3, 2),
    ]


async def test_row_delete_clear_references_empty_and_no_key(refs_ds):
    response = await _delete(
        refs_ds, "/data/users/2/-/delete", {"clear_references": []}
    )
    assert response.json() == {"ok": True, "references_cleared": {}}
    # Without the key: just the row
    response = await _delete(refs_ds, "/data/users/1/-/delete")
    assert response.json() == {"ok": True}
    assert await _references(refs_ds) == {**USER_1, "users": 0}


@pytest.mark.parametrize(
    "body,error",
    (
        (
            {"clear_references": ["posts.author_id", "badges.user_id"]},
            "Cannot clear badges.user_id: it is NOT NULL",
        ),
        (
            {"clear_references": ["memberships.user_id"]},
            (
                "Cannot clear memberships.user_id: it is part of the primary "
                "key of memberships"
            ),
        ),
        (
            {"clear_references": ["posts.nope", "users.id"]},
            "Not a foreign key that references users: posts.nope, users.id. "
            "Use one of: " + USER_REFERENCES,
        ),
        (
            {"clear_references": "posts.author_id"},
            "clear_references must be a list of table.column names",
        ),
        (
            {"clear_references": [1]},
            "clear_references must be a list of table.column names",
        ),
        (
            {"clear_references": True},
            "clear_references must be a list of table.column names",
        ),
        (
            {"clear_references": False},
            "clear_references must be a list of table.column names",
        ),
    ),
)
async def test_row_delete_clear_references_errors(refs_ds, body, error):
    response = await _delete(refs_ds, "/data/users/1/-/delete", body)
    assert response.status_code == 400
    assert response.json()["errors"] == [error]
    # Nothing was changed or deleted, not even the references that could be
    # cleared
    assert await _references(refs_ds) == USER_1


async def test_row_delete_clear_references_permission_denied(refs_ds):
    token = _restricted_token(refs_ds, ["vt"], {"users": ["dr"], "notes": ["ur"]})
    response = await _delete(
        refs_ds,
        "/data/users/1/-/delete",
        {"clear_references": ["notes.user_id", "posts.author_id"]},
        token=token,
    )
    assert response.status_code == 403
    assert response.json()["errors"] == ["Permission denied: need update-row on posts"]
    assert await _references(refs_ds) == USER_1


async def test_row_delete_clear_references_is_one_transaction(refs_ds):
    db = refs_ds.get_database("data")
    await db.execute_write("""
        create trigger keep_ada before delete on users when old.id = 1
        begin select raise(abort, 'Ada stays'); end
    """)
    response = await _delete(
        refs_ds,
        "/data/users/1/-/delete",
        {"clear_references": ["notes.user_id", "posts.author_id"]},
    )
    assert response.status_code == 400
    assert response.json()["errors"] == ["Ada stays"]
    # The references were cleared first, and rolled back
    assert await _references(refs_ds) == USER_1


async def test_row_delete_clear_references_past_the_count_cap(refs_ds, monkeypatch):
    import datasette.views.row

    # Counts stop at the cap; clearing does not
    monkeypatch.setattr(datasette.views.row, "FOREIGN_KEY_TABLES_COUNT_CAP", 2)
    response = await refs_ds.client.get(
        "/data/users/1.json?_extra=foreign_key_tables",
        cookies={"ds_actor": refs_ds.client.actor_cookie({"id": "root"})},
    )
    author = next(
        item
        for item in response.json()["foreign_key_tables"]
        if (item["other_table"], item["other_column"]) == ("posts", "author_id")
    )
    assert (author["count"], author["count_capped"]) == (2, True)
    response = await _delete(
        refs_ds, "/data/users/1/-/delete", {"clear_references": ["posts.author_id"]}
    )
    assert response.json()["references_cleared"] == {"posts.author_id": 4}


async def test_row_delete_clear_references_events_and_redirect(refs_ds):
    from datasette.events import DeleteRowEvent, UpdateRowEvent

    events = []

    async def track(event):
        events.append(event)

    refs_ds.track_event = track
    response = await _delete(
        refs_ds,
        "/data/users/1/-/delete?_redirect_to_table=1",
        {"clear_references": ["posts.editor_id", "notes.user_id"]},
    )
    assert response.json() == {
        "ok": True,
        "references_cleared": {"posts.editor_id": 1, "notes.user_id": 1},
        "redirect": "/data/users",
    }
    # One update-row event per row that changed, then the delete
    assert [(type(e), e.table, e.pks) for e in events] == [
        (UpdateRowEvent, "posts", [2]),
        (UpdateRowEvent, "notes", [1]),
        (DeleteRowEvent, "users", [1]),
    ]
    messages = refs_ds.unsign(response.cookies["ds_messages"], "messages")
    assert messages == [["Deleted row 1 (ada), cleared 2 references", 1]]


async def test_row_delete_clear_references_immutable(refs_ds):
    db = refs_ds.get_database("data")
    db.is_mutable = False
    try:
        response = await _delete(
            refs_ds, "/data/users/1/-/delete", {"clear_references": ["notes.user_id"]}
        )
    finally:
        db.is_mutable = True
    assert response.status_code == 403
    assert response.json()["errors"] == ["Database is immutable"]


async def test_row_delete_cannot_both_delete_and_clear(extra_ds):
    # reviews is a configured relationship of films whose film_id is
    # nullable: its rows can be deleted with the film, or kept and cleared
    db = extra_ds.get_database("data")
    before = (
        await db.execute("select count(*) from reviews where film_id = 1")
    ).first()[0]
    assert before
    response = await _delete(
        extra_ds,
        "/data/films/1/-/delete",
        {"delete_m2m": ["reviews"], "clear_references": ["reviews.film_id"]},
    )
    assert response.status_code == 400
    assert response.json()["errors"] == [
        "Cannot both delete and clear reviews.film_id: delete_m2m deletes reviews"
    ]
    assert (await db.execute("select count(*) from films where id = 1")).first()[0]
    assert (await db.execute("select count(*) from reviews where film_id = 1")).first()[
        0
    ] == before


async def test_row_delete_clear_instead_of_delete(extra_ds):
    db = extra_ds.get_database("data")
    before = (
        await db.execute("select count(*) from reviews where film_id = 1")
    ).first()[0]
    response = await _delete(
        extra_ds,
        "/data/films/1/-/delete",
        {"delete_m2m": ["film_crew"], "clear_references": ["reviews.film_id"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["references_cleared"] == {"reviews.film_id": before}
    # The reviews are kept, with no film
    assert (
        await db.execute("select count(*) from reviews where film_id is null")
    ).first()[0] == before


# Extra column values shown in pills

PILL_SCHEMA = """
    create table films (id integer primary key, title text);
    create table people (id integer primary key, name text);
    -- No extra columns
    create table film_fans (
        film_id integer not null references films(id),
        person_id integer not null references people(id),
        primary key (film_id, person_id)
    );
    -- One extra column
    create table film_actors (
        film_id integer not null references films(id),
        person_id integer not null references people(id),
        role text,
        primary key (film_id, person_id)
    );
    -- Two, one of them a number
    create table film_jobs (
        film_id integer not null references films(id),
        person_id integer not null references people(id),
        job text,
        hours real,
        primary key (film_id, person_id)
    );
    -- Three
    create table film_crew (
        film_id integer not null references films(id),
        person_id integer not null references people(id),
        job text not null,
        department text,
        credited integer not null default 1,
        primary key (film_id, person_id)
    );
    -- A blob
    create table film_photos (
        film_id integer not null references films(id),
        person_id integer not null references people(id),
        caption text,
        photo blob,
        primary key (film_id, person_id)
    );
    -- No declared type
    create table film_scores (
        film_id integer not null references films(id),
        person_id integer not null references people(id),
        score,
        primary key (film_id, person_id)
    );
    -- Can link a pair more than once. The id is not an extra column
    create table film_credits (
        id integer primary key,
        film_id integer references films(id),
        person_id integer references people(id),
        job text
    );
    -- So that it is detected, read-only
    create index film_credits_film on film_credits(film_id);
    -- Five, one of them a blob: too many to be detected, so it is only shown
    -- when configured
    create table film_notes (
        film_id integer not null references films(id),
        person_id integer not null references people(id),
        note text,
        scan blob,
        pages integer,
        rating real,
        source text,
        primary key (film_id, person_id)
    );
    -- Every extra column is a blob
    create table film_scans (
        film_id integer not null references films(id),
        person_id integer not null references people(id),
        front blob,
        back blob,
        primary key (film_id, person_id)
    );
    -- award is part of the primary key but not a foreign key, so it is an
    -- extra column. Detected, read-only, through the primary key's index
    create table film_awards (
        film_id integer not null references films(id),
        person_id integer not null references people(id),
        award text,
        year integer,
        primary key (film_id, person_id, award)
    );
    insert into films values (1, 'Alpha'), (2, 'Beta');
    insert into people values (1, 'Ann'), (2, 'Bo'), (3, 'Cy');
    insert into film_fans values (1, 1);
    insert into film_actors values (1, 1, 'Lead'), (1, 2, null), (1, 3, '');
    insert into film_jobs values (1, 1, 'Editor', 12.5), (1, 2, null, 3);
    insert into film_crew values (1, 1, 'Editor', 'Editing', 1);
    insert into film_photos values (1, 1, 'Smiling', x'00ff');
    insert into film_scores values (1, 1, 7);
    insert into film_credits (film_id, person_id, job) values
        (1, 1, 'Editor'), (1, 1, 'Producer'), (1, 1, 'Editor'), (1, 1, ''),
        (1, 2, null);
    insert into film_notes values (1, 1, 'Long take', x'01', 12, 4.5, 'BBC');
    insert into film_scans values (1, 1, x'ff', null);
    insert into film_awards values (1, 1, 'Oscar', 2001);
    -- Film 2: links whose shown values are all empty
    insert into film_crew values (2, 2, '', null, 0);
    insert into film_actors values (2, 2, '');
"""

PILL_JUNCTIONS = [
    "film_fans",
    "film_actors",
    "film_jobs",
    "film_crew",
    "film_photos",
    "film_scores",
    "film_credits",
    "film_notes",
    "film_scans",
    "film_awards",
]


async def _pill_ds(entries=None):
    "A Datasette with PILL_SCHEMA, optionally with an m2m list for films"
    tables = {}
    if entries is not None:
        tables["films"] = {"m2m": entries}
    ds = Datasette(memory=True, config={"databases": {"data": {"tables": tables}}})
    db = ds.add_memory_database("test_m2m_pills_" + uuid.uuid4().hex, name="data")
    await db.execute_write_script(PILL_SCHEMA)
    await ds.invoke_startup()
    return ds


def _pill_cell(html, name, row="1"):
    soup = Soup(html, "html.parser")
    cell = soup.select_one(f'td.m2m-col[data-m2m="{name}"][data-row-path="{row}"]')
    if cell is None:
        cell = soup.select_one(f'.row-m2m-items[data-m2m="{name}"]')
    return cell


def _pills(html, name, row="1"):
    """
    ``(label, href)`` for each plain pill in the films row cell for name,
    and ``(label, href, values, junction row href)`` for each split pill.
    The values are the right half's text, such as "Editor · Editing+1"
    """
    pills = []
    for pill in _pill_cell(html, name, row).select(".m2m-item"):
        if "m2m-item-split" not in pill["class"]:
            pills.append((pill.get_text(), pill["href"]))
            continue
        label = pill.select_one(".m2m-item-label")
        extra = pill.select_one(".m2m-item-extra")
        pills.append(
            (label.get_text(), label["href"], extra.get_text(), extra.get("href"))
        )
    return pills


async def test_m2m_pill_columns_default_rule():
    # Configured: film_notes has five extra columns, too many to be detected
    ds = await _pill_ds(PILL_JUNCTIONS)
    m2m = await _m2m_extra(ds, "/data/films.json?_extra=m2m")
    assert {
        name: (m2m[name]["pill_columns"], m2m[name]["pill_columns_more"])
        for name in PILL_JUNCTIONS
    } == {
        # 0 extra columns: nothing to show, and nothing to count
        "film_fans": ([], 0),
        # 1 and 2 text or number columns: all shown
        "film_actors": (["role"], 0),
        "film_jobs": (["job", "hours"], 0),
        # 3: the first two, and one more
        "film_crew": (["job", "department"], 1),
        # A blob is never shown, but is counted
        "film_photos": (["caption"], 1),
        # No declared type: shown
        "film_scores": (["score"], 0),
        # The integer primary key does not count
        "film_credits": (["job"], 0),
        # 5: the first two text or number columns, in table order, skipping
        # the blob; the other three, the blob among them, are counted
        "film_notes": (["note", "pages"], 3),
        # Only blobs: nothing shown, both counted
        "film_scans": ([], 2),
        # A primary key column that is not a foreign key is an extra column
        "film_awards": (["award", "year"], 0),
    }
    assert all(m2m[name]["pill_columns_error"] is None for name in PILL_JUNCTIONS)


async def test_m2m_pill_html_table_page():
    # Configured: film_notes has five extra columns, too many to be detected
    ds = await _pill_ds(PILL_JUNCTIONS)
    html = (await ds.client.get("/data/films")).text
    # Highest key first. An empty string or null adds nothing, so those
    # links get a plain pill, since there are no other columns to count
    assert _pills(html, "film_actors") == [
        ("Cy", "/data/people/3"),
        ("Bo", "/data/people/2"),
        ("Ann", "/data/people/1", "Lead", "/data/film_actors/1,1"),
    ]
    # Values joined by a middle dot, empty ones skipped
    assert _pills(html, "film_jobs") == [
        ("Bo", "/data/people/2", "3.0", "/data/film_jobs/1,2"),
        ("Ann", "/data/people/1", "Editor · 12.5", "/data/film_jobs/1,1"),
    ]
    # Three extra columns: the first two, then "+1"
    assert _pills(html, "film_crew") == [
        ("Ann", "/data/people/1", "Editor · Editing+1", "/data/film_crew/1,1")
    ]
    assert _pills(html, "film_fans") == [("Ann", "/data/people/1")]
    assert _pills(html, "film_scores") == [
        ("Ann", "/data/people/1", "7", "/data/film_scores/1,1")
    ]
    assert _pills(html, "film_photos") == [
        ("Ann", "/data/people/1", "Smiling+1", "/data/film_photos/1,1")
    ]
    assert _pills(html, "film_notes") == [
        ("Ann", "/data/people/1", "Long take · 12+3", "/data/film_notes/1,1")
    ]
    # Only blobs: just "+2"
    assert _pills(html, "film_scans") == [
        ("Ann", "/data/people/1", "+2", "/data/film_scans/1,1")
    ]
    assert _pills(html, "film_awards") == [
        ("Ann", "/data/people/1", "Oscar · 2001", "/data/film_awards/1,1,Oscar")
    ]
    # A pair linked more than once: one split pill for each junction row
    # with a value, in primary key order, and one plain pill for those
    # without
    assert _pills(html, "film_credits") == [
        ("Bo", "/data/people/2"),
        ("Ann", "/data/people/1", "Editor", "/data/film_credits/1"),
        ("Ann", "/data/people/1", "Producer", "/data/film_credits/2"),
        ("Ann", "/data/people/1", "Editor", "/data/film_credits/3"),
        ("Ann", "/data/people/1"),
    ]
    # A link whose shown values are all empty: just "+1" when the junction
    # has other columns, still linking to the junction row. Without other
    # columns it is a plain pill
    assert _pills(html, "film_crew", row="2") == [
        ("Bo", "/data/people/2", "+1", "/data/film_crew/2,2")
    ]
    assert _pills(html, "film_actors", row="2") == [("Bo", "/data/people/2")]
    # Each half has its own title, and the right half its own accessible
    # name, which includes its visible text
    soup = Soup(html, "html.parser")
    pill = soup.select_one(
        'td[data-m2m="film_jobs"][data-row-path="1"] .m2m-item-split[data-value="1"]'
    )
    assert pill.name == "span"
    label, extra = pill.find_all(recursive=False)
    assert (label.name, label["class"], label["title"]) == (
        "a",
        ["m2m-item-label"],
        "Ann",
    )
    assert (extra.name, extra["class"], extra["title"], extra["aria-label"]) == (
        "a",
        ["m2m-item-extra"],
        "film_jobs row: job: Editor, hours: 12.5",
        "film_jobs row: job: Editor, hours: 12.5",
    )

    def right_half(name, row="1"):
        return soup.select_one(
            f'td[data-m2m="{name}"][data-row-path="{row}"] .m2m-item-extra'
        )

    # The title lists every extra column, not only those shown, with null,
    # empty and binary values described
    assert right_half("film_jobs")["title"] == "film_jobs row: job: null, hours: 3.0"
    assert right_half("film_crew")["title"] == (
        "film_crew row: job: Editor, department: Editing, credited: 1"
    )
    assert right_half("film_notes")["title"] == (
        "film_notes row: note: Long take, scan: <Binary: 1 bytes>, pages: 12, "
        "rating: 4.5, source: BBC"
    )
    assert right_half("film_awards")["title"] == (
        "film_awards row: award: Oscar, year: 2001"
    )
    crew_2 = right_half("film_crew", "2")
    assert crew_2["title"] == (
        "film_crew row: job: (empty), department: null, credited: 0"
    )
    assert crew_2["aria-label"] == crew_2["title"]
    # The values and "+N" are separate spans, so "+N" can stay visible
    # while the values are cut. A right half with only "+N" has its own
    # class
    crew = right_half("film_crew")
    assert [(span["class"], span.get_text()) for span in crew.find_all("span")] == [
        (["m2m-item-values"], "Editor · Editing"),
        (["m2m-item-more"], "+1"),
    ]
    assert crew["class"] == ["m2m-item-extra"]
    assert crew_2["class"] == ["m2m-item-extra", "m2m-item-extra-more"]
    assert [span["class"] for span in crew_2.find_all("span")] == [["m2m-item-more"]]
    scans = right_half("film_scans")
    assert scans["class"] == ["m2m-item-extra", "m2m-item-extra-more"]
    assert scans["title"] == "film_scans row: front: <Binary: 1 bytes>, back: null"
    # The pills of a relationship with pill columns or "+N" are in an
    # m2m-items-split list, the others in a plain one
    for name in ("film_jobs", "film_scans"):
        cell = _pill_cell(html, name)
        assert cell.select_one(".m2m-items")["class"] == [
            "m2m-items",
            "m2m-items-split",
        ]
    cell = _pill_cell(html, "film_fans")
    assert cell.select_one(".m2m-items")["class"] == ["m2m-items"]


async def test_m2m_pill_html_row_page():
    ds = await _pill_ds()
    html = (await ds.client.get("/data/films/1")).text
    assert ("Ann", "/data/people/1", "Lead", "/data/film_actors/1,1") in _pills(
        html, "film_actors"
    )
    assert [p[2] for p in _pills(html, "film_credits") if len(p) == 4] == [
        "Editor",
        "Producer",
        "Editor",
    ]


async def test_m2m_pill_values_are_escaped():
    ds = await _pill_ds()
    db = ds.get_database("data")
    await db.execute_write(
        "update film_actors set role = ? where person_id = 1",
        ['<script>alert("x")</script> & "quotes"'],
    )
    await db.execute_write("update people set name = ? where id = 1", ["<b>Ann</b>"])
    html = (await ds.client.get("/data/films")).text
    assert "<script>alert" not in html
    assert "<b>Ann</b>" not in html
    assert (
        '<a class="m2m-item-label" href="/data/people/1" '
        'title="&lt;b&gt;Ann&lt;/b&gt;">&lt;b&gt;Ann&lt;/b&gt;</a>'
    ) in html
    escaped = "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt; &amp; &#34;quotes&#34;"
    assert (
        f'<a class="m2m-item-extra" href="/data/film_actors/1,1" '
        f'title="film_actors row: role: {escaped}" '
        f'aria-label="film_actors row: role: {escaped}">'
        f'<span class="m2m-item-values">{escaped}</span></a>'
    ) in html
    assert _pills(html, "film_actors")[-1] == (
        "<b>Ann</b>",
        "/data/people/1",
        '<script>alert("x")</script> & "quotes"',
        "/data/film_actors/1,1",
    )
    # Values that are not shown, only listed in the title, are escaped too
    await db.execute_write(
        "update film_crew set credited = ? where person_id = 1",
        ['<img src=x onerror="y"> & co'],
    )
    html = (await ds.client.get("/data/films")).text
    assert "<img src=x" not in html
    title = (
        "film_crew row: job: Editor, department: Editing, credited: "
        "&lt;img src=x onerror=&#34;y&#34;&gt; &amp; co"
    )
    assert (
        f'<a class="m2m-item-extra" href="/data/film_crew/1,1" title="{title}" '
        f'aria-label="{title}"><span class="m2m-item-values">Editor · Editing'
        '</span><span class="m2m-item-more">+1</span></a>'
    ) in html
    extra = _pill_cell(html, "film_crew").select_one(".m2m-item-extra")
    assert extra["title"] == (
        'film_crew row: job: Editor, department: Editing, credited: <img src=x onerror="y"> & co'
    )


def test_m2m_pill_html_without_junction_url():
    # A link without a URL for its junction row gets a right half that is
    # plain text, not a link
    entry = {
        "items": [
            {
                "value": 1,
                "label": "Ann & <Bo>",
                "url": "/data/people/1",
                "links": [{"through": {"role": "<Lead>"}}],
            }
        ],
        "truncated": False,
    }
    html = str(m2m_items_html(entry, info={"pill_columns": ["role"], "junction": "j"}))
    assert html == (
        '<span class="m2m-items m2m-items-split">'
        '<span class="m2m-item m2m-item-split" data-value="1">'
        '<a class="m2m-item-label" href="/data/people/1" '
        'title="Ann &amp; &lt;Bo&gt;">Ann &amp; &lt;Bo&gt;</a>'
        '<span class="m2m-item-extra" title="j row: role: &lt;Lead&gt;" '
        'aria-label="j row: role: &lt;Lead&gt;">'
        '<span class="m2m-item-values">&lt;Lead&gt;</span></span></span></span>'
    )


@pytest.mark.parametrize(
    "through,shown,title",
    (
        # Booleans are shown as SQLite stores them
        ({"flag": True}, [("flag", "1")], "j row: flag: 1"),
        ({"flag": False}, [("flag", "0")], "j row: flag: 0"),
        # Objects and lists are not shown in the pill, but are in its title
        ({"tags": ["a", "b"]}, [], 'j row: tags: ["a", "b"]'),
        ({"meta": {"a": 1}}, [], 'j row: meta: {"a": 1}'),
        # Numbers as they are
        ({"stars": 2.0}, [("stars", "2.0")], "j row: stars: 2.0"),
        # No extra columns at all
        ({}, [], "j row"),
    ),
)
def test_m2m_pill_values_and_title(through, shown, title):
    from datasette.m2m_html import pill_extra_values, pill_title

    link = {"url": "/data/j/1", "through": through}
    assert pill_extra_values(link, list(through)) == shown
    assert pill_title(link, "j") == title


def test_m2m_pill_title_without_through():
    from datasette.m2m_html import pill_title

    assert pill_title({"url": "/data/j/1"}, "j") == "j row"


def test_m2m_pill_html_more_only():
    # A link with no values to show, of a junction table with other extra
    # columns: the right half is just "+N", with every value in its title
    entry = {
        "items": [
            {
                "value": "a&b",
                "label": "<Ann>",
                "url": "/data/people/a~26b",
                "links": [
                    {
                        "url": "/data/j/1",
                        "through": {
                            "role": "",
                            "note": 'Says "hi" & <waves>',
                            "long": "x" * 100,
                        },
                        "truncated_columns": ["long"],
                    }
                ],
            }
        ],
        "truncated": False,
    }
    info = {"pill_columns": ["role"], "pill_columns_more": 2, "junction": "j<1>"}
    html = str(m2m_items_html(entry, info=info))
    title = (
        "j&lt;1&gt; row: role: (empty), note: Says &#34;hi&#34; &amp; "
        "&lt;waves&gt;, long: " + "x" * 100 + "…"
    )
    assert html == (
        '<span class="m2m-items m2m-items-split">'
        '<span class="m2m-item m2m-item-split" data-value="&#34;a&amp;b&#34;">'
        '<a class="m2m-item-label" href="/data/people/a~26b" '
        'title="&lt;Ann&gt;">&lt;Ann&gt;</a>'
        f'<a class="m2m-item-extra m2m-item-extra-more" href="/data/j/1" '
        f'title="{title}" aria-label="{title}">'
        '<span class="m2m-item-more">+2</span></a></span></span>'
    )
    # No pill columns and no "+N": plain pills
    html = str(m2m_items_html(entry, info={"pill_columns": [], "junction": "j"}))
    assert html == (
        '<span class="m2m-items"><a class="m2m-item" href="/data/people/a~26b" '
        'data-value="&#34;a&amp;b&#34;">&lt;Ann&gt;</a></span>'
    )


async def test_m2m_pill_columns_config():
    ds = await _pill_ds(
        [
            {"name": "film_crew", "pill_columns": ["credited"]},
            {"name": "film_actors", "pill_columns": []},
            {"name": "film_jobs", "pill_columns": False},
            {
                "name": "film_photos",
                "pill_columns": ["caption"],
                "label": "photos",
            },
            {"name": "film_notes", "pill_columns": ["source", "note"]},
            {"name": "film_scans", "pill_columns": []},
            "film_credits",
        ]
    )
    m2m = await _m2m_extra(ds, "/data/films.json?_extra=m2m")
    assert {
        name: (info["pill_columns"], info["pill_columns_more"])
        for name, info in m2m.items()
    } == {
        # A list names exactly the columns to show, in its order, and "+N"
        # counts the others
        "film_crew": (["credited"], 2),
        # [] and false: no values and no "+N"
        "film_actors": ([], 0),
        "film_jobs": ([], 0),
        "film_photos": (["caption"], 1),
        "film_notes": (["source", "note"], 3),
        "film_scans": ([], 0),
        # Listed by name alone: the default rule
        "film_credits": (["job"], 0),
    }
    html = (await ds.client.get("/data/films")).text
    assert _pills(html, "film_crew") == [
        ("Ann", "/data/people/1", "1+2", "/data/film_crew/1,1")
    ]
    assert _pills(html, "film_notes") == [
        ("Ann", "/data/people/1", "BBC · Long take+3", "/data/film_notes/1,1")
    ]
    assert _pills(html, "film_photos") == [
        ("Ann", "/data/people/1", "Smiling+1", "/data/film_photos/1,1")
    ]
    # [] and false: plain pills, with no right half at all, even for a
    # junction table whose columns would otherwise get "+N"
    assert _pills(html, "film_actors")[-1] == ("Ann", "/data/people/1")
    assert _pills(html, "film_jobs") == [
        ("Bo", "/data/people/2"),
        ("Ann", "/data/people/1"),
    ]
    assert _pills(html, "film_scans") == [("Ann", "/data/people/1")]
    for name in ("film_actors", "film_jobs", "film_scans"):
        assert not _pill_cell(html, name).select(".m2m-item-split, .m2m-items-split")
    # Up to three, here every extra column, so no "+N"
    ds = await _pill_ds(
        [{"name": "film_crew", "pill_columns": ["job", "department", "credited"]}]
    )
    m2m = await _m2m_extra(ds, "/data/films.json?_extra=m2m")
    assert m2m["film_crew"]["pill_columns_more"] == 0
    html = (await ds.client.get("/data/films")).text
    assert _pills(html, "film_crew")[0][2] == "Editor · Editing · 1"
    # A configured list whose values are all empty for a link: just "+N"
    assert _pills(html, "film_crew", row="2") == [
        ("Bo", "/data/people/2", "0", "/data/film_crew/2,2")
    ]
    ds = await _pill_ds([{"name": "film_crew", "pill_columns": ["department"]}])
    html = (await ds.client.get("/data/films")).text
    assert _pills(html, "film_crew", row="2") == [
        ("Bo", "/data/people/2", "+2", "/data/film_crew/2,2")
    ]


@pytest.mark.parametrize(
    "entry,error",
    (
        (
            {"name": "film_crew", "pill_columns": ["jobb"]},
            (
                "Unknown column in pill_columns for film_crew on films: jobb. "
                "Its extra columns are: job, department, credited"
            ),
        ),
        (
            {"name": "film_fans", "pill_columns": ["x", "y"]},
            (
                "Unknown columns in pill_columns for film_fans on films: x, y. "
                "film_fans has no extra columns"
            ),
        ),
        (
            {"name": "film_photos", "pill_columns": ["photo"]},
            (
                "pill_columns for film_photos on films cannot show photo: only text "
                "and number columns can be shown"
            ),
        ),
        (
            {"name": "film_crew", "pill_columns": "job"},
            (
                "pill_columns for film_crew on films must be a list of column names, "
                "or false"
            ),
        ),
        (
            {
                "name": "film_crew",
                "pill_columns": ["job", "department", "credited", "job2"],
            },
            "pill_columns for film_crew on films can list at most 3 columns",
        ),
    ),
)
async def test_m2m_pill_columns_config_errors(entry, error):
    ds = await _pill_ds([entry])
    name = entry["name"]
    m2m = await _m2m_extra(ds, "/data/films.json?_extra=m2m")
    # The page still works, with no values or "+N" in the pills, and says
    # why
    assert m2m[name]["pill_columns"] == []
    assert m2m[name]["pill_columns_more"] == 0
    assert m2m[name]["pill_columns_error"] == error
    response = await ds.client.get("/data/films")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    th = soup.select_one(f'th[data-m2m="{name}"]')
    assert th["title"].endswith(" " + error)
    assert not soup.select(".m2m-item-split")


async def test_m2m_pill_through_in_table_json():
    ds = await _pill_ds(
        [{"name": "film_crew", "pill_columns": ["job"]}, "film_credits", "film_fans"]
    )
    data = (await ds.client.get("/data/films.json?_extra=m2m&_shape=objects")).json()
    # The m2m extra: through has every extra column, not just pill_columns
    assert data["m2m"]["film_crew"]["rows"]["1"]["items"][0]["links"] == [
        {
            "path": "1,1",
            "url": "/data/film_crew/1,1",
            "through": {"job": "Editor", "department": "Editing", "credited": 1},
        }
    ]
    assert data["m2m"]["film_crew"]["pill_columns"] == ["job"]


async def test_m2m_pill_row_page_json_unchanged():
    ds = await _pill_ds([{"name": "film_crew", "pill_columns": ["job"]}])
    data = (await ds.client.get("/data/films/1.json?_extra=m2m")).json()
    # The row page still returns every extra column in through
    assert data["m2m"]["film_crew"]["rows"]["1"]["items"] == [
        {
            "value": 1,
            "label": "Ann",
            "url": "/data/people/1",
            "links": [
                {
                    "path": "1,1",
                    "url": "/data/film_crew/1,1",
                    "through": {
                        "job": "Editor",
                        "department": "Editing",
                        "credited": 1,
                    },
                }
            ],
        }
    ]


async def test_m2m_pills_nom2m():
    ds = await _pill_ds()
    soup = Soup((await ds.client.get("/data/films?_nom2m=1")).text, "html.parser")
    # No many-to-many columns: film_actors gets a column as a table that
    # points at this one instead
    assert not soup.select("[data-m2m]")
    assert soup.select_one('th[data-incoming="film_actors.film_id"]')
    soup = Soup((await ds.client.get("/data/films/1?_nom2m=1")).text, "html.parser")
    # No many-to-many relationship: film_actors is shown as a table that
    # points at the row instead
    assert not soup.select("[data-m2m]")
    assert soup.select_one('.row-m2m-reference[data-referenced-by="film_actors"]')


async def test_m2m_pills_one_query_per_relationship(monkeypatch):
    # Configured: film_notes has five extra columns, too many to be detected
    ds = await _pill_ds(PILL_JUNCTIONS)
    db = ds.get_database("data")
    queries = []
    original = db.execute

    async def execute(sql, *args, **kwargs):
        if "json_each(:m2m_ids)" in sql:
            queries.append(sql)
        return await original(sql, *args, **kwargs)

    monkeypatch.setattr(db, "execute", execute)
    response = await ds.client.get("/data/films")
    assert response.status_code == 200
    assert len(queries) == len(PILL_JUNCTIONS)


async def test_nom2m_scope(movies_ds, monkeypatch):
    db = movies_ds.get_database("data")
    prefetches = []
    original = db.execute

    async def execute(sql, *args, **kwargs):
        # The prefetch for the m2m extra
        if ":m2m_count_cap" in sql:
            prefetches.append(sql)
        return await original(sql, *args, **kwargs)

    monkeypatch.setattr(db, "execute", execute)
    # Plain JSON has no many-to-many data and runs no m2m queries, without
    # needing ?_nom2m=1
    for path in ("/data/movies.json", "/data/movies/1.json"):
        data = (await movies_ds.client.get(path)).json()
        assert "m2m" not in data
        rows = [data["row"]] if "row" in data else data["rows"]
        assert not any("movie_actors" in row for row in rows)
    assert prefetches == []
    # ?_nom2m=1 empties the m2m extra
    data = (
        await movies_ds.client.get(
            "/data/movies.json?_extra=m2m&_nom2m=1&_shape=objects"
        )
    ).json()
    assert data["m2m"] == {}
    assert list(data["rows"][0]) == ["id", "title"]
    assert prefetches == []
    # m2m_through is not affected
    data = (
        await movies_ds.client.get(
            "/data/actors.json?_m2m.movie_actors=1&_extra=m2m_through"
            "&_nom2m=1&_sort=id&_size=1"
        )
    ).json()
    assert data["rows"] == [{"id": 1, "name": "Ann"}]
    assert data["m2m_through"]["rows"]["1"]["links"][0]["through"] == {"role": "lead"}
    # Nor are ?_m2m. filters and ?_facet_m2m=
    with_nom2m = (
        await movies_ds.client.get(
            "/data/actors.json?_m2m.movie_actors=1&_facet_m2m=movie_actors"
            "&_nom2m=1&_extra=facet_results"
        )
    ).json()
    without = (
        await movies_ds.client.get(
            "/data/actors.json?_m2m.movie_actors=1&_facet_m2m=movie_actors"
            "&_extra=facet_results"
        )
    ).json()
    assert len(with_nom2m["rows"]) == 7
    assert with_nom2m["rows"] == without["rows"]

    def counts(data):
        return [
            (r["value"], r["count"])
            for r in data["facet_results"]["results"]["movie_actors"]["results"]
        ]

    assert counts(with_nom2m) == counts(without)
    assert counts(with_nom2m)
    assert prefetches == []


async def test_through_still_refused_where_it_is_not_redirected(ds_client):
    # /-/count uses the same filters but is not redirected: ?_through= is an
    # error rather than being ignored, which would count every row
    response = await ds_client.post(
        "/fixtures/roadside_attractions/-/count?"
        + _through_qs(
            table="roadside_attraction_characteristics",
            column="characteristic_id",
            value="1",
        )
    )
    assert response.status_code == 400
    assert response.json()["error"] == (
        "?_through= has been replaced by ?_m2m.<table>.<column>=<value>"
    )


async def test_through_redirect_base_url():
    ds = Datasette(memory=True, settings={"base_url": "/prefix/"})
    db = ds.add_memory_database(f"through_{uuid.uuid4().hex}", name="data")
    await db.execute_write_script("create table t (id integer primary key)")
    await ds.invoke_startup()
    response = await ds.client.get(
        # ds.client adds the base_url
        "/data/t.json?"
        + _through_qs(table="j", column="c", value="1")
    )
    assert response.status_code == 302
    assert response.headers["location"] == "/prefix/data/t.json?_m2m.j.c=1"


@pytest.fixture
def broken_detection(monkeypatch):
    async def boom(db):
        raise RuntimeError("detection is broken")

    monkeypatch.setattr(datasette.m2m, "_all_foreign_keys", boom)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    (
        "/fixtures/roadside_attractions",
        "/fixtures/roadside_attractions?_facet=name",
        "/fixtures/roadside_attractions/1",
        "/fixtures/attraction_characteristic",
    ),
)
async def test_html_pages_render_when_detection_fails(
    ds_client, broken_detection, caplog, path
):
    response = await ds_client.get(path)
    assert response.status_code == 200, response.text
    soup = Soup(response.text, "html.parser")
    assert not soup.select("[data-m2m]")
    assert not soup.select('optgroup[label="Related tables"]')
    assert "detection is broken" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    (
        "/fixtures/roadside_attractions.json?_extra=m2m",
        "/fixtures/roadside_attractions/1.json?_extra=m2m",
    ),
)
async def test_m2m_extra_reports_detection_failure(ds_client, broken_detection, path):
    response = await ds_client.get(path)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["m2m"] == {}
    assert data["m2m_error"] == (
        "Could not detect many-to-many relationships: detection is broken"
    )
    for row in data.get("rows") or []:
        assert not any(key.startswith("_m2m") for key in row)
        assert "roadside_attraction_characteristics" not in row


@pytest.mark.asyncio
async def test_no_m2m_error_key_when_detection_works(ds_client):
    response = await ds_client.get("/fixtures/roadside_attractions.json?_extra=m2m")
    assert "m2m_error" not in response.json()


@pytest.mark.asyncio
async def test_relationships_resolved_once_per_request(movies_ds, monkeypatch):
    # The m2m extra, the filter form and facet suggestions all need the
    # table's relationships: each is worked out once per request
    resolved = []
    original = datasette.m2m._resolve_m2m_relation

    async def counting(ds, request, database, table, junction, far_column):
        resolved.append((database, table, junction, far_column))
        return await original(ds, request, database, table, junction, far_column)

    monkeypatch.setattr(datasette.m2m, "_resolve_m2m_relation", counting)
    displayed = []
    original_displayed = datasette.m2m._displayed_m2m_relations_for_table

    async def counting_displayed(*args):
        displayed.append(args[2:])
        return await original_displayed(*args)

    monkeypatch.setattr(
        datasette.m2m, "_displayed_m2m_relations_for_table", counting_displayed
    )
    response = await movies_ds.client.get("/data/movies?_m2m.movie_actors=1")
    assert response.status_code == 200
    assert resolved
    assert len(resolved) == len(set(resolved)), resolved
    assert displayed == [("data", "movies")]
    # A second request works them out again
    before = len(resolved)
    await movies_ds.client.get("/data/movies")
    assert len(resolved) > before


# The kind of every table with exactly two single-column foreign keys, see
# junction_kind() and the table in docs/many_to_many.rst
_AB = "a references xs(id), b references ys(id)"
JUNCTION_KIND_CASES = (
    # Nothing but the two foreign keys, and perhaps an integer id
    (f"j ({_AB})", "plain"),
    (f"j (id integer primary key, {_AB})", "plain"),
    (f"j ({_AB}, primary key (a, b))", "plain"),
    (f"j ({_AB}, primary key (a, b)) without rowid", "plain"),
    ("j (a integer primary key references xs(id), b references ys(id))", "plain"),
    # Extra columns, each pair once
    (f"j ({_AB}, role text, primary key (a, b))", "extra_columns"),
    (f"j ({_AB}, role text, primary key (b, a)) without rowid", "extra_columns"),
    (f"j (id integer primary key, {_AB}, role text, unique (a, b))", "extra_columns"),
    (f"j (id integer primary key, {_AB}, role text, unique (b, a))", "extra_columns"),
    (
        f"j (id integer primary key, {_AB}, role text, unique (a, b)) without rowid",
        "extra_columns",
    ),
    (f"j ({_AB}, role text, unique (a, b))", "extra_columns"),
    # Columns of their own, and the same pair can appear more than once
    (f"j (id integer primary key, {_AB}, note text)", "repeatable"),
    (
        f"j (id integer primary key, {_AB}, note text, unique (a, b, note))",
        "repeatable",
    ),
    (f"j (id int primary key, {_AB})", "repeatable"),
    (f"j (id text primary key, {_AB})", "repeatable"),
    (
        "j (a integer primary key references xs(id), b references ys(id), note text)",
        "repeatable",
    ),
    (f"j ({_AB}, note text)", "repeatable"),
    (f"j ({_AB}, n integer, primary key (a, b, n))", "repeatable"),
    # Not two foreign keys: only through configuration
    (f"j ({_AB}, c references xs(id))", "repeatable"),
)


@pytest.mark.parametrize("table,kind", JUNCTION_KIND_CASES)
async def test_junction_kind(table, kind):
    from datasette.m2m import junction_kind

    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_m2m_junction_kind_" + str(abs(hash(table))))
    await db.execute_write_script(
        "create table xs (id integer primary key); "
        "create table ys (id integer primary key); "
        f"create table {table};"
    )
    assert await junction_kind(db, "j") == kind


async def test_junction_kind_partial_unique_index_is_repeatable():
    from datasette.m2m import junction_kind

    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_m2m_junction_kind_partial")
    await db.execute_write_script(
        "create table xs (id integer primary key); "
        "create table ys (id integer primary key); "
        f"create table j (id integer primary key, {_AB}, note text); "
        "create unique index j_pair on j(a, b) where note is not null;"
    )
    assert await junction_kind(db, "j") == "repeatable"
    # Without the where clause the pair is unique
    await db.execute_write_script(
        "drop index j_pair; create unique index j_pair on j(a, b);"
    )
    assert await junction_kind(db, "j") == "extra_columns"


@pytest.mark.skipif(
    not supports_generated_columns(), reason="Generated columns need SQLite 3.31"
)
async def test_junction_kind_ignores_generated_columns():
    # A generated column is not counted, as it is not an extra column: two
    # foreign keys and a generated column make a plain junction table, even
    # with no key on the pair
    from datasette.m2m import junction_kind

    ds = Datasette(memory=True)
    db = ds.add_memory_database("test_m2m_junction_kind_generated")
    await db.execute_write_script(
        "create table xs (id integer primary key); "
        "create table ys (id integer primary key); "
        "create table j (a references xs(id), b references ys(id), "
        "ab text generated always as (a || '-' || b)); "
        "create table k (id integer primary key, a references xs(id), "
        "b references ys(id), ab text generated always as (a || '-' || b) "
        "stored); "
        "create table e (a references xs(id), b references ys(id), note text, "
        "ab text generated always as (a || '-' || b), primary key (a, b)); "
        "create table r (a references xs(id), b references ys(id), note text, "
        "ab text generated always as (a || '-' || b));"
    )
    assert await junction_kind(db, "j") == "plain"
    assert await junction_kind(db, "k") == "plain"
    # Real extra columns still count, with or without a unique pair
    assert await junction_kind(db, "e") == "extra_columns"
    assert await junction_kind(db, "r") == "repeatable"


# A junction table with extra columns whose primary key is its own id, with
# a unique index on the pair: editable by default, with each link's junction
# row found by the pair and addressed by its id
MEMBERSHIPS_SCHEMA = """
    create table users (id integer primary key, name text);
    create table teams (id integer primary key, name text);
    create table memberships (
        id integer primary key,
        user_id integer not null references users(id),
        team_id integer not null references teams(id),
        role text,
        unique (user_id, team_id)
    );
    insert into users values (1, 'ada'), (2, 'grace');
    insert into teams values (1, 'red'), (2, 'blue'), (3, 'green');
    insert into memberships values (10, 1, 1, 'lead'), (11, 1, 2, null),
        (12, 2, 1, 'member');
"""


async def _memberships_ds():
    ds = Datasette(memory=True)
    ds.root_enabled = True
    db = ds.add_memory_database(
        f"test_m2m_memberships_{time.monotonic_ns()}", name="data"
    )
    await db.execute_write_script(MEMBERSHIPS_SCHEMA)
    await ds.invoke_startup()
    return ds


async def _memberships(ds):
    return [
        tuple(row)
        for row in (
            await ds.get_database("data").execute(
                "select id, user_id, team_id, role from memberships order by id"
            )
        ).rows
    ]


async def test_unique_pair_junction_with_its_own_id_is_editable():
    ds = await _memberships_ds()
    root = _headers(_write_token(ds))
    data = (await ds.client.get("/data/users/1.json?_extra=m2m", headers=root)).json()
    memberships = data["m2m"]["memberships"]
    assert memberships["junction_kind"] == "extra_columns"
    assert memberships["unique_pair"] is True
    assert (
        memberships["can_add"],
        memberships["can_remove"],
        memberships["can_update"],
    ) == (True, True, True)
    assert [c["name"] for c in memberships["extra_columns"]] == ["role"]
    # Each link's path is the junction row's own id
    items = memberships["rows"]["1"]["items"]
    assert {
        item["value"]: [link["path"] for link in item["links"]] for item in items
    } == {
        1: ["10"],
        2: ["11"],
    }
    # Shown from the teams side too, which has no index on team_id
    data = (await ds.client.get("/data/teams/1.json?_extra=m2m", headers=root)).json()
    assert data["m2m"]["memberships"]["junction_kind"] == "extra_columns"


async def test_unique_pair_junction_link_api_add_update_remove():
    ds = await _memberships_ds()
    events = []

    async def track(event):
        events.append(event)

    ds.track_event = track
    response = await _post_m2m(
        ds,
        "/data/users/1/-/m2m/memberships",
        {
            "add": [{"value": 3, "through": {"role": "guest"}}],
            "update": [{"value": 1, "through": {"role": "owner"}}],
            "remove": [2],
        },
    )
    assert response.status_code == 200, response.text
    assert await _memberships(ds) == [
        (10, 1, 1, "owner"),
        (12, 2, 1, "member"),
        (13, 1, 3, "guest"),
    ]
    # Events carry the junction rows' real ids
    assert sorted(
        (e.name, getattr(e, "pks", None)) for e in events if e.table == "memberships"
    ) == [("delete-row", [11]), ("insert-rows", None), ("update-row", [10])]
    # Adding a pair that is already linked does not add a second row
    response = await _post_m2m(ds, "/data/users/1/-/m2m/memberships", {"add": [1]})
    assert response.status_code == 200, response.text
    assert len(await _memberships(ds)) == 3


async def test_unique_pair_junction_row_update_insert_and_delete():
    ds = await _memberships_ds()
    token = _write_token(ds)
    response = await ds.client.post(
        "/data/users/2/-/update",
        json={
            "update": {"name": "grace h"},
            "m2m": {"memberships": {"add": [{"value": 2, "through": {"role": "x"}}]}},
        },
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    response = await ds.client.post(
        "/data/users/-/insert",
        json={
            "row": {"id": 3, "name": "katherine"},
            "m2m": {"memberships": {"add": [1]}},
        },
        headers=_headers(token),
    )
    assert response.status_code == 201, response.text
    assert [r[1:] for r in await _memberships(ds)] == [
        (1, 1, "lead"),
        (1, 2, None),
        (2, 1, "member"),
        (2, 2, "x"),
        (3, 1, None),
    ]
    response = await _delete(
        ds, "/data/users/1/-/delete", {"delete_m2m": ["memberships"]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["m2m_deleted"] == {"memberships": 2}
    assert [r[1] for r in await _memberships(ds)] == [2, 2, 3]


async def test_unique_pair_junction_can_be_removed():
    ds = await _memberships_ds()
    token = _write_token(ds)
    data = (await ds.client.get("/data/users/-/m2m", headers=_headers(token))).json()
    [junction] = data["junctions"]
    assert junction["junction_kind"] == "extra_columns"
    assert junction["can_remove"] is True
    assert junction["extra_columns"] == ["role"]
    response = await ds.client.post(
        "/data/users/-/alter",
        json={"operations": [{"op": "drop_m2m", "args": {"junction": "memberships"}}]},
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    assert not await ds.get_database("data").table_exists("memberships")


# A junction table column that is part of its primary key, but is not one
# of the two foreign keys, is an extra column

KEYED_EXTRA_SCHEMA = """
    create table films (id integer primary key, title text);
    create table people (id integer primary key, name text);
    -- The pair is not unique: repeatable
    create table film_credits (
        film_id integer references films(id),
        person_id integer references people(id),
        role text,
        primary key (film_id, person_id, role)
    );
    -- The pair is unique, so award identifies nothing on its own
    create table film_awards (
        film_id integer references films(id),
        person_id integer references people(id),
        award text,
        primary key (film_id, person_id, award)
    );
    create unique index film_awards_pair on film_awards(film_id, person_id);
    insert into films values (1, 'Alpha');
    insert into people values (1, 'Ann'), (2, 'Bo'), (3, 'Cy');
    insert into film_credits values (1, 1, 'Director'), (1, 1, 'Writer'),
        (1, 2, 'Lead');
    insert into film_awards values (1, 1, 'Oscar');
"""


async def _keyed_extra_ds():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {"tables": {"films": {"m2m": ["film_credits", "film_awards"]}}}
            }
        },
    )
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_keyed_" + uuid.uuid4().hex, name="data")
    await db.execute_write_script(KEYED_EXTRA_SCHEMA)
    await ds.invoke_startup()
    return ds


async def test_primary_key_column_is_an_extra_column():
    ds = await _keyed_extra_ds()
    m2m = await _m2m_extra(ds, "/data/films/1.json?_extra=m2m")
    credits = m2m["film_credits"]
    assert credits["junction_kind"] == "repeatable"
    assert [c["name"] for c in credits["extra_columns"]] == ["role"]
    assert (credits["pill_columns"], credits["pill_columns_more"]) == (["role"], 0)
    assert {
        item["value"]: _throughs(item) for item in credits["rows"]["1"]["items"]
    } == {1: [{"role": "Director"}, {"role": "Writer"}], 2: [{"role": "Lead"}]}
    assert m2m["film_awards"]["junction_kind"] == "extra_columns"
    assert m2m["film_awards"]["pill_columns"] == ["award"]
    html = (await ds.client.get("/data/films")).text
    assert _pills(html, "film_credits") == [
        ("Bo", "/data/people/2", "Lead", "/data/film_credits/1,2,Lead"),
        ("Ann", "/data/people/1", "Director", "/data/film_credits/1,1,Director"),
        ("Ann", "/data/people/1", "Writer", "/data/film_credits/1,1,Writer"),
    ]


async def test_primary_key_extra_column_writes():
    from datasette.events import UpdateRowEvent

    ds = await _keyed_extra_ds()
    events = []

    async def track(event):
        events.append(event)

    ds.track_event = track
    # Added with a value for it
    response = await _post_m2m(
        ds,
        "/data/films/1/-/m2m/film_credits",
        {"add": [{"value": 3, "through": {"role": "Editor"}}]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 1
    # Not updated through a repeatable junction table: a pair does not
    # identify one row
    response = await _post_m2m(
        ds,
        "/data/films/1/-/m2m/film_credits",
        {"update": [{"value": 2, "through": {"role": "Cameo"}}]},
    )
    assert response.status_code == 400
    assert response.json()["errors"][0].startswith(
        "Cannot update links through film_credits"
    )
    # With a unique pair the update changes the row's primary key, and the
    # event and link have the new one
    response = await _post_m2m(
        ds,
        "/data/films/1/-/m2m/film_awards",
        {"update": [{"value": 1, "through": {"award": "BAFTA"}}]},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["updated"] == 1
    assert [link["path"] for link in data["items"][0]["links"]] == ["1,1,BAFTA"]
    assert [
        (type(e), e.table, e.pks) for e in events if isinstance(e, UpdateRowEvent)
    ] == [(UpdateRowEvent, "film_awards", [1, 1, "BAFTA"])]
    # Removed by the pair, whatever the rest of the key
    response = await _post_m2m(ds, "/data/films/1/-/m2m/film_credits", {"remove": [1]})
    assert response.json()["removed"] == 2


# Mistakes in the m2m configuration are logged as warnings, once each

WARNINGS_SCHEMA = """
    create table films (id integer primary key, title text);
    create table people (id integer primary key, name text);
    create table film_actors (
        film_id integer references films(id),
        person_id integer references people(id),
        primary key (film_id, person_id)
    );
    create table film_secrets (
        film_id integer references films(id),
        person_id integer references people(id),
        primary key (film_id, person_id)
    );
    insert into films values (1, 'Alpha');
    insert into people values (1, 'Ann');
    insert into film_actors values (1, 1);
    insert into film_secrets values (1, 1);
"""


async def _warnings_ds(films_config):
    datasette.m2m.reset_m2m_config_warnings()
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "data": {
                    "tables": {
                        "films": films_config,
                        # Only root can view it
                        "film_secrets": {"allow": {"id": "root"}},
                    }
                }
            }
        },
    )
    ds.root_enabled = True
    db = ds.add_memory_database("test_m2m_warnings_" + uuid.uuid4().hex, name="data")
    await db.execute_write_script(WARNINGS_SCHEMA)
    await ds.invoke_startup()
    return ds


async def _m2m_extra_as(ds, path, actor_id):
    cookies = {"ds_actor": ds.client.actor_cookie({"id": actor_id})}
    response = await ds.client.get(path, cookies=cookies)
    assert response.status_code == 200, response.text
    return response.json()["m2m"]


def _m2m_warnings(caplog):
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == "datasette.m2m" and r.levelname == "WARNING"
    ]


async def test_m2m_config_warning_for_a_value_that_is_not_a_list(caplog):
    ds = await _warnings_ds({"m2m": "film_actors"})
    for _ in range(3):
        m2m = await _m2m_extra(ds, "/data/films.json?_extra=m2m")
    # Ignored: relationships are detected as without configuration
    assert list(m2m) == ["film_actors"]
    assert _m2m_warnings(caplog) == [
        (
            "Ignoring the m2m configuration of table films in database data: "
            "expected false or a list of relationship names, got 'film_actors'"
        )
    ]


async def test_m2m_config_warnings_for_items_and_names(caplog):
    ds = await _warnings_ds(
        {
            "m2m": [
                5,
                {"label": "No name"},
                {"name": 3},
                "nope",
                "people",
                "a.b.c",
                "film_actors",
                "film_secrets",
            ]
        }
    )
    for _ in range(2):
        m2m = await _m2m_extra(ds, "/data/films.json?_extra=m2m")
    assert list(m2m) == ["film_actors"]
    assert _m2m_warnings(caplog) == [
        (
            "Ignoring 5 in the m2m configuration of table films in database data: "
            'expected a relationship name or an object with a "name"'
        ),
        (
            "Ignoring {'label': 'No name'} in the m2m configuration of table films "
            'in database data: expected a relationship name or an object with a "name"'
        ),
        (
            "Ignoring {'name': 3} in the m2m configuration of table films in "
            'database data: expected a relationship name or an object with a "name"'
        ),
        (
            "Ignoring 'nope' in the m2m configuration of table films in database "
            "data: expected the name of a many-to-many relationship of films, but "
            "there is no table nope in database data"
        ),
        (
            "Ignoring 'people' in the m2m configuration of table films in database "
            "data: expected the name of a many-to-many relationship of films, but "
            "people is not a many-to-many table for films"
        ),
        (
            "Ignoring 'a.b.c' in the m2m configuration of table films in database "
            "data: expected the name of a many-to-many relationship of films, but "
            "it is not a valid relationship name: use <table> or <table>.<column>, "
            "with any full stops in names tilde-encoded as ~2E"
        ),
    ]
    # A junction table the actor cannot view is normal, not a mistake: it is
    # shown for root
    m2m = await _m2m_extra_as(ds, "/data/films.json?_extra=m2m", "root")
    assert list(m2m) == ["film_actors", "film_secrets"]
    assert len(_m2m_warnings(caplog)) == 6
    # Logged again only after a reset
    datasette.m2m.reset_m2m_config_warnings()
    caplog.clear()
    await _m2m_extra(ds, "/data/films.json?_extra=m2m")
    assert len(_m2m_warnings(caplog)) == 6


async def test_m2m_facet_config_warnings(caplog):
    ds = await _warnings_ds(
        {
            "facets": [
                {"m2m": "film_actors"},
                {"m2m": "nope"},
                {"m2m": {"column": "x"}},
                {"m2m": "film_secrets"},
            ]
        }
    )
    for _ in range(2):
        response = await ds.client.get("/data/films.json?_extra=facet_results")
        assert response.status_code == 200, response.text
    assert list(response.json()["facet_results"]["results"]) == ["film_actors"]
    assert _m2m_warnings(caplog) == [
        (
            "Ignoring 'nope' in the facets configuration of table films in "
            "database data: expected the name of a many-to-many relationship of "
            "films, but there is no table nope in database data"
        ),
        (
            "Ignoring m2m facet {'column': 'x'} in the facets configuration of "
            "table films in database data: expected a relationship name or "
            '{"table": "junction", "column": "column"}'
        ),
    ]


async def test_foreign_key_details_junction_unknown(refs_ds, monkeypatch, caplog):
    import datasette.views.table_extras

    path = "/data/users/1.json?_extra=foreign_key_details"
    cookies = {"ds_actor": refs_ds.client.actor_cookie({"id": "root"})}
    items = (await refs_ds.client.get(path, cookies=cookies)).json()[
        "foreign_key_details"
    ]
    assert items and all(item["junction_unknown"] is False for item in items)

    async def fail(*args, **kwargs):
        raise sqlite3.OperationalError("schema is broken")

    monkeypatch.setattr(
        datasette.views.table_extras, "displayed_m2m_relations_for_table", fail
    )
    response = await refs_ds.client.get(path, cookies=cookies)
    assert response.status_code == 200, response.text
    items = response.json()["foreign_key_details"]
    assert items
    assert all(
        item["junction_unknown"] is True and item["junction"] is False for item in items
    )
    assert "Could not find the junction tables that reference users" in caplog.text


@pytest.mark.asyncio
async def test_foreign_key_index_matches_a_scan_of_every_foreign_key():
    # _foreign_keys_of() and _junction_candidates() use the cached indexes
    # of _all_foreign_keys(): they must give what a scan of the whole list
    # with _same_table() gives, including for names that differ in case
    ds = Datasette()
    db = ds.add_memory_database(f"fk_index_{uuid.uuid4().hex}", name="data")
    await db.execute_write_script("""
        create table Posts (id integer primary key, a int, b int, unique (a, b));
        create table tags (id integer primary key, parent_id int references TAGS(id));
        create table post_tags (
            post_id int references posts(id), tag_id int references Tags(id)
        );
        create table Post_Links (
            from_id int references POSTS(id), to_id int references posts(id)
        );
        create table three (
            post_id int references posts(id), tag_id int references tags(id),
            other_id int references tags(id)
        );
        create table compound (
            x int, y int, tag_id int references tags(id),
            foreign key (x, y) references posts(a, b)
        );
        create table unrelated (id integer primary key);
        """)
    from datasette.m2m import (
        _all_foreign_keys,
        _foreign_keys_of,
        _junction_candidates,
        _same_table,
        _two_foreign_keys,
    )

    all_fks = await _all_foreign_keys(db)
    for name in (
        "posts",
        "POSTS",
        "Tags",
        "post_tags",
        "POST_LINKS",
        "three",
        "compound",
        "unrelated",
        "missing",
    ):
        assert await _foreign_keys_of(db, name) == [
            fk for fk in all_fks if _same_table(fk.table, name)
        ]
        by_junction = {}
        for fk in all_fks:
            by_junction.setdefault(fk.table, []).append(fk)
        expected = []
        for junction, fks in by_junction.items():
            two = _two_foreign_keys(fks)
            if (
                not _same_table(junction, name)
                and two is not None
                and any(_same_table(fk.other_table, name) for fk in two)
                and not any(_same_table(fk.other_table, junction) for fk in two)
            ):
                expected.append((junction, two))
        assert await _junction_candidates(db, name) == expected
    # compound has a compound foreign key, three has three foreign keys
    assert [j for j, _ in await _junction_candidates(db, "POSTS")] == [
        "Post_Links",
        "post_tags",
    ]


def _scan_incoming_foreign_key_details(conn, table):
    # What the foreign_key_details extra used before the foreign keys were
    # cached: a PRAGMA foreign_key_list and table_info for every table
    from collections import Counter

    from datasette.utils import escape_sqlite

    tables = [
        r[0] for r in conn.execute("select name from sqlite_master where type='table'")
    ]
    details = {}
    for other_table in tables:
        infos = conn.execute(
            f"PRAGMA foreign_key_list({escape_sqlite(other_table)})"
        ).fetchall()
        id_counts = Counter(info[0] for info in infos)
        columns = None
        for id, _seq, table_name, from_, to_, _on_update, on_delete, _match in infos:
            if table_name != table or id_counts[id] != 1:
                continue
            if columns is None:
                columns = {
                    row[1]: row
                    for row in conn.execute(
                        f"PRAGMA table_info({escape_sqlite(other_table)})"
                    ).fetchall()
                }
            column_info = columns.get(from_)
            details[(other_table, from_)] = {
                "column": to_,
                "on_delete": (on_delete or "NO ACTION").upper(),
                "notnull": bool(column_info and column_info[3]),
                "primary_key": bool(column_info and column_info[5]),
            }
    return dict(sorted(details.items()))


INCOMING_SCHEMA = """
create table people (id integer primary key, email text unique, name text);
create table Places (code text primary key, a int, b int, unique (a, b));
-- Two columns of the same table reference one table, and on delete actions
create table messages (
    id integer primary key,
    sender_id integer not null references people(id) on delete cascade,
    recipient_id integer references people(id) on delete set null,
    -- A foreign key to a column that is not the primary key
    sender_email text references people(email),
    place text references places(code)
);
-- Self-reference, and foreign keys that name no column. (A table with
-- foreign keys from one table that name a column and that do not would make
-- get_all_foreign_keys() fail as it sorts None against a string.)
create table employees (
    id integer primary key,
    manager_id integer references employees(id),
    mentor_id integer references people,
    person_id integer references people
);
-- Compound foreign keys are left out; differently spelled names are matched
-- exactly, as get_all_foreign_keys() matches them
create table visits (
    person_id integer references PEOPLE(id),
    a int, b int,
    foreign key (a, b) references Places(a, b),
    primary key (person_id, a)
);
-- Two foreign keys on the same column: the last one PRAGMA foreign_key_list
-- lists, which is the first declared, wins
create table doubled (
    person_id integer references people(id) on delete restrict,
    foreign key (person_id) references people(id) on delete cascade
);
create table unreferenced (id integer primary key);
"""


@pytest.mark.asyncio
@pytest.mark.parametrize("fixtures", (True, False))
async def test_incoming_foreign_keys_match_a_scan_of_every_table(fixtures):
    # The row page's foreign_key_tables and foreign_key_details come from
    # the cached list of every foreign key: they must be exactly what
    # get_all_foreign_keys() and a PRAGMA for every table gave
    from datasette.m2m import (
        incoming_foreign_key_details,
        incoming_foreign_keys_for_table,
    )
    from datasette.utils import get_all_foreign_keys

    if fixtures:
        from .fixtures import make_ds

        ds = await make_ds()
        db = ds.get_database("fixtures")
    else:
        ds = Datasette()
        db = ds.add_memory_database(f"incoming_{uuid.uuid4().hex}", name="data")
        await db.execute_write_script(INCOMING_SCHEMA)
    try:
        all_foreign_keys = await db.execute_fn(get_all_foreign_keys)
        checked = 0
        for table in await db.table_names():
            assert (
                await incoming_foreign_keys_for_table(db, table)
                == all_foreign_keys[table]["incoming"]
            ), table
            expected = await db.execute_fn(
                lambda conn, table=table: _scan_incoming_foreign_key_details(
                    conn, table
                )
            )
            details = await incoming_foreign_key_details(db, table)
            assert details == expected, table
            assert list(details) == list(expected)
            checked += len(expected)
        assert checked
    finally:
        if fixtures:
            ds.close()
    if not fixtures:
        assert await incoming_foreign_keys_for_table(db, "people") == [
            {"other_table": "doubled", "column": "id", "other_column": "person_id"},
            {"other_table": "doubled", "column": "id", "other_column": "person_id"},
            {"other_table": "employees", "column": None, "other_column": "mentor_id"},
            {"other_table": "employees", "column": None, "other_column": "person_id"},
            {
                "other_table": "messages",
                "column": "email",
                "other_column": "sender_email",
            },
            {"other_table": "messages", "column": "id", "other_column": "recipient_id"},
            {"other_table": "messages", "column": "id", "other_column": "sender_id"},
        ]
        details = await incoming_foreign_key_details(db, "people")
        assert details[("doubled", "person_id")]["on_delete"] == "RESTRICT"
        assert details[("messages", "sender_id")] == {
            "column": "id",
            "on_delete": "CASCADE",
            "notnull": True,
            "primary_key": False,
        }


@pytest.mark.asyncio
async def test_row_extras_share_the_incoming_foreign_keys(ds_client, monkeypatch):
    # foreign_key_tables and foreign_key_details, which the row delete dialog
    # asks for together, work out the incoming foreign keys once
    from datasette.views.row import RowView

    calls = []
    original = RowView.incoming_foreign_keys

    async def counting(self, *args, **kwargs):
        calls.append(args)
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(RowView, "incoming_foreign_keys", counting)
    response = await ds_client.get(
        "/fixtures/simple_primary_key/1.json?_extra=foreign_key_tables,foreign_key_details"
    )
    assert response.status_code == 200
    data = response.json()
    assert data["foreign_key_tables"]
    assert [
        {k: v for k, v in fk.items() if k not in ("count", "count_capped", "link")}
        for fk in data["foreign_key_tables"]
    ] == [
        {k: fk[k] for k in ("other_table", "column", "other_column")}
        for fk in data["foreign_key_details"]
    ]
    assert len(calls) == 1
