"""
Tests for ?_m2m. filters and the ?_facet_m2m= facet, which filter and facet
a table by a many-to-many relationship through a junction table.
"""

import pytest
import pytest_asyncio

from datasette.app import Datasette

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
        (f"&{M2M}=1", [3, 4], 'where has attraction_characteristic "Museum"'),
        (
            f"&{M2M}__exact=1",
            [3, 4],
            'where has attraction_characteristic "Museum"',
        ),
        (
            f"&{M2M}__not=1",
            [1, 2],
            'where has no attraction_characteristic "Museum"',
        ),
        (
            f"&{M2M}__in=1,2",
            [1, 2, 3, 4],
            'where has attraction_characteristic in ["Museum", "Paranormal"]',
        ),
        (
            f"&{M2M}__in=[1]",
            [3, 4],
            'where has attraction_characteristic in ["Museum"]',
        ),
        (
            f"&{M2M}__notin=1,2",
            [],
            'where has no attraction_characteristic in ["Museum", "Paranormal"]',
        ),
        # Repeating the key means "has both"
        (
            f"&{M2M}=1&{M2M}=2",
            [4],
            (
                'where has attraction_characteristic "Museum" and has '
                'attraction_characteristic "Paranormal"'
            ),
        ),
        # Naming the foreign key column explicitly
        (
            f"&{M2M}.characteristic_id=2",
            [1, 2, 4],
            'where has attraction_characteristic "Paranormal"',
        ),
        # A value with no matching rows
        (f"&{M2M}=999", [], 'where has attraction_characteristic "999"'),
    ),
)
async def test_m2m_filters(ds_client, qs, expected_pks, expected_description):
    pks, description = await _pks_and_description(ds_client, qs)
    assert pks == expected_pks
    assert description == expected_description


async def test_m2m_filter_combined_with_column_filter(ds_client):
    # ?_through= used to share the :p0 parameter name with column filters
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
        (
            (
                '_through={"table":"roadside_attraction_characteristics",'
                '"column":"characteristic_id","value":"1"}'
            ),
            "?_through= has been removed, use ?_m2m.<table>=<value> instead",
        ),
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
    assert "has no attraction_characteristic &#34;Paranormal&#34;" in response.text
    # Preserved by the filter form, which only renders column filters itself
    assert f'<input type="hidden" name="{M2M}__not" value="2">' in response.text
    assert 'name="_filter_column_1"' in response.text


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
