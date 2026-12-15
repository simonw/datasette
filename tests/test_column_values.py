import pytest

from datasette.app import Datasette


@pytest.fixture
async def ds():
    ds = Datasette(memory=True, settings={"default_facet_size": 3})
    db = ds.add_memory_database("column_values")
    await db.execute_write(
        "create table requests (id integer primary key, category text, ref text)"
    )
    await db.execute_write_many(
        "insert into requests (category, ref) values (?, ?)",
        [
            ("Graffiti", "r1"),
            ("Graffiti", "r2"),
            ("Pothole", "r3"),
            ("Photography", "r4"),
            (None, "r5"),
            ("", "r6"),
        ],
    )
    await ds.invoke_startup()
    return ds


@pytest.mark.asyncio
async def test_column_values_lists_values_of_a_low_cardinality_column(ds):
    response = await ds.client.get(
        "/column_values/requests/-/column-values?column=category"
    )
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "column": "category",
        "values": [
            {"value": "Graffiti", "count": 2},
            {"value": "Photography", "count": 1},
            {"value": "Pothole", "count": 1},
        ],
        "truncated": False,
        "timed_out": False,
    }


@pytest.mark.asyncio
async def test_column_values_lists_nothing_for_a_high_cardinality_column(ds):
    response = await ds.client.get("/column_values/requests/-/column-values?column=ref")
    assert response.json()["values"] == []
    assert response.json()["truncated"] is True


@pytest.mark.asyncio
async def test_column_values_search_puts_prefix_matches_first(ds):
    response = await ds.client.get(
        "/column_values/requests/-/column-values?column=category&q=g"
    )
    assert response.json()["values"] == [
        {"value": "Graffiti", "count": 2},
        {"value": "Photography", "count": 1},
    ]
    # Searching works for a high cardinality column too
    response = await ds.client.get(
        "/column_values/requests/-/column-values?column=ref&q=r1"
    )
    assert response.json()["values"] == [{"value": "r1", "count": 1}]


@pytest.mark.asyncio
async def test_column_values_counts_for_given_values(ds):
    response = await ds.client.get(
        "/column_values/requests/-/column-values"
        "?column=category&value=Pothole&value=Nope&value=Graffiti"
    )
    assert response.json() == {
        "ok": True,
        "column": "category",
        "values": [
            {"value": "Pothole", "count": 1},
            {"value": "Nope", "count": 0},
            {"value": "Graffiti", "count": 2},
        ],
        "truncated": False,
        "timed_out": False,
    }
    # Values are strings in the query string, whatever the column's type
    response = await ds.client.get(
        "/column_values/requests/-/column-values?column=id&value=2&value=99"
    )
    assert response.json()["values"] == [
        {"value": "2", "count": 1},
        {"value": "99", "count": 0},
    ]


@pytest.mark.asyncio
async def test_column_values_of_the_rows_other_filters_leave(ds):
    # The rest of the query string filters the table
    response = await ds.client.get(
        "/column_values/requests/-/column-values?column=category&ref__in=r1,r3,r6"
    )
    assert response.json()["values"] == [
        {"value": "Graffiti", "count": 1},
        {"value": "Pothole", "count": 1},
    ]
    response = await ds.client.get(
        "/column_values/requests/-/column-values?column=category&q=g&ref=r2"
    )
    assert response.json()["values"] == [{"value": "Graffiti", "count": 1}]
    response = await ds.client.get(
        "/column_values/requests/-/column-values"
        "?column=category&value=Graffiti&value=Pothole&ref__not=r1"
    )
    assert response.json()["values"] == [
        {"value": "Graffiti", "count": 1},
        {"value": "Pothole", "count": 1},
    ]
    # A bad filter is an error, as it is for the table
    response = await ds.client.get(
        "/column_values/requests/-/column-values?column=category&ref__in=[1"
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_column_values_unknown_column(ds):
    response = await ds.client.get(
        "/column_values/requests/-/column-values?column=nope"
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_column_values_requires_view_table():
    ds = Datasette(
        memory=True,
        config={"databases": {"private": {"allow": {"id": "root"}}}},
    )
    db = ds.add_memory_database("private")
    await db.execute_write("create table t (id integer primary key, c text)")
    await ds.invoke_startup()
    response = await ds.client.get("/private/t/-/column-values?column=c")
    assert response.status_code == 403
