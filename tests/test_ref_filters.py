import pytest

from datasette.app import Datasette


@pytest.fixture
async def ds():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("ref_filters")
    await db.execute_write_script("""
        create table agencies (id integer primary key, name text);
        create table requests (
            id integer primary key,
            agency_id integer references agencies(id),
            category text
        );
        create index requests_agency_id on requests(agency_id);
        create table notes (
            id integer primary key,
            agency_id integer references agencies(id)
        );
        insert into agencies values (1, 'Public Works'), (2, 'Parks'), (3, 'Unused');
        insert into requests values (1, 1, 'Pothole'), (2, 1, 'Graffiti'), (3, 2, 'Tree'),
            (4, null, 'Unassigned');
        """)
    await ds.invoke_startup()
    return ds


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value,expected,description",
    (
        ("1", ["Public Works", "Parks"], "where requests exist"),
        ("0", ["Unused"], "where no requests exist"),
    ),
)
async def test_ref_filter(ds, value, expected, description):
    response = await ds.client.get(
        f"/ref_filters/agencies.json?_ref.requests.agency_id={value}"
        "&_extra=human_description_en"
    )
    assert response.status_code == 200
    data = response.json()
    assert [row["name"] for row in data["rows"]] == expected
    assert data["human_description_en"] == description


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    (
        # Not 1 or 0
        "_ref.requests.agency_id=2",
        # Not a foreign key to this table
        "_ref.requests.category=1",
        # No index on the foreign key, so it is not shown as a column either
        "_ref.notes.agency_id=1",
        "_ref.requests=1",
    ),
)
async def test_ref_filter_errors(ds, query):
    response = await ds.client.get(f"/ref_filters/agencies.json?{query}")
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_ref_filter_form(ds):
    response = await ds.client.get("/ref_filters/agencies")
    assert response.status_code == 200
    assert '<optgroup label="Tables that link here">' in response.text
    assert (
        '<option value="_ref.requests.agency_id" data-ref-table="requests">'
        "requests (where agency_id = this)" in response.text
    )
    # The form redirects to the filter
    response = await ds.client.get(
        "/ref_filters/agencies?_filter_column=_ref.requests.agency_id"
        "&_filter_op=exact__0&_filter_value="
    )
    assert response.status_code == 302
    assert response.headers["location"].endswith("?_ref.requests.agency_id=0")
    # Which is shown as a row of the form, not a hidden field
    response = await ds.client.get("/ref_filters/agencies?_ref.requests.agency_id=0")
    assert response.status_code == 200
    assert 'class="filter-row filter-controls-row filter-row-ref"' in response.text
    assert '<option value="exact__0" selected>has none</option>' in response.text
    filters_form = response.text.split('<form class="core filters"')[1].split(
        "</form>"
    )[0]
    assert 'name="_ref.requests.agency_id"' not in filters_form
