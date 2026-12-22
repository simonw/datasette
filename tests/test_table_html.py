import pathlib
import re
import urllib.parse
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup as Soup

from datasette.app import Datasette
from datasette.database import Database
from datasette.facets import ColumnFacet, is_facet_selected, load_facet_configs

from .fixtures import get_unprefixed, make_ds, make_ds_on_disk
from .utils import inner_html


def table_data_from_soup(soup):
    import json
    import re

    table_script = next(
        s for s in soup.find_all("script") if "_datasetteTableData" in (s.string or "")
    )
    match = re.search(
        r"window\._datasetteTableData\s*=\s*({.*?});",
        table_script.string,
        re.DOTALL,
    )
    return json.loads(match.group(1))


def database_data_from_soup(soup):
    import json
    import re

    database_script = next(
        s
        for s in soup.find_all("script")
        if "_datasetteDatabaseData" in (s.string or "")
    )
    match = re.search(
        r"window\._datasetteDatabaseData\s*=\s*({.*?});",
        database_script.string,
        re.DOTALL,
    )
    return json.loads(match.group(1))


DEFAULT_EXPRESSION_OPTIONS = [
    {
        "value": "current_timestamp",
        "label": "Current timestamp in UTC, e.g. 2026-05-01 13:34:00",
        "sqliteType": "text",
    },
    {
        "value": "current_date",
        "label": "Current date in UTC, e.g. 2026-05-01",
        "sqliteType": "text",
    },
    {
        "value": "current_time",
        "label": "Current time in UTC, e.g. 13:34:00",
        "sqliteType": "text",
    },
    {
        "value": "current_unixtime",
        "label": "Current Unix time, integer seconds since the epoch",
        "sqliteType": "integer",
    },
    {
        "value": "current_unixtime_ms",
        "label": "Current Unix time, integer milliseconds since the epoch",
        "sqliteType": "integer",
    },
]


@pytest.mark.parametrize("table", ("simple_primary_key", "simple_view"))
@pytest.mark.parametrize("duration", (0.125, 0.25))
async def test_table_footer_query_ms(ds_client, monkeypatch, table, duration):
    times = iter((10.0, 10.0 + duration))
    # Only mock the table view's clock, leaving SQL time limits unaffected.
    monkeypatch.setattr(
        "datasette.views.table.time", SimpleNamespace(perf_counter=lambda: next(times))
    )
    response = await ds_client.get(f"/fixtures/{table}")
    assert response.status_code == 200
    footer = Soup(response.text, "html.parser").find("footer")
    assert f"Queries took {duration * 1000}ms" in footer.get_text()


@pytest.mark.parametrize(
    "path,expected_definition_sql",
    [
        (
            "/fixtures/facet_cities",
            """
CREATE TABLE facet_cities (
    id integer primary key,
    name text
);
        """.strip(),
        ),
        (
            "/fixtures/compound_three_primary_keys",
            """
CREATE TABLE compound_three_primary_keys (
  pk1 varchar(30),
  pk2 varchar(30),
  pk3 varchar(30),
  content text,
  PRIMARY KEY (pk1, pk2, pk3)
);
CREATE INDEX idx_compound_three_primary_keys_content ON compound_three_primary_keys(content);
            """.strip(),
        ),
    ],
)
async def test_table_definition_sql(path, expected_definition_sql, ds_client):
    response = await ds_client.get(path)
    soup = Soup(response.text, "html.parser")
    pre = soup.select_one("pre.wrapped-sql")
    assert pre.string == expected_definition_sql
    # With a button to copy it
    button = soup.select_one("details.table-schema datasette-copy-button")
    assert button["for"] == pre["id"]
    assert soup.find("script", src=re.compile(r"copy-button\.js"))


async def test_table_cell_truncation():
    ds = await make_ds(settings={"truncate_cells_html": 5})
    response = await ds.client.get("/fixtures/facetable")
    assert response.status_code == 200
    table = Soup(response.content, "html.parser").find("table")
    assert table["class"] == ["rows-and-columns"]
    assert [
        td.string for td in table.find_all("td", {"class": "col-neighborhood-b352a7"})
    ] == [
        "Missi…",
        "Dogpa…",
        "SOMA",
        "Tende…",
        "Berna…",
        "Hayes…",
        "Holly…",
        "Downt…",
        "Los F…",
        "Korea…",
        "Downt…",
        "Greek…",
        "Corkt…",
        "Mexic…",
        "Arcad…",
    ]
    # URLs should be truncated too
    response2 = await ds.client.get("/fixtures/roadside_attractions")
    assert response2.status_code == 200
    table = Soup(response2.content, "html.parser").find("table")
    tds = table.find_all("td", {"class": "col-url"})
    assert [str(td) for td in tds] == [
        '<td class="col-url type-str"><a href="https://www.mysteryspot.com/">http…</a></td>',
        '<td class="col-url type-str"><a href="https://winchestermysteryhouse.com/">http…</a></td>',
        '<td class="col-url type-none">\xa0</td>',
        '<td class="col-url type-str"><a href="https://www.bigfootdiscoveryproject.com/">http…</a></td>',
    ]


async def test_add_filter_redirects(ds_client):
    filter_args = urllib.parse.urlencode(
        {"_filter_column": "content", "_filter_op": "startswith", "_filter_value": "x"}
    )
    path_base = "/fixtures/simple_primary_key"
    path = path_base + "?" + filter_args
    response = await ds_client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("?content__startswith=x")

    # Adding a redirect to an existing query string:
    path = path_base + "?foo=bar&" + filter_args
    response = await ds_client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("?foo=bar&content__startswith=x")

    # Test that op with a __x suffix overrides the filter value
    path = (
        path_base
        + "?"
        + urllib.parse.urlencode(
            {
                "_filter_column": "content",
                "_filter_op": "isnull__5",
                "_filter_value": "x",
            }
        )
    )
    response = await ds_client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("?content__isnull=5")


async def test_existing_filter_redirects(ds_client):
    filter_args = {
        "_filter_column_1": "name",
        "_filter_op_1": "contains",
        "_filter_value_1": "hello",
        "_filter_column_2": "age",
        "_filter_op_2": "gte",
        "_filter_value_2": "22",
        "_filter_column_3": "age",
        "_filter_op_3": "lt",
        "_filter_value_3": "30",
        "_filter_column_4": "name",
        "_filter_op_4": "contains",
        "_filter_value_4": "world",
    }
    path_base = "/fixtures/simple_primary_key"
    path = path_base + "?" + urllib.parse.urlencode(filter_args)
    response = await ds_client.get(path)
    assert response.status_code == 302
    assert_querystring_equal(
        "name__contains=hello&age__gte=22&age__lt=30&name__contains=world",
        response.headers["Location"].split("?")[1],
    )

    # Setting _filter_column_3 to empty string should remove *_3 entirely
    filter_args["_filter_column_3"] = ""
    path = path_base + "?" + urllib.parse.urlencode(filter_args)
    response = await ds_client.get(path)
    assert response.status_code == 302
    assert_querystring_equal(
        "name__contains=hello&age__gte=22&name__contains=world",
        response.headers["Location"].split("?")[1],
    )

    # ?_filter_op=exact should be removed if unaccompanied by _fiter_column
    response = await ds_client.get(path_base + "?_filter_op=exact")
    assert response.status_code == 302
    assert "?" not in response.headers["Location"]


@pytest.mark.parametrize(
    "qs,expected_hidden",
    (
        # Things that should be reflected in hidden form fields:
        ("_facet=_neighborhood", {"_facet": "_neighborhood"}),
        ("_where=1+=+1&_col=_city_id", {"_where": "1 = 1", "_col": "_city_id"}),
        # Things that should NOT be reflected in hidden form fields:
        (
            "_facet=_neighborhood&_neighborhood__exact=Downtown",
            {"_facet": "_neighborhood"},
        ),
        ("_facet=_neighborhood&_city_id__gt=1", {"_facet": "_neighborhood"}),
    ),
)
async def test_reflected_hidden_form_fields(ds_client, qs, expected_hidden):
    # https://github.com/simonw/datasette/issues/1527
    response = await ds_client.get(f"/fixtures/facetable?{qs}")
    # In this case we should NOT have a hidden _neighborhood__exact=Downtown field
    form = Soup(response.text, "html.parser").find("form")
    hidden_inputs = {
        input["name"]: input["value"] for input in form.select("input[type=hidden]")
    }
    assert hidden_inputs == expected_hidden


async def test_empty_search_parameter_gets_removed(ds_client):
    path_base = "/fixtures/simple_primary_key"
    path = (
        path_base
        + "?"
        + urllib.parse.urlencode(
            {
                "_search": "",
                "_filter_column": "name",
                "_filter_op": "exact",
                "_filter_value": "chidi",
            }
        )
    )
    response = await ds_client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("?name__exact=chidi")


async def test_searchable_view_persists_fts_table(ds_client):
    # The search form should persist ?_fts_table as a hidden field
    response = await ds_client.get(
        "/fixtures/searchable_view_configured_by_metadata"
        "?_fts_table=searchable_fts&_fts_pk=pk"
    )
    inputs = Soup(response.text, "html.parser").find("form").find_all("input")
    hiddens = [i for i in inputs if i["type"] == "hidden"]
    assert [(hidden["name"], hidden["value"]) for hidden in hiddens] == [
        ("_fts_table", "searchable_fts"),
        ("_fts_pk", "pk"),
    ]


async def test_sort_by_desc_redirects(ds_client):
    path_base = "/fixtures/sortable"
    path = (
        path_base
        + "?"
        + urllib.parse.urlencode({"_sort": "sortable", "_sort_by_desc": "1"})
    )
    response = await ds_client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("?_sort_desc=sortable")


async def test_sort_links(ds_client):
    response = await ds_client.get("/fixtures/sortable?_sort=sortable")
    assert response.status_code == 200
    ths = Soup(response.text, "html.parser").find_all("th")
    attrs_and_link_attrs = [
        {
            "attrs": th.attrs,
            "a_href": (th.find("a")["href"] if th.find("a") else None),
        }
        for th in ths
    ]
    assert attrs_and_link_attrs == [
        {
            "attrs": {
                "class": ["col-Link"],
                "scope": "col",
                "data-column": "Link",
                "data-column-type": "",
                "data-column-not-null": "0",
                "data-is-pk": "0",
                "data-is-link-column": "1",
            },
            "a_href": None,
        },
        {
            "attrs": {
                "class": ["col-pk1"],
                "scope": "col",
                "data-column": "pk1",
                "data-col-value": "pk1",
                "data-column-type": "varchar(30)",
                "data-column-not-null": "0",
                "data-is-pk": "1",
            },
            "a_href": None,
        },
        {
            "attrs": {
                "class": ["col-pk2"],
                "scope": "col",
                "data-column": "pk2",
                "data-col-value": "pk2",
                "data-column-type": "varchar(30)",
                "data-column-not-null": "0",
                "data-is-pk": "1",
            },
            "a_href": None,
        },
        {
            "attrs": {
                "class": ["col-content"],
                "scope": "col",
                "data-column": "content",
                "data-col-value": "content",
                "data-column-type": "text",
                "data-column-not-null": "0",
                "data-is-pk": "0",
            },
            "a_href": None,
        },
        {
            "attrs": {
                "class": ["col-sortable"],
                "scope": "col",
                "data-column": "sortable",
                "data-col-value": "sortable",
                "data-column-type": "integer",
                "data-column-not-null": "0",
                "data-is-pk": "0",
            },
            "a_href": "/fixtures/sortable?_sort_desc=sortable",
        },
        {
            "attrs": {
                "class": ["col-sortable_with_nulls"],
                "scope": "col",
                "data-column": "sortable_with_nulls",
                "data-col-value": "sortable_with_nulls",
                "data-column-type": "real",
                "data-column-not-null": "0",
                "data-is-pk": "0",
            },
            "a_href": "/fixtures/sortable?_sort=sortable_with_nulls",
        },
        {
            "attrs": {
                "class": ["col-sortable_with_nulls_2"],
                "scope": "col",
                "data-column": "sortable_with_nulls_2",
                "data-col-value": "sortable_with_nulls_2",
                "data-column-type": "real",
                "data-column-not-null": "0",
                "data-is-pk": "0",
            },
            "a_href": "/fixtures/sortable?_sort=sortable_with_nulls_2",
        },
        {
            "attrs": {
                "class": ["col-text"],
                "scope": "col",
                "data-column": "text",
                "data-col-value": "text",
                "data-column-type": "text",
                "data-column-not-null": "0",
                "data-is-pk": "0",
            },
            "a_href": "/fixtures/sortable?_sort=text",
        },
    ]


@pytest.mark.parametrize(
    "path,expected",
    (
        # Labels are expanded by default, so _city_id cells link to facet_cities
        ("/fixtures/facetable", {"_city_id": "1"}),
        # With labels off the cells are plain numbers
        ("/fixtures/facetable?_labels=off", {}),
    ),
)
async def test_th_data_has_fks(ds_client, path, expected):
    response = await ds_client.get(path)
    assert response.status_code == 200
    ths = Soup(response.text, "html.parser").select("thead th")
    has_fks = {
        th["data-column"]: th["data-has-fks"] for th in ths if th.get("data-has-fks")
    }
    assert has_fks == expected


