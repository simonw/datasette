from datasette.app import Datasette
from datasette.database import QueryInterrupted


async def test_autocomplete_single_pk_exact_match_and_label_order():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("autocomplete_single")
    await db.execute_write_script("""
        create table people (
            id integer primary key,
            name text
        );
        insert into people (id, name) values
            (2, 'Longer non-label pk match'),
            (20, '2'),
            (21, '22'),
            (200, 'A'),
            (3, 'A label containing 2');
        """)

    response = await ds.client.get("/autocomplete_single/people/-/autocomplete?q=2")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "rows": [
            {"pks": {"id": 2}, "path": "2", "label": "Longer non-label pk match"},
            {"pks": {"id": 20}, "path": "20", "label": "2"},
            {"pks": {"id": 21}, "path": "21", "label": "22"},
            {"pks": {"id": 3}, "path": "3", "label": "A label containing 2"},
            {"pks": {"id": 200}, "path": "200", "label": "A"},
        ],
    }


async def test_autocomplete_blank_q_returns_no_results():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("autocomplete_blank")
    await db.execute_write_script("""
        create table people (
            id integer primary key,
            name text
        );
        insert into people (id, name) values
            (1, 'Alice'),
            (2, 'Bob');
        """)

    response = await ds.client.get("/autocomplete_blank/people/-/autocomplete?q=")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "rows": []}

    response = await ds.client.get("/autocomplete_blank/people/-/autocomplete")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "rows": []}


async def test_autocomplete_invalid_initial(ds_client):
    response = await ds_client.get(
        "/fixtures/facet_cities/-/autocomplete?_initial=maybe"
    )
    assert response.status_code == 400
    assert "_initial" in response.json()["error"]


async def test_autocomplete_initial_returns_latest_rows():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("autocomplete_initial")
    await db.execute_write_script("""
        create table people (
            id integer primary key,
            name text
        );
        insert into people (id, name) values
            (1, 'Alice'),
            (2, 'Bob'),
            (3, 'Cleo');
        """)

    response = await ds.client.get(
        "/autocomplete_initial/people/-/autocomplete?_initial=1"
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "rows": [
            {"pks": {"id": 3}, "path": "3", "label": "Cleo"},
            {"pks": {"id": 2}, "path": "2", "label": "Bob"},
            {"pks": {"id": 1}, "path": "1", "label": "Alice"},
        ],
    }

    response = await ds.client.get(
        "/autocomplete_initial/people/-/autocomplete?q=&_initial=1"
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "rows": [
            {"pks": {"id": 3}, "path": "3", "label": "Cleo"},
            {"pks": {"id": 2}, "path": "2", "label": "Bob"},
            {"pks": {"id": 1}, "path": "1", "label": "Alice"},
        ],
    }


async def test_autocomplete_escapes_like_characters():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("autocomplete_escape")
    await db.execute_write_script("""
        create table tags (
            id integer primary key,
            name text
        );
        insert into tags (id, name) values
            (1, '100% real'),
            (2, '100X real'),
            (3, '100 percent real');
        """)

    response = await ds.client.get("/autocomplete_escape/tags/-/autocomplete?q=100%25")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "rows": [
            {"pks": {"id": 1}, "path": "1", "label": "100% real"},
        ],
    }


async def test_autocomplete_compound_pk_searches_all_pk_columns():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("autocomplete_compound")
    await db.execute_write_script("""
        create table places (
            country text,
            code text,
            name text,
            primary key (country, code)
        );
        insert into places (country, code, name) values
            ('us', 'ca', 'California'),
            ('ca', 'bc', 'British Columbia'),
            ('mx', 'ca', 'Campeche'),
            ('zz', 'zz', 'Nothing');
        """)

    response = await ds.client.get("/autocomplete_compound/places/-/autocomplete?q=ca")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "rows": [
            {
                "pks": {"country": "mx", "code": "ca"},
                "path": "mx,ca",
                "label": "Campeche",
            },
            {
                "pks": {"country": "us", "code": "ca"},
                "path": "us,ca",
                "label": "California",
            },
            {
                "pks": {"country": "ca", "code": "bc"},
                "path": "ca,bc",
                "label": "British Columbia",
            },
        ],
    }


async def test_autocomplete_primary_key_called_label():
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "autocomplete_label_pk": {
                    "tables": {"things": {"label_column": "name"}}
                }
            }
        },
    )
    db = ds.add_memory_database("autocomplete_label_pk")
    await db.execute_write_script("""
        create table things (
            label text primary key,
            name text
        );
        insert into things (label, name) values
            ('abc', 'Display value'),
            ('def', 'Other value');
        """)

    response = await ds.client.get("/autocomplete_label_pk/things/-/autocomplete?q=abc")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "rows": [
            {"pks": {"label": "abc"}, "path": "abc", "label": "Display value"},
        ],
    }


async def test_autocomplete_timeout_uses_prefix_fallback(monkeypatch):
    ds = Datasette(
        memory=True,
        config={
            "databases": {
                "autocomplete_timeout": {"tables": {"things": {"label_column": "name"}}}
            }
        },
        settings={
            "num_sql_threads": 1,
        },
    )
    db = ds.add_memory_database("autocomplete_timeout")
    await db.execute_write_script("""
        create table things (
            id text primary key,
            name text
        );
        insert into things (id, name) values
            ('other-000001', 'item-1999 label-only match');
        """)

    def insert_rows(conn):
        conn.executemany(
            "insert into things (id, name) values (?, ?)",
            ((f"item-1999{i:02d}", f"name 1999{i:02d}") for i in range(12)),
        )

    await db.execute_write_fn(insert_rows)

    original_execute = db.execute
    timeout_was_simulated = False

    async def execute_with_simulated_timeout(sql, params=None, *args, **kwargs):
        nonlocal timeout_was_simulated
        if (
            not timeout_was_simulated
            and isinstance(params, dict)
            and params.get("q") == "item-1999"
            and "prefix_end" not in params
        ):
            timeout_was_simulated = True
            raise QueryInterrupted(Exception("interrupted"), sql, params)
        return await original_execute(sql, params, *args, **kwargs)

    monkeypatch.setattr(db, "execute", execute_with_simulated_timeout)

    response = await ds.client.get(
        "/autocomplete_timeout/things/-/autocomplete?q=item-1999"
    )

    assert response.status_code == 200
    assert timeout_was_simulated
    data = response.json()
    assert data == {
        "ok": True,
        "rows": [
            {
                "pks": {"id": f"item-1999{i:02d}"},
                "path": f"item-1999{i:02d}",
                "label": f"name 1999{i:02d}",
            }
            for i in range(10)
        ],
    }
