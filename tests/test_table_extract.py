"""
Tests for POST /<database>/<table>/-/extract-columns
"""

import sqlite3
import time

import pytest
import sqlite_utils
from bs4 import BeautifulSoup

from datasette.app import Datasette
from datasette.tokens import TokenRestrictions
from datasette.utils import error_body
from datasette.utils.sqlite import supports_generated_columns

from .test_api_write import _headers, write_token
from .utils import last_event

TREES = [
    (1, "1 Oak St", "Coast Live Oak", "Quercus agrifolia", "DPW"),
    (2, "2 Oak St", "Coast Live Oak", "Quercus agrifolia", "Private"),
    (3, "3 Oak St", "Ginkgo", "Ginkgo biloba", "DPW"),
    (4, "4 Oak St", None, None, "DPW"),
    (5, "5 Oak St", "Ginkgo", "Ginkgo biloba", None),
]


@pytest.fixture
def ds_extract(tmp_path):
    db_path = str(tmp_path / "data.db")
    immutable_path = str(tmp_path / "immutable.db")
    for path in (db_path, immutable_path):
        conn = sqlite3.connect(path)
        conn.execute("vacuum")
        conn.execute(
            "create table trees (id INTEGER primary key, address TEXT, "
            "common_name TEXT, latin_name TEXT, caretaker TEXT)"
        )
        conn.executemany("insert into trees values (?, ?, ?, ?, ?)", TREES)
        conn.execute("create table other (id integer primary key, name text)")
        # Columns can be extracted into a table with a unique key, like
        # these two. Extracting never adds an index to an existing table
        conn.execute("create table keepers (id INTEGER primary key, name TEXT unique)")
        conn.execute("create table owners (id INTEGER primary key, name TEXT)")
        conn.execute("create unique index owners_name on owners (name)")
        conn.execute("insert into keepers (name) values ('Port'), ('DPW')")
        conn.execute("create table no_id (pk integer primary key, name text)")
        # SQLite 3.25.0 refuses to rebuild a table referenced by a view.
        # Dependent views are covered in test_extract_dependencies.py.
        conn.execute("create view a_view as select * from other")
        conn.commit()
        conn.close()
    ds = Datasette([db_path], immutables=[immutable_path])
    ds.root_enabled = True
    yield ds
    ds.close()


def _db(ds):
    return sqlite_utils.Database(ds.get_database("data").path)


async def _extract(
    ds, body, permissions=("vt", "at", "ct", "ir"), database="data", confirm=True
):
    "confirm=False asks what the extract would do, without doing it"
    if confirm:
        body = dict(body, confirm=True)
    return await ds.client.post(
        f"/{database}/trees/-/extract-columns",
        json=body,
        headers=_headers(write_token(ds, permissions=list(permissions))),
    )


@pytest.mark.parametrize("error", [RuntimeError, ValueError, sqlite3.ProgrammingError])
async def test_extract_unexpected_error_rolls_back(ds_extract, monkeypatch, error):
    from datasette.views import table_extract

    before = list(_db(ds_extract).conn.iterdump())
    schema = table_extract._table_schema_from_conn

    def broken_schema(conn, table_name):
        if table_name == "people":
            # The new table has been populated, but the transaction is still open.
            assert conn.execute("select count(*) from people").fetchone()[0] == 2
            raise error("broken schema lookup")
        return schema(conn, table_name)

    monkeypatch.setattr(table_extract, "_table_schema_from_conn", broken_schema)
    response = await _extract(ds_extract, {"columns": ["caretaker"], "table": "people"})
    assert response.status_code == 500
    assert "broken schema lookup" in response.text
    assert list(_db(ds_extract).conn.iterdump()) == before
    assert not getattr(ds_extract, "_tracked_events", [])


async def test_extract_cannot_drop_indexed_column(ds_extract):
    db = _db(ds_extract)
    db.execute("create index by_caretaker on trees(caretaker)")
    db.conn.commit()
    before = list(db.conn.iterdump())
    response = await _extract(ds_extract, {"columns": ["caretaker"]})
    assert response.status_code == 400
    assert "by_caretaker" in response.json()["errors"][0]
    assert list(db.conn.iterdump()) == before


async def test_extract_single_column_uses_sqlite_utils_defaults(ds_extract):
    response = await _extract(ds_extract, {"columns": ["caretaker"]})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["table"] == "trees"
    assert data["extracted_table"] == "caretaker"
    assert data["fk_column"] == "caretaker_id"
    assert data["extracted_rows"] == 2
    assert data["table_url"] == "http://localhost/data/trees"
    assert data["extracted_table_url"] == "http://localhost/data/caretaker"
    assert "caretaker_id" in data["schema"]
    assert "caretaker_id" not in data["before_schema"]

    db = _db(ds_extract)
    assert [column.name for column in db["trees"].columns] == [
        "id",
        "address",
        "common_name",
        "latin_name",
        "caretaker_id",
    ]
    assert db["caretaker"].columns_dict == {"id": int, "caretaker": str}
    foreign_key = db["trees"].foreign_keys[0]
    assert (foreign_key.column, foreign_key.other_table, foreign_key.other_column) == (
        "caretaker_id",
        "caretaker",
        "id",
    )
    names = {row["id"]: row["caretaker"] for row in db["caretaker"].rows}
    assert [
        names.get(row["caretaker_id"]) for row in db["trees"].rows_where(order_by="id")
    ] == ["DPW", "Private", "DPW", "DPW", None]