async def test_sort_menu_excludes_unsortable_primary_key():
    # https://github.com/simonw/datasette/issues/1980
    ds = Datasette(
        [],
        metadata={
            "databases": {
                "data": {"tables": {"timezones": {"sortable_columns": ["tzid"]}}}
            }
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_sort_menu_unsortable_pk"), name="data"
        )
        await db.execute_write_script("""
            create table timezones (
                id integer primary key,
                tzid text
            );
            insert into timezones (id, tzid) values (133, 'Europe/London');
        """)
        response = await ds.client.get("/data/timezones")
        assert response.status_code == 200
        select = Soup(response.text, "html.parser").find("select", {"name": "_sort"})
        options = [option["value"] for option in select.find_all("option")]
        assert options == ["", "tzid"]
    finally:
        ds.close()


async def test_facet_display(ds_client):
    response = await ds_client.get(
        "/fixtures/facetable?_facet=planet_int&_facet=_city_id&_facet=on_earth"
    )
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    divs = soup.find("div", {"class": "facet-results"}).find_all("div")
    actual = []
    for div in divs:
        actual.append(
            {
                "name": div.find("strong").text.split()[0],
                "items": [
                    {
                        "name": a.text,
                        "qs": a["href"].split("?")[-1],
                        "count": int(
                            a.parent.find(
                                "span", {"class": "facet-count"}
                            ).text.replace(",", "")
                        ),
                    }
                    for a in div.find("ul").find_all("a")
                ],
            }
        )
    assert actual == [
        {
            "name": "_city_id",
            "items": [
                {
                    "name": "San Francisco",
                    "qs": "_facet=planet_int&_facet=_city_id&_facet=on_earth&_city_id__exact=1",
                    "count": 6,
                },
                {
                    "name": "Los Angeles",
                    "qs": "_facet=planet_int&_facet=_city_id&_facet=on_earth&_city_id__exact=2",
                    "count": 4,
                },
                {
                    "name": "Detroit",
                    "qs": "_facet=planet_int&_facet=_city_id&_facet=on_earth&_city_id__exact=3",
                    "count": 4,
                },
                {
                    "name": "Memnonia",
                    "qs": "_facet=planet_int&_facet=_city_id&_facet=on_earth&_city_id__exact=4",
                    "count": 1,
                },
            ],
        },
        {
            "name": "planet_int",
            "items": [
                {
                    "name": "1",
                    "qs": "_facet=planet_int&_facet=_city_id&_facet=on_earth&planet_int=1",
                    "count": 14,
                },
                {
                    "name": "2",
                    "qs": "_facet=planet_int&_facet=_city_id&_facet=on_earth&planet_int=2",
                    "count": 1,
                },
            ],
        },
        {
            "name": "on_earth",
            "items": [
                {
                    "name": "1",
                    "qs": "_facet=planet_int&_facet=_city_id&_facet=on_earth&on_earth=1",
                    "count": 14,
                },
                {
                    "name": "0",
                    "qs": "_facet=planet_int&_facet=_city_id&_facet=on_earth&on_earth=0",
                    "count": 1,
                },
            ],
        },
    ]


@pytest.mark.parametrize(
    "filters", ["state=CA", "state__exact=CA", "state=CA&state__exact=CA"]
)
async def test_facet_remove_exact_filter(ds_client, filters):
    response = await ds_client.get(
        f"/fixtures/facetable?_facet=state&{filters}&on_earth=1"
    )
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    remove_link = soup.select_one('.facet-info[data-column="state"] li a.cross')
    assert remove_link is not None
    url = urllib.parse.urlsplit(remove_link["href"])
    assert urllib.parse.parse_qsl(url.query) == [
        ("_facet", "state"),
        ("on_earth", "1"),
    ]
    unfiltered = await ds_client.get(f"{url.path}.json?{url.query}")
    assert unfiltered.status_code == 200
    rows = unfiltered.json()["rows"]
    assert len(rows) == 14
    assert all(row["on_earth"] == 1 for row in rows)
    assert {row["state"] for row in rows} == {"CA", "MI"}


async def test_facets_persist_through_filter_form(ds_client):
    response = await ds_client.get(
        "/fixtures/facetable?_facet=planet_int&_facet=_city_id&_facet_array=tags"
    )
    assert response.status_code == 200
    inputs = Soup(response.text, "html.parser").find("form").find_all("input")
    hiddens = [i for i in inputs if i["type"] == "hidden"]
    assert [(hidden["name"], hidden["value"]) for hidden in hiddens] == [
        ("_facet", "planet_int"),
        ("_facet", "_city_id"),
        ("_facet_array", "tags"),
    ]


async def test_next_does_not_persist_in_hidden_field(ds_client):
    response = await ds_client.get("/fixtures/searchable?_size=1&_next=1")
    assert response.status_code == 200
    inputs = Soup(response.text, "html.parser").find("form").find_all("input")
    hiddens = [i for i in inputs if i["type"] == "hidden"]
    assert [(hidden["name"], hidden["value"]) for hidden in hiddens] == [
        ("_size", "1"),
    ]


async def test_table_html_simple_primary_key(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key?_size=3")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    assert table["class"] == ["rows-and-columns"]
    ths = table.find_all("th")
    assert ths[0].find("a").string.strip() == "id\xa0▼"
    for expected_col, th in zip(("content",), ths[1:]):
        a = th.find("a")
        assert a.string == expected_col
        assert a["href"].endswith(f"/simple_primary_key?_size=3&_sort={expected_col}")
        assert a["rel"] == ["nofollow"]
    assert [[str(td) for td in tr.select("td")] for tr in table.select("tbody tr")] == [
        [
            '<td class="col-id type-pk"><a href="/fixtures/simple_primary_key/1">1</a></td>',
            '<td class="col-content type-str">hello</td>',
        ],
        [
            '<td class="col-id type-pk"><a href="/fixtures/simple_primary_key/2">2</a></td>',
            '<td class="col-content type-str">world</td>',
        ],
        [
            '<td class="col-id type-pk"><a href="/fixtures/simple_primary_key/3">3</a></td>',
            '<td class="col-content type-str">\xa0</td>',
        ],
    ]


async def test_table_csv_json_export_interface(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key?id__gt=2")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    # The "Export data" button opens the export dialog
    button = soup.select_one(".table-tools button.export-data-button")
    assert button.text.strip() == "Export data"
    assert button["aria-controls"] == "export-dialog"
    assert button["commandfor"] == "export-dialog"
    assert button["command"] == "show-modal"
    dialog = soup.select_one("datasette-modal > dialog#export-dialog")
    assert dialog["aria-labelledby"] == "export-dialog-title"
    assert soup.find(id="export-dialog-title").text == "Export data"
    # The old export links and advanced export box are gone
    assert soup.find("div", {"class": "advanced-export"}) is None
    assert "This data as" not in response.text
    # One row per format, each with Copy / View / Download / Copy URL
    rows = dialog.select(".export-option")
    assert [
        (
            row["data-export-format"],
            row.select_one(".export-option-name").text,
            [el["data-export-action"] for el in row.select("[data-export-action]")],
        )
        for row in rows
    ] == [
        (format, name, ["copy", "view", "download", "copy-url"])
        for format, name in (
            ("tsv", "TSV"),
            ("csv", "CSV"),
            ("json", "JSON"),
            ("json-array", "JSON array"),
            ("json-nl", "Newline-delimited JSON"),
            ("json-object", "JSON object"),
            ("format-1", "testall"),
            ("format-2", "testnone"),
            ("format-3", "testresponse"),
        )
    ]
    # View and Download are links that work without JavaScript
    links = {
        row["data-export-format"]: (
            row.select_one('a[data-export-action="view"]'),
            row.select_one('a[data-export-action="download"]'),
        )
        for row in rows
        if row["data-export-format"] not in ("tsv", "csv")
    }
    assert {
        format: (view["href"], download["href"], download["download"])
        for format, (view, download) in links.items()
    } == {
        # View pretty-prints the JSON, Download does not
        "json": (
            "/fixtures/simple_primary_key.json?id__gt=2&_pretty=1",
            "/fixtures/simple_primary_key.json?id__gt=2",
            "simple_primary_key.json",
        ),
        "json-array": (
            "/fixtures/simple_primary_key.json?id__gt=2&_shape=array&_pretty=1",
            "/fixtures/simple_primary_key.json?id__gt=2&_shape=array",
            "simple_primary_key.json",
        ),
        # ?_pretty=1 has no effect on newline-delimited JSON
        "json-nl": (
            "/fixtures/simple_primary_key.json?id__gt=2&_shape=array&_nl=on",
            "/fixtures/simple_primary_key.json?id__gt=2&_shape=array&_nl=on",
            "simple_primary_key.jsonl",
        ),
        "json-object": (
            "/fixtures/simple_primary_key.json?id__gt=2&_shape=object&_pretty=1",
            "/fixtures/simple_primary_key.json?id__gt=2&_shape=object",
            "simple_primary_key.json",
        ),
        # Formats from register_output_renderer plugins
        "format-1": (
            "/fixtures/simple_primary_key.testall?id__gt=2",
            "/fixtures/simple_primary_key.testall?id__gt=2",
            "simple_primary_key.testall",
        ),
        "format-2": (
            "/fixtures/simple_primary_key.testnone?id__gt=2",
            "/fixtures/simple_primary_key.testnone?id__gt=2",
            "simple_primary_key.testnone",
        ),
        "format-3": (
            "/fixtures/simple_primary_key.testresponse?id__gt=2",
            "/fixtures/simple_primary_key.testresponse?id__gt=2",
            "simple_primary_key.testresponse",
        ),
    }
    # Copy needs the clipboard API, so export-dialog.js reveals it
    assert all(
        el.has_attr("hidden") for el in dialog.select('[data-export-action^="copy"]')
    )
    # TSV and CSV share a form, so its options apply to both: View submits
    # it, Download submits it with _dl=on, and TSV sends it to .tsv instead
    form = dialog.select_one("form.export-csv-form")
    # ...in a box of their own, as the options do not apply to other formats
    boxes = dialog.select(".modal-body > .export-options")
    assert [box.name for box in boxes] == ["div", "ul"]
    assert boxes[0]["class"] == ["export-options", "export-option-group"]
    assert boxes[0].select_one("form") is form
    assert [row["data-export-format"] for row in boxes[0].select(".export-option")] == [
        "tsv",
        "csv",
    ]
    assert form["action"] == "/fixtures/simple_primary_key.csv"
    assert form["method"] == "get"
    inputs = [str(input) for input in form.find_all("input")]
    assert inputs == [
        '<input name="id__gt" type="hidden" value="2"/>',
        '<input name="_size" type="hidden" value="max"/>',
    ]
    for format, formaction in (
        ("tsv", "/fixtures/simple_primary_key.tsv"),
        ("csv", None),
    ):
        row = form.select_one(f'[data-export-format="{format}"]')
        view = row.select_one('[data-export-action="view"]')
        assert (view.name, view["type"], view.get("formaction")) == (
            "button",
            "submit",
            formaction,
        )
        download = row.select_one('[data-export-action="download"]')
        assert (
            download["type"],
            download["name"],
            download["value"],
            download.get("formaction"),
        ) == ("submit", "_dl", "on", formaction)
    assert (
        "Excel or Google Sheets"
        in form.select_one(
            '[data-export-format="tsv"] .export-option-description'
        ).get_text()
    )
    # The dialog can be closed without JavaScript
    close = dialog.select_one(".modal-footer button.export-dialog-close")
    assert close["commandfor"] == "export-dialog"
    assert close["command"] == "close"


async def test_table_view_and_edit_sql_button(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key?id__gt=2")
    soup = Soup(response.text, "html.parser")
    tools = soup.select_one(".table-tools")
    assert [" ".join(el.text.split()) for el in tools.select(".quiet-button")] == [
        "View and edit SQL",
        "Export data",
        # The count is hidden until the columns are not the default ones
        "Columns 1 of 1",
    ]
    assert tools.select_one(".columns-button-count").has_attr("hidden")
    link = tools.select_one("a.quiet-button.view-sql-button")
    assert link["href"].startswith("/fixtures/-/query?sql=select+id")
    assert link["title"].startswith("select id, content from simple_primary_key")
    # The link should go straight to the query page, not via a redirect
    query_response = await ds_client.get(link["href"].replace("&amp;", "&"))
    assert query_response.status_code == 200


def _export_urls(soup):
    "Export dialog View link hrefs, plus where the TSV and CSV form goes, in order"
    return [
        (
            el["href"]
            if el.name == "a"
            else el.get("formaction") or el.find_parent("form")["action"]
        )
        for el in soup.select('.export-links [data-export-action="view"]')
    ]


async def test_base_url_export_links_are_not_double_prefixed(ds_client_base_url_prefix):
    for path, expected_json, expected_csv in (
        (
            "/prefix/fixtures/simple_primary_key?id__gt=2",
            "/prefix/fixtures/simple_primary_key.json?id__gt=2",
            "/prefix/fixtures/simple_primary_key.csv",
        ),
        (
            "/prefix/fixtures/simple_primary_key/1",
            "/prefix/fixtures/simple_primary_key/1.json",
            "/prefix/fixtures/simple_primary_key/1.csv",
        ),
        (
            "/prefix/fixtures/-/query?sql=select+1",
            "/prefix/fixtures/-/query.json?sql=select+1",
            "/prefix/fixtures/-/query.csv",
        ),
    ):
        response = await get_unprefixed(ds_client_base_url_prefix, path)
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")
        hrefs = _export_urls(soup)
        # View adds ?_pretty=1 to the JSON URL
        sep = "&" if "?" in expected_json else "?"
        assert f"{expected_json}{sep}_pretty=1" in hrefs
        assert expected_csv in hrefs
        assert expected_csv.replace(".csv", ".tsv") in hrefs
        assert not [href for href in hrefs if href.startswith("/prefix/prefix/")]
        assert response.headers["link"] == (
            f"<http://localhost{expected_json}>; "
            'rel="alternate"; type="application/json+datasette"'
        )


async def test_base_url_export_links_when_database_matches_prefix():
    with make_ds_on_disk(settings={"base_url": "/data/"}, filename="data.db") as ds:
        client = ds.client
        response = await get_unprefixed(
            client, "/data/data/simple_primary_key?id__gt=2"
        )
        assert response.status_code == 200
        hrefs = _export_urls(Soup(response.text, "html.parser"))
        assert "/data/data/simple_primary_key.json?id__gt=2&_pretty=1" in hrefs
        assert "/data/data/simple_primary_key.csv" in hrefs
        assert "/data/data/simple_primary_key.tsv" in hrefs
        assert response.headers["link"] == (
            "<http://localhost/data/data/simple_primary_key.json?id__gt=2>; "
            'rel="alternate"; type="application/json+datasette"'
        )


async def test_csv_json_export_links_include_labels_if_foreign_keys(ds_client):
    response = await ds_client.get("/fixtures/facetable")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    actual = _export_urls(soup)
    expected = [
        "/fixtures/facetable.tsv",
        "/fixtures/facetable.csv",
        "/fixtures/facetable.json?_labels=on&_pretty=1",
        "/fixtures/facetable.json?_labels=on&_shape=array&_pretty=1",
        "/fixtures/facetable.json?_labels=on&_shape=array&_nl=on",
        "/fixtures/facetable.json?_labels=on&_shape=object&_pretty=1",
        "/fixtures/facetable.testall?_labels=on",
        "/fixtures/facetable.testnone?_labels=on",
        "/fixtures/facetable.testresponse?_labels=on",
    ]
    assert actual == expected
    # The TSV and CSV form expands labels by default
    labels = soup.select_one("form.export-csv-form input[name=_labels]")
    assert labels.has_attr("checked")


async def test_table_not_exists(ds_client):
    assert "Table not found" in (await ds_client.get("/fixtures/blah")).text


async def test_table_html_no_primary_key(ds_client):
    response = await ds_client.get("/fixtures/no_primary_key")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    # We have disabled sorting for this table using metadata.json
    assert [th.string.strip() for th in table.select("thead th")[2:]] == [
        "content",
        "a",
        "b",
        "c",
    ]
    expected = [
        [
            f'<td class="col-Link type-pk"><a href="/fixtures/no_primary_key/{i}">{i}</a></td>',
            f'<td class="col-rowid type-int">{i}</td>',
            f'<td class="col-content type-str">{i}</td>',
            f'<td class="col-a type-str">a{i}</td>',
            f'<td class="col-b type-str">b{i}</td>',
            f'<td class="col-c type-str">c{i}</td>',
        ]
        for i in range(1, 51)
    ]
    assert [
        [str(td) for td in tr.select("td")] for tr in table.select("tbody tr")
    ] == expected


async def test_rowid_sortable_no_primary_key(ds_client):
    response = await ds_client.get("/fixtures/no_primary_key")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    assert table["class"] == ["rows-and-columns"]
    ths = table.find_all("th")
    assert ths[1].find("a").string.strip() == "rowid\xa0▼"


async def test_table_html_compound_primary_key(ds_client):
    response = await ds_client.get("/fixtures/compound_primary_key")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    ths = table.find_all("th")
    assert ths[0].string.strip() == "Link"
    for expected_col, th in zip(("pk1", "pk2", "content"), ths[1:]):
        a = th.find("a")
        assert a.string == expected_col
        assert th["class"] == [f"col-{expected_col}"]
        assert a["href"].endswith(f"/compound_primary_key?_sort={expected_col}")
    expected = [
        [
            '<td class="col-Link type-pk"><a href="/fixtures/compound_primary_key/a,b">a,b</a></td>',
            '<td class="col-pk1 type-str">a</td>',
            '<td class="col-pk2 type-str">b</td>',
            '<td class="col-content type-str">c</td>',
        ],
        [
            '<td class="col-Link type-pk"><a href="/fixtures/compound_primary_key/a~2Fb,~2Ec-d">a/b,.c-d</a></td>',
            '<td class="col-pk1 type-str">a/b</td>',
            '<td class="col-pk2 type-str">.c-d</td>',
            '<td class="col-content type-str">c</td>',
        ],
        [
            '<td class="col-Link type-pk"><a href="/fixtures/compound_primary_key/d,e">d,e</a></td>',
            '<td class="col-pk1 type-str">d</td>',
            '<td class="col-pk2 type-str">e</td>',
            '<td class="col-content type-str">{"row": {"pk1": "d", "pk2": "e", "content": "RENDER_CELL_DEMO"}, "column": "content", "table": "compound_primary_key", "database": "fixtures", "pks": ["pk1", "pk2"], "config": {"depth": "database"}}</td>',
        ],
    ]
    assert [
        [str(td) for td in tr.select("td")] for tr in table.select("tbody tr")
    ] == expected
    rows = table.select("tbody tr")
    assert rows[0]["data-row"] == "a,b"
    assert "data-row-pk-path" not in rows[0].attrs
    assert "data-row-label" not in rows[0].attrs
    assert rows[1]["data-row"] == "a~2Fb,~2Ec-d"
    assert "data-row-pk-path" not in rows[1].attrs
    assert "data-row-label" not in rows[1].attrs


async def test_table_html_foreign_key_links(ds_client):
    response = await ds_client.get("/fixtures/foreign_key_references")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    actual = [[str(td) for td in tr.select("td")] for tr in table.select("tbody tr")]
    assert actual == [
        [
            '<td class="col-pk type-pk"><a href="/fixtures/foreign_key_references/1">1</a></td>',
            '<td class="col-foreign_key_with_label type-int"><a class="fk-item" href="/fixtures/simple_primary_key/1" title="hello">hello</a>\xa0<em>1</em></td>',
            '<td class="col-foreign_key_with_blank_label type-int"><a class="fk-item" href="/fixtures/simple_primary_key/3" title="-">-</a>\xa0<em>3</em></td>',
            '<td class="col-foreign_key_with_no_label type-str"><a class="fk-item" href="/fixtures/primary_key_multiple_columns/1" title="1">1</a></td>',
            '<td class="col-foreign_key_compound_pk1 type-str">a</td>',
            '<td class="col-foreign_key_compound_pk2 type-str">b</td>',
        ],
        [
            '<td class="col-pk type-pk"><a href="/fixtures/foreign_key_references/2">2</a></td>',
            '<td class="col-foreign_key_with_label type-none">\xa0</td>',
            '<td class="col-foreign_key_with_blank_label type-none">\xa0</td>',
            '<td class="col-foreign_key_with_no_label type-none">\xa0</td>',
            '<td class="col-foreign_key_compound_pk1 type-none">\xa0</td>',
            '<td class="col-foreign_key_compound_pk2 type-none">\xa0</td>',
        ],
    ]


@pytest.mark.parametrize("referenced_table", ("authors", "AuThOrS"))
async def test_table_html_foreign_key_to_missing_table_is_not_linked(referenced_table):
    # https://github.com/simonw/datasette/issues/1515
    ds = Datasette([])
    db = ds.add_database(
        Database(ds, memory_name="test_foreign_key_to_missing_table"), name="data"
    )
    await db.execute_write_script(f"""
        create table authors (id integer primary key, name text);
        create table books (
            id integer primary key,
            author_id integer references {referenced_table}(id),
            missing_id integer references missing_table(id)
        );
        insert into authors (id, name) values (1, 'Ada');
        insert into books (id, author_id, missing_id) values (1, 1, 7);
        """)
    response = await ds.client.get("/data/books")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    cells = {td["class"][0]: str(td) for td in table.select("tbody tr")[0].select("td")}
    assert cells["col-author_id"] == (
        '<td class="col-author_id type-int">'
        f'<a class="fk-item" href="/data/{referenced_table}/1" title="Ada">Ada</a> <em>1</em></td>'
    )
    assert cells["col-missing_id"] == '<td class="col-missing_id type-int">7</td>'
    # The JSON labels are left alone as well
    data = (await ds.client.get("/data/books.json?_labels=on")).json()
    assert data["rows"][0]["missing_id"] == 7
    assert data["rows"][0]["author_id"] == {"value": 1, "label": "Ada"}


async def test_table_html_foreign_key_facets(ds_client):
    response = await ds_client.get(
        "/fixtures/foreign_key_references?_facet=foreign_key_with_blank_label"
    )
    assert response.status_code == 200
    assert (
        '<li style="--facet-proportion: 50.00%"><a href="http://localhost/fixtures/foreign_key_references?_facet=foreign_key_with_blank_label&amp;foreign_key_with_blank_label=3"'
        ' data-facet-value="3">-</a> <span class="facet-count">1</span></li>'
    ) in response.text


async def test_facet_proportion_bars(tmp_path):
    db_path = str(tmp_path / "colors.db")
    ds = Datasette([db_path])
    db = ds.get_database("colors")
    await db.execute_write_script("""
        create table t (id integer primary key, color text);
        insert into t (color) values ('red'), ('red'), ('red'), ('blue');
        """)

    def proportions(html):
        soup = Soup(html, "html.parser")
        return [
            (li.find(["a", "span"]).text, li.get("style"))
            for li in soup.select('.facet-info[data-column="color"] li')
        ]

    try:
        # Each value's share of the rows in the current result set
        response = await ds.client.get("/colors/t?_facet=color")
        assert proportions(response.text) == [
            ("red", "--facet-proportion: 75.00%"),
            ("blue", "--facet-proportion: 25.00%"),
        ]
        # Selected values are measured against the filtered rows
        response = await ds.client.get("/colors/t?_facet=color&color=red")
        assert proportions(response.text) == [("red", "--facet-proportion: 100.00%")]
        # No bars when the total is a capped lower bound
        db.count_limit = 2
        response = await ds.client.get("/colors/t?_facet=color&id__gt=0")
        assert "2+ rows" in response.text
        assert proportions(response.text) == [("red", None), ("blue", None)]
    finally:
        ds.close()


async def test_table_html_disable_foreign_key_links_with_labels(ds_client):
    response = await ds_client.get(
        "/fixtures/foreign_key_references?_labels=off&_size=1"
    )
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    actual = [[str(td) for td in tr.select("td")] for tr in table.select("tbody tr")]
    assert actual == [
        [
            '<td class="col-pk type-pk"><a href="/fixtures/foreign_key_references/1">1</a></td>',
            '<td class="col-foreign_key_with_label type-int">1</td>',
            '<td class="col-foreign_key_with_blank_label type-int">3</td>',
            '<td class="col-foreign_key_with_no_label type-str">1</td>',
            '<td class="col-foreign_key_compound_pk1 type-str">a</td>',
            '<td class="col-foreign_key_compound_pk2 type-str">b</td>',
        ]
    ]


async def test_table_html_foreign_key_custom_label_column(ds_client):
    response = await ds_client.get("/fixtures/custom_foreign_key_label")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    expected = [
        [
            '<td class="col-pk type-pk"><a href="/fixtures/custom_foreign_key_label/1">1</a></td>',
            '<td class="col-foreign_key_with_custom_label type-str"><a class="fk-item" href="/fixtures/primary_key_multiple_columns_explicit_label/1" title="world2">world2</a>\xa0<em>1</em></td>',
        ]
    ]
    assert [
        [str(td) for td in tr.select("td")] for tr in table.select("tbody tr")
    ] == expected


@pytest.mark.parametrize(
    "path,expected_column_options",
    [
        ("/fixtures/infinity", ["- column -", "rowid", "value"]),
        (
            "/fixtures/primary_key_multiple_columns",
            ["- column -", "id", "content", "content2"],
        ),
        ("/fixtures/compound_primary_key", ["- column -", "pk1", "pk2", "content"]),
    ],
)
async def test_table_html_filter_form_column_options(
    path, expected_column_options, ds_client
):
    response = await ds_client.get(path)
    assert response.status_code == 200
    form = Soup(response.text, "html.parser").find("form")
    column_options = [
        o.attrs.get("value") or o.string
        # Many-to-many relationships are in an optgroup after the columns
        for o in form.select("select[name=_filter_column] > option")
    ]
    assert column_options == expected_column_options


async def test_table_html_filter_form_still_shows_nocol_columns(ds_client):
    # https://github.com/simonw/datasette/issues/1503
    response = await ds_client.get("/fixtures/sortable?_nocol=sortable")
    assert response.status_code == 200
    form = Soup(response.text, "html.parser").find("form")
    assert [
        o.string
        for o in form.select("select[name='_filter_column']")[0].select("option")
    ] == [
        "- column -",
        "pk1",
        "pk2",
        "content",
        "sortable_with_nulls",
        "sortable_with_nulls_2",
        "text",
        # Moved to the end because it is no longer returned by the query:
        "sortable",
    ]


async def test_column_chooser_present(ds_client):
    response = await ds_client.get("/fixtures/facetable")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    # Web component should be present
    chooser = soup.find("column-chooser")
    assert chooser is not None
    # Script block should contain column data as JSON

    scripts = soup.find_all("script")
    chooser_script = [s for s in scripts if "_columnChooserData" in (s.string or "")]
    assert len(chooser_script) == 1
    script_text = chooser_script[0].string
    # Extract the JSON data
    assert "allColumns" in script_text
    assert "selectedColumns" in script_text
    assert "primaryKeys" in script_text


@pytest.mark.parametrize(
    "path", ["/fixtures/facetable", "/fixtures/123_starts_with_digits"]
)
async def test_column_actions_are_in_the_columns_dialog(ds_client, path):
    response = await ds_client.get(path)
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    # No separate button for small screens: the Columns dialog lists them
    assert soup.select_one("button.column-actions-mobile") is None
    assert soup.select_one("button.columns-button") is not None
    # Its column actions are built from <th data-column> elements, so the
    # thead must render even when the table has no rows.
    ths = soup.select("table.rows-and-columns thead th[data-column]")
    assert len(ths) >= 1


async def test_row_delete_action_data_attributes():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "tables": {
                        "items": {
                            "permissions": {
                                "update-row": {"id": "root"},
                                "delete-row": {"id": "root"},
                            },
                        },
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_row_delete_actions"), name="data"
        )
        await db.execute_write_script("""
            create table items (id integer primary key, name text, score integer);
            insert into items (id, name, score) values (1, 'One', 5);
            """)
        response = await ds.client.get("/data/items", actor={"id": "root"})
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")
        assert table_data_from_soup(soup) == {
            "database": "data",
            "table": "items",
            "tableUrl": "/data/items",
            "executeSql": {
                "queryUrl": "/data/-/query.json",
                "editorUrl": "/data/-/query",
                "columns": [
                    {"name": "id", "type": "integer"},
                    {"name": "name", "type": "text"},
                    {"name": "score", "type": "integer"},
                ],
            },
        }
        assert soup.select_one('button[data-table-action="insert-row"]') is None

        row = soup.select_one("table.rows-and-columns tbody tr")
        assert row["data-row"] == "1"
        assert row["data-row-label"] == "One"
        assert {key for key in row.attrs if key.startswith("data-row")} == {
            "data-row",
            "data-row-display",
            "data-row-label",
        }

        edit_button = row.select_one(
            'button.row-inline-action-edit[data-row-action="edit"]'
        )
        assert edit_button is not None
        assert edit_button["aria-label"] == "Edit row 1 One"
        assert edit_button["title"] == "Edit row"
        assert edit_button.find("svg") is not None

        button = row.select_one(
            'button.row-inline-action-delete[data-row-action="delete"]'
        )
        assert button is not None
        assert button["aria-label"] == "Delete row 1 One"
        assert button["title"] == "Delete row"
        assert button.find("svg") is not None

        response = await ds.client.get("/data/items?_col=score", actor={"id": "root"})
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")
        row = soup.select_one("table.rows-and-columns tbody tr")
        assert row["data-row"] == "1"
        assert "data-row-label" not in row.attrs

        edit_button = row.select_one(
            'button.row-inline-action-edit[data-row-action="edit"]'
        )
        assert edit_button is not None
        assert edit_button["aria-label"] == "Edit row 1"

        button = row.select_one(
            'button.row-inline-action-delete[data-row-action="delete"]'
        )
        assert button is not None
        assert button["aria-label"] == "Delete row 1"
    finally:
        ds.close()


async def test_database_create_table_action_button_and_data():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "permissions": {
                        "create-table": {"id": "root"},
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_database_create_table_action"), name="data"
        )
        await db.execute_write_script("""
            create table items (id integer primary key, name text);
            """)

        response = await ds.client.get("/data", actor={"id": "root"})
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")

        button = soup.select_one(
            'button.action-menu-button[data-database-action="create-table"]'
        )
        assert button is not None
        assert button["aria-label"] == "Create table in data"
        assert button["role"] == "menuitem"
        description = button.find("span", class_="dropdown-description")
        assert description.text.strip() == "Create a new table in this database."
        description.extract()
        assert button.text.strip() == "Create table"
        assert any(
            "edit-tools-loader.js" in script.get("src", "")
            for script in soup.find_all("script")
        )
        assert database_data_from_soup(soup) == {
            "createTable": {
                "path": "/data/-/create",
                "foreignKeyTargetsPath": "/data/-/foreign-key-targets",
                "m2mTableSearchPath": "/-/jump.json?type=table&database=data",
                "databaseName": "data",
                "columnTypes": ["text", "integer", "float", "blob"],
                "defaultExpressions": DEFAULT_EXPRESSION_OPTIONS,
                "canInsertRows": False,
                "canDropTable": False,
                "maxPostBodyBytes": 10 * 1024 * 1024,
            },
        }
        assert "customColumnTypes" not in database_data_from_soup(soup)["createTable"]

        response_without_permission = await ds.client.get(
            "/data", actor={"id": "someone-else"}
        )
        assert response_without_permission.status_code == 200
        soup_without_permission = Soup(response_without_permission.text, "html.parser")
        assert (
            soup_without_permission.select_one(
                'button[data-database-action="create-table"]'
            )
            is None
        )
        assert not any(
            "_datasetteDatabaseData" in (script.string or "")
            for script in soup_without_permission.find_all("script")
        )
    finally:
        ds.close()


async def test_database_create_table_data_includes_insert_row_permission():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "permissions": {
                        "create-table": {"id": "root"},
                        "insert-row": {"id": "root"},
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_database_create_table_insert_permission"),
            name="data",
        )
        await db.execute_write_script("""
            create table items (id integer primary key, name text);
            """)

        response = await ds.client.get("/data", actor={"id": "root"})
        assert response.status_code == 200
        create_table_data = database_data_from_soup(Soup(response.text, "html.parser"))[
            "createTable"
        ]
        assert create_table_data["canInsertRows"] is True
    finally:
        ds.close()


async def test_database_create_table_data_includes_custom_column_types():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "permissions": {
                        "create-table": {"id": "root"},
                        "set-column-type": {"id": "root"},
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_database_create_table_custom_types"),
            name="data",
        )
        await db.execute_write_script("""
            create table items (id integer primary key, name text);
            """)

        response = await ds.client.get("/data", actor={"id": "root"})
        assert response.status_code == 200
        create_table_data = database_data_from_soup(Soup(response.text, "html.parser"))[
            "createTable"
        ]
        assert create_table_data["customColumnTypes"] == [
            {
                "name": "email",
                "description": "Email address",
                "sqliteTypes": ["text"],
                "fixedSqliteType": "text",
            },
            {
                "name": "json",
                "description": "JSON data",
                "sqliteTypes": ["text"],
                "fixedSqliteType": "text",
            },
            {
                "name": "textarea",
                "description": "Multiline text",
                "sqliteTypes": ["text"],
                "fixedSqliteType": "text",
            },
            {
                "name": "url",
                "description": "URL",
                "sqliteTypes": ["text"],
                "fixedSqliteType": "text",
            },
        ]
    finally:
        ds.close()


async def test_table_alter_action_button_and_data():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "tables": {
                        "items": {
                            "permissions": {
                                "alter-table": {"id": ["root", "alter-only"]},
                                "set-column-type": {"id": "root"},
                                "drop-table": {"id": "root"},
                            },
                            "column_types": {"name": "textarea"},
                        },
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_table_alter_action"), name="data"
        )
        await db.execute_write_script("""
            create table items (
                id integer primary key,
                name text not null,
                score integer default 5,
                created text default current_timestamp,
                created_ms integer default (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER))
            );
            """)
        response = await ds.client.get("/data/items", actor={"id": "root"})
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")

        button = soup.select_one(
            'button.action-menu-button[data-table-action="alter-table"]'
        )
        assert button is not None
        assert button["aria-label"] == "Alter table items"
        assert button["role"] == "menuitem"
        description = button.find("span", class_="dropdown-description")
        assert description.text.strip() == (
            "Change columns and primary key for this table."
        )
        description.extract()
        assert button.text.strip() == "Alter table"
        assert any(
            "edit-tools-loader.js" in script.get("src", "")
            for script in soup.find_all("script")
        )

        alter_data = table_data_from_soup(soup)["alterTable"]
        assert alter_data["path"] == "/data/items/-/alter"
        assert alter_data["tableName"] == "items"
        assert alter_data["primaryKeys"] == ["id"]
        assert alter_data["columnTypes"] == ["text", "integer", "float", "blob"]
        assert alter_data["foreignKeyTargetsPath"] == (
            "/data/-/foreign-key-targets?table=items"
        )
        # The Relationships section searches the database's tables
        assert alter_data["m2mTableSearchPath"] == (
            "/-/jump.json?type=table&database=data"
        )
        assert any(
            "autocomplete.js" in script.get("src", "")
            for script in soup.find_all("script")
        )
        assert alter_data["defaultExpressions"] == DEFAULT_EXPRESSION_OPTIONS
        assert [option["name"] for option in alter_data["customColumnTypes"]] == [
            "email",
            "json",
            "textarea",
            "url",
        ]
        assert alter_data["dropPath"] == "/data/items/-/drop"
        assert alter_data["columns"] == [
            {
                "name": "id",
                "type": "integer",
                "sqlite_type": "INTEGER",
                "notnull": 0,
                "default": None,
                "has_default": False,
                "is_pk": True,
                "foreign_key": None,
                "column_type": None,
            },
            {
                "name": "name",
                "type": "text",
                "sqlite_type": "TEXT",
                "notnull": 1,
                "default": None,
                "has_default": False,
                "is_pk": False,
                "foreign_key": None,
                "column_type": {"type": "textarea", "config": None},
            },
            {
                "name": "score",
                "type": "integer",
                "sqlite_type": "INTEGER",
                "notnull": 0,
                "default": "5",
                "has_default": True,
                "is_pk": False,
                "foreign_key": None,
                "column_type": None,
            },
            {
                "name": "created",
                "type": "text",
                "sqlite_type": "TEXT",
                "notnull": 0,
                "default": None,
                "default_expr": "current_timestamp",
                "has_default": True,
                "is_pk": False,
                "foreign_key": None,
                "column_type": None,
            },
            {
                "name": "created_ms",
                "type": "integer",
                "sqlite_type": "INTEGER",
                "notnull": 0,
                "default": None,
                "default_expr": "current_unixtime_ms",
                "has_default": True,
                "is_pk": False,
                "foreign_key": None,
                "column_type": None,
            },
        ]

        response_without_permission = await ds.client.get(
            "/data/items", actor={"id": "someone-else"}
        )
        assert response_without_permission.status_code == 200
        soup_without_permission = Soup(response_without_permission.text, "html.parser")
        assert (
            soup_without_permission.select_one(
                'button[data-table-action="alter-table"]'
            )
            is None
        )
        assert "alterTable" not in table_data_from_soup(soup_without_permission)

        # An actor that can alter but not drop should not get a dropPath
        response_alter_only = await ds.client.get(
            "/data/items", actor={"id": "alter-only"}
        )
        assert response_alter_only.status_code == 200
        alter_only_data = table_data_from_soup(
            Soup(response_alter_only.text, "html.parser")
        )["alterTable"]
        assert "dropPath" not in alter_only_data
    finally:
        ds.close()


async def test_table_insert_action_button_and_data():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "tables": {
                        "items": {
                            "permissions": {
                                "insert-row": {"id": "root"},
                            },
                            "column_types": {"body": "textarea"},
                        },
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_table_insert_action"), name="data"
        )
        await db.execute_write_script("""
            create table items (
                id integer primary key,
                name text not null,
                score integer default 5,
                price numeric,
                created text default (datetime('now')),
                body text,
                typeless
            );
            """)
        response = await ds.client.get("/data/items", actor={"id": "root"})
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")

        button = soup.select_one(
            'button.table-insert-row[data-table-action="insert-row"]'
        )
        assert button is not None
        assert button.text.strip() == "Insert row"
        assert button.find("svg") is not None
        assert button.find_parent("div", class_="table-row-toolbar") is not None

        insert_data = table_data_from_soup(soup)["insertRow"]
        assert insert_data["path"] == "/data/items/-/insert"
        assert insert_data["tableName"] == "items"
        assert insert_data["primaryKeys"] == ["id"]
        assert insert_data["maxInsertRows"] == 100
        assert [column["name"] for column in insert_data["columns"]] == [
            "name",
            "score",
            "price",
            "created",
            "body",
            "typeless",
        ]
        name, score, price, created, body, typeless = insert_data["columns"]
        assert name["notnull"] == 1
        assert name["sqlite_type"] == "TEXT"
        assert name["value_kind"] == "string"
        assert not name["has_default"]
        assert score["default"] == "5"
        assert score["has_default"]
        assert score["sqlite_type"] == "INTEGER"
        assert score["value_kind"] == "number"
        assert price["sqlite_type"] == "NUMERIC"
        assert price["value_kind"] == "string"
        assert created["default"] == "datetime('now')"
        assert created["has_default"]
        assert created["sqlite_type"] == "TEXT"
        assert body["sqlite_type"] == "TEXT"
        assert body["value_kind"] == "string"
        assert body["column_type"] == {"type": "textarea", "config": None}
        assert typeless["sqlite_type"] == "BLOB"
        assert typeless["value_kind"] == "string"
    finally:
        ds.close()


async def test_table_insert_action_includes_compound_primary_keys():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "tables": {
                        "memberships": {
                            "permissions": {
                                "insert-row": {"id": "root"},
                            },
                        },
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_table_insert_compound_pk"), name="data"
        )
        await db.execute_write_script("""
            create table memberships (
                account text,
                username text,
                role text,
                primary key (account, username)
            );
            """)
        response = await ds.client.get("/data/memberships", actor={"id": "root"})
        assert response.status_code == 200
        insert_data = table_data_from_soup(Soup(response.text, "html.parser"))[
            "insertRow"
        ]
        assert insert_data["tableName"] == "memberships"
        assert insert_data["primaryKeys"] == ["account", "username"]
        assert [column["name"] for column in insert_data["columns"]] == [
            "account",
            "username",
            "role",
        ]
        assert [column["is_pk"] for column in insert_data["columns"]] == [
            True,
            True,
            False,
        ]
    finally:
        ds.close()


async def test_table_data_includes_foreign_key_autocomplete_urls():
    ds = Datasette([])
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_table_foreign_key_autocomplete"), name="data"
        )
        await db.execute_write_script("""
            create table authors (
                id integer primary key,
                name text
            );
            create table tags (
                slug text unique,
                name text
            );
            create table articles (
                id integer primary key,
                author_id integer references authors(id),
                implicit_author_id integer references authors,
                tag_slug text references tags(slug),
                title text
            );
            insert into authors (id, name) values (1, 'Ada Lovelace');
            insert into tags (slug, name) values ('science', 'Science');
            insert into articles (
                id,
                author_id,
                implicit_author_id,
                tag_slug,
                title
            ) values (
                1,
                1,
                1,
                'science',
                'Notes'
            );
            """)
        response = await ds.client.get("/data/articles")
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")
        table_data = table_data_from_soup(soup)
        assert table_data["foreignKeys"] == {
            "author_id": "/data/authors/-/autocomplete",
            "implicit_author_id": "/data/authors/-/autocomplete",
        }
        assert any(
            "autocomplete.js" in (script.get("src") or "")
            for script in soup.find_all("script")
        )
    finally:
        ds.close()


async def test_table_fragment_endpoint(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key/-/fragment?_row=1")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    soup = Soup(response.text, "html.parser")
    assert soup.find("html") is None
    rows = soup.select("[data-row]")
    assert len(rows) == 1
    assert rows[0]["data-row"] == "1"
    assert rows[0]["data-row-label"] == "hello"
    assert {key for key in rows[0].attrs if key.startswith("data-row")} == {
        "data-row",
        "data-row-display",
        "data-row-label",
    }


async def test_table_fragment_row_parameter_replaces_pk_filters(ds_client):
    response = await ds_client.get(
        "/fixtures/simple_primary_key/-/fragment?id=2&_row=1"
    )
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    rows = soup.select("[data-row]")
    assert len(rows) == 1
    assert rows[0]["data-row"] == "1"
    assert rows[0]["data-row-label"] == "hello"


async def test_row_page_edit_delete_action_menu_buttons():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "tables": {
                        "items": {
                            "permissions": {
                                "update-row": {"id": "root"},
                                "delete-row": {"id": "root"},
                            },
                        },
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_row_page_edit_delete_actions"), name="data"
        )
        await db.execute_write_script("""
            create table items (id integer primary key, name text, score integer);
            insert into items (id, name, score) values (1, 'One', 5);
            """)
        response = await ds.client.get("/data/items/1", actor={"id": "root"})
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")
        assert table_data_from_soup(soup) == {
            "database": "data",
            "table": "items",
            "tableUrl": "/data/items",
        }
        script_srcs = [script.get("src") or "" for script in soup.find_all("script")]
        assert any("edit-tools-loader.js" in src for src in script_srcs)
        assert not any("table.js" in src for src in script_srcs)

        row = soup.select_one("dl.row-fields")
        assert row["data-row"] == "1"
        assert row["data-row-label"] == "One"

        edit_button = soup.select_one(
            'details.actions-menu-links button.action-menu-button[data-row-action="edit"]'
        )
        assert edit_button is not None
        assert edit_button["aria-label"] == "Edit row 1 One"
        assert edit_button["data-row"] == "1"
        assert edit_button["data-row-label"] == "One"
        assert edit_button["role"] == "menuitem"
        assert edit_button.find("span", class_="dropdown-description").text.strip() == (
            "Open a dialog to edit this row."
        )
        edit_button.find("span").extract()
        assert edit_button.text.strip() == "Edit row"

        delete_button = soup.select_one(
            'details.actions-menu-links button.action-menu-button[data-row-action="delete"]'
        )
        assert delete_button is not None
        assert delete_button["aria-label"] == "Delete row 1 One"
        assert delete_button["data-row"] == "1"
        assert delete_button["data-row-label"] == "One"
        assert delete_button["role"] == "menuitem"
        assert delete_button.find(
            "span", class_="dropdown-description"
        ).text.strip() == ("Open a confirmation dialog to delete this row.")
        delete_button.find("span").extract()
        assert delete_button.text.strip() == "Delete row"
    finally:
        ds.close()


@pytest.mark.parametrize(
    "actor,permission,expect_loader",
    (
        (None, None, False),
        ({"id": "root"}, None, False),
        ({"id": "root"}, "update-row", True),
        ({"id": "root"}, "delete-row", True),
        ({"id": "root"}, "insert-row", True),
    ),
)
async def test_table_page_edit_tools_loader_only_for_editors(
    actor, permission, expect_loader
):
    # edit-tools.js is large, so table pages only include the small loader
    # when the actor can edit something - and never edit-tools.js directly
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "tables": {
                        "items": {
                            "permissions": (
                                {permission: {"id": "root"}} if permission else {}
                            ),
                        },
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_table_page_edit_tools_loader"),
            name="data",
        )
        await db.execute_write_script("""
            create table if not exists items (id integer primary key, name text);
            """)
        response = await ds.client.get("/data/items", actor=actor)
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")
        script_srcs = [script.get("src") or "" for script in soup.find_all("script")]
        has_loader = any("edit-tools-loader.js" in src for src in script_srcs)
        assert has_loader == expect_loader
        assert not any(src.endswith("edit-tools.js") for src in script_srcs)
        assert not any("/edit-tools.js?" in src for src in script_srcs)
    finally:
        ds.close()


async def test_row_delete_redirect_to_table_sets_message():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "tables": {
                        "items": {
                            "permissions": {
                                "delete-row": {"id": "root"},
                            },
                        },
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_row_delete_redirect"), name="data"
        )
        await db.execute_write_script("""
            create table items (id integer primary key, name text);
            insert into items (id, name) values (1, 'One');
            """)
        response = await ds.client.post(
            "/data/items/1/-/delete?_redirect_to_table=1", actor={"id": "root"}
        )
        assert response.status_code == 200
        assert response.json() == {"ok": True, "redirect": "/data/items"}
        assert ds.unsign(response.cookies["ds_messages"], "messages") == [
            ["Deleted row 1 (One)", ds.INFO]
        ]
    finally:
        ds.close()


async def test_row_update_sets_message():
    ds = Datasette(
        [],
        config={
            "databases": {
                "data": {
                    "tables": {
                        "items": {
                            "permissions": {
                                "update-row": {"id": "root"},
                            },
                        },
                    },
                },
            },
        },
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_row_update_message"), name="data"
        )
        await db.execute_write_script("""
            create table items (id integer primary key, name text);
            insert into items (id, name) values (1, 'One');
            """)
        long_name = "Two " + ("long label " * 12)
        truncated_name = long_name[:79] + "\u2026"
        response = await ds.client.post(
            "/data/items/1/-/update?_message=1",
            actor={"id": "root"},
            json={"update": {"name": long_name}, "return": True},
        )
        assert response.status_code == 200
        assert response.json()["rows"][0]["name"] == long_name
        assert ds.unsign(response.cookies["ds_messages"], "messages") == [
            [f"Updated row 1 ({truncated_name})", ds.INFO]
        ]
    finally:
        ds.close()


async def test_table_data_uses_base_url(ds_client_base_url_prefix):
    response = await get_unprefixed(
        ds_client_base_url_prefix, "/prefix/fixtures/simple_primary_key"
    )
    assert response.status_code == 200
    import json
    import re

    soup = Soup(response.text, "html.parser")
    table_script = next(
        s for s in soup.find_all("script") if "_datasetteTableData" in (s.string or "")
    )
    match = re.search(
        r"window\._datasetteTableData\s*=\s*({.*?});",
        table_script.string,
        re.DOTALL,
    )
    assert json.loads(match.group(1)) == {
        "database": "fixtures",
        "table": "simple_primary_key",
        "tableUrl": "/prefix/fixtures/simple_primary_key",
        "executeSql": {
            "queryUrl": "/prefix/fixtures/-/query.json",
            "editorUrl": "/prefix/fixtures/-/query",
            "columns": [
                {"name": "id", "type": "integer"},
                {"name": "content", "type": "text"},
            ],
        },
    }


@pytest.mark.parametrize("allow_sql", (True, False))
async def test_table_page_column_statistics_requires_execute_sql(allow_sql):
    # The column statistics dialog builds SQL in JavaScript, so its script and
    # the URLs it needs are only included if the actor can execute SQL
    config = {} if allow_sql else {"allow_sql": {}}
    ds = await make_ds(config=config)
    response = await ds.client.get("/fixtures/sortable")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    table_data = table_data_from_soup(soup)
    # column-stats.js is never loaded up front: a small inline loader
    # imports it the first time the dialog is opened
    script_srcs = [script.get("src") or "" for script in soup.find_all("script")]
    assert not any("/column-stats.js" in src for src in script_srcs)
    has_script = "/column-stats.js" in response.text
    if allow_sql:
        execute_sql = table_data["executeSql"]
        assert execute_sql["queryUrl"] == "/fixtures/-/query.json"
        assert execute_sql["editorUrl"] == "/fixtures/-/query"
        assert "filter" not in execute_sql
        assert has_script
    else:
        assert "executeSql" not in table_data
        assert not has_script


async def test_table_page_column_statistics_columns(ds_client):
    # Every column is listed with its declared type, including columns hidden
    # with ?_nocol= and the rowid of a table without a primary key
    response = await ds_client.get("/fixtures/no_primary_key?_nocol=content")
    assert response.status_code == 200
    table_data = table_data_from_soup(Soup(response.text, "html.parser"))
    assert table_data["executeSql"]["columns"] == [
        {"name": "rowid", "type": "integer"},
        {"name": "content", "type": "text"},
        {"name": "a", "type": "text"},
        {"name": "b", "type": "text"},
        {"name": "c", "type": "text"},
    ]


async def test_table_page_column_statistics_filter(ds_client):
    # Column statistics use the table's current filters. Pagination from
    # ?_next= is not part of the filter and numeric parameters keep their type.
    response = await ds_client.get(
        "/fixtures/facetable?planet_int__gt=0&state=CA&_where=pk+<+10&_next=2"
    )
    assert response.status_code == 200
    table_data = table_data_from_soup(Soup(response.text, "html.parser"))
    assert table_data["executeSql"]["filter"] == {
        "where": '"planet_int" > :p0 and "state" = :p1 and pk < 10',
        "params": {"p0": 0, "p1": "CA"},
        "description": 'where pk < 10, planet_int > 0 and state = "CA"',
    }


async def test_table_fragment_custom_table_include():
    ds = await make_ds(
        template_dir=str(pathlib.Path(__file__).parent / "test_templates")
    )
    response = await ds.client.get(
        "/fixtures/complex_foreign_keys/-/fragment?f1=1&f2=2"
    )
    assert response.status_code == 200
    assert str(
        Soup(response.text, "html.parser").select_one("div.custom-table-row")
    ) == (
        '<div class="custom-table-row">'
        '1 - 2 - <a class="fk-item" href="/fixtures/simple_primary_key/1" title="hello">hello</a> <em>1</em>'
        "</div>"
    )


async def test_table_fragment_uses_render_cell_hook():
    from markupsafe import Markup

    from datasette import hookimpl

    class TestRenderCellPlugin:
        __name__ = "TestRenderCellPlugin"

        @hookimpl
        def render_cell(self, value, column, table, database):
            if database == "data" and table == "items" and column == "name":
                return Markup(f"<strong>{value}</strong>")
            return None

    ds = Datasette(memory=True)
    await ds.invoke_startup()
    db = ds.add_memory_database("data")
    await db.execute_write("create table items (id integer primary key, name text)")
    await db.execute_write("insert into items values (1, 'Alice')")
    ds.pm.register(TestRenderCellPlugin(), name="TestRenderCellPlugin")
    try:
        response = await ds.client.get("/data/items/-/fragment?id=1")
        assert response.status_code == 200
        assert "<strong>Alice</strong>" in response.text
    finally:
        ds.pm.unregister(name="TestRenderCellPlugin")
        ds.close()


async def test_zero_row_table_renders_thead(ds_client):
    response = await ds_client.get("/fixtures/123_starts_with_digits")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    table = soup.select_one("table.rows-and-columns")
    assert table is not None
    column_names = [
        th.get("data-column") for th in table.select("thead th[data-column]")
    ]
    assert "content" in column_names
    assert table.select_one("tbody tr") is None
    assert soup.select_one("p.zero-results") is not None


async def test_column_chooser_data_reflects_col_filtering(ds_client):
    response = await ds_client.get("/fixtures/facetable?_col=state&_col=created")
    assert response.status_code == 200
    import json
    import re

    soup = Soup(response.text, "html.parser")
    chooser = soup.find("column-chooser")
    assert chooser is not None
    scripts = soup.find_all("script")
    chooser_script = [s for s in scripts if "_columnChooserData" in (s.string or "")]
    script_text = chooser_script[0].string
    # Parse the JSON object from the script
    match = re.search(
        r"window\._columnChooserData\s*=\s*({.*?});", script_text, re.DOTALL
    )
    data = json.loads(match.group(1))
    # All non-PK columns should still be listed in allColumns
    assert "state" in data["allColumns"]
    assert "created" in data["allColumns"]
    assert "planet_int" in data["allColumns"]
    # Only state and created should be in selectedColumns (plus pk)
    non_pk_selected = [
        c for c in data["selectedColumns"] if c not in data["primaryKeys"]
    ]
    assert "state" in non_pk_selected
    assert "created" in non_pk_selected
    assert "planet_int" not in non_pk_selected


async def test_column_chooser_shown_for_views(ds_client):
    response = await ds_client.get("/fixtures/simple_view")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    chooser = soup.find("column-chooser")
    assert chooser is not None
    scripts = soup.find_all("script")
    chooser_script = [s for s in scripts if "_columnChooserData" in (s.string or "")]
    assert len(chooser_script) == 1


async def test_compound_primary_key_with_foreign_key_references(ds_client):
    # e.g. a many-to-many table with a compound primary key on the two columns
    response = await ds_client.get("/fixtures/searchable_tags")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    expected = [
        [
            '<td class="col-Link type-pk"><a href="/fixtures/searchable_tags/1,feline">1,feline</a></td>',
            '<td class="col-searchable_id type-int"><a class="fk-item" href="/fixtures/searchable/1" title="1">1</a></td>',
            '<td class="col-tag type-str"><a class="fk-item" href="/fixtures/tags/feline" title="feline">feline</a></td>',
        ],
        [
            '<td class="col-Link type-pk"><a href="/fixtures/searchable_tags/2,canine">2,canine</a></td>',
            '<td class="col-searchable_id type-int"><a class="fk-item" href="/fixtures/searchable/2" title="2">2</a></td>',
            '<td class="col-tag type-str"><a class="fk-item" href="/fixtures/tags/canine" title="canine">canine</a></td>',
        ],
    ]
    assert [
        [str(td) for td in tr.select("td")] for tr in table.select("tbody tr")
    ] == expected


async def test_view_html(ds_client):
    response = await ds_client.get("/fixtures/simple_view?_size=3")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    ths = table.select("thead th")
    assert len(ths) == 2
    assert ths[0].find("a") is not None
    assert ths[0].find("a")["href"].endswith("/simple_view?_size=3&_sort=content")
    assert ths[0].find("a").string.strip() == "content"
    assert ths[1].find("a") is None
    assert ths[1].string.strip() == "upper_content"
    expected = [
        [
            '<td class="col-content type-str">hello</td>',
            '<td class="col-upper_content type-str">HELLO</td>',
        ],
        [
            '<td class="col-content type-str">world</td>',
            '<td class="col-upper_content type-str">WORLD</td>',
        ],
        [
            '<td class="col-content type-str">\xa0</td>',
            '<td class="col-upper_content type-str">\xa0</td>',
        ],
    ]
    assert [
        [str(td) for td in tr.select("td")] for tr in table.select("tbody tr")
    ] == expected


async def test_table_metadata(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    # Page title should be custom and should be HTML escaped
    assert inner_html(soup.find("h1")) == "This &lt;em&gt;HTML&lt;/em&gt; is escaped"
    # Description should be custom and NOT escaped (we used description_html)
    assert (
        inner_html(soup.find("div", {"class": "metadata-description"}))
        == "Simple <em>primary</em> key"
    )


@pytest.mark.parametrize(
    "path,has_object,has_stream,has_expand",
    [
        ("/fixtures/no_primary_key", False, True, False),
        ("/fixtures/complex_foreign_keys", True, False, True),
    ],
)
async def test_export_dialog_options(
    ds_client, path, has_object, has_stream, has_expand
):
    response = await ds_client.get(path)
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    dialog = soup.select_one("dialog#export-dialog")
    # TSV then CSV first, as the most popular formats
    expected_formats = ["tsv", "csv", "json", "json-array", "json-nl"]
    if has_object:
        expected_formats.append("json-object")
    formats = [row["data-export-format"] for row in dialog.select(".export-option")]
    assert formats[: len(expected_formats)] == expected_formats
    assert "json-object" in formats if has_object else "json-object" not in formats
    # TSV and CSV options
    checkboxes = [input["name"] for input in dialog.select("form input[type=checkbox]")]
    assert checkboxes == (
        (["_labels"] if has_expand else []) + (["_stream"] if has_stream else [])
    )
    if has_stream:
        assert dialog.select_one(".export-stream-label").text == "Include all 202 rows"
    if has_expand:
        assert "Expand labels" in dialog.text


def _export_rows(dialog):
    "{format: (label, partial)} for the dialog's row count pills"
    return {
        el.find_parent(class_="export-option")["data-export-format"]: (
            el.text,
            el["data-partial"] == "true",
        )
        for el in dialog.select("[data-export-rows]")
    }


@pytest.mark.parametrize(
    "path,expected_scope,expected_json,expected_csv,expected_stream,expected_attrs",
    [
        (
            "/fixtures/facetable?state=CA&_sort_desc=pk&_where=_city_id=1",
            'Filtered rows where _city_id=1 and state = "CA", sorted by pk descending',
            ("All 6 rows", False),
            ("All 6 rows", False),
            None,
            {"page": "6", "more": "false", "total": "6"},
        ),
        (
            "/fixtures/searchable?_search=dog",
            'Filtered rows where search matches "dog"',
            ("All 2 rows", False),
            ("All 2 rows", False),
            None,
            {"page": "2", "more": "false", "total": "2"},
        ),
        # JSON gets this page, CSV gets up to max_returned_rows (100 here),
        # so there is no need to offer "Include all 15 rows"
        (
            "/fixtures/facetable?_size=2",
            "All rows in this table",
            ("First 2 of 15 rows", True),
            ("All 15 rows", False),
            None,
            {"page": "2", "more": "true", "total": "15"},
        ),
        (
            "/fixtures/compound_three_primary_keys",
            "All rows in this table",
            ("First 50 of 1,001 rows", True),
            ("First 100 of 1,001 rows", True),
            "Include all 1,001 rows",
            {"page": "50", "more": "true", "total": "1001"},
        ),
        (
            "/fixtures/paginated_view",
            "All rows in this view",
            ("First 25 of 202 rows", True),
            ("First 100 of 202 rows", True),
            "Include all 202 rows",
            {"page": "25", "more": "true", "total": "202"},
        ),
        # Without a count, export-dialog.js fetches it when the dialog opens
        (
            "/fixtures/facetable?_size=2&_nocount=1",
            "All rows in this table",
            ("First 2 rows", True),
            ("Up to 100 rows", True),
            "Include all rows",
            {
                "page": "2",
                "more": "true",
                "total": "",
                "count-url": "/fixtures/facetable/-/count",
            },
        ),
    ],
)
async def test_export_dialog_scope_and_row_counts(
    ds_client,
    path,
    expected_scope,
    expected_json,
    expected_csv,
    expected_stream,
    expected_attrs,
):
    response = await ds_client.get(path)
    assert response.status_code == 200
    dialog = Soup(response.text, "html.parser").select_one("dialog#export-dialog")
    assert dialog.select_one(".export-scope").get_text() == expected_scope
    rows = _export_rows(dialog)
    assert rows["json"] == expected_json
    assert rows["json-array"] == expected_json
    assert rows["csv"] == expected_csv
    assert rows["tsv"] == expected_csv
    stream = dialog.select_one(".export-stream-label")
    assert (stream.text if stream else None) == expected_stream
    attrs = {
        (
            key.removeprefix("data-rows-")
            if key.startswith("data-rows-")
            else "count-url"
        ): value
        for key, value in dialog.attrs.items()
        if key.startswith("data-rows-") or key == "data-count-url"
    }
    assert attrs == {"max": "100", "later": "false", **expected_attrs}


@pytest.mark.parametrize(
    "size,expected_json,expected_csv",
    [
        # Page 2 of 8: CSV continues from this page up to max_returned_rows
        (2, ("2 rows on this page", True), ("Up to 100 rows from this page", True)),
        # Page 2 of 2, the last page
        (10, ("5 rows on this page", True), ("5 rows on this page", True)),
    ],
)
async def test_export_dialog_on_later_pages(
    ds_client, size, expected_json, expected_csv
):
    first = await ds_client.get(f"/fixtures/facetable.json?_size={size}")
    next_token = first.json()["next"]
    response = await ds_client.get(
        f"/fixtures/facetable?_size={size}&_next={next_token}"
    )
    soup = Soup(response.text, "html.parser")
    dialog = soup.select_one("dialog#export-dialog")
    # Exports are of the rows on this page, so they keep the ?_next= cursor
    assert dialog.select_one('a[data-export-action="view"]')["href"] == (
        f"/fixtures/facetable.json?_size={size}&_next={next_token}&_labels=on&_pretty=1"
    )
    assert [
        (input["name"], input["value"])
        for input in dialog.select("form input[type=hidden]")
    ] == [("_next", next_token), ("_size", "max")]
    rows = _export_rows(dialog)
    assert rows["json"] == expected_json
    assert rows["csv"] == expected_csv
    assert rows["tsv"] == expected_csv
    # ...and say so
    note = soup.find(id="export-page-note")
    assert note.text == (
        "These exports start from this page, not the first page. "
        "Check “Include all rows” to export every row as TSV or CSV."
    )
    assert dialog["aria-describedby"] == "export-scope export-page-note"
    # "Include all rows" is offered on every later page, starting from row 1
    assert dialog.select_one(".export-stream-label").text == (
        "Include all 15 rows from the first page"
    )
    assert dialog["data-rows-later"] == "true"


async def test_export_dialog_first_page_has_no_page_note(ds_client):
    response = await ds_client.get("/fixtures/facetable?_size=2")
    soup = Soup(response.text, "html.parser")
    assert soup.find(id="export-page-note") is None
    assert soup.select_one("dialog#export-dialog")["data-rows-later"] == "false"


async def test_export_dialog_keeps_blank_filter_values(ds_client):
    # ?content= filters for content = "", so the CSV export must keep it
    response = await ds_client.get("/fixtures/simple_primary_key?content=")
    dialog = Soup(response.text, "html.parser").select_one("dialog#export-dialog")
    assert dialog.select_one(".export-scope").get_text() == (
        'Filtered rows where content = ""'
    )
    assert [
        (input["name"], input["value"])
        for input in dialog.select("form input[type=hidden]")
    ] == [("content", ""), ("_size", "max")]
    assert dialog.select_one('a[data-export-action="view"]')["href"] == (
        "/fixtures/simple_primary_key.json?content=&_pretty=1"
    )
    assert _export_rows(dialog)["csv"] == ("All 1 row", False)


async def test_table_links_keep_blank_filter_values(ds_client):
    # Sort, facet and suggested facet links must not drop ?content=
    response = await ds_client.get(
        "/fixtures/simple_primary_key?content=&_facet=content"
    )
    soup = Soup(response.text, "html.parser")
    sort_hrefs = [a["href"] for a in soup.select("th a")]
    assert "/fixtures/simple_primary_key?content=&_facet=content&_sort=content" in (
        sort_hrefs
    )
    assert all("content=&" in href for href in sort_hrefs)
    assert soup.select_one(".facet-info a.cross")["href"] == (
        "/fixtures/simple_primary_key?content="
    )


async def test_export_dialog_accessible_descriptions(ds_client):
    response = await ds_client.get("/fixtures/facetable?_size=2&state=CA")
    soup = Soup(response.text, "html.parser")
    dialog = soup.select_one("dialog#export-dialog")
    # The scope is read out when the dialog opens
    assert soup.find(id=dialog["aria-describedby"]).get_text() == (
        'Filtered rows where state = "CA"'
    )
    # Each group of actions is named by its format and described by its rows
    groups = dialog.select('.export-actions[role="group"]')
    assert [
        (
            soup.find(id=group["aria-labelledby"]).text,
            soup.find(id=group["aria-describedby"]).text,
        )
        for group in groups
    ][:6] == [
        ("TSV", "All 10 rows"),
        ("CSV", "All 10 rows"),
        ("JSON", "First 2 of 10 rows"),
        ("JSON array", "First 2 of 10 rows"),
        ("Newline-delimited JSON", "First 2 of 10 rows"),
        ("JSON object", "First 2 of 10 rows"),
    ]
    ids = [el["id"] for el in soup.select("[id]")]
    assert len(ids) == len(set(ids))


async def test_export_dialog_no_csv_without_rows(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key?id=999")
    soup = Soup(response.text, "html.parser")
    dialog = soup.select_one("dialog#export-dialog")
    # JSON is still offered for an empty result, TSV and CSV are not
    assert dialog.select_one('a[data-export-action="view"]')["href"] == (
        "/fixtures/simple_primary_key.json?id=999&_pretty=1"
    )
    assert dialog.select_one("form.export-csv-form") is None


async def test_row_export_dialog(ds_client):
    response = await ds_client.get("/fixtures/simple_primary_key/1")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    assert "This data as" not in response.text
    button = soup.select_one(".row-page-actions button.export-data-button")
    assert button["commandfor"] == "export-dialog"
    dialog = soup.select_one("datasette-modal > dialog#export-dialog")
    assert dialog.select_one(".modal-meta").text == "simple_primary_key"
    assert dialog.select_one(".export-scope").get_text() == "This row where id = 1"
    assert dialog["aria-describedby"] == "export-scope"
    # TSV, CSV and JSON for this one row, plus formats from plugins
    formats = [
        (
            row["data-export-format"],
            [el["data-export-action"] for el in row.select("[data-export-action]")],
        )
        for row in dialog.select(".export-option")
    ]
    assert [format for format, _ in formats] == [
        "tsv",
        "csv",
        "json",
        "format-1",
        "format-2",
        "format-3",
    ]
    assert {tuple(actions) for _, actions in formats} == {
        ("copy", "view", "download", "copy-url")
    }
    assert dialog.select_one(
        '[data-export-format="json"] .export-option-description'
    ).text == ("The row inside an object, with extra details")
    assert _export_urls(soup)[:3] == [
        "/fixtures/simple_primary_key/1.tsv",
        "/fixtures/simple_primary_key/1.csv",
        "/fixtures/simple_primary_key/1.json?_pretty=1",
    ]
    assert dialog.select_one('a[data-export-action="download"]')["download"] == (
        "simple_primary_key.json"
    )
    # Every format returns just this row: no row counts, and no options
    assert dialog.select("[data-export-rows]") == []
    assert not [key for key in dialog.attrs if key.startswith("data-rows-")]
    assert not [
        group
        for group in dialog.select(".export-actions")
        if group.has_attr("aria-describedby")
    ]
    assert dialog.select_one(".export-csv-options") is None
    assert soup.find(id="export-page-note") is None
    # ...and no _size=max, which would do nothing for a single row
    assert dialog.select("form.export-csv-form input") == []
    ids = [el["id"] for el in soup.select("[id]")]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(
    "path,expected_scope",
    (
        (
            "/fixtures/compound_primary_key/a,b",
            'This row where pk1 = "a" and pk2 = "b"',
        ),
        ("/fixtures/no_primary_key/1", "This row where rowid = 1"),
    ),
)
async def test_row_export_dialog_scope(ds_client, path, expected_scope):
    response = await ds_client.get(path)
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    assert soup.select_one("#export-dialog .export-scope").get_text() == expected_scope


@pytest.mark.parametrize(
    "path,expected_href",
    [
        ("/fixtures/facetable", None),
        ("/fixtures/facetable?_sort=pk&_facet=state", None),
        (
            "/fixtures/facetable?state=CA&_city_id__gt=1&_sort=pk&_facet=state",
            "/fixtures/facetable?_sort=pk&_facet=state",
        ),
        (
            "/fixtures/facetable?state=CA&_next=5&_where=_city_id%3D1",
            "/fixtures/facetable?_where=_city_id%3D1",
        ),
    ],
)
async def test_clear_filters_button(ds_client, path, expected_href):
    response = await ds_client.get(path)
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    links = soup.select("form.filters a.filters-clear")
    if expected_href is None:
        assert links == []
    else:
        assert [(a.text, a["href"]) for a in links] == [
            ("Clear filters", expected_href)
        ]


async def test_extra_where_clauses(ds_client):
    response = await ds_client.get(
        "/fixtures/facetable?_where=_neighborhood='Dogpatch'&_where=_city_id=1"
    )
    soup = Soup(response.text, "html.parser")
    div = soup.select(".extra-wheres")[0]
    assert div.find("h3").text == "2 extra where clauses"
    hrefs = [a["href"] for a in div.find_all("a")]
    assert hrefs == [
        "/fixtures/facetable?_where=_city_id%3D1",
        "/fixtures/facetable?_where=_neighborhood%3D%27Dogpatch%27",
    ]
    # These should also be persisted as hidden fields
    inputs = soup.find("form").find_all("input")
    hiddens = [i for i in inputs if i["type"] == "hidden"]
    assert [(hidden["name"], hidden["value"]) for hidden in hiddens] == [
        ("_where", "_neighborhood='Dogpatch'"),
        ("_where", "_city_id=1"),
    ]


@pytest.mark.parametrize(
    "path,expected_hidden",
    [
        ("/fixtures/facetable?_size=10", [("_size", "10")]),
        (
            "/fixtures/facetable?_size=10&_ignore=1&_ignore=2",
            [
                ("_size", "10"),
                ("_ignore", "1"),
                ("_ignore", "2"),
            ],
        ),
    ],
)
async def test_other_hidden_form_fields(ds_client, path, expected_hidden):
    response = await ds_client.get(path)
    soup = Soup(response.text, "html.parser")
    inputs = soup.find("form").find_all("input")
    hiddens = [i for i in inputs if i["type"] == "hidden"]
    assert [(hidden["name"], hidden["value"]) for hidden in hiddens] == expected_hidden


@pytest.mark.parametrize(
    "path,expected_hidden",
    [
        ("/fixtures/searchable?_search=terry", []),
        ("/fixtures/searchable?_sort=text2", []),
        ("/fixtures/searchable?_sort_desc=text2", []),
        ("/fixtures/searchable?_sort=text2&_where=1", [("_where", "1")]),
    ],
)
async def test_search_and_sort_fields_not_duplicated(ds_client, path, expected_hidden):
    # https://github.com/simonw/datasette/issues/1214
    response = await ds_client.get(path)
    soup = Soup(response.text, "html.parser")
    inputs = soup.find("form").find_all("input")
    hiddens = [i for i in inputs if i["type"] == "hidden"]
    assert [(hidden["name"], hidden["value"]) for hidden in hiddens] == expected_hidden


async def test_binary_data_display_in_table(ds_client):
    response = await ds_client.get("/fixtures/binary_data")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    expected_tds = [
        [
            '<td class="col-Link type-pk"><a href="/fixtures/binary_data/1">1</a></td>',
            '<td class="col-rowid type-int">1</td>',
            '<td class="col-data type-bytes"><a class="blob-download" href="/fixtures/binary_data/1.blob?_blob_column=data">&lt;Binary:\xa07\xa0bytes&gt;</a></td>',
        ],
        [
            '<td class="col-Link type-pk"><a href="/fixtures/binary_data/2">2</a></td>',
            '<td class="col-rowid type-int">2</td>',
            '<td class="col-data type-bytes"><a class="blob-download" href="/fixtures/binary_data/2.blob?_blob_column=data">&lt;Binary:\xa07\xa0bytes&gt;</a></td>',
        ],
        [
            '<td class="col-Link type-pk"><a href="/fixtures/binary_data/3">3</a></td>',
            '<td class="col-rowid type-int">3</td>',
            '<td class="col-data type-none">\xa0</td>',
        ],
    ]
    assert [
        [str(td) for td in tr.select("td")] for tr in table.select("tbody tr")
    ] == expected_tds


async def test_custom_table_include():
    ds = await make_ds(
        template_dir=str(pathlib.Path(__file__).parent / "test_templates")
    )
    response = await ds.client.get("/fixtures/complex_foreign_keys")
    assert response.status_code == 200
    assert str(
        Soup(response.text, "html.parser").select_one("div.custom-table-row")
    ) == (
        '<div class="custom-table-row">'
        '1 - 2 - <a class="fk-item" href="/fixtures/simple_primary_key/1" title="hello">hello</a> <em>1</em>'
        "</div>"
    )


@pytest.mark.parametrize("json", (True, False))
@pytest.mark.parametrize(
    "params,error",
    (
        ("?_sort=bad", "Cannot sort table by bad"),
        ("?_sort_desc=bad", "Cannot sort table by bad"),
        (
            "?_sort=state&_sort_desc=state",
            "Cannot use _sort and _sort_desc at the same time",
        ),
    ),
)
async def test_sort_errors(ds_client, json, params, error):
    path = "/fixtures/facetable{}{}".format(
        ".json" if json else "",
        params,
    )
    response = await ds_client.get(path)
    assert response.status_code == 400
    if json:
        assert response.json() == {
            "ok": False,
            "error": error,
            "errors": [error],
            "status": 400,
        }
    else:
        assert error in response.text


@pytest.mark.parametrize(
    "table_name,expected_headers,expected_cells,reverse_querystring",
    (
        pytest.param(
            "facet_cities",
            ["id", "name\xa0▼"],
            [
                ("id", 3, "name", "Detroit"),
                ("id", 2, "name", "Los Angeles"),
                ("id", 4, "name", "Memnonia"),
                ("id", 1, "name", "San Francisco"),
            ],
            "?_sort_desc=name",
            id="sort",
        ),
        pytest.param(
            "attraction_characteristic",
            ["pk\xa0▲", "name"],
            [
                ("pk", 2, "name", "Paranormal"),
                ("pk", 1, "name", "Museum"),
            ],
            "?_sort=pk",
            id="sort_desc",
        ),
    ),
)
async def test_metadata_sort(
    ds_client, table_name, expected_headers, expected_cells, reverse_querystring
):
    response = await ds_client.get(f"/fixtures/{table_name}")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    assert table["class"] == ["rows-and-columns"]
    # Many-to-many columns are not real columns and have no sort link
    ths = [th for th in table.find_all("th") if not th.has_attr("data-m2m")]
    assert [th.find("a").string.strip() for th in ths] == expected_headers
    rows = [
        [str(td) for td in tr.select("td:not([data-m2m])")]
        for tr in table.select("tbody tr")
    ]
    expected = [
        [
            f'<td class="col-{pk_col} type-pk"><a href="/fixtures/{table_name}/{pk}">{pk}</a></td>',
            f'<td class="col-{name_col} type-str">{name}</td>',
        ]
        for pk_col, pk, name_col, name in expected_cells
    ]
    assert rows == expected
    # Make sure you can reverse that sort order
    response = await ds_client.get(f"/fixtures/{table_name}{reverse_querystring}")
    assert response.status_code == 200
    table = Soup(response.text, "html.parser").find("table")
    rows = [
        [str(td) for td in tr.select("td:not([data-m2m])")]
        for tr in table.select("tbody tr")
    ]
    assert list(reversed(expected)) == rows


@pytest.mark.parametrize(
    "max_returned_rows,path,expected_num_facets,expected_ellipses,expected_ellipses_url",
    (
        (
            5,
            # Default should show 2 facets
            "/fixtures/facetable?_facet=_neighborhood",
            2,
            True,
            "/fixtures/facetable?_facet=_neighborhood&_facet_size=max",
        ),
        # _facet_size above max_returned_rows should show max_returned_rows (5)
        (
            5,
            "/fixtures/facetable?_facet=_neighborhood&_facet_size=50",
            5,
            True,
            "/fixtures/facetable?_facet=_neighborhood&_facet_size=max",
        ),
        # If max_returned_rows is high enough, should return all
        (
            20,
            "/fixtures/facetable?_facet=_neighborhood&_facet_size=max",
            14,
            False,
            None,
        ),
        # If num facets > max_returned_rows, show ... without a link
        # _facet_size above max_returned_rows should show max_returned_rows (5)
        (
            5,
            "/fixtures/facetable?_facet=_neighborhood&_facet_size=max",
            5,
            True,
            None,
        ),
    ),
)
async def test_facet_more_links(
    max_returned_rows,
    path,
    expected_num_facets,
    expected_ellipses,
    expected_ellipses_url,
):
    ds = await make_ds(
        settings={"max_returned_rows": max_returned_rows, "default_facet_size": 2}
    )
    response = await ds.client.get(path)
    soup = Soup(response.content, "html.parser")
    lis = soup.select("#facet-neighborhood-b352a7 ul li:not(.facet-truncated)")
    facet_truncated = soup.select_one(".facet-truncated")
    assert len(lis) == expected_num_facets
    if not expected_ellipses:
        assert facet_truncated is None
    else:
        if expected_ellipses_url:
            assert facet_truncated.find("a")["href"] == expected_ellipses_url
        else:
            assert facet_truncated.find("a") is None


async def test_unavailable_table_does_not_break_sort_relationships():
    # https://github.com/simonw/datasette/issues/1305
    ds = await make_ds(
        config={
            "databases": {
                "fixtures": {"tables": {"foreign_key_references": {"allow": False}}}
            }
        }
    )
    response = await ds.client.get("/?_sort=relationships")
    assert response.status_code == 200


async def test_column_metadata(ds_client):
    response = await ds_client.get("/fixtures/roadside_attractions")
    soup = Soup(response.text, "html.parser")
    dl = soup.find("dl")
    assert [(dt.text, dt.next_sibling.text) for dt in dl.find_all("dt")] == [
        ("address", "The street address for the attraction"),
        ("name", "The name of the attraction"),
    ]
    assert (
        soup.select("th[data-column=name]")[0]["data-column-description"]
        == "The name of the attraction"
    )
    assert (
        soup.select("th[data-column=address]")[0]["data-column-description"]
        == "The street address for the attraction"
    )


async def test_facet_total():
    # https://github.com/simonw/datasette/issues/1423
    # https://github.com/simonw/datasette/issues/1556
    ds = await make_ds(settings={"max_returned_rows": 100})
    path = "/fixtures/sortable?_facet=content&_facet=pk1"
    response = await ds.client.get(path)
    assert response.status_code == 200
    fragments = (
        '<span class="facet-info-total">&gt;30</span>',
        '<span class="facet-info-total">8</span>',
    )
    for fragment in fragments:
        assert fragment in response.text


async def test_sort_rowid_with_next(ds_client):
    # https://github.com/simonw/datasette/issues/1470
    response = await ds_client.get("/fixtures/binary_data?_size=1&_next=1&_sort=rowid")
    assert response.status_code == 200


def assert_querystring_equal(expected, actual):
    assert sorted(expected.split("&")) == sorted(actual.split("&"))


@pytest.mark.parametrize(
    "path,expected",
    (
        (
            "/fixtures/facetable",
            "fixtures: facetable: 15 rows",
        ),
        (
            "/fixtures/facetable?on_earth__exact=1",
            "fixtures: facetable: 14 rows where on_earth = 1",
        ),
    ),
)
async def test_table_page_title(ds_client, path, expected):
    response = await ds_client.get(path)
    title = Soup(response.text, "html.parser").find("title").text
    assert title == expected


async def test_table_post_method_not_allowed(ds_client):
    response = await ds_client.post("/fixtures/facetable")
    assert response.status_code == 405
    assert "Method not allowed" in response.text


@pytest.mark.parametrize("allow_facet", (True, False))
async def test_allow_facet_off(allow_facet):
    ds = await make_ds(settings={"default_allow_facet": allow_facet})
    response = await ds.client.get("/fixtures/facetable")
    expected = "DATASETTE_ALLOW_FACET = {};".format("true" if allow_facet else "false")
    assert expected in response.text
    if allow_facet:
        assert "Suggested facets" in response.text
    else:
        assert "Suggested facets" not in response.text


async def _suggested_facet_links(ds, path):
    response = await ds.client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    return {
        " ".join(a.get_text().split()): a["href"]
        for a in Soup(response.text, "html.parser").select("a.suggested-facet")
    }


@pytest.mark.parametrize(
    "path,expected_url",
    (
        ("/fixtures/facetable", "/fixtures/facetable/-/suggested-facets"),
        (
            "/fixtures/facetable?state=CA&_facet=state",
            "/fixtures/facetable/-/suggested-facets?state=CA&_facet=state",
        ),
        ("/fixtures/facetable?_nosuggest=1", None),
        ("/fixtures/facetable?_nofacet=1", None),
        ("/fixtures/facetable?_size=5&_next=5", None),
    ),
)
async def test_table_page_defers_suggested_facets(
    ds_client, monkeypatch, path, expected_url
):
    async def suggest(self):
        raise AssertionError("Table page should not calculate suggested facets")

    monkeypatch.setattr("datasette.facets.ColumnFacet.suggest", suggest)
    response = await ds_client.get(path)
    assert response.status_code == 200
    placeholder = Soup(response.text, "html.parser").select_one(".suggested-facets")
    if expected_url is None:
        assert placeholder is None
    else:
        assert placeholder["data-suggested-facets-url"] == expected_url
        assert "Loading" in placeholder.get_text()


async def test_suggested_facets_fragment(ds_client):
    links = await _suggested_facet_links(
        ds_client.ds,
        "/fixtures/facetable/-/suggested-facets?planet_int=1&_facet=state",
    )
    # Links are to the table page, and leave out facets already applied
    assert "state" not in links
    assert links["_city_id"] == (
        "http://localhost/fixtures/facetable?planet_int=1&_facet=state&_facet=_city_id"
    )
    assert links["created date"] == (
        "http://localhost/fixtures/facetable?planet_int=1&_facet=state"
        "&_facet_date=created"
    )


async def test_suggested_facets_fragment_matches_json(ds_client):
    for table in ("facetable", "simple_view", "no_primary_key", "sortable"):
        links = await _suggested_facet_links(
            ds_client.ds, f"/fixtures/{table}/-/suggested-facets"
        )
        data = (
            await ds_client.get(f"/fixtures/{table}.json?_extra=suggested_facets")
        ).json()
        assert list(links.values()) == [
            facet["toggle_url"].replace(".json?_extra=suggested_facets&", "?")
            for facet in data["suggested_facets"]
        ]


async def test_suggested_facets_fragment_base_url():
    ds = await make_ds(settings={"base_url": "/prefix/"})
    page = await ds.client.get(ds.urls.path("/fixtures/facetable"))
    url = Soup(page.text, "html.parser").select_one(".suggested-facets")[
        "data-suggested-facets-url"
    ]
    assert url == "/prefix/fixtures/facetable/-/suggested-facets"
    # ds.client adds the prefix to this path itself
    links = await _suggested_facet_links(ds, "/fixtures/facetable/-/suggested-facets")
    assert links["state"] == "http://localhost/prefix/fixtures/facetable?_facet=state"


@pytest.mark.parametrize("setting", ("suggest_facets", "default_allow_facet"))
async def test_suggested_facets_fragment_disabled(setting):
    ds = await make_ds(settings={setting: False})
    response = await ds.client.get("/fixtures/facetable/-/suggested-facets")
    assert response.status_code == 200
    assert response.text == ""


@pytest.mark.parametrize(
    "path,status",
    (
        ("/fixtures/missing/-/suggested-facets", 404),
        ("/fixtures/facetable/-/suggested-facets?_facet=missing", 400),
        ("/fixtures/facetable/-/suggested-facets?_where=missing=1", 400),
    ),
)
async def test_suggested_facets_fragment_errors(ds_client, path, status):
    assert (await ds_client.get(path)).status_code == status


async def test_suggested_facets_fragment_permissions():
    ds = await make_ds(
        config={
            "databases": {
                "fixtures": {"tables": {"facetable": {"allow": {"id": "root"}}}}
            }
        }
    )
    path = "/fixtures/facetable/-/suggested-facets"
    assert (await ds.client.get(path)).status_code == 403
    response = await ds.client.get(path, actor={"id": "root"})
    assert response.status_code == 200
    assert "suggested-facet-name" in response.text
    assert response.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize(
    "size,title,length_bytes",
    (
        (2000, ' title="2.0 kB"', "2,000"),
        (20000, ' title="20.0 kB"', "20,000"),
        (20, "", "20"),
    ),
)
async def test_format_of_binary_links(size, title, length_bytes):
    ds = Datasette()
    db_name = f"binary-links-{size}"
    db = ds.add_memory_database(db_name)
    sql = f"select zeroblob({size}) as blob"
    await db.execute_write(f"create table blobs as {sql}")
    response = await ds.client.get(f"/{db_name}/blobs")
    assert response.status_code == 200
    expected = f"{title}>&lt;Binary:&nbsp;{length_bytes}&nbsp;bytes&gt;</a>"
    assert expected in response.text
    # And test with arbitrary SQL query too
    sql_response = await ds.client.get(f"{db_name}/-/query", params={"sql": sql})
    assert sql_response.status_code == 200
    assert expected in sql_response.text


async def test_binary_links_for_views_without_rowid(ds_client):
    # https://github.com/simonw/datasette/issues/2601
    response = await ds_client.get("/fixtures/binary_data_view")
    assert response.status_code == 200
    links = Soup(response.text, "html.parser").select("a.blob-download")
    assert [link.text for link in links] == ["<Binary:\xa07\xa0bytes>"] * 2
    # Views have no rowid, so each link finds its blob by content hash
    for link, expected in zip(
        links, (b"\x15\x1c\x02\xc7\xad\x05\xfe", b"\x15\x1c\x03\xc7\xad\x05\xfe")
    ):
        href = link["href"]
        assert href.startswith(
            "/fixtures/binary_data_view.blob?_blob_column=data&_blob_hash="
        )
        blob_response = await ds_client.get(href)
        assert blob_response.status_code == 200
        assert blob_response.content == expected


@pytest.mark.parametrize(
    "config",
    (
        # Blocked at table level
        {
            "databases": {
                "foreign_key_labels": {
                    "tables": {
                        # Table a is only visible to root
                        "a": {"allow": {"id": "root"}},
                    }
                }
            }
        },
        # Blocked at database level
        {
            "databases": {
                "foreign_key_labels": {
                    # Only root can view this database
                    "allow": {"id": "root"},
                    "tables": {
                        # But table b is visible to everyone
                        "b": {"allow": True},
                    },
                }
            }
        },
        # Blocked at the instance level
        {
            "allow": {"id": "root"},
            "databases": {
                "foreign_key_labels": {
                    "tables": {
                        # Table b is visible to everyone
                        "b": {"allow": True},
                    }
                }
            },
        },
    ),
)
async def test_foreign_key_labels_obey_permissions(config):
    ds = Datasette(config=config)
    db = ds.add_memory_database("foreign_key_labels")
    await db.execute_write(
        "create table if not exists a(id integer primary key, name text)"
    )
    await db.execute_write("insert or replace into a (id, name) values (1, 'hello')")
    await db.execute_write(
        "create table if not exists b(id integer primary key, name text, a_id integer references a(id))"
    )
    await db.execute_write(
        "insert or replace into b (id, name, a_id) values (1, 'world', 1)"
    )
    # Anonymous user can see table b but not table a
    await ds.client.get("/foreign_key_labels.json")
    anon_a = await ds.client.get("/foreign_key_labels/a.json?_labels=on")
    assert anon_a.status_code == 403
    anon_b = await ds.client.get("/foreign_key_labels/b.json?_labels=on")
    assert anon_b.status_code == 200
    # root user can see both
    cookies = {"ds_actor": ds.sign({"a": {"id": "root"}}, "actor")}
    root_a = await ds.client.get(
        "/foreign_key_labels/a.json?_labels=on", cookies=cookies
    )
    assert root_a.status_code == 200
    root_b = await ds.client.get(
        "/foreign_key_labels/b.json?_labels=on", cookies=cookies
    )
    assert root_b.status_code == 200
    # Labels should have been expanded for root
    assert root_b.json() == {
        "ok": True,
        "next": None,
        "next_url": None,
        "rows": [{"id": 1, "name": "world", "a_id": {"value": 1, "label": "hello"}}],
        "truncated": False,
    }
    # But not for anon
    assert anon_b.json() == {
        "ok": True,
        "next": None,
        "next_url": None,
        "rows": [{"id": 1, "name": "world", "a_id": 1}],
        "truncated": False,
    }


async def test_foreign_keys_special_character_in_database_name(ds_on_disk_with_dot):
    # https://github.com/simonw/datasette/pull/2476
    client = ds_on_disk_with_dot.client
    response = await client.get("/fixtures~2Edot/complex_foreign_keys")
    assert (
        '<a class="fk-item" href="/fixtures~2Edot/simple_primary_key/2" title="world">world</a>'
        in response.text
    )


async def test_search_box_shows_current_search(ds_client):
    response = await ds_client.get("/fixtures/searchable?_search=dog")
    assert response.status_code == 200
    search_input = Soup(response.text, "html.parser").select_one("input#_search")
    assert search_input["value"] == "dog"
    response = await ds_client.get("/fixtures/searchable")
    search_input = Soup(response.text, "html.parser").select_one("input#_search")
    assert search_input["value"] == ""


@pytest.mark.asyncio
async def test_rows_with_null_primary_key_have_no_link_or_actions():
    # https://github.com/simonw/datasette/issues/2145
    # https://github.com/simonw/datasette/issues/2805
    ds = Datasette(
        config={
            "databases": {
                "data": {
                    "permissions": {
                        "update-row": {"id": "root"},
                        "delete-row": {"id": "root"},
                    }
                }
            }
        }
    )
    try:
        db = ds.add_database(Database(ds, memory_name="test_null_pk_rows"), name="data")
        await db.execute_write_script("""
            create table items (id text primary key, name text, data blob);
            insert into items (id, name, data) values (null, 'First null', x'0102');
            insert into items (id, name, data) values (null, 'Second null', null);
            insert into items (id, name, data) values ('None', 'String None', null);
            create table compound (a text, b text, name text, primary key (a, b));
            insert into compound (a, b, name) values ('x', null, 'Partial null');
            insert into compound (a, b, name) values ('x', 'y', 'Not null');
            """)
        response = await ds.client.get("/data/items", actor={"id": "root"})
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")
        rows = soup.select("table.rows-and-columns tbody tr")
        assert len(rows) == 3
        for row in rows[:2]:
            # No row link, no edit or delete buttons, no row identifier
            assert not any(key.startswith("data-row") for key in row.attrs)
            assert row.select("button") == []
            pk_cell = row.select_one("td.col-id")
            assert pk_cell.find("a") is None
            assert pk_cell.text.strip() == ""
        # The blob is linked by its content hash, not by a row path
        blob_href = rows[0].select_one("a.blob-download")["href"]
        assert blob_href.startswith("/data/items.blob?")
        assert "_blob_hash=" in blob_href
        blob_response = await ds.client.get(blob_href, actor={"id": "root"})
        assert blob_response.status_code == 200
        assert blob_response.content == b"\x01\x02"

        # A row with the string 'None' as its primary key is a normal row
        assert rows[2]["data-row"] == "None"
        assert rows[2].select_one("td.col-id a")["href"] == "/data/items/None"
        assert rows[2].select_one('button[data-row-action="edit"]') is not None
        assert rows[2].select_one('button[data-row-action="delete"]') is not None
        # ... and its row page is that row, not one of the null ones
        row_response = await ds.client.get(
            "/data/items/None.json", actor={"id": "root"}
        )
        assert row_response.json()["row"]["name"] == "String None"

        # One null value in a compound primary key is enough
        response = await ds.client.get("/data/compound", actor={"id": "root"})
        assert response.status_code == 200
        soup = Soup(response.text, "html.parser")
        by_name = {
            row.select_one("td.col-name").text: row
            for row in soup.select("table.rows-and-columns tbody tr")
        }
        partial = by_name["Partial null"]
        assert "data-row" not in partial.attrs
        assert partial.select("a") == []
        assert partial.select("button") == []
        assert by_name["Not null"]["data-row"] == "x,y"
        assert by_name["Not null"].select_one("td.col-Link a")["href"] == (
            "/data/compound/x,y"
        )

        # The blob column still exports as a working URL
        csv_response = await ds.client.get("/data/items.csv", actor={"id": "root"})
        assert csv_response.status_code == 200
        assert "/data/items.blob?_blob_column=data&_blob_hash=" in csv_response.text
        assert "/data/items/None.blob" not in csv_response.text
    finally:
        ds.close()


@pytest.mark.asyncio
async def test_rows_with_null_primary_key_have_no_row_page():
    ds = Datasette(
        config={
            "databases": {
                "data": {
                    "permissions": {
                        "update-row": {"id": "root"},
                        "delete-row": {"id": "root"},
                    }
                }
            }
        }
    )
    try:
        db = ds.add_database(
            Database(ds, memory_name="test_null_pk_row_page"), name="data"
        )
        await db.execute_write_script("""
            create table items (id text primary key, name text);
            insert into items (id, name) values (null, 'Null');
            create table compound (a text, b text, name text, primary key (a, b));
            insert into compound (a, b, name) values ('x', null, 'Partial null');
            """)
        for path in (
            "/data/items/None",
            "/data/items/null",
            "/data/items/None.json",
            "/data/compound/x,None",
            "/data/compound/x,",
        ):
            response = await ds.client.get(path, actor={"id": "root"})
            assert response.status_code == 404, path
        for path in ("/data/items/None/-/update", "/data/items/None/-/delete"):
            response = await ds.client.post(
                path, json={"update": {"name": "Changed"}}, actor={"id": "root"}
            )
            assert response.status_code == 404, path
        assert (await db.execute("select name from items")).first()[0] == "Null"
    finally:
        ds.close()


async def test_m2m_table_search_path_uses_base_url():
    from datasette.views.table_create_alter import m2m_table_search_path

    ds = Datasette([], settings={"base_url": "/prefix/"})
    db = ds.add_memory_database("test_m2m_table_search_path", name="my data")
    await db.execute_write("create table if not exists t (id integer primary key)")
    await ds.invoke_startup()
    await ds._refresh_schemas()
    path = m2m_table_search_path(ds, "my data")
    assert path == "/prefix/-/jump.json?type=table&database=my+data"
    response = await ds.client.get(path.removeprefix("/prefix"))
    assert [match["name"] for match in response.json()["matches"]] == ["my data: t"]


@pytest.fixture
async def suggest_cache_ds(monkeypatch):
    """(ds, calls): calls has an item each time suggestions are calculated"""
    ds = Datasette(memory=True)
    db = ds.add_memory_database("suggest_cache", name="data")
    await db.execute_write_script("""
        create table items (id integer primary key, category text, size text);
        with recursive n(id) as (select 1 union all select id + 1 from n where id < 200)
        insert into items select id, 'c' || (id % 3), 's' || (id % 2) from n;
        """)
    calls = []
    original = ColumnFacet.suggest

    async def suggest(self):
        calls.append(self.request.query_string)
        return await original(self)

    monkeypatch.setattr(ColumnFacet, "suggest", suggest)
    # So that a busy machine does not make any of these count as slow
    monkeypatch.setattr("datasette.facets.SUGGEST_CACHE_SLOW_MS", 60_000)
    # Other tests may have registered facet classes from tests/plugins
    monkeypatch.setattr("datasette.facets.only_built_in_facets", lambda: True)
    yield ds, calls
    ds.close()


SUGGEST_PATH = "/data/items/-/suggested-facets"


async def test_suggested_facets_cached(suggest_cache_ds):
    ds, calls = suggest_cache_ds
    first = await _suggested_facet_links(ds, SUGGEST_PATH)
    assert first["category"] == "http://localhost/data/items?_facet=category"
    assert await _suggested_facet_links(ds, SUGGEST_PATH) == first
    assert len(calls) == 1
    # A different display of the same rows shares the cache, with its own links
    links = await _suggested_facet_links(
        ds, SUGGEST_PATH + "?_sort_desc=size&_col=size&_size=10"
    )
    assert len(calls) == 1
    assert links["category"] == (
        "http://localhost/data/items"
        "?_sort_desc=size&_col=size&_size=10&_facet=category"
    )
    # JSON API suggestions are not cached
    await ds.client.get("/data/items.json?_extra=suggested_facets")
    assert len(calls) == 2


@pytest.mark.parametrize(
    "qs", ("?id__gt=5", "?_facet_size=2", "?_facet_other=1", "?_plugin=1")
)
async def test_suggested_facets_cache_varies_by_arguments(suggest_cache_ds, qs):
    ds, calls = suggest_cache_ds
    await _suggested_facet_links(ds, SUGGEST_PATH)
    await _suggested_facet_links(ds, SUGGEST_PATH + qs)
    await _suggested_facet_links(ds, SUGGEST_PATH + qs)
    assert len(calls) == 2


@pytest.mark.parametrize("cached_by", ("", "?_facet=size"))
@pytest.mark.parametrize("selected", ("category", '{"column": "category"}'))
async def test_suggested_facets_cache_shared_by_selected_facets(
    suggest_cache_ds, cached_by, selected
):
    ds, calls = suggest_cache_ds
    await _suggested_facet_links(ds, SUGGEST_PATH + cached_by)
    qs = "?" + urllib.parse.urlencode({"_facet": selected, "_sort": "size"})
    for path in (SUGGEST_PATH, "/data/items"):
        links = await _suggested_facet_links(ds, path + qs)
        # Leaves out the selected facet, and keeps it in the other links
        assert links == {"size": f"http://localhost/data/items{qs}&_facet=size"}
    # Removing the facet brings back its suggestion
    assert set(await _suggested_facet_links(ds, SUGGEST_PATH)) == {"category", "size"}
    assert len(calls) == 1


async def test_suggested_facets_cache_not_shared_with_plugin_facets(
    suggest_cache_ds, monkeypatch
):
    ds, calls = suggest_cache_ds
    monkeypatch.setattr("datasette.facets.only_built_in_facets", lambda: False)
    for _ in range(2):
        await _suggested_facet_links(ds, SUGGEST_PATH)
        links = await _suggested_facet_links(ds, SUGGEST_PATH + "?_facet=category")
        assert list(links) == ["size"]
    assert calls == ["", "_facet=category"]


@pytest.mark.parametrize(
    "type,name,args,expected",
    (
        (None, "created", "_facet=created", True),
        (None, "created", "_facet_date=created", False),
        ("date", "created", "_facet_date=created", True),
        ("date", "created", "_facet=created", False),
        ("array", "tags", "_facet_array=tags", True),
        ("array", "tags", "_facet_array=other", False),
        ("m2m", "j", "_facet_m2m=j", True),
        ("m2m", "j", "_facet_m2m=j.tag_id", True),
        ("m2m", "j.tag_id", "_facet_m2m=j", True),
        ("m2m", "j.tag_id", "_facet_m2m=j.tag_id", True),
        ("m2m", "j.tag_id", "_facet_m2m=j.other_id", False),
        ("m2m", "j", "_facet_m2m=k", False),
        ("m2m", "j", '_facet_m2m={"table":"j"}', True),
        ("m2m", "j", "_facet_m2m=a.b.c", False),
    ),
)
def test_is_facet_selected(type, name, args, expected):
    suggestion = {"name": name}
    if type:
        suggestion["type"] = type
    configs = load_facet_configs(SimpleNamespace(query_string=args), None)
    assert is_facet_selected(suggestion, configs) is expected


async def test_suggested_facets_cache_varies_by_actor(suggest_cache_ds):
    ds, calls = suggest_cache_ds
    for actor in (None, {"id": "one"}, {"id": "two"}, {"id": "one"}, None):
        response = await ds.client.get(SUGGEST_PATH, actor=actor)
        assert response.status_code == 200
    assert len(calls) == 3


@pytest.mark.parametrize("rows,cached", ((99, False), (100, True)))
async def test_suggested_facets_cache_min_rows(suggest_cache_ds, rows, cached):
    ds, calls = suggest_cache_ds
    for _ in range(2):
        links = await _suggested_facet_links(ds, f"{SUGGEST_PATH}?id__lte={rows}")
        assert "category" in links
    assert len(calls) == (1 if cached else 2)


async def test_suggested_facets_cache_few_rows_but_slow(suggest_cache_ds, monkeypatch):
    ds, calls = suggest_cache_ds
    monkeypatch.setattr("datasette.facets.SUGGEST_CACHE_SLOW_MS", 0)
    for _ in range(2):
        links = await _suggested_facet_links(ds, f"{SUGGEST_PATH}?id__lte=20")
        assert "category" in links
    assert len(calls) == 1


async def test_suggested_facets_cache_empty_result(suggest_cache_ds):
    # Finding no suggestions can be slow too
    ds, calls = suggest_cache_ds
    path = SUGGEST_PATH + "?_facet=category&_facet=size"
    for _ in range(2):
        assert await _suggested_facet_links(ds, path) == {}
    assert len(calls) == 1


async def test_suggested_facets_cache_expires(suggest_cache_ds, monkeypatch):
    ds, calls = suggest_cache_ds
    monkeypatch.setattr("datasette.facets.SUGGEST_CACHE_TTL_SECONDS", 0)
    for _ in range(2):
        await _suggested_facet_links(ds, SUGGEST_PATH)
    assert len(calls) == 2


async def test_suggested_facets_cache_is_capped(suggest_cache_ds, monkeypatch):
    ds, calls = suggest_cache_ds
    monkeypatch.setattr("datasette.facets.SUGGEST_CACHE_MAX_ENTRIES", 2)
    paths = [f"{SUGGEST_PATH}?id__gt={n}" for n in range(3)]
    for path in (paths[0], paths[1], paths[0], paths[2]):
        await _suggested_facet_links(ds, path)
    assert len(ds._facet_suggestion_cache) == 2
    assert len(calls) == 3
    # paths[1] was the least recently used
    await _suggested_facet_links(ds, paths[0])
    assert len(calls) == 3
    await _suggested_facet_links(ds, paths[1])
    assert len(calls) == 4


async def test_suggested_facets_cache_checks_permission(suggest_cache_ds):
    ds, _ = suggest_cache_ds
    assert (await ds.client.get(SUGGEST_PATH)).status_code == 200
    ds.config = {"databases": {"data": {"allow": False}}}
    assert (await ds.client.get(SUGGEST_PATH)).status_code == 403


async def test_suggested_facets_not_cached_for_unusual_links(
    suggest_cache_ds, monkeypatch
):
    ds, calls = suggest_cache_ds
    recorded = ColumnFacet.suggest

    async def suggest(self):
        return [
            dict(facet, toggle_url="https://example.com/?a=1")
            for facet in await recorded(self)
        ]

    monkeypatch.setattr(ColumnFacet, "suggest", suggest)
    for _ in range(2):
        links = await _suggested_facet_links(ds, SUGGEST_PATH)
        assert links["category"] == "https://example.com/?a=1"
    assert len(calls) == 2


@pytest.mark.parametrize(
    "qs", ("", "?id__gt=5&category__not=c1", "?_sort_desc=size&_col=size")
)
async def test_table_page_includes_cached_suggested_facets(suggest_cache_ds, qs):
    ds, calls = suggest_cache_ds
    # The table page never calculates them, and does not find any at first
    soup = Soup((await ds.client.get("/data/items" + qs)).text, "html.parser")
    assert soup.select("a.suggested-facet") == []
    assert soup.select_one("[data-suggested-facets-url]")
    assert calls == []
    links = await _suggested_facet_links(ds, SUGGEST_PATH + qs)
    assert await _suggested_facet_links(ds, "/data/items" + qs) == links
    soup = Soup((await ds.client.get("/data/items" + qs)).text, "html.parser")
    assert soup.select_one("[data-suggested-facets-url]") is None
    assert len(calls) == 1


async def test_table_page_cached_suggested_facets_none_found(suggest_cache_ds):
    ds, _ = suggest_cache_ds
    qs = "?_facet=category&_facet=size"
    await _suggested_facet_links(ds, SUGGEST_PATH + qs)
    soup = Soup((await ds.client.get("/data/items" + qs)).text, "html.parser")
    suggested = soup.select_one(".suggested-facets")
    assert "None found" in suggested.get_text()
    assert not suggested.has_attr("data-suggested-facets-url")


async def test_table_page_cached_suggested_facets_varies_by_actor(suggest_cache_ds):
    ds, _ = suggest_cache_ds
    await ds.client.get(SUGGEST_PATH, actor={"id": "one"})
    for actor, expected in (
        ({"id": "one"}, True),
        ({"id": "two"}, False),
        (None, False),
    ):
        response = await ds.client.get("/data/items", actor=actor)
        assert ("suggested-facet-name" in response.text) is expected
