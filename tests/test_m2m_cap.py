"""
Tests for M2M_DETECTED_DISPLAY_LIMIT: without an m2m configuration list, a
table shows only the first 10 relationships that are detected for it.
"""

import time

import pytest
from bs4 import BeautifulSoup as Soup

import datasette.m2m
from datasette.app import Datasette
from datasette.m2m import M2M_DETECTED_DISPLAY_LIMIT
from datasette.utils.sqlite import supports_json

pytestmark = pytest.mark.skipif(
    not supports_json(),
    reason="Many-to-many relationships, and Datasette's permission checks, need SQLite's JSON functions",
)


def _schema(count):
    # hub is linked to o00 ... through junction tables j00 ..., in name order
    sql = [
        "create table hub (id integer primary key, name text);",
        "insert into hub values (1, 'one'), (2, 'two');",
    ]
    for i in range(count):
        sql.append(f"""
            create table o{i:02d} (id integer primary key, name text);
            insert into o{i:02d} values (1, 'first {i}'), (2, 'second {i}');
            create table j{i:02d} (
                hub_id integer not null references hub(id),
                o_id integer not null references o{i:02d}(id),
                primary key (hub_id, o_id)
            );
            create index j{i:02d}_o_id on j{i:02d}(o_id);
            insert into j{i:02d} values (1, 1), (2, 1);
            """)
    return "\n".join(sql)


async def _ds(count=12, m2m=None, name="test_m2m_cap"):
    tables = {} if m2m is None else {"hub": {"m2m": m2m}}
    ds = Datasette(
        memory=True,
        config={"databases": {"data": {"tables": tables}}},
    )
    ds.root_enabled = True
    db = ds.add_memory_database(f"{name}_{count}_{id(ds)}", name="data")
    await db.execute_write_script(_schema(count))
    await ds.invoke_startup()
    return ds


def _token(ds):
    return "dstok_{}".format(
        ds.sign(
            {"a": "root", "token": "dstok", "t": int(time.time())}, namespace="token"
        )
    )


def _headers(ds):
    return {"Authorization": f"Bearer {_token(ds)}"}


EXPECTED = [f"j{i:02d}" for i in range(10)]


def test_limit_is_ten():
    assert M2M_DETECTED_DISPLAY_LIMIT == 10


async def test_table_page_shows_first_ten():
    ds = await _ds()
    response = await ds.client.get("/data/hub")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    assert [th["data-m2m"] for th in soup.select("th[data-m2m]")] == EXPECTED
    # The filter form still offers the relationships that are not shown, as
    # it does for relationships a configuration list leaves out
    values = {option.get("value") for option in soup.select("option")}
    assert {"_m2m.j10", "_m2m.j11"} <= values


async def test_json_m2m_extra_is_capped():
    ds = await _ds()
    data = (await ds.client.get("/data/hub.json?_extra=m2m")).json()
    assert list(data["m2m"]) == EXPECTED
    data = (await ds.client.get("/data/hub/1.json?_extra=m2m")).json()
    assert list(data["m2m"]) == EXPECTED


async def test_row_page_shows_first_ten():
    ds = await _ds()
    response = await ds.client.get("/data/hub/1")
    soup = Soup(response.text, "html.parser")
    assert [
        div["data-m2m"] for div in soup.select("div.row-m2m-relationship[data-m2m]")
    ] == EXPECTED


async def test_col_shows_relationships_beyond_the_limit():
    ds = await _ds()
    response = await ds.client.get("/data/hub?_col=id&_col=m2m:j11")
    assert response.status_code == 200
    soup = Soup(response.text, "html.parser")
    assert [th["data-m2m"] for th in soup.select("th[data-m2m]")] == ["j11"]


@pytest.mark.parametrize("count", (9, 10))
async def test_all_shown_up_to_the_limit(count):
    ds = await _ds(count)
    response = await ds.client.get("/data/hub")
    soup = Soup(response.text, "html.parser")
    assert len(soup.select("th[data-m2m]")) == count
    data = (await ds.client.get("/data/hub.json?_extra=m2m")).json()
    assert len(data["m2m"]) == count


async def test_relationships_beyond_the_limit_still_work():
    ds = await _ds()
    # ?_m2m. filters
    response = await ds.client.get("/data/hub.json?_m2m.j11=1")
    assert response.status_code == 200
    assert [row["id"] for row in response.json()["rows"]] == [1, 2]
    # ?_facet_m2m=
    response = await ds.client.get("/data/hub.json?_facet_m2m=j11&_extra=facet_results")
    assert response.status_code == 200
    results = response.json()["facet_results"]["results"]["j11"]["results"]
    assert [(r["value"], r["count"]) for r in results] == [(1, 2)]
    # The link write API
    response = await ds.client.post(
        "/data/hub/1/-/m2m/j11", json={"add": [2]}, headers=_headers(ds)
    )
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 1
    rows = (await ds.get_database("data").execute("select * from j11")).rows
    assert sorted(tuple(row) for row in rows) == [(1, 1), (1, 2), (2, 1)]
    # GET -/m2m lists every junction table, saying which are shown
    response = await ds.client.get("/data/hub/-/m2m", headers=_headers(ds))
    displayed = {j["junction"]: j["displayed"] for j in response.json()["junctions"]}
    assert displayed == {f"j{i:02d}": i < 10 for i in range(12)}