async def test_extract_several_columns_with_names_and_rename(ds_extract):
    response = await _extract(
        ds_extract,
        {
            "columns": ["common_name", "latin_name"],
            "table": "species",
            "fk_column": "species",
            "rename": {"common_name": "name"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["extracted_rows"] == 2

    db = _db(ds_extract)
    assert list(db["species"].rows) == [
        {"id": 1, "name": "Coast Live Oak", "latin_name": "Quercus agrifolia"},
        {"id": 2, "name": "Ginkgo", "latin_name": "Ginkgo biloba"},
    ]
    # The foreign key takes the place of the first extracted column, and a
    # row that was null in every extracted column gets a null foreign key
    assert list(db["trees"].rows_where(order_by="id")) == [
        {"id": 1, "address": "1 Oak St", "species": 1, "caretaker": "DPW"},
        {"id": 2, "address": "2 Oak St", "species": 1, "caretaker": "Private"},
        {"id": 3, "address": "3 Oak St", "species": 2, "caretaker": "DPW"},
        {"id": 4, "address": "4 Oak St", "species": None, "caretaker": "DPW"},
        {"id": 5, "address": "5 Oak St", "species": 2, "caretaker": None},
    ]


async def test_extract_tracks_events(ds_extract):
    response = await _extract(ds_extract, {"columns": ["caretaker"]})
    assert response.status_code == 200
    events = {event.name: event for event in ds_extract._tracked_events}
    assert events["create-table"].table == "caretaker"
    assert events["create-table"].schema == response.json()["extracted_schema"]
    assert events["alter-table"].table == "trees"
    assert events["alter-table"].after_schema == response.json()["schema"]
    assert last_event(ds_extract).name == "alter-table"


@pytest.fixture
def trees_with_taxon_id(ds_extract):
    db = _db(ds_extract)
    db["trees"].add_column("taxon_id", int)
    db.conn.executemany(
        "update trees set taxon_id = ? where id = ?",
        [(47, 1), (47, 2), (9, 3), (9, 5)],
    )
    db.conn.commit()
    return ds_extract


@pytest.mark.parametrize(
    "options,pk,fk",
    [
        ({}, "taxon_id", "taxon_id"),
        ({"rename": {"taxon_id": "id"}}, "id", "taxon_id"),
        ({"fk_column": "species_id"}, "taxon_id", "species_id"),
    ],
)
async def test_extract_chosen_pk(trees_with_taxon_id, options, pk, fk):
    ds = trees_with_taxon_id
    body = {
        "columns": ["common_name", "taxon_id", "latin_name"],
        "table": "species",
        "pk": "taxon_id",
        "label_column": "common_name",
        **options,
    }
    permissions = ("vt", "at", "ct", "ir", "slc")
    preview = await _extract(ds, body, permissions, confirm=False)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["can_extract"] is True
    assert data["extracted_pk"] == pk
    assert data["fk_column"] == fk
    assert {c["name"]: (c["is_pk"], c["source"]) for c in data["target_columns"]} == {
        pk: (True, "taxon_id"),
        "common_name": (False, "common_name"),
        "latin_name": (False, "latin_name"),
    }
    assert (data["distinct_count"], data["null_row_count"]) == (2, 1)
    assert not _db(ds)["species"].exists()

    response = await _extract(ds, body, permissions)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["extracted_pk"] == pk
    assert data["fk_column"] == fk
    assert data["extracted_rows"] == 2
    assert await ds.get_label_column("data", "species") == "common_name"

    db = _db(ds)
    assert db["species"].columns_dict == {
        pk: int,
        "common_name": str,
        "latin_name": str,
    }
    assert db["species"].pks == [pk]
    assert db["species"].get(47)["common_name"] == "Coast Live Oak"
    assert db["species"].get(9)["latin_name"] == "Ginkgo biloba"
    assert set(db["trees"].columns_dict) == {"id", "address", "caretaker", fk}
    assert [row[fk] for row in db["trees"].rows_where(order_by="id")] == [
        47,
        47,
        9,
        None,
        9,
    ]
    (foreign_key,) = db["trees"].foreign_keys
    assert (foreign_key.column, foreign_key.other_table, foreign_key.other_column) == (
        fk,
        "species",
        pk,
    )
    assert not db.conn.execute("pragma foreign_key_check").fetchall()


async def test_extract_text_pk_preserves_leading_zeros(ds_extract):
    db = _db(ds_extract)
    db.execute(
        "update trees set caretaker = case caretaker "
        "when 'DPW' then '001' when 'Private' then '1' end"
    )
    db.conn.commit()
    body = {"columns": ["caretaker"], "pk": "caretaker", "table": "people"}
    preview = await _extract(ds_extract, body, confirm=False)
    (fk,) = [c for c in preview.json()["source_columns"] if c["is_fk"]]
    assert fk["type"] == "TEXT"
    response = await _extract(ds_extract, body)
    assert response.status_code == 200, response.text
    db = _db(ds_extract)
    assert db["people"].pks == ["caretaker"]
    assert {r["caretaker"] for r in db["people"].rows} == {"001", "1"}
    assert [r["caretaker"] for r in db["trees"].rows_where(order_by="id")] == [
        "001",
        "1",
        "001",
        "001",
        None,
    ]


async def test_extract_pk_does_not_collapse_case_variants(ds_extract):
    db = _db(ds_extract)
    db.execute("alter table trees add column code text collate nocase")
    db.execute(
        "update trees set code = case id when 1 then 'Oak' when 2 then 'oak' end"
    )
    db.conn.commit()
    body = {"columns": ["code"], "pk": "code", "table": "codes"}
    preview = await _extract(ds_extract, body, confirm=False)
    assert preview.json()["distinct_count"] == 2
    assert {row["values"][0] for row in preview.json()["sample_rows"]} == {"Oak", "oak"}
    response = await _extract(ds_extract, body)
    assert response.status_code == 200, response.text
    assert {row["code"] for row in _db(ds_extract)["codes"].rows} == {"Oak", "oak"}


@pytest.mark.parametrize(
    "change,error",
    [
        (
            "update trees set common_name = 'Another oak' where id = 2",
            "conflicting values",
        ),
        ("update trees set taxon_id = null where id = 2", "null taxon_id"),
    ],
)
async def test_extract_rechecks_pk_before_writing(trees_with_taxon_id, change, error):
    ds = trees_with_taxon_id
    body = {
        "columns": ["taxon_id", "common_name"],
        "table": "species",
        "pk": "taxon_id",
        "label_column": "common_name",
    }
    permissions = ("vt", "at", "ct", "ir", "slc")
    preview = await _extract(ds, body, permissions, confirm=False)
    assert preview.json()["can_extract"] is True

    # The data can change after a successful preview.
    db = _db(ds)
    db.execute(change)
    db.conn.commit()
    before = list(db.conn.iterdump())
    response = await _extract(ds, body, permissions)
    assert response.status_code == 400, response.text
    assert "taxon_id" in response.json()["errors"][0]
    assert error in response.json()["errors"][0]
    assert list(_db(ds).conn.iterdump()) == before
    assert await ds.get_label_column("data", "species") is None
    assert not getattr(ds, "_tracked_events", [])


@pytest.mark.parametrize(
    "table,pk",
    [
        ("people", "missing"),
        ("people", "address"),  # A real column, but not being extracted
        ("people", "name"),  # The key must use the name before renaming
        ("keepers", "caretaker"),  # Only new tables can use a chosen key
    ],
)
async def test_extract_invalid_pk(ds_extract, table, pk):
    body = {
        "columns": ["caretaker"],
        "rename": {"caretaker": "name"},
        "table": table,
        "pk": pk,
    }
    before = list(_db(ds_extract).conn.iterdump())
    preview = await _extract(ds_extract, body, confirm=False)
    assert preview.status_code == 200, preview.text
    assert preview.json()["can_extract"] is False
    problem = next(p for p in preview.json()["problems"] if p["field"] == "pk")
    response = await _extract(ds_extract, body)
    assert response.status_code == 400, response.text
    assert problem["message"] in response.json()["errors"]
    assert list(_db(ds_extract).conn.iterdump()) == before


async def test_extract_without_confirm_changes_nothing(ds_extract):
    before = _db(ds_extract).schema
    response = await _extract(
        ds_extract,
        {
            "columns": ["common_name", "latin_name"],
            "table": "species",
            "rename": {"common_name": "name"},
        },
        confirm=False,
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "message": 'Pass "confirm": true to confirm',
        "can_extract": True,
        "can_set_label_column": False,
        "problems": [],
        "table": "species",
        "table_exists": False,
        "fk_column": "species_id",
        "target_columns": [
            {"name": "id", "is_pk": True, "source": None},
            {"name": "name", "is_pk": False, "source": "common_name"},
            {"name": "latin_name", "is_pk": False, "source": "latin_name"},
        ],
        "columns": [
            {"name": "common_name", "new_name": "name", "type": "TEXT"},
            {"name": "latin_name", "new_name": "latin_name", "type": "TEXT"},
        ],
        "source_columns": [
            {"name": "id", "type": "INTEGER", "is_pk": True, "is_fk": False},
            {"name": "address", "type": "TEXT", "is_pk": False, "is_fk": False},
            {"name": "species_id", "type": "INTEGER", "is_pk": False, "is_fk": True},
            {"name": "caretaker", "type": "TEXT", "is_pk": False, "is_fk": False},
        ],
        "row_count": 5,
        "distinct_count": 2,
        "new_row_count": 2,
        "null_row_count": 1,
        "sample_rows": [
            {
                "values": ["Coast Live Oak", "Quercus agrifolia"],
                "row_count": 2,
                "exists": False,
            },
            {"values": ["Ginkgo", "Ginkgo biloba"], "row_count": 2, "exists": False},
        ],
    }
    assert _db(ds_extract).schema == before
    assert not getattr(ds_extract, "_tracked_events", [])


@pytest.mark.parametrize("table", ("people", "keepers"))
@pytest.mark.parametrize("allowed", (False, True))
async def test_extract_label_column_permission_on_destination(
    ds_extract, table, allowed
):
    # "people" is new, "keepers" already exists. Permission to set the
    # label on the source alone is not enough for either destination.
    restrictions = (
        TokenRestrictions()
        .allow_all("view-table")
        .allow_resource("data", "trees", "alter-table")
        .allow_database("data", "create-table")
        .allow_resource("data", table, "insert-row")
        .allow_resource("data", table if allowed else "trees", "set-label-column")
    )
    token = await ds_extract.create_token(
        "root", restrictions=restrictions, handler="signed"
    )
    body = {
        "columns": ["caretaker"],
        "table": table,
        "rename": {"caretaker": "name"},
    }

    async def post(**options):
        return await ds_extract.client.post(
            "/data/trees/-/extract-columns",
            headers=_headers(token),
            json={**body, **options},
        )

    before = list(_db(ds_extract).conn.iterdump())
    preview = await post()
    assert preview.status_code == 200, preview.text
    assert preview.json()["can_extract"] is True
    assert preview.json()["can_set_label_column"] is allowed

    preview = await post(label_column="name")
    assert preview.status_code == (200 if allowed else 403), preview.text
    assert await ds_extract.get_label_column("data", table) is None
    assert list(_db(ds_extract).conn.iterdump()) == before

    response = await post(label_column="name", confirm=True)
    if allowed:
        assert response.status_code == 200, response.text
        assert response.json()["label_column"] == "name"
        assert await ds_extract.get_label_column("data", table) == "name"
        label = await ds_extract.get_database("data").table_label(table)
        assert (label.column, label.source) == ("name", "saved")
    else:
        assert response.status_code == 403, response.text
        assert await ds_extract.get_label_column("data", table) is None
        assert list(_db(ds_extract).conn.iterdump()) == before
        assert not getattr(ds_extract, "_tracked_events", [])
    assert await ds_extract.get_label_column("data", "trees") is None


async def test_extract_uses_chosen_label_for_foreign_keys(ds_extract):
    response = await _extract(
        ds_extract,
        {
            "columns": ["common_name", "latin_name"],
            "table": "species",
            "rename": {"common_name": "name", "latin_name": "scientific_name"},
            "label_column": "scientific_name",
        },
        permissions=("vt", "at", "ct", "ir", "slc"),
    )
    assert response.status_code == 200, response.text
    # The saved choice takes precedence over the automatic "name" label.
    rows = await ds_extract.client.get("/data/trees.json?_labels=on&_sort=id")
    assert rows.json()["rows"][0]["species_id"]["label"] == "Quercus agrifolia"


@pytest.mark.parametrize(
    "label_column,options",
    [("common_name", {}), ("id", {}), ("{name}", {}), ("name", {"pk": "common_name"})],
)
async def test_extract_label_must_be_a_destination_column(
    ds_extract, label_column, options
):
    body = {
        "columns": ["common_name", "latin_name"],
        "rename": {"common_name": "name"},
        "table": "species",
        "label_column": label_column,
        **options,
    }
    permissions = ("vt", "at", "ct", "ir", "slc")
    before = list(_db(ds_extract).conn.iterdump())
    preview = await _extract(ds_extract, body, permissions, confirm=False)
    assert preview.status_code == 200, preview.text
    assert preview.json()["can_extract"] is False
    (problem,) = preview.json()["problems"]
    assert problem["field"] == "label_column"

    response = await _extract(ds_extract, body, permissions)
    assert response.status_code == 400, response.text
    assert problem["message"] in response.json()["errors"]
    assert list(_db(ds_extract).conn.iterdump()) == before
    assert await ds_extract.get_label_column("data", "species") is None


async def test_extract_omitting_label_preserves_existing_choice(ds_extract):
    await ds_extract.set_label_column("data", "keepers", "Keeper {name}")
    response = await _extract(
        ds_extract,
        {"columns": ["caretaker"], "table": "keepers", "rename": {"caretaker": "name"}},
    )
    assert response.status_code == 200, response.text
    assert await ds_extract.get_label_column("data", "keepers") == "Keeper {name}"


async def test_extract_warns_if_saving_label_fails(ds_extract, monkeypatch):
    async def fail_to_save_label(database, table, label_column):
        raise sqlite3.OperationalError("internal database is locked")

    monkeypatch.setattr(ds_extract, "set_label_column", fail_to_save_label)
    response = await _extract(
        ds_extract,
        {"columns": ["caretaker"], "label_column": "caretaker"},
        permissions=("vt", "at", "ct", "ir", "slc"),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    assert "Set label column" in data["label_column_warning"]
    assert "label_column" not in data
    assert await ds_extract.get_label_column("data", "caretaker") is None
    db = _db(ds_extract)
    key = db["trees"].get(1)["caretaker_id"]
    assert db["caretaker"].get(key)["caretaker"] == "DPW"
    assert last_event(ds_extract).name == "alter-table"


@pytest.mark.parametrize(
    "body,field,message",
    (
        (
            {"columns": ["id"]},
            "columns",
            "id is a primary key and cannot be extracted",
        ),
        ({"columns": ["nope"]}, "columns", "Column nope does not exist"),
        (
            {"columns": ["caretaker", "caretaker"]},
            "columns",
            "Column caretaker is listed more than once",
        ),
        # A table that exists is extracted into, so its columns have to match
        (
            {"columns": ["caretaker"], "table": "other"},
            "rename",
            "other has no column called caretaker",
        ),
        (
            {"columns": ["caretaker"], "table": "OTHER"},
            "rename",
            "other has no column called caretaker",
        ),
        (
            {"columns": ["id"], "table": "other"},
            "columns",
            "id is a primary key and cannot be extracted",
        ),
        (
            {
                "columns": ["caretaker"],
                "table": "other",
                "rename": {"caretaker": "id"},
            },
            "rename",
            "caretaker cannot go in the id column of other",
        ),
        (
            {
                "columns": ["caretaker"],
                "table": "no_id",
                "rename": {"caretaker": "name"},
            },
            "table",
            (
                "no_id cannot be used: it needs to be an ordinary table with a "
                "single primary key called id"
            ),
        ),
        (
            {"columns": ["caretaker"], "table": "trees"},
            "table",
            "Columns cannot be extracted into their own table",
        ),
        (
            {"columns": ["caretaker"], "table": "a_view"},
            "table",
            "a_view already exists and is not a table",
        ),
        (
            {"columns": ["caretaker"], "table": "bad\x00name"},
            "table",
            "Invalid table name",
        ),
        (
            {"columns": ["caretaker"], "fk_column": "bad\x00name"},
            "fk_column",
            "Column names cannot contain null characters",
        ),
        (
            {"columns": ["caretaker"], "rename": {"caretaker": "bad\x00name"}},
            "rename",
            "Column names cannot contain null characters",
        ),
        (
            {"columns": ["caretaker"], "table": "sqlite_things"},
            "table",
            "Invalid table name",
        ),
        (
            {"columns": ["caretaker"], "table": " "},
            "table",
            "The new table needs a name",
        ),
        (
            {"columns": ["caretaker"], "fk_column": "address"},
            "fk_column",
            "This table already has a column called address",
        ),
        (
            {"columns": ["caretaker"], "rename": {"address": "x"}},
            "rename",
            "address is renamed but is not being extracted",
        ),
        (
            {"columns": ["caretaker"], "rename": {"caretaker": "id"}},
            "rename",
            "The new table has its own id column: pick a different name for caretaker",
        ),
        (
            {
                "columns": ["common_name", "latin_name"],
                "rename": {"common_name": "latin_name"},
            },
            "rename",
            "Two columns would both be called latin_name",
        ),
    ),
)
async def test_extract_problems(ds_extract, body, field, message):
    before = _db(ds_extract).schema
    preview = await _extract(ds_extract, body, confirm=False)
    assert preview.status_code == 200
    assert preview.json()["can_extract"] is False
    assert {"field": field, "message": message} in preview.json()["problems"]

    response = await _extract(ds_extract, body)
    assert response.status_code == 400
    assert message in response.json()["errors"]
    assert _db(ds_extract).schema == before


@pytest.mark.parametrize("pk", [None, "common_name"])
@pytest.mark.parametrize(
    "feature",
    [
        "triggers",
        pytest.param(
            "generated columns",
            marks=pytest.mark.skipif(
                not supports_generated_columns(), reason="Needs generated columns"
            ),
        ),
    ],
)
async def test_extract_refuses_loss_of_source_schema(ds_extract, pk, feature):
    db = _db(ds_extract)
    if feature == "triggers":
        db.execute(
            "create trigger log_address after insert on trees "
            "begin insert into other(name) values (new.address); end"
        )
    else:
        db.execute(
            "alter table trees add column uppercase text "
            "generated always as (upper(address)) virtual"
        )
    db.conn.commit()
    before = list(db.conn.iterdump())
    body = {"columns": ["common_name", "latin_name"], "table": "species", "pk": pk}
    preview = await _extract(ds_extract, body, confirm=False)
    assert preview.json()["can_extract"] is False
    assert feature in preview.json()["problems"][0]["message"]
    result = await _extract(ds_extract, body)
    assert result.status_code == 400
    assert feature in result.json()["errors"][0]
    assert list(db.conn.iterdump()) == before
    assert not getattr(ds_extract, "_tracked_events", [])


@pytest.mark.parametrize("confirm", ("true", "false", 1, 0, None, "yes"))
async def test_extract_confirm_must_be_a_boolean(ds_extract, confirm):
    before = _db(ds_extract).schema
    response = await _extract(
        ds_extract, {"columns": ["caretaker"], "confirm": confirm}, confirm=False
    )
    assert response.status_code == 400
    assert response.json() == error_body(["confirm must be true or false"], 400)
    assert _db(ds_extract).schema == before


async def test_extract_confirm_false_is_the_same_as_leaving_it_out(ds_extract):
    before = _db(ds_extract).schema
    body = {"columns": ["caretaker"]}
    without = await _extract(ds_extract, body, confirm=False)
    with_false = await _extract(ds_extract, dict(body, confirm=False), confirm=False)
    assert without.status_code == with_false.status_code == 200
    assert without.json() == with_false.json()
    assert without.json()["message"] == 'Pass "confirm": true to confirm'
    assert _db(ds_extract).schema == before


@pytest.mark.parametrize(
    "body,expected_error",
    (
        ({}, "columns: Field required"),
        ({"columns": []}, "columns: List should have at least 1 item"),
        (
            {"columns": ["caretaker"], "nope": 1},
            "nope: Extra inputs are not permitted",
        ),
    ),
)
async def test_extract_validation_errors(ds_extract, body, expected_error):
    response = await _extract(ds_extract, body)
    assert response.status_code == 400
    assert any(error.startswith(expected_error) for error in response.json()["errors"])


@pytest.mark.parametrize("confirm", (True, False))
@pytest.mark.parametrize(
    "permissions,expected_error",
    (
        (["at", "ct", "ir"], "Permission denied: need view-table"),
        (["vt", "ct", "ir"], "Permission denied: need alter-table"),
        (["vt", "at", "ir"], "Permission denied: need create-table"),
        (["vt", "at", "ct"], "Permission denied: need insert-row for caretaker"),
    ),
)
async def test_extract_permission_denied(
    ds_extract, permissions, expected_error, confirm
):
    response = await _extract(
        ds_extract, {"columns": ["caretaker"]}, permissions, confirm=confirm
    )
    assert response.status_code == 403
    assert response.json() == error_body([expected_error], 403)


@pytest.mark.parametrize("insert_on", ("trees", "keepers", "people"))
async def test_extract_new_table_requires_insert_on_destination(ds_extract, insert_on):
    restrictions = (
        TokenRestrictions()
        .allow_resource("data", "trees", "view-table")
        .allow_resource("data", "trees", "alter-table")
        .allow_database("data", "create-table")
        .allow_resource("data", insert_on, "insert-row")
    )
    token = await ds_extract.create_token(
        "root", restrictions=restrictions, handler="signed"
    )
    before = list(_db(ds_extract).conn.iterdump())
    for confirm in (False, True):
        response = await ds_extract.client.post(
            "/data/trees/-/extract-columns",
            headers=_headers(token),
            json={"columns": ["caretaker"], "table": "people", "confirm": confirm},
        )
        if insert_on == "people":
            assert response.status_code == 200, response.text
            if confirm:
                assert response.json()["extracted_rows"] == 2
                assert _db(ds_extract)["people"].exists()
                continue
            assert response.json()["can_extract"] is True
        else:
            assert response.status_code == 403, response.text
            assert response.json() == error_body(
                ["Permission denied: need insert-row for people"], 403
            )
        assert list(_db(ds_extract).conn.iterdump()) == before
        assert not getattr(ds_extract, "_tracked_events", [])


async def test_extract_immutable_database(ds_extract):
    response = await _extract(
        ds_extract, {"columns": ["caretaker"]}, database="immutable"
    )
    assert response.status_code == 403
    assert response.json() == error_body(["Database is immutable"], 403)


@pytest.mark.parametrize(
    "schema,existing",
    [
        (
            "id integer primary key, name text unique, role text not null",
            "42, 'DPW', 'staff'",
        ),
        (
            "id integer primary key, name text unique check(name != 'Private')",
            "42, 'Port'",
        ),
        ("id text primary key, name text unique", "'001', 'DPW'"),
    ],
)
async def test_extract_rolls_back_unmatched_values(ds_extract, schema, existing):
    # An existing row can match even if other inserts fail or receive NULL IDs.
    db = _db(ds_extract)
    db.execute(f"create table people ({schema})")
    db.execute(f"insert into people values ({existing})")
    db.conn.commit()
    before = list(db.conn.iterdump())
    body = {
        "columns": ["caretaker"],
        "table": "people",
        "rename": {"caretaker": "name"},
        "label_column": "name",
    }
    result = await _extract(ds_extract, body, permissions=("vt", "at", "ir", "slc"))
    assert result.status_code == 400
    assert "would lose or change values" in result.json()["errors"][0]
    assert list(db.conn.iterdump()) == before
    assert await ds_extract.get_label_column("data", "people") is None
    assert not getattr(ds_extract, "_tracked_events", [])


@pytest.mark.parametrize("pk", [None, "common_name"])
async def test_extract_without_copying_source_to_temp(ds_extract, pk):
    db = ds_extract.get_database("data")
    statements = []
    await db.execute_write_fn(lambda conn: conn.set_trace_callback(statements.append))
    try:
        response = await _extract(
            ds_extract,
            {"columns": ["common_name", "latin_name"], "table": "species", "pk": pk},
        )
    finally:
        await db.execute_write_fn(lambda conn: conn.set_trace_callback(None))
    assert response.status_code == 200, response.text
    creates = [sql.lower() for sql in statements if sql.lower().startswith("create")]
    assert any("species" in sql for sql in creates)
    assert not any(
        "create temp" in sql or "create table temp." in sql for sql in creates
    )


@pytest.mark.parametrize(
    "setup,columns,pk",
    [
        # sqlite-utils creates a TEXT column for an untyped integer.
        (
            "alter table trees add column code; update trees set code = 10;",
            ["code", "caretaker"],
            None,
        ),
        # The foreign keys all resolve, but one spelling would be lost.
        (
            (
                "alter table trees add column name text collate nocase; "
                "update trees set name = case id when 1 then 'Ada' else 'ada' end;"
            ),
            ["name"],
            None,
        ),
        # Even columns outside the extraction can change during the rebuild.
        *[
            (
                (
                    "alter table trees add column note numeric; "
                    f"update trees set note = {value};"
                ),
                ["common_name", "latin_name"],
                pk,
            )
            for pk in (None, "common_name")
            for value in (42, 9007199254740993)
        ],
    ],
)
async def test_extract_rolls_back_loss_of_stored_values(ds_extract, setup, columns, pk):
    db = _db(ds_extract)
    db.conn.executescript(setup)
    before = list(db.conn.iterdump())
    body = {"columns": columns, "table": "lookup", "pk": pk}
    result = await _extract(ds_extract, body)
    assert result.status_code == 400
    assert "would lose or change values" in result.json()["errors"][0]
    assert list(db.conn.iterdump()) == before
    assert not getattr(ds_extract, "_tracked_events", [])


async def test_extract_keeps_sparse_rowids_and_mixed_values(ds_extract):
    db = _db(ds_extract)
    db.conn.executescript("""
        drop table trees;
        create table trees (kind text, label text, note blob);
        insert into trees (rowid, kind, label, note) values
            (4, 'oak', null, x'00'), (28, 'oak', null, x''),
            (70, null, null, 1), (95, null, '', 1.0);
    """)
    query = "select rowid, kind, label, note, typeof(note) from trees order by rowid"
    before = db.execute(query).fetchall()
    response = await _extract(
        ds_extract, {"columns": ["kind", "label"], "table": "names"}
    )
    assert response.status_code == 200, response.text
    assert (
        db.execute(
            "select t.rowid, n.kind, n.label, t.note, typeof(t.note) "
            "from trees t left join names n on n.id = t.names_id order by t.rowid"
        ).fetchall()
        == before
    )
    assert not db.execute("pragma foreign_key_check").fetchall()


@pytest.mark.parametrize(
    "schema,reason",
    [
        ("(id text primary key, name text) without rowid", "WITHOUT ROWID"),
        ("(rowid, _rowid_, oid, name text)", "rowid aliases"),
    ],
)
async def test_extract_needs_accessible_rowid(ds_extract, schema, reason):
    db = _db(ds_extract)
    db.conn.executescript(f"drop table trees; create table trees {schema};")
    if reason == "WITHOUT ROWID":
        db.conn.executescript("insert into trees values ('t1', 'Oak');")
    before = list(db.conn.iterdump())
    response = await _extract(ds_extract, {"columns": ["name"]})
    assert response.status_code == 400
    assert reason in response.json()["errors"][0]
    assert list(db.conn.iterdump()) == before


@pytest.mark.parametrize("existing", (False, True))
async def test_extract_destination_changed_after_preview(ds_extract, existing):
    db = _db(ds_extract)
    create = "create table people (id integer primary key, name text unique)"
    if existing:
        db.execute(create)
        db.conn.commit()
    body = {
        "columns": ["caretaker"],
        "table": "people",
        "rename": {"caretaker": "name"},
    }
    preview = (await _extract(ds_extract, body, confirm=False)).json()
    assert preview["can_extract"] and preview["table_exists"] is existing
    db.execute("drop table people" if existing else create)
    db.conn.commit()
    before = list(db.conn.iterdump())
    response = await _extract(
        ds_extract,
        dict(body, expected_table_exists=preview["table_exists"], label_column="name"),
        permissions=("vt", "at", "ct", "ir", "slc"),
    )
    assert response.status_code == 400
    assert "Choose the destination again" in response.json()["errors"][0]
    assert list(db.conn.iterdump()) == before
    assert await ds_extract.get_label_column("data", "people") is None
    assert not getattr(ds_extract, "_tracked_events", [])


@pytest.mark.parametrize("abort", [False, True])
async def test_extract_destination_insert_trigger(ds_extract, abort):
    db = _db(ds_extract)
    db.execute("create table audit (name text)")
    reject = "select raise(abort, 'keeper rejected');" if abort else ""
    db.execute(
        "create trigger log_keeper after insert on keepers begin "
        f"insert into audit values (new.name); {reject} end"
    )
    before = list(db.conn.iterdump())
    body = {
        "columns": ["caretaker"],
        "table": "keepers",
        "rename": {"caretaker": "name"},
    }
    preview = await _extract(ds_extract, body, confirm=False)
    assert preview.json()["can_extract"]
    assert list(db.conn.iterdump()) == before
    response = await _extract(ds_extract, body)
    if abort:
        assert response.status_code == 400
        assert "keeper rejected" in response.text
        assert list(db.conn.iterdump()) == before
    else:
        assert response.status_code == 200, response.text
        assert list(db["audit"].rows) == [{"name": "Private"}]


async def test_extract_into_existing_table(ds_extract):
    body = {
        "columns": ["caretaker"],
        "table": "keepers",
        "rename": {"caretaker": "name"},
    }
    preview = await _extract(
        ds_extract, body, permissions=("vt", "at", "ir"), confirm=False
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["can_extract"] is True
    assert data["table_exists"] is True
    assert data["fk_column"] == "keepers_id"
    assert data["target_columns"] == [
        {"name": "id", "is_pk": True, "source": None},
        {"name": "name", "is_pk": False, "source": "caretaker"},
    ]
    assert (data["distinct_count"], data["new_row_count"]) == (2, 1)
    assert data["sample_rows"] == [
        {"values": ["DPW"], "row_count": 3, "exists": True},
        {"values": ["Private"], "row_count": 1, "exists": False},
    ]

    # Extracting into a table that exists needs insert-row, not create-table
    indexes = [index.name for index in _db(ds_extract)["keepers"].indexes]
    response = await _extract(ds_extract, body, permissions=("vt", "at", "ir"))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["extracted_table"] == "keepers"
    assert data["extracted_table_created"] is False
    assert data["extracted_rows"] == 3
    assert data["extracted_rows_added"] == 1

    db = _db(ds_extract)
    # It already had a unique key for the values, and gets no index of its own
    assert [index.name for index in db["keepers"].indexes] == indexes
    # Values that were there already keep their rows, and the rest are added
    assert list(db["keepers"].rows) == [
        {"id": 1, "name": "Port"},
        {"id": 2, "name": "DPW"},
        {"id": 3, "name": "Private"},
    ]
    assert [row["keepers_id"] for row in db["trees"].rows_where(order_by="id")] == [
        2,
        3,
        2,
        2,
        None,
    ]
    events = [event.name for event in ds_extract._tracked_events]
    assert events == ["insert-rows", "alter-table"]


async def test_extract_two_columns_into_one_shared_table(ds_extract):
    db = _db(ds_extract)
    db["trees"].add_column("planted_by", str)
    db.execute("update trees set planted_by = 'Port' where id in (1, 2)")
    db.execute("update trees set planted_by = 'Friends' where id = 3")
    db.conn.commit()

    first = await _extract(
        ds_extract,
        {
            "columns": ["caretaker"],
            "table": "keepers",
            "fk_column": "caretaker_id",
            "rename": {"caretaker": "name"},
        },
    )
    assert first.status_code == 200, first.text
    second = await _extract(
        ds_extract,
        {
            "columns": ["planted_by"],
            "table": "keepers",
            "fk_column": "planted_by_id",
            "rename": {"planted_by": "name"},
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["extracted_rows_added"] == 1

    db = _db(ds_extract)
    assert [row["name"] for row in db["keepers"].rows] == [
        "Port",
        "DPW",
        "Private",
        "Friends",
    ]
    assert {
        (key.column, key.other_table, key.other_column)
        for key in db["trees"].foreign_keys
    } == {("caretaker_id", "keepers", "id"), ("planted_by_id", "keepers", "id")}
    assert list(db["trees"].rows_where("id = 3")) == [
        {
            "id": 3,
            "address": "3 Oak St",
            "common_name": "Ginkgo",
            "latin_name": "Ginkgo biloba",
            "caretaker_id": 2,
            "planted_by_id": 4,
        }
    ]


async def test_extract_into_existing_table_problems(ds_extract):
    db = _db(ds_extract)
    db["sizes"].insert_all([{"id": 1, "name": 1}], pk="id")
    db["sizes"].create_index(["name"], unique=True)
    body = {"columns": ["caretaker"], "rename": {"caretaker": "name"}}

    different_type = await _extract(
        ds_extract, dict(body, table="sizes"), confirm=False
    )
    assert different_type.json()["problems"] == [
        {
            "field": "rename",
            "message": "caretaker and sizes.name are different types of column",
        }
    ]


@pytest.mark.parametrize(
    "index_sql",
    (
        None,
        "create index other_name on other (name)",
        "create unique index other_name on other (name) where name is not null",
        "create unique index other_name on other (name collate nocase)",
        "create unique index other_name on other (name, id)",
        "create unique index other_name on other (lower(name))",
    ),
)
async def test_extract_into_existing_table_needs_a_unique_index(ds_extract, index_sql):
    db = _db(ds_extract)
    if index_sql:
        db.execute(index_sql)
        db.conn.commit()
    before = db.schema
    body = {"columns": ["caretaker"], "table": "other", "rename": {"caretaker": "name"}}
    message = (
        "other needs a unique index on name before values can be extracted into it"
    )

    preview = await _extract(ds_extract, body, confirm=False)
    assert preview.json()["can_extract"] is False
    assert preview.json()["problems"] == [{"field": "table", "message": message}]
    assert preview.json()["new_row_count"] is None

    response = await _extract(ds_extract, body)
    assert response.status_code == 400
    assert response.json()["errors"] == [message]
    assert _db(ds_extract).schema == before


async def test_extract_into_existing_table_with_a_unique_index(ds_extract):
    # A unique index under any name will do, and no second one is added
    body = {
        "columns": ["caretaker"],
        "table": "owners",
        "rename": {"caretaker": "name"},
    }
    response = await _extract(ds_extract, body)
    assert response.status_code == 200, response.text
    db = _db(ds_extract)
    assert [index.name for index in db["owners"].indexes] == ["owners_name"]
    assert [row["name"] for row in db["owners"].rows] == ["DPW", "Private"]


async def test_extract_into_existing_table_needs_insert_row(ds_extract):
    response = await _extract(
        ds_extract,
        {"columns": ["caretaker"], "table": "keepers", "rename": {"caretaker": "name"}},
        permissions=("vt", "at", "ct"),
    )
    assert response.status_code == 403
    assert response.json() == error_body(
        ["Permission denied: need insert-row for keepers"], 403
    )


async def test_extract_lists_tables_to_extract_into(ds_extract):
    path = "/data/trees/-/extract-columns"
    response = await ds_extract.client.get(
        path, headers=_headers(write_token(ds_extract))
    )
    assert response.status_code == 200, response.text
    # Only tables with a primary key called id and a unique key to match
    # values against, and not the table itself
    name_column = [{"name": "name", "type": "TEXT", "kind": "str"}]
    assert response.json() == {
        "ok": True,
        "can_create_table": True,
        "column_kinds": {
            "id": "int",
            "address": "str",
            "common_name": "str",
            "latin_name": "str",
            "caretaker": "str",
        },
        "tables": [
            {"name": "keepers", "columns": name_column, "unique_keys": [["name"]]},
            {"name": "owners", "columns": name_column, "unique_keys": [["name"]]},
        ],
    }
    # Only tables the actor can view and insert into
    token = "dstok_{}".format(
        ds_extract.sign(
            {
                "a": "root",
                "token": "dstok",
                "t": int(time.time()),
                "_r": {
                    "a": ["at"],
                    "r": {
                        "data": {
                            "trees": ["vt"],
                            "keepers": ["vt", "ir"],
                            "owners": ["ir"],
                        }
                    },
                },
            },
            namespace="token",
        )
    )
    limited = await ds_extract.client.get(path, headers=_headers(token))
    assert limited.status_code == 200, limited.text
    assert limited.json()["can_create_table"] is False
    assert [table["name"] for table in limited.json()["tables"]] == ["keepers"]

    denied = await ds_extract.client.get(
        path, headers=_headers(write_token(ds_extract, permissions=["ir"]))
    )
    assert denied.status_code == 403


@pytest.mark.parametrize(
    "can_alter,can_create,insert_on,show_extract",
    [
        (True, True, "database", True),
        (False, True, "database", False),
        (True, False, "database", False),
        (True, True, None, False),
        (True, True, "trees", False),
        (True, True, "keepers", False),
    ],
)
async def test_extract_ui_permissions(
    ds_extract, can_alter, can_create, insert_on, show_extract
):
    restrictions = (
        TokenRestrictions()
        .allow_all("view-instance")
        .allow_database("data", "view-database")
        .allow_all("view-table")
    )
    if can_alter:
        restrictions.allow_resource("data", "trees", "alter-table")
    if can_create:
        restrictions.allow_database("data", "create-table")
    if insert_on == "database":
        restrictions.allow_database("data", "insert-row")
    elif insert_on:
        restrictions.allow_resource("data", insert_on, "insert-row")
    token = await ds_extract.create_token(
        "root", restrictions=restrictions, handler="signed"
    )
    page = await ds_extract.client.get("/data/trees", headers=_headers(token))
    assert page.status_code == 200, page.text
    assert ('data-table-action="alter-table"' in page.text) is can_alter
    assert ('"alterTable"' in page.text) is can_alter
    assert ('data-table-action="extract-columns"' in page.text) is show_extract
    assert ('"extractColumns"' in page.text) is show_extract

    targets = await ds_extract.client.get(
        "/data/trees/-/extract-columns", headers=_headers(token)
    )
    if not can_alter:
        assert targets.status_code == 403
        return
    assert targets.status_code == 200, targets.text
    assert targets.json()["can_create_table"] is show_extract
    if insert_on == "keepers":
        # A writable existing table is still available through the API.
        assert [t["name"] for t in targets.json()["tables"]] == ["keepers"]


async def test_extract_table_action_and_page_data(ds_extract):
    cookies = {"ds_actor": ds_extract.client.actor_cookie({"id": "root"})}
    response = await ds_extract.client.get("/data/trees", cookies=cookies)
    assert response.status_code == 200
    assert 'data-table-action="extract-columns"' in response.text
    assert '"extractColumns"' in response.text
    assert '"/data/trees/-/extract-columns"' in response.text
    assert "edit-tools-extract.js" in response.text

    html = BeautifulSoup(response.text, "html.parser")
    loader = html.select_one("script[data-edit-tools-extract-src]")
    css_url = loader.get("data-edit-tools-extract-css")
    assert css_url
    assert html.find("link", href=css_url) is None
    styles = await ds_extract.client.get(css_url)
    assert styles.status_code == 200
    assert styles.headers["content-type"].startswith("text/css")
    assert "dialog.extract-dialog" in styles.text
    global_styles = await ds_extract.client.get(ds_extract.urls.static("app.css"))
    assert global_styles.status_code == 200
    assert "dialog.extract-dialog" not in global_styles.text

    anonymous = await ds_extract.client.get("/data/trees")
    assert 'data-table-action="extract-columns"' not in anonymous.text
    assert '"extractColumns"' not in anonymous.text

    immutable = await ds_extract.client.get("/immutable/trees", cookies=cookies)
    assert 'data-table-action="extract-columns"' not in immutable.text
