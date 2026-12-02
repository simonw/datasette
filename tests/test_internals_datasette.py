"""
Tests for the datasette.app.Datasette class
"""

import asyncio
import dataclasses
import hashlib
import importlib
import json
import os
import re
import sqlite3
import time

import pytest
from itsdangerous import BadSignature

from datasette import Context
from datasette.app import Database, Datasette, ResourcesSQL
from datasette.database import DatasetteClosedError
from datasette.resources import DatabaseResource
from datasette.utils import PrefixedUrlString
from datasette.utils.asgi import Request


@pytest.fixture
def datasette(ds_client):
    return ds_client.ds


def test_get_database(datasette):
    db = datasette.get_database("fixtures")
    assert db.name == "fixtures"
    with pytest.raises(KeyError):
        datasette.get_database("missing")


def test_get_database_no_argument(datasette):
    # Returns the first available database:
    db = datasette.get_database()
    assert db.name == "fixtures"


@pytest.mark.parametrize("value", ["hello", 123, {"key": "value"}])
@pytest.mark.parametrize("namespace", [None, "two"])
def test_sign_unsign(datasette, value, namespace):
    extra_args = [namespace] if namespace else []
    signed = datasette.sign(value, *extra_args)
    assert value != signed
    assert value == datasette.unsign(signed, *extra_args)
    with pytest.raises(BadSignature):
        datasette.unsign(signed[:-1] + ("!" if signed[-1] != "!" else ":"))


@pytest.mark.parametrize(
    "setting,expected",
    (
        ("base_url", "/"),
        ("max_stream_mb", 100),
        ("default_allow_stream", True),
        # Previous names for those two settings still work
        ("max_csv_mb", 100),
        ("allow_csv_stream", True),
    ),
)
def test_datasette_setting(datasette, setting, expected):
    assert datasette.setting(setting) == expected


def _setup_static_app_root(tmp_path, monkeypatch, filename, content):
    app_module = importlib.import_module("datasette.app")
    app_root = tmp_path / "app-root"
    static_path = app_root / "datasette" / "static"
    static_path.mkdir(parents=True)
    asset_path = static_path / filename
    asset_path.write_bytes(content)
    monkeypatch.setattr(app_module, "app_root", app_root)
    return asset_path


async def test_static_template_function_hashes_core_asset(tmp_path, monkeypatch):
    _setup_static_app_root(tmp_path, monkeypatch, "demo.js", b"const demo = true;")
    ds = Datasette()
    template = ds.get_jinja_environment().from_string("{{ static('demo.js') }}")
    expected_hash = hashlib.sha256(b"const demo = true;").hexdigest()[:12]

    assert await template.render_async() == f"/-/static/demo.js?_hash={expected_hash}"
    assert isinstance(ds.static("demo.js"), PrefixedUrlString)


def test_static_hash_cached_when_cache_headers_enabled(tmp_path, monkeypatch):
    asset_path = _setup_static_app_root(tmp_path, monkeypatch, "demo.js", b"let a = 1;")
    ds = Datasette(cache_headers=True)
    first_url = ds.static("demo.js")

    asset_path.write_bytes(b"let a = 2;")

    assert ds.static("demo.js") == first_url


def test_static_hash_recalculated_when_cache_headers_disabled(tmp_path, monkeypatch):
    asset_path = _setup_static_app_root(tmp_path, monkeypatch, "demo.js", b"let a = 1;")
    ds = Datasette(cache_headers=False)
    first_url = ds.static("demo.js")

    asset_path.write_bytes(b"let a = 2;")

    expected_hash = hashlib.sha256(b"let a = 2;").hexdigest()[:12]
    assert ds.static("demo.js") == f"/-/static/demo.js?_hash={expected_hash}"
    assert ds.static("demo.js") != first_url


def test_static_hashes_mounted_static_file(tmp_path):
    static_path = tmp_path / "static-files"
    static_path.mkdir()
    asset_path = static_path / "styles.css"
    asset_path.write_bytes(b"body { color: black; }")
    ds = Datasette(static_mounts=[("assets", str(static_path))])
    expected_hash = hashlib.sha256(b"body { color: black; }").hexdigest()[:12]

    assert ds.static("styles.css", mount="assets") == (
        f"/assets/styles.css?_hash={expected_hash}"
    )

    ds._settings["base_url"] = "/prefix/"
    assert ds.static("styles.css", mount="assets") == (
        f"/prefix/assets/styles.css?_hash={expected_hash}"
    )


