import pytest

from datasette.app import Datasette


@pytest.fixture
async def ds():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("filter_pills")
    await db.execute_write("create table agencies (id integer primary key, name text)")
    await db.execute_write(
        "create table requests (id integer primary key, category text, "
        "agency_id integer references agencies(id))"
    )
    await db.execute_write_many(
        "insert into agencies (id, name) values (?, ?)",
        [(1, "Public Works"), (2, "Parks & <Rec>")],
    )
    await db.execute_write_many(
        "insert into requests (category, agency_id) values (?, ?)",
        [("Graffiti", 1), ("Pothole", 2), ("Tree", 2)],
    )
    await ds.invoke_startup()
    return ds


def pill(key, label=None):
    if label is None:
        return f'<span class="filter-pill">{key}</span>'
    return (
        '<span class="filter-pill filter-pill-split">'
        f'<span class="filter-pill-key">{key} </span>'
        f'<span class="filter-pill-label">{label}</span></span>'
    )


PARKS = pill(2, "Parks &amp; &lt;Rec&gt;")
WORKS = pill(1, "Public Works")
TREE = pill("Tree")
POTHOLE = pill("Pothole")


def summary(html):
    return (
        html.split('<span class="table-summary-description">')[1]
        .split("</span>\n")[0]
        .strip()
    )


@pytest.mark.asyncio
async def test_foreign_key_filter_is_described_with_a_pill(ds):
    response = await ds.client.get(
        "/filter_pills/requests?agency_id=2&category=Pothole"
    )
    assert response.status_code == 200
    assert summary(response.text) == (
        f"where agency_id = {PARKS} and category = &#34;Pothole&#34;"
    )
    # The page title and the JSON description still have the key
    assert "where agency_id = 2 and category = &#34;Pothole&#34;</title>" in (
        response.text
    )
    data = (
        await ds.client.get(
            "/filter_pills/requests.json?agency_id=2&_extra=human_description_en"
        )
    ).json()
    assert data["human_description_en"] == "where agency_id = 2"
    # The filter form is given the label for its pill
    assert 'data-labels=\'{"2": "Parks \\u0026 \\u003cRec\\u003e"}\'' in (response.text)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query,expected",
    (
        # A key with no row is shown as it is
        ("agency_id__in=1,2,9", f"where agency_id in {WORKS} {PARKS} {pill(9)}"),
        ("agency_id__not=1", f"where agency_id != {WORKS}"),
        # The values of a list are pills too, but not split ones
        (
            "category__in=Tree,Pothole&agency_id=1",
            f"where agency_id = {WORKS} and category in {TREE} {POTHOLE}",
        ),
        (
            'category__notin=["a, b", 3]',
            f"where category not in {pill('a, b')} {pill(3)}",
        ),
        # Other operators compare the key itself
        ("agency_id__gt=1", "where agency_id &gt; 1"),
        ("category=Tree", "where category = &#34;Tree&#34;"),
    ),
)
async def test_filter_descriptions_as_html(ds, query, expected):
    response = await ds.client.get(f"/filter_pills/requests?{query}")
    assert summary(response.text) == expected