async def test_delete_dialog_accounts_for_every_relationship():
    ds = await _ds()
    response = await ds.client.get(
        "/data/hub/1.json?_extra=m2m,foreign_key_details&_m2m_size=0",
        headers=_headers(ds),
    )
    data = response.json()
    assert len(data["m2m"]) == 10
    details = {item["other_table"]: item for item in data["foreign_key_details"]}
    for i in range(12):
        assert details[f"j{i:02d}"]["junction"] is True
        assert details[f"j{i:02d}"]["m2m"] == f"j{i:02d}"
    response = await ds.client.post(
        "/data/hub/1/-/delete",
        json={"delete_m2m": ["j00", "j11"]},
        headers=_headers(ds),
    )
    assert response.status_code == 200, response.text
    assert response.json()["m2m_deleted"] == {"j00": 1, "j11": 1}


async def test_configured_list_is_not_capped():
    names = [f"j{i:02d}" for i in range(12)]
    ds = await _ds(m2m=list(reversed(names)))
    data = (await ds.client.get("/data/hub.json?_extra=m2m")).json()
    assert list(data["m2m"]) == list(reversed(names))
    response = await ds.client.get("/data/hub")
    soup = Soup(response.text, "html.parser")
    assert len(soup.select("th[data-m2m]")) == 12


async def test_m2m_false_shows_none():
    ds = await _ds(m2m=False)
    data = (await ds.client.get("/data/hub.json?_extra=m2m")).json()
    assert data["m2m"] == {}
    soup = Soup((await ds.client.get("/data/hub")).text, "html.parser")
    assert soup.select("th[data-m2m]") == []


async def test_relationships_beyond_the_limit_cost_nothing(monkeypatch):
    # Neither the m2m extra's permission checks nor the table page's
    # relationships that are worked out in full grow with the junction
    # tables beyond the limit
    counts = {}
    original_allowed = Datasette.allowed
    original_allowed_check_many = Datasette.allowed_check_many
    original_displayed = datasette.m2m._displayed_from_relation

    async def allowed(self, *args, **kwargs):
        counts["allowed"] = counts.get("allowed", 0) + 1
        return await original_allowed(self, *args, **kwargs)

    async def allowed_check_many(self, *args, **kwargs):
        counts["allowed_check_many"] = counts.get("allowed_check_many", 0) + 1
        return await original_allowed_check_many(self, *args, **kwargs)

    async def displayed(*args, **kwargs):
        counts["displayed"] = counts.get("displayed", 0) + 1
        return await original_displayed(*args, **kwargs)

    monkeypatch.setattr(Datasette, "allowed", allowed)
    monkeypatch.setattr(Datasette, "allowed_check_many", allowed_check_many)
    monkeypatch.setattr(datasette.m2m, "_displayed_from_relation", displayed)

    async def measure(count, path):
        ds = await _ds(count, name="test_m2m_cap_cost")
        await ds.client.get(path)
        counts.clear()
        response = await ds.client.get(path)
        assert response.status_code == 200
        return dict(counts)

    path = "/data/hub.json?_extra=m2m"
    small = await measure(12, path)
    large = await measure(30, path)
    assert small["displayed"] == large["displayed"] == 10
    assert small == large
    small = await measure(12, "/data/hub")
    large = await measure(30, "/data/hub")
    assert small["displayed"] == large["displayed"] == 10
    # The row page. Its "Related rows" section checks view-table once for
    # each table that references the row's table, junction tables included,
    # whether or not they are relationships. A junction table that is not
    # shown as a relationship has no label column, so its pills borrow the
    # label of the rows it links to, which needs a second check: that the
    # actor can view that other table
    small = await measure(12, "/data/hub/1")
    large = await measure(30, "/data/hub/1")
    assert small["displayed"] == large["displayed"] == 10
    assert large["allowed"] - small["allowed"] == 2 * (30 - 12)
    # A URL that chooses columns, as a remembered layout does, resolves the
    # relationships it names and no others
    for path in (
        "/data/hub?_col=id",
        "/data/hub?_col=id&_col=m2m:j11",
        "/data/hub.json?_col=id&_col=m2m:j11&_extra=m2m",
    ):
        small = await measure(12, path)
        large = await measure(30, path)
        assert small["displayed"] == large["displayed"] <= 11, path