def test_static_hashes_plugin_static_file(tmp_path, monkeypatch):
    plugin_static_path = tmp_path / "plugin-static"
    plugin_static_path.mkdir()
    asset_path = plugin_static_path / "plugin.js"
    asset_path.write_bytes(b"console.log('plugin');")
    app_module = importlib.import_module("datasette.app")
    monkeypatch.setattr(
        app_module,
        "get_plugins",
        lambda: [
            {
                "name": "datasette-cluster-map",
                "static_path": str(plugin_static_path),
                "templates_path": None,
            }
        ],
    )
    ds = Datasette()
    expected_hash = hashlib.sha256(b"console.log('plugin');").hexdigest()[:12]

    assert ds.static("plugin.js", plugin="datasette_cluster_map") == (
        f"/-/static-plugins/datasette_cluster_map/plugin.js?_hash={expected_hash}"
    )


def _sha(content):
    return hashlib.sha256(content).hexdigest()[:12]


def test_import_map(tmp_path, monkeypatch):
    core_static = _setup_static_app_root(
        tmp_path, monkeypatch, "modal.js", b"export {};"
    ).parent
    (core_static / "app.css").write_bytes(b"body {}")
    (core_static / "favicon.png").write_bytes(b"png")
    plugin_static_path = tmp_path / "plugin-static"
    (plugin_static_path / "lib").mkdir(parents=True)
    (plugin_static_path / "map.js").write_bytes(b"import './lib/util.js';")
    (plugin_static_path / "lib" / "util.js").write_bytes(b"export {};")
    (plugin_static_path / "README.md").write_bytes(b"Not in the map")
    app_module = importlib.import_module("datasette.app")
    monkeypatch.setattr(
        app_module,
        "get_plugins",
        lambda: [
            {
                "name": "datasette-cluster-map",
                "static_path": str(plugin_static_path),
                "templates_path": None,
            },
            {"name": "no-static", "static_path": None, "templates_path": None},
        ],
    )
    ds = Datasette()
    ds._settings["base_url"] = "/prefix/"
    plugin_urls = "/prefix/-/static-plugins/datasette-cluster-map/"
    underscore_urls = "/prefix/-/static-plugins/datasette_cluster_map/"
    map_js = plugin_urls + "map.js?_hash=" + _sha(b"import './lib/util.js';")
    util_js = plugin_urls + "lib/util.js?_hash=" + _sha(b"export {};")
    assert ds.import_map() == {
        "imports": {
            "datasette/app.css": "/prefix/-/static/app.css?_hash=" + _sha(b"body {}"),
            "datasette/modal.js": "/prefix/-/static/modal.js?_hash="
            + _sha(b"export {};"),
            "datasette-cluster-map/lib/util.js": util_js,
            plugin_urls + "lib/util.js": util_js,
            underscore_urls + "lib/util.js": util_js,
            "datasette-cluster-map/map.js": map_js,
            plugin_urls + "map.js": map_js,
            underscore_urls + "map.js": map_js,
        }
    }


def test_import_map_cached_when_cache_headers_enabled(tmp_path, monkeypatch):
    asset_path = _setup_static_app_root(tmp_path, monkeypatch, "demo.js", b"let a = 1;")
    ds = Datasette(cache_headers=True)
    first = ds.import_map()
    asset_path.write_bytes(b"let a = 2;")
    assert ds.import_map() == first
    # Without cache headers the map always has the latest hashes
    ds = Datasette(cache_headers=False)
    assert ds.import_map()["imports"]["datasette/demo.js"].endswith(_sha(b"let a = 2;"))


async def test_import_map_on_every_page():
    ds = Datasette()
    response = await ds.client.get("/")
    match = re.search(
        r'<script type="importmap">(.*?)</script>', response.text, re.DOTALL
    )
    assert json.loads(match.group(1)) == ds.import_map()
    # It comes before any other script, so every module can use it
    assert response.text.index("<script") == match.start()


def test_static_rejects_plugin_and_mount():
    ds = Datasette()
    with pytest.raises(ValueError):
        ds.static("styles.css", plugin="datasette_cluster_map", mount="assets")


def test_static_rejects_path_traversal(tmp_path, monkeypatch):
    _setup_static_app_root(tmp_path, monkeypatch, "demo.js", b"")
    ds = Datasette()

    with pytest.raises(ValueError, match="cannot escape static root"):
        ds.static("../secret.js")


async def test_datasette_constructor():
    ds = Datasette()
    databases = (await ds.client.get("/-/databases.json")).json()["databases"]
    assert databases == [
        {
            "name": "_memory",
            "route": "_memory",
            "path": None,
            "size": 0,
            "is_mutable": False,
            "is_memory": True,
            "hash": None,
        }
    ]


async def test_num_sql_threads_zero():
    ds = Datasette([], memory=True, settings={"num_sql_threads": 0})
    ds.root_enabled = True
    db = ds.add_database(Database(ds, memory_name="test_num_sql_threads_zero"))
    await db.execute_write("create table t(id integer primary key)")
    await db.execute_write("insert into t (id) values (1)")
    response = await ds.client.get("/-/threads.json", actor={"id": "root"})
    assert response.json() == {"ok": True, "num_threads": 0, "threads": []}
    response2 = await ds.client.get("/test_num_sql_threads_zero/t.json?_shape=array")
    assert response2.json() == [{"id": 1}]


ROOT = {"id": "root"}
ALLOW_ROOT = {"allow": {"id": "root"}}


@pytest.mark.parametrize(
    "actor,config,action,resource,should_allow,expected_private",
    (
        (None, ALLOW_ROOT, "view-instance", None, False, False),
        (ROOT, ALLOW_ROOT, "view-instance", None, True, True),
        (
            None,
            {"databases": {"_memory": ALLOW_ROOT}},
            "view-database",
            DatabaseResource(database="_memory"),
            False,
            False,
        ),
        (
            ROOT,
            {"databases": {"_memory": ALLOW_ROOT}},
            "view-database",
            DatabaseResource(database="_memory"),
            True,
            True,
        ),
        # Check private is false for non-protected instance check
        (
            ROOT,
            {"allow": True},
            "view-instance",
            None,
            True,
            False,
        ),
    ),
)
async def test_datasette_check_visibility(
    actor, config, action, resource, should_allow, expected_private
):
    ds = Datasette([], memory=True, config=config)
    await ds.invoke_startup()
    visible, private = await ds.check_visibility(
        actor, action=action, resource=resource
    )
    assert visible == should_allow
    assert private == expected_private


async def test_datasette_render_template_no_request():
    # https://github.com/simonw/datasette/issues/1849
    ds = Datasette(memory=True)
    await ds.invoke_startup()
    rendered = await ds.render_template("error.html")
    assert "Error " in rendered


async def test_datasette_render_template_with_dataclass():
    @dataclasses.dataclass
    class ExampleContext(Context):
        title: str
        status: int
        error: str

    context = ExampleContext(title="Hello", status=200, error="Error message")
    ds = Datasette(memory=True)
    await ds.invoke_startup()
    rendered = await ds.render_template("error.html", context)
    assert "<h1>Hello</h1>" in rendered
    assert "Error message" in rendered


def test_datasette_error_if_string_not_list(tmpdir):
    # https://github.com/simonw/datasette/issues/1985
    db_path = str(tmpdir / "data.db")
    with pytest.raises(ValueError):
        Datasette(db_path)


async def test_get_action(ds_client):
    ds = ds_client.ds
    for name_or_abbr in (
        "vi",
        "view-instance",
        "vt",
        "view-table",
        "sct",
        "set-column-type",
    ):
        action = ds.get_action(name_or_abbr)
        if "-" in name_or_abbr:
            assert action.name == name_or_abbr
        else:
            assert action.abbr == name_or_abbr
    # And test None return for missing action
    assert ds.get_action("missing-permission") is None


async def test_apply_metadata_json():
    ds = Datasette(
        metadata={
            "databases": {
                "legislators": {
                    "tables": {"offices": {"summary": "office address or sumtin"}},
                    "queries": {
                        "millennial_representatives": {
                            "summary": "Social media accounts for current legislators"
                        }
                    },
                }
            },
            "weird_instance_value": {"nested": [1, 2, 3]},
        },
    )
    await ds.invoke_startup()
    assert (await ds.client.get("/")).status_code == 200
    value = (await ds.get_instance_metadata()).get("weird_instance_value")
    assert value == '{"nested": [1, 2, 3]}'


async def test_allowed_resources_sql(datasette):
    result = await datasette.allowed_resources_sql(
        action="view-table",
        actor=None,
    )
    assert isinstance(result, ResourcesSQL)
    assert "all_rules AS" in result.sql
    assert result.params["action"] == "view-table"


async def test_datasette_close_closes_all_databases_and_executor():
    ds = Datasette(memory=True)
    await ds.invoke_startup()
    # Confirm internal DB has write machinery running
    assert ds._internal_database._write_thread is not None
    assert ds._internal_database._write_thread.is_alive()
    temp_path = ds._internal_database.path
    assert os.path.exists(temp_path)
    executor = ds.executor
    ds.close()
    # Executor is shut down
    assert executor._shutdown
    # All attached Database instances are closed
    for db in ds.databases.values():
        assert db._closed
    assert ds._internal_database._closed
    # Temp internal DB file is unlinked
    assert not os.path.exists(temp_path)


async def test_datasette_close_is_idempotent():
    ds = Datasette(memory=True)
    await ds.invoke_startup()
    ds.close()
    # Second call should be a no-op
    ds.close()


async def test_datasette_close_raises_on_use():
    ds = Datasette(memory=True)
    await ds.invoke_startup()
    ds.close()
    with pytest.raises(DatasetteClosedError):
        await ds.get_internal_database().execute("select 1")


async def _datasette_with_sleeping_execute(tmp_path, sleep_ms=200):
    db_path = tmp_path / "data.db"
    internal_path = tmp_path / "internal.db"
    sqlite3.connect(db_path).close()
    ds = Datasette([str(db_path)], internal=str(internal_path))
    loop = asyncio.get_running_loop()
    sql_started = asyncio.Event()
    original_prepare_connection = ds._prepare_connection

    def prepare_connection(conn, name):
        original_prepare_connection(conn, name)

        def sleep_ms(ms):
            loop.call_soon_threadsafe(sql_started.set)
            time.sleep(ms / 1000)
            return ms

        conn.create_function("sleep_ms", 1, sleep_ms)

    ds._prepare_connection = prepare_connection
    task = asyncio.create_task(
        ds.get_database().execute(
            f"select sleep_ms({sleep_ms})", custom_time_limit=1000
        )
    )
    await asyncio.wait_for(sql_started.wait(), timeout=5)
    return ds, task


async def test_datasette_close_waits_for_in_flight_execute(tmp_path):
    ds, task = await _datasette_with_sleeping_execute(tmp_path)
    ds.close()
    results = await task
    assert [tuple(row) for row in results.rows] == [(200,)]


async def test_datasette_close_waits_for_cancelled_in_flight_execute(tmp_path):
    ds, task = await _datasette_with_sleeping_execute(tmp_path)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    ds.close()


async def test_asgi_lifespan_shutdown_closes_datasette():
    ds = Datasette(memory=True)
    app = ds.app()
    # Drive an ASGI lifespan: startup, then shutdown.
    messages_sent = []
    inbox = [
        {"type": "lifespan.startup"},
        {"type": "lifespan.shutdown"},
    ]

    async def receive():
        return inbox.pop(0)

    async def send(message):
        messages_sent.append(message)

    await app({"type": "lifespan"}, receive, send)
    assert {"type": "lifespan.startup.complete"} in messages_sent
    assert {"type": "lifespan.shutdown.complete"} in messages_sent
    assert ds._closed


async def test_datasette_close_continues_past_db_error():
    # If one Database raises during close(), the others still get closed.
    ds = Datasette(memory=True)
    await ds.invoke_startup()

    class Boom(Database):
        def close(self):
            raise RuntimeError("boom")

    ds.add_database(Boom(ds, is_memory=True), name="bad")
    good = ds.add_database(Database(ds, is_memory=True), name="good")
    with pytest.raises(RuntimeError, match="boom"):
        ds.close()
    assert good._closed
    assert ds._internal_database._closed


async def test_datasette_render_template_dataclass_values_not_deep_copied():
    # display_rows can contain values like sqlite3.Row that cannot be
    # deep-copied, so render_template must convert Context dataclasses
    # shallowly - https://github.com/simonw/datasette/issues/2127
    class RefusesDeepCopy:
        def __deepcopy__(self, memo):
            raise RuntimeError("deepcopy not supported")

        def __str__(self):
            return "shallow-copied-value"

    @dataclasses.dataclass
    class ExampleContext(Context):
        title: str
        status: int
        error: RefusesDeepCopy

    context = ExampleContext(title="Hello", status=200, error=RefusesDeepCopy())
    ds = Datasette(memory=True)
    await ds.invoke_startup()
    rendered = await ds.render_template("error.html", context)
    assert "shallow-copied-value" in rendered


async def test_resolve_row_row_pk_values():
    ds = Datasette()
    db = ds.add_memory_database("test_resolve_row_row_pk_values")
    await db.execute_write_script("""
        create table typed (id integer primary key, name text);
        insert into typed values (1, 'one');
        create table compound (a integer, b text, primary key (a, b));
        insert into compound values (2, 'x');
        create table no_pk (name text);
        insert into no_pk values ('row');
        """)
    for table, pks, expected_pk_values, expected_row_pk_values in (
        ("typed", "1", ["1"], [1]),
        ("compound", "2,x", ["2", "x"], [2, "x"]),
        ("no_pk", "1", ["1"], [1]),
    ):
        request = Request.fake(
            f"/{db.name}/{table}/{pks}",
            url_vars={"database": db.name, "table": table, "pks": pks},
        )
        resolved = await ds.resolve_row(request)
        assert resolved.pk_values == expected_pk_values
        assert resolved.row_pk_values == expected_row_pk_values
