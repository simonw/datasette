import base64
import json
import re
import socket
import subprocess
import sys
import time
import urllib.parse

import httpx2
import pytest

from datasette.fixtures import write_fixture_database
from datasette.utils.sqlite import sqlite3

PNG_1X1_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
)


def find_free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_server(process, url, timeout=30):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            raise AssertionError(
                "Datasette server exited early\n"
                f"stdout:\n{stdout}\n"
                f"stderr:\n{stderr}"
            )
        try:
            response = httpx2.get(url, timeout=1.0)
            if response.status_code < 500:
                return
            last_error = f"HTTP {response.status_code}: {response.text[:200]}"
        except httpx2.HTTPError as ex:
            last_error = repr(ex)
        time.sleep(0.1)
    if process.poll() is None:
        process.terminate()
        try:
            stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
    else:
        stdout, stderr = process.communicate()
    raise AssertionError(
        f"Timed out waiting for {url}: {last_error}\n"
        f"stdout:\n{stdout}\n"
        f"stderr:\n{stderr}"
    )


@pytest.fixture
def datasette_server(tmp_path):
    yield from _datasette_server(tmp_path)


@pytest.fixture
def datasette_server_drop_table(tmp_path):
    # The same, with permission to drop any table in the data database
    yield from _datasette_server(tmp_path, {"drop-table": True})


@pytest.fixture
def datasette_server_set_label_column(tmp_path):
    # The same, with permission to set the label column of any table in the
    # data database
    yield from _datasette_server(tmp_path, {"set-label-column": True})


def _datasette_server(tmp_path, data_permissions=None):
    fixtures_db_path = tmp_path / "fixtures.db"
    write_fixture_database(str(fixtures_db_path))
    data_db_path = tmp_path / "data.db"
    write_playwright_database(str(data_db_path))
    config_path = tmp_path / "datasette.json"
    write_playwright_config(config_path, data_permissions)
    plugins_dir = tmp_path / "plugins"
    write_playwright_plugin(plugins_dir)
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(fixtures_db_path),
            str(data_db_path),
            "--config",
            str(config_path),
            "--plugins-dir",
            str(plugins_dir),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--setting",
            "num_sql_threads",
            "1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@pytest.fixture(scope="module")
def name_collision_server(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("name-collisions")
    db_paths = []
    for database in ("data", "tag", "swatch", "table"):
        db_path = tmp_path / f"{database}.db"
        db_paths.append(str(db_path))
        conn = sqlite3.connect(db_path)
        try:
            tables = ["items"]
            if database == "data":
                tables += [
                    "create-column-headings",
                    "alter-column-headings",
                    "create-column-label",
                    "alter-column-label",
                    "create-icon-button",
                    "alter-icon-button",
                    "wrapper",
                    "tools",
                    "schema",
                    "row-toolbar",
                    "count",
                ]
            for table in tables:
                conn.execute(f'create table "{table}" (id integer primary key)')
                conn.executemany(
                    f'insert into "{table}" values (?)',
                    ((n,) for n in range(1, 10003 if table == "count" else 51)),
                )
            conn.commit()
        finally:
            conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "data": {
                        "queries": {
                            name: {"sql": "select * from items"}
                            for name in (
                                "row-detail",
                                "card-sql",
                                "row",
                                "cards",
                                "list-filters",
                            )
                        }
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            *db_paths,
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--setting",
            "num_sql_threads",
            "1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def write_playwright_database(db_path):
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table count_numbers (id integer primary key);
        with recursive sequence(id) as (
            select 1 union all select id + 1 from sequence where id < 10002
        )
        insert into count_numbers select id from sequence;
        create table projects (
            id integer primary key,
            title text not null,
            metadata text,
            logo text,
            notes text,
            score integer default 5
        );
        create table defaults_demo (
            id integer primary key,
            created_ms integer default (CAST((julianday('now') - 2440587.5) * 86400000 AS INTEGER))
        );
        create table binary_files (
            id integer primary key,
            name text not null,
            data blob
        );
        create table bulk_defaults (
            id integer primary key,
            title text not null,
            status text not null default 'todo',
            score integer default 5
        );
        create table upsert_items (
            id text primary key,
            title text,
            metadata text
        );
        insert into projects (title, metadata, logo, notes, score) values
            (
                'Build Datasette',
                '{"ok": true}',
                'asset-original',
                'Initial notes',
                5
            );
        insert into upsert_items (id, title, metadata) values
            ('existing', 'Existing title', '{"old": true}');
        create table long_notes (
            id integer primary key,
            title text,
            body text
        );
        create table stats_demo (
            id integer primary key,
            score integer,
            city text
        );
        create table drop_demo (id integer primary key, name text);
        insert into drop_demo (name) values ('one'), ('two');
        with recursive sequence(n) as (
            select 1 union all select n + 1 from sequence where n < 20
        )
        insert into stats_demo (score, city)
        select
            n,
            case
                when n <= 8 then 'London'
                when n <= 13 then 'Paris'
                when n <= 15 then ''
                when n <= 17 then null
                else 'Oslo'
            end
        from sequence;
        -- score_expr has no type affinity, so filtering it on a string
        -- parameter would compare integers against text
        create view stats_demo_view as
            select id, score + 0 as score_expr, city from stats_demo;
        -- Table and column names that match names used inside the column
        -- statistics queries
        create table stats (id integer primary key, vals integer, bucket text);
        insert into stats (vals, bucket) values
            (0, '2020-01-01'), (1, '2020-02-01'), (2, '2020-03-01'),
            (3, '2021-01-01'), (4, '2021-02-01'), (5, '2021-03-01'),
            (6, '2022-01-01'), (7, '2022-02-01'), (8, '2022-03-01'),
            (9, '2022-04-01');
        create table positions (id integer primary key);
        insert into positions (id) values (2), (3), (4), (5), (6), (7);
        """)
        conn.execute(
            "insert into long_notes (title, body) values (?, ?)",
            ("Long", "\n".join(f"Line {i} of a long note" for i in range(1, 13))),
        )
        conn.execute(
            "insert into long_notes (title, body) values (?, ?)",
            ("Short", "A short note"),
        )
        conn.execute(
            "insert into binary_files (name, data) values (?, ?)",
            ("Raw bytes", b"\x00\x01\x02\x03"),
        )
        conn.execute(
            "insert into binary_files (name, data) values (?, ?)",
            ("PNG image", PNG_1X1_BYTES),
        )
        conn.execute(
            "insert into binary_files (name, data) values (?, ?)",
            ("Null bytes", None),
        )
        conn.commit()
    finally:
        conn.close()


def write_playwright_config(config_path, data_permissions=None):
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "fixtures": {
                        "queries": {
                            "𝐜𝐢𝐭𝐢𝐞𝐬": "select id, name from facet_cities order by id limit 1;",
                            "long_sql_token": "select\n  '{}' as value".format(
                                "x" * 200
                            ),
                        },
                    },
                    "data": {
                        "queries": {
                            "project_titles": {
                                "title": "Project titles",
                                "sql": "select title from projects",
                            },
                            "project_by_title": {
                                "title": "Project by title",
                                "sql": "select * from projects where title = :title",
                            },
                        },
                        "permissions": {
                            "create-table": True,
                            "execute-write-sql": True,
                            "insert-row": True,
                            "set-column-type": True,
                            **(data_permissions or {}),
                        },
                        "tables": {
                            "projects": {
                                "label_column": "title",
                                "column_types": {
                                    "metadata": "json",
                                    "logo": "asset",
                                    "notes": "textarea",
                                },
                                "permissions": {
                                    "alter-table": True,
                                    "insert-row": True,
                                    "update-row": True,
                                    "delete-row": True,
                                },
                            },
                            "defaults_demo": {
                                "permissions": {
                                    "alter-table": True,
                                },
                            },
                            "binary_files": {
                                "label_column": "name",
                                "permissions": {
                                    "insert-row": True,
                                    "update-row": True,
                                    "delete-row": True,
                                },
                            },
                            "bulk_defaults": {
                                "permissions": {
                                    "insert-row": True,
                                },
                            },
                            "upsert_items": {
                                "permissions": {
                                    "insert-row": True,
                                    "update-row": True,
                                },
                            },
                            "drop_demo": {
                                "permissions": {
                                    "alter-table": True,
                                    "drop-table": True,
                                },
                            },
                        },
                    },
                },
            }
        ),
        "utf-8",
    )


def write_playwright_plugin(plugins_dir):
    plugins_dir.mkdir()
    (plugins_dir / "playwright_plugin.py").write_text(
        '''
from datasette import hookimpl
from datasette.column_types import ColumnType, SQLiteType


class AssetColumnType(ColumnType):
    name = "asset"
    description = "Demo asset picker"
    sqlite_types = (SQLiteType.TEXT,)


@hookimpl
def register_column_types(datasette):
    return [AssetColumnType]


@hookimpl
def register_output_renderer(datasette):
    from datasette.utils.asgi import Response

    def page(rows):
        return Response.html(f"<!DOCTYPE html><h1>{len(rows)} rows</h1>")

    return [
        # Returns a web page without saying so, like older plugins
        {"extension": "htmlpage", "render": page},
        {
            "extension": "chart",
            "render": page,
            "label": "Chart",
            "description": "Opens a chart of these rows",
            "is_webpage": True,
        },
        {
            "extension": "gz",
            "render": lambda: Response(
                body=b"\\x1f\\x8b", content_type="application/gzip"
            ),
            "label": "Gzipped data",
            "is_binary": True,
        },
    ]


@hookimpl
def extra_body_script():
    return {
        "module": True,
        "script": """
document.addEventListener("datasette_init", function (event) {
  event.detail.registerPlugin("playwright-jump-section", {
    version: "0.1",
    makeJumpSections() {
      return [
        {
          id: "agent-chat",
          render(node, context) {
            if (!context.navigationSearch || !context.input) {
              throw new Error("Expected navigation search context");
            }
            node.innerHTML = [
              '<section class="agent-jump-start">',
              '<button type="button" data-playwright-agent-chat>',
              'Start a new agent chat',
              '</button>',
              '</section>',
            ].join("");
            node.querySelector("button").addEventListener("click", function () {
              window.location.href = "/-/playwright-agent";
            });
          },
        },
      ];
    },
  });

  event.detail.registerPlugin("playwright-homepage-section", {
    version: "0.1",
    makeHomepageSections(context) {
      if (!context.container) {
        throw new Error("Expected homepage section context");
      }
      return [
        {
          id: "playwright-homepage",
          title: "Playwright section",
          render(node) {
            node.innerHTML =
              '<p data-playwright-homepage-section>Hello from a plugin</p>';
          },
        },
      ];
    },
  });

  event.detail.registerPlugin("playwright-asset-field", {
    version: "0.1",
    makeColumnField(context) {
      if (!context.columnType || context.columnType.type !== "asset") {
        return;
      }
      return {
        render(field) {
          const wrapper = document.createElement("div");
          wrapper.className = "playwright-asset-picker";
          wrapper.dataset.column = field.context.column;
          wrapper.dataset.database = field.context.database || "";
          wrapper.dataset.table = field.context.table || "";
          wrapper.dataset.tableUrl = field.context.tableUrl || "";
          wrapper.dataset.mode = field.context.mode || "";
          wrapper.dataset.columnType = field.context.columnType.type;

          field.input.type = "hidden";
          const value = document.createElement("span");
          value.className = "playwright-asset-value";
          const button = document.createElement("button");
          button.type = "button";
          button.className = "playwright-asset-select";
          button.textContent = "Use demo asset";

          function sync() {
            value.textContent = field.getValue() || "No asset selected";
          }

          button.addEventListener("click", function () {
            field.setValue("asset-from-plugin");
            sync();
          });

          wrapper.appendChild(field.input);
          wrapper.appendChild(value);
          wrapper.appendChild(button);
          sync();
          return wrapper;
        },
        focus(field) {
          const button = field.root.querySelector(".playwright-asset-select");
          if (button) {
            button.focus();
          }
        },
      };
    },
  });
});
""",
    }
''',
        "utf-8",
    )


def project_rows(datasette_server, **filters):
    params = {
        "_shape": "objects",
        **{key: str(value) for key, value in filters.items()},
    }
    response = httpx2.get(f"{datasette_server}data/projects.json", params=params)
    response.raise_for_status()
    return response.json()["rows"]


def project_row(datasette_server, pk):
    rows = project_rows(datasette_server, id=pk)
    assert len(rows) == 1
    return rows[0]


def binary_file_blob(datasette_server, pk):
    response = httpx2.get(
        f"{datasette_server}data/binary_files/{pk}.blob",
        params={"_blob_column": "data"},
    )
    response.raise_for_status()
    return response.content


def wait_for_binary_control_file(binary_control, size, name=None):
    binary_control.locator(
        ".row-edit-binary-size", has_text=f"Binary: {size} bytes"
    ).wait_for()
    if name:
        binary_control.locator(".row-edit-binary-name", has_text=name).wait_for()


def bulk_default_rows(datasette_server, **filters):
    params = {
        "_shape": "objects",
        **{key: str(value) for key, value in filters.items()},
    }
    response = httpx2.get(f"{datasette_server}data/bulk_defaults.json", params=params)
    response.raise_for_status()
    return response.json()["rows"]


def upsert_item_rows(datasette_server, **filters):
    params = {
        "_shape": "objects",
        **{key: str(value) for key, value in filters.items()},
    }
    response = httpx2.get(f"{datasette_server}data/upsert_items.json", params=params)
    response.raise_for_status()
    return response.json()["rows"]


def upsert_item_row(datasette_server, pk):
    rows = upsert_item_rows(datasette_server, id=pk)
    assert len(rows) == 1
    return rows[0]


def open_column_chooser(page):
    page.evaluate("""async () => {
        const columns = await import("datasette/table-columns.js");
        await columns.openColumnChooser();
    }""")


def expose_datasette_modal(page):
    # modal.js is a module, so tests that call DatasetteModal directly
    # import it and make it available to their page.evaluate() code
    page.evaluate("""async () => {
        const { DatasetteModal } = await import("datasette/modal.js");
        window.DatasetteModal = DatasetteModal;
    }""")


# Whether the dialogs have imported edit-tools-import.js
IMPORT_TOOLS_LOADED = """async () => {
    const editTools = await import("datasette/edit-tools.js");
    return editTools.importToolsLoaded();
}"""


def set_import_batch_rows(page, rows):
    page.evaluate(
        """async (rows) => {
            const importTools = await import("datasette/edit-tools-import.js");
            importTools.setImportBatchRows(rows);
        }""",
        rows,
    )


def open_bulk_insert_dialog(page, url):
    page.goto(url)
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator(".row-edit-bulk-insert").click()
    # The import tools are fetched when the dialog is switched to multiple
    # rows. What is typed before they arrive is checked once they have.
    page.wait_for_function(IMPORT_TOOLS_LOADED)
    return dialog


def open_jump_menu(page):
    page.keyboard.press("/")
    page.locator("navigation-search .search-input").wait_for()


@pytest.mark.playwright
def test_datasette_homepage_contains_datasette(page, datasette_server):
    page.goto(datasette_server)
    assert "Datasette" in page.locator("body").inner_text()


@pytest.mark.playwright
def test_create_table_flow(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    assert dialog.locator(".modal-title").inner_text() == "Create a table in data"
    placeholder_select = dialog.locator(".table-create-custom-column-type").nth(0)
    assert placeholder_select.input_value() == ""
    assert (
        placeholder_select.locator("option:checked").inner_text() == "- custom type -"
    )
    assert "table-create-input-placeholder" in placeholder_select.get_attribute("class")
    assert (
        dialog.locator(".table-create-column-name").nth(0).get_attribute("placeholder")
        == "column name"
    )
    assert dialog.locator(".table-create-column-main").first.evaluate("""node => {
            const inputHeight = node.querySelector(
                ".table-create-column-name"
            ).getBoundingClientRect().height;
            const selectHeight = node.querySelector(
                ".table-create-column-type"
            ).getBoundingClientRect().height;
            return Math.abs(inputHeight - selectHeight) <= 1;
        }""")
    dialog.locator('input[name="table"]').fill("playwright_created")
    dialog.locator(".table-create-column-name").nth(1).fill("title")
    dialog.locator(".table-create-more-options").nth(1).click()
    dialog.locator(".table-create-not-null-input").nth(1).check()
    title_defaults = dialog.locator(".table-create-default-options").nth(1)
    assert title_defaults.locator("summary").inner_text() == "Set a default value"
    title_defaults.locator("summary").click()
    assert "or default to a specific value" in title_defaults.inner_text()
    title_default_expr = title_defaults.locator(".table-create-default-expr")
    title_default_input = title_defaults.locator(".table-create-default")
    assert (
        "Current timestamp in UTC, e.g. 2026-05-01 13:34:00"
        in title_default_expr.locator("option").nth(1).inner_text()
    )
    title_default_expr.select_option("current_timestamp")
    assert title_default_input.is_enabled()
    title_default_input.fill("Untitled")
    assert title_default_expr.input_value() == ""
    dialog.locator(".table-create-add-column").click()
    dialog.locator(".table-create-column-name").nth(2).fill("score")
    dialog.locator(".table-create-column-type").nth(2).select_option("integer")
    dialog.locator(".table-create-add-column").click()
    dialog.locator(".table-create-column-name").nth(3).fill("metadata")
    dialog.locator(".table-create-column-type").nth(3).select_option("integer")
    dialog.locator(".table-create-more-options").nth(3).click()
    dialog.locator(".table-create-custom-column-type").nth(3).select_option("json")
    assert dialog.locator(".table-create-column-type").nth(3).input_value() == "text"
    assert "table-create-input-placeholder" not in dialog.locator(
        ".table-create-custom-column-type"
    ).nth(3).get_attribute("class")

    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_created")
    assert "playwright_created" in page.locator("h1").inner_text()

    response = httpx2.get(
        f"{datasette_server}data/playwright_created.json?_extra=columns,column_types"
    )
    response.raise_for_status()
    data = response.json()
    assert data["columns"] == [
        "id",
        "title",
        "score",
        "metadata",
    ]
    assert data["column_types"] == {
        "metadata": {"type": "json", "config": None},
    }
    schema_response = httpx2.get(
        f"{datasette_server}data/-/query.json",
        params={
            "sql": (
                "select sql from sqlite_master where type = 'table' "
                "and name = 'playwright_created'"
            )
        },
    )
    schema_response.raise_for_status()
    schema = schema_response.json()["rows"][0]["sql"]
    assert "title" in schema
    assert "NOT NULL DEFAULT 'Untitled'" in schema


@pytest.mark.playwright
def test_create_table_from_data_flow(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    from_data = dialog.locator(".table-create-from-data")
    assert from_data.inner_text() == "Create table from data"
    from_data.click()

    assert dialog.locator(".table-create-columns").is_hidden()
    assert dialog.locator(".table-create-data").is_visible()
    assert dialog.locator(".table-create-save").inner_text() == "Preview rows"
    assert (
        dialog.locator(".table-create-data-note").inner_text()
        == "Paste TSV, CSV, or JSON. You can also open a file or drop it onto this textarea"
    )
    assert dialog.locator(".table-create-data-open-file").inner_text() == "open a file"
    assert (
        dialog.locator(".table-create-data-editor").evaluate(
            """node => Array.from(node.children)
            .filter((child) => !child.hidden)
            .map((child) => child.className)
            .join(" ")"""
        )
        == ("table-create-data-note table-create-input table-create-data-textarea")
    )
    assert dialog.locator(".table-create-manual").inner_text() == (
        "Create table manually"
    )
    assert (
        dialog.get_by_label("Paste TSV, CSV, or JSON").get_attribute("id")
        == "table-create-data-textarea"
    )

    textarea = dialog.locator(".table-create-data-textarea")
    dropped_value = textarea.evaluate("""node => new Promise((resolve) => {
            node.addEventListener("input", () => resolve(node.value), { once: true });
            const file = new File(["short_id,name\\nx,Ada"], "Repo Export 2026!!.CSV", { type: "text/csv" });
            const dataTransfer = new DataTransfer();
            dataTransfer.items.add(file);
            node.dispatchEvent(new DragEvent("dragenter", { bubbles: true, cancelable: true, dataTransfer }));
            node.dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer }));
            node.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer }));
        })""")
    assert dropped_value == "short_id,name\nx,Ada"
    assert dialog.locator(".table-create-table-name").input_value() == (
        "repo_export_2026"
    )

    dialog.locator(".table-create-table-name").fill("playwright_from_data")
    textarea.fill(
        json.dumps(
            {
                "metadata": [{"short_id": "a", "name": "Ignored", "score": 9}],
                "people": [
                    {"short_id": "b", "name": "Ada", "score": 1},
                    {"short_id": "c", "name": "Bob", "score": 2.5},
                ],
            }
        )
    )
    dialog.locator(".table-create-save").click()

    assert dialog.locator(".table-create-data-textarea").is_hidden()
    assert dialog.locator(".table-create-save").inner_text() == "Create table"
    assert dialog.locator(".table-create-cancel").inner_text() == "Back"
    assert dialog.locator(".table-create-data-preview-summary").inner_text() == (
        "Previewing 2 rows."
    )
    assert dialog.locator(".table-create-data-primary-key").input_value() == "short_id"
    names = dialog.locator(".table-create-data-preview-column-name")
    assert [names.nth(i).input_value() for i in range(names.count())] == [
        "short_id",
        "name",
        "score",
    ]
    preview_text = dialog.locator(".table-create-data-preview-table").inner_text()
    assert "Ada" in preview_text
    assert "2.5" in preview_text
    preview_cell_style = dialog.locator(
        ".table-create-data-preview-table td"
    ).first.evaluate(
        """node => ({
            overflowWrap: getComputedStyle(node).overflowWrap,
            whiteSpace: getComputedStyle(node).whiteSpace
        })"""
    )
    assert preview_cell_style == {
        "overflowWrap": "anywhere",
        "whiteSpace": "normal",
    }

    dialog.locator(".table-create-cancel").click()
    assert dialog.evaluate("node => node.open")
    assert dialog.locator(".table-create-data-textarea").is_visible()
    assert '"people"' in dialog.locator(".table-create-data-textarea").input_value()
    assert dialog.locator(".table-create-save").inner_text() == "Preview rows"

    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-save").inner_text() == "Create table"
    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_from_data")

    response = httpx2.get(
        f"{datasette_server}data/playwright_from_data.json?_shape=objects"
    )
    response.raise_for_status()
    data = response.json()
    assert data["rows"] == [
        {"short_id": "b", "name": "Ada", "score": 1},
        {"short_id": "c", "name": "Bob", "score": 2.5},
    ]


@pytest.mark.playwright
def test_create_table_from_csv_leading_zeros_and_hex_are_text(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    dialog.locator(".table-create-from-data").click()
    dialog.locator(".table-create-table-name").fill("playwright_leading_zeros")
    dialog.locator(".table-create-data-textarea").fill(
        "name,zip,code,hex,count,ratio\n"
        "A,94107,7,0x1A,0,0.5\n"
        "B,01234,-007,12,10,-.25\n"
        "C,10001,8,13,-3,1e3"
    )
    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-save").inner_text() == "Create table"
    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_leading_zeros")

    response = httpx2.get(
        f"{datasette_server}data/playwright_leading_zeros.json?_shape=objects"
    )
    response.raise_for_status()
    assert response.json()["rows"] == [
        {
            "name": "A",
            "zip": "94107",
            "code": "7",
            "hex": "0x1A",
            "count": 0,
            "ratio": 0.5,
        },
        {
            "name": "B",
            "zip": "01234",
            "code": "-007",
            "hex": "12",
            "count": 10,
            "ratio": -0.25,
        },
        {
            "name": "C",
            "zip": "10001",
            "code": "8",
            "hex": "13",
            "count": -3,
            "ratio": 1000.0,
        },
    ]


def _open_create_table_from_data(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()
    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    # The import tools are only fetched once the dialog is used for data
    assert not page.evaluate(IMPORT_TOOLS_LOADED)
    dialog.locator(".table-create-from-data").click()
    page.wait_for_function(IMPORT_TOOLS_LOADED)
    return dialog


def _large_csv(rows, header="name,score,note"):
    # More than the 1MB that is put in the textarea
    padding = "x" * 100
    lines = [header] + rows(padding)
    content = "\n".join(lines) + "\n"
    assert len(content) > 1024 * 1024
    return content.encode("utf-8")


def _data_query(datasette_server, sql):
    response = httpx2.get(
        f"{datasette_server}data/-/query.json",
        params={"sql": sql, "_shape": "arrays"},
    )
    response.raise_for_status()
    return response.json()["rows"]


@pytest.mark.playwright
def test_import_parser_matches_parser_for_pasted_text(page, datasette_server):
    # createDelimitedParser() is given text a piece at a time. Whatever the
    # pieces, it has to find the rows that splitDelimitedRows() finds.
    _open_create_table_from_data(page, datasette_server)
    result = page.evaluate("""async () => {
        const { splitDelimitedRows } = await import("datasette/edit-tools.js");
        const { createDelimitedParser } = await import(
            "datasette/edit-tools-import.js"
        );
        const alphabet = ["a", "b", ",", ",", '"', '"', "\\n", "\\r", "\\r\\n", "\\t", " ", "é", '""'];
        let seed = 7;
        const random = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
        const blank = (row) => row.every((value) => value.trim() === "");
        let compared = 0;
        let unclosed = 0;
        for (let t = 0; t < 3000; t += 1) {
            let text = "";
            const length = Math.floor(random() * 30);
            for (let i = 0; i < length; i += 1) {
                text += alphabet[Math.floor(random() * alphabet.length)];
            }
            for (const delimiter of [",", "\\t"]) {
                let expected = null;
                try {
                    expected = splitDelimitedRows(text, delimiter);
                } catch (error) {
                    expected = null;
                }
                const parser = createDelimitedParser(delimiter, {});
                let rows = [];
                let failed = false;
                try {
                    let position = 0;
                    while (position < text.length) {
                        const size = 1 + Math.floor(random() * 5);
                        rows = rows.concat(parser.push(text.slice(position, position + size)).rows);
                        position += size;
                    }
                    rows = rows.concat(parser.end().rows);
                } catch (error) {
                    failed = true;
                }
                if (expected === null) {
                    if (!failed) {
                        return "Expected an unclosed quote error for " + JSON.stringify(text);
                    }
                    unclosed += 1;
                    continue;
                }
                const want = JSON.stringify(expected.filter((row) => !blank(row)));
                const got = failed ? "error" : JSON.stringify(rows.filter((row) => !blank(row)));
                if (want !== got) {
                    return JSON.stringify(text) + " gave " + got + ", expected " + want;
                }
                compared += 1;
            }
        }
        const parser = createDelimitedParser(",", {});
        const first = parser.push('h1,h2\\r\\n1,"a\\nb"\\n\\n3,4');
        const last = parser.end();
        return {
            compared: compared > 1000,
            unclosed: unclosed > 1000,
            lines: first.lines.concat(last.lines),
            rows: first.rows.concat(last.rows),
        };
    }""")
    assert result == {
        "compared": True,
        "unclosed": True,
        # The line that each row starts on: the second row has two lines
        "lines": [1, 2, 4, 5],
        "rows": [["h1", "h2"], ["1", "a\nb"], [""], ["3", "4"]],
    }


@pytest.mark.playwright
def test_create_table_from_large_csv_file(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)
    # Several batches, without needing a file of many megabytes
    set_import_batch_rows(page, 3000)

    def rows(padding):
        # score is blank for more rows than types are detected from, and
        # one of the values after that is not a number
        return [
            "name {},{},{}".format(
                i, "" if i <= 1200 else ("N/A" if i == 1500 else i), padding
            )
            for i in range(1, 16001)
        ]

    dialog.locator(".table-create-data-file-input").set_input_files(
        {"name": "Big Import.csv", "mimeType": "text/csv", "buffer": _large_csv(rows)}
    )
    # It goes straight to the preview, without filling the textarea
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    assert dialog.locator(".table-create-table-name").input_value() == "big_import"
    assert dialog.locator(".table-create-data-textarea").input_value() == ""
    summary = dialog.locator(".table-create-data-preview-summary").inner_text()
    assert summary.startswith("Previewing the first 100 rows of this 1.")
    assert summary.endswith(
        "MB file. Column types are detected from the first 1,000 rows."
    )
    assert dialog.locator(".table-create-data-preview-table tbody tr").count() == 100
    assert dialog.locator(".table-create-data-primary-key").input_value() == (
        "__datasette_automatic_pk__"
    )
    types = dialog.locator(".table-create-data-preview-type")
    assert [types.nth(i).input_value() for i in range(3)] == ["text", "text", "text"]

    # Back shows the file, not the textarea
    dialog.locator(".table-create-cancel").click()
    assert dialog.locator(".table-create-data-textarea").is_hidden()
    assert (
        dialog.locator(".table-create-data-file-name")
        .inner_text()
        .startswith("Big Import.csv (1.")
    )
    dialog.locator(".table-create-save").click()
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")

    # score was blank in every row that was looked at: make it an integer
    types = dialog.locator(".table-create-data-preview-type")
    types.nth(1).select_option("integer")
    assert (
        dialog.locator(".table-create-data-preview-table tbody td").nth(1).inner_text()
        == "null"
    )
    dialog.locator(".table-create-save").click()

    # One value was not an integer, so the dialog stays open to say so
    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    assert dialog.locator(".table-create-data-import-result").inner_text() == (
        "Imported 16,000 rows into big_import."
    )
    assert dialog.locator(
        ".table-create-data-import-mismatches li"
    ).all_inner_texts() == ["score: 1 value is not an integer"]
    assert dialog.locator(".import-progress-status").inner_text() == (
        "16,000 rows imported."
    )
    assert dialog.locator(".table-create-data-drop-table").count() == 0
    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/big_import")

    assert _data_query(
        datasette_server,
        "select count(*), min(id), max(id), sum(score is null), "
        "sum(typeof(score) = 'integer'), sum(typeof(score) = 'text') "
        "from big_import",
    ) == [[16000, 1, 16000, 1200, 14799, 1]]
    assert _data_query(
        datasette_server,
        "select id, name, score from big_import where id in (1, 1500, 16000)",
    ) == [[1, "name 1", None], [1500, "name 1500", "N/A"], [16000, "name 16000", 16000]]


@pytest.mark.playwright
def test_create_table_from_large_csv_file_skips_bad_rows(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)

    def rows(padding):
        # Two rows have too many values, and two have the same key
        result = []
        for i in range(1, 12001):
            key = 2000 if i == 9000 else i
            extra = ",extra" if i in (5000, 7000) else ""
            result.append(f"{key},{i},{padding}{extra}")
        return result

    dialog.locator(".table-create-data-file-input").set_input_files(
        {
            "name": "bad_rows.csv",
            "mimeType": "text/csv",
            "buffer": _large_csv(rows, header="key,score,note"),
        }
    )
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    assert dialog.locator(".table-create-data-primary-key").input_value() == "key"
    dialog.locator(".table-create-save").click()

    question = dialog.locator(".import-progress-question")
    expect(question).to_be_visible()
    assert dialog.locator(".import-progress-message").inner_text() == (
        "Row 5,000, on line 5,001, has 4 values, but only 3 columns were provided."
    )
    # Every row before it has been saved, and the import cannot be stopped
    # from the footer while it is asking
    assert _data_query(datasette_server, "select count(*) from bad_rows") == [[4999]]
    assert dialog.locator(".table-create-cancel").is_disabled()
    assert question.locator("button").all_inner_texts() == [
        "Skip this row",
        "Skip all rows like this",
        "Stop import",
    ]
    question.get_by_text("Skip all rows like this").click()

    # The duplicate key is rejected by the server, and found by sending
    # smaller and smaller parts of its batch
    expect(dialog.locator(".import-progress-message")).to_have_text(
        "Row 9,000 was rejected: UNIQUE constraint failed: bad_rows.key"
    )
    assert question.locator("button").all_inner_texts() == [
        "Skip this row",
        "Skip all rejected rows",
        "Skip all duplicates",
        "Stop import",
    ]
    question.get_by_text("Skip this row").click()

    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    assert dialog.locator(".table-create-data-import-result").inner_text() == (
        "Imported 11,997 rows into bad_rows. 3 rows were skipped."
    )
    assert _data_query(
        datasette_server,
        "select count(*), sum(score), sum(key in (5000, 7000, 9000)) from bad_rows",
    ) == [[11997, sum(range(1, 12001)) - 5000 - 7000 - 9000, 0]]
    # Closing reloads the page, which now lists the table
    # There was no permission to drop the table, so no button for that
    assert dialog.locator(".table-create-data-drop-table").count() == 0
    with page.expect_navigation():
        dialog.locator(".table-create-cancel").click()
    expect(page.locator('a[href$="/data/bad_rows"]').first).to_be_visible()


@pytest.mark.playwright
def test_create_table_from_csv_skip_all_duplicates(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)
    dialog.locator(".table-create-table-name").fill("with_duplicates")
    dialog.locator(".table-create-data-textarea").fill(
        "code,name\n" + "\n".join(f"c{i % 40},Name {i}" for i in range(50))
    )
    dialog.locator(".table-create-save").click()
    # name is unique in the rows, but code is the shorter of the two
    dialog.locator(".table-create-data-primary-key").select_option("code")
    dialog.locator(".table-create-save").click()

    question = dialog.locator(".import-progress-question")
    expect(dialog.locator(".import-progress-message")).to_have_text(
        "Row 41 was rejected: UNIQUE constraint failed: with_duplicates.code"
    )
    question.get_by_text("Skip all duplicates").click()

    # The server says how many rows it left out
    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    assert dialog.locator(".table-create-data-import-result").inner_text() == (
        "Imported 40 rows into with_duplicates. " "10 rows were left out as duplicates."
    )
    assert dialog.locator(".import-progress-status").inner_text() == (
        "40 rows imported, 10 already existed."
    )
    assert _data_query(
        datasette_server, "select count(*), max(name) from with_duplicates"
    ) == [[40, "Name 9"]]


@pytest.mark.playwright
def test_create_table_from_csv_retries_after_lost_response(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)
    set_import_batch_rows(page, 10)
    dialog.locator(".table-create-table-name").fill("lost_response")
    dialog.locator(".table-create-data-textarea").fill(
        "name,score\n" + "\n".join(f"Name {i},{i}" for i in range(1, 36))
    )
    dialog.locator(".table-create-save").click()
    dialog.locator(".table-create-data-primary-key").select_option(
        "__datasette_automatic_pk__"
    )

    # The second batch is saved, but its response never arrives
    requests = []

    def handle(route):
        requests.append(route.request.post_data_json)
        if len(requests) == 2:
            route.fetch()
            route.abort()
        else:
            route.continue_()

    page.route("**/data/lost_response/-/insert", handle)
    dialog.locator(".table-create-save").click()

    question = dialog.locator(".import-progress-question")
    expect(dialog.locator(".import-progress-message")).to_have_text(
        "Could not save rows 11 to 20: The connection failed."
    )
    assert dialog.locator(".import-progress-detail").inner_text() == (
        "They may or may not have been saved. Trying again will not add them twice."
    )
    assert question.locator("button").all_inner_texts() == [
        "Try again",
        "Skip these rows",
        "Stop import",
    ]
    question.get_by_text("Try again").click()

    # Nothing to report, so it goes straight to the table
    page.wait_for_url("**/data/lost_response")
    assert _data_query(
        datasette_server, "select count(*), min(id), max(id) from lost_response"
    ) == [[35, 1, 35]]
    assert [len(request["rows"]) for request in requests] == [10, 10, 10, 10, 5]
    assert requests[0]["columns"] == ["id", "name", "score"]
    # Numbers are sent as their text, for SQLite to convert
    assert requests[0]["rows"][0] == [1, "Name 1", "1"]


@pytest.mark.playwright
def test_create_table_from_csv_stop_import_button(page, datasette_server):
    from playwright.sync_api import expect

    dialog = _open_create_table_from_data(page, datasette_server)
    set_import_batch_rows(page, 10)
    dialog.locator(".table-create-table-name").fill("stopped_early")
    dialog.locator(".table-create-data-textarea").fill(
        "name,score\n" + "\n".join(f"Name {i},{i}" for i in range(1, 501))
    )
    dialog.locator(".table-create-save").click()

    def handle(route):
        time.sleep(0.05)
        route.continue_()

    page.route("**/data/stopped_early/-/insert", handle)
    dialog.locator(".table-create-save").click()
    cancel = dialog.locator(".table-create-cancel")
    expect(cancel).to_have_text("Stop import")
    assert dialog.locator(".table-create-save").is_disabled()
    assert dialog.locator(".table-create-save").inner_text() == "Importing..."
    cancel.click()

    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    result = dialog.locator(".table-create-data-import-result").inner_text()
    match = re.match(
        r"^Import stopped\. (\d+) rows were imported into stopped_early "
        r"before it stopped\.$",
        result,
    )
    assert match, result
    imported = int(match.group(1))
    # It stopped at the end of a batch, part of the way through
    assert 0 < imported < 500
    assert imported % 10 == 0
    assert _data_query(datasette_server, "select count(*) from stopped_early") == [
        [imported]
    ]


@pytest.mark.playwright
def test_create_table_from_large_csv_file_stop_and_drop(
    page, datasette_server_drop_table
):
    from playwright.sync_api import expect

    datasette_server = datasette_server_drop_table
    dialog = _open_create_table_from_data(page, datasette_server)

    def rows(padding):
        return [
            "name {},{},{}{}".format(i, i, padding, ",extra" if i == 6000 else "")
            for i in range(1, 12001)
        ]

    dialog.locator(".table-create-data-file-input").set_input_files(
        {"name": "stopped.csv", "mimeType": "text/csv", "buffer": _large_csv(rows)}
    )
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    dialog.locator(".table-create-save").click()
    question = dialog.locator(".import-progress-question")
    expect(question).to_be_visible()
    question.get_by_text("Stop import").click()

    expect(dialog.locator(".table-create-save")).to_have_text("View table")
    assert dialog.locator(".table-create-cancel").inner_text() == "Close"
    assert dialog.locator(".table-create-data-import-result").inner_text() == (
        "Import stopped. 5,999 rows were imported into stopped before it stopped."
    )
    assert _data_query(datasette_server, "select count(*) from stopped") == [[5999]]

    drop = dialog.locator(".table-create-data-drop-table")
    assert drop.inner_text() == "Drop table stopped"
    drop.click()
    # Back at the preview, ready to try again
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    assert dialog.locator(".table-create-data-preview").is_visible()
    assert dialog.locator(".table-create-data-import").is_hidden()
    assert _data_query(
        datasette_server,
        "select count(*) from sqlite_master where name = 'stopped'",
    ) == [[0]]


@pytest.mark.playwright
def test_create_table_from_csv_keeps_numeric_type_when_values_are_blank(
    page, datasette_server
):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    dialog.locator(".table-create-from-data").click()
    dialog.locator(".table-create-table-name").fill("playwright_numeric_blanks")
    dialog.locator(".table-create-data-textarea").fill("name,score\nA,1\nB,")
    dialog.locator(".table-create-save").click()

    assert dialog.locator(".table-create-save").inner_text() == "Create table"
    preview_text = dialog.locator(".table-create-data-preview-table").inner_text()
    assert "A" in preview_text
    assert "1" in preview_text
    assert "B" in preview_text
    assert "null" in preview_text

    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_numeric_blanks")

    response = httpx2.get(
        f"{datasette_server}data/playwright_numeric_blanks.json?_shape=objects"
    )
    response.raise_for_status()
    assert response.json()["rows"] == [
        {"name": "A", "score": 1},
        {"name": "B", "score": None},
    ]

    schema_response = httpx2.get(
        f"{datasette_server}data/-/query.json",
        params={
            "sql": (
                "select type from pragma_table_info('playwright_numeric_blanks') "
                "where name = 'score'"
            )
        },
    )
    schema_response.raise_for_status()
    assert schema_response.json()["rows"] == [{"type": "INTEGER"}]


@pytest.mark.playwright
def test_create_table_from_csv_blank_and_repeated_headers(page, datasette_server):
    # A blank header, a repeated header and a trailing comma on every line
    dialog = _open_create_table_from_data(page, datasette_server)
    dialog.locator(".table-create-table-name").fill("playwright_messy_headers")
    dialog.locator(".table-create-data-textarea").fill(
        "name,,score,Name,\nAda,x,1,first,\nBob,y,2,second,\n"
    )
    dialog.locator(".table-create-save").click()
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    assert dialog.locator(".table-create-error").is_hidden()

    names = dialog.locator(".table-create-data-preview-column-name")
    types = dialog.locator(".table-create-data-preview-type")

    def column_names():
        return [names.nth(i).input_value() for i in range(names.count())]

    assert column_names() == ["name", "untitled_2", "score", "Name_2", "untitled_5"]
    assert dialog.locator(".table-create-data-preview-renamed").inner_text() == (
        "Column 2 has no header, so it is named untitled_2. "
        "Column 4 repeats the header Name, so it is named Name_2. "
        "Column 5 has no header, so it is named untitled_5. "
        "You can change the name of any column below."
    )
    assert names.nth(1).get_attribute("aria-label") == "Name of column 2"
    pk = dialog.locator(".table-create-data-primary-key")
    # Its values are the shortest, so it is suggested as the primary key
    assert pk.input_value() == "untitled_2"

    # The primary key follows its column when the column is renamed
    names.nth(0).fill("person")
    names.nth(1).fill("code")
    assert pk.input_value() == "code"

    # A name that is already used is marked, and stops the table being made
    names.nth(1).fill("Score")
    assert names.nth(1).get_attribute("aria-invalid") == "true"
    assert names.nth(2).get_attribute("aria-invalid") == "true"
    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-error").inner_text() == (
        "Duplicate column name: score"
    )
    names.nth(1).fill("")
    assert names.nth(2).get_attribute("aria-invalid") is None
    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-error").inner_text() == (
        "Column 2 needs a name."
    )
    names.nth(1).fill("code")
    assert names.nth(1).get_attribute("aria-invalid") is None
    assert pk.input_value() == "code"

    # A skipped column is greyed out and cannot be the primary key
    types.nth(4).select_option("skip")
    assert names.nth(4).is_disabled()
    assert "table-create-data-preview-skipped" in (
        dialog.locator(".table-create-data-preview-table th")
        .nth(4)
        .get_attribute("class")
    )
    pk_options = pk.locator("option").all_inner_texts()
    assert pk_options == ["Automatic ID column", "person", "code", "score", "Name_2"]
    types.nth(1).select_option("skip")
    assert pk.input_value() == "__datasette_automatic_pk__"
    types.nth(1).select_option("text")
    pk.select_option("person")

    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_messy_headers")
    assert _data_query(
        datasette_server,
        "select name, type, pk from pragma_table_info('playwright_messy_headers')",
    ) == [
        ["person", "TEXT", 1],
        ["code", "TEXT", 0],
        ["score", "INTEGER", 0],
        ["Name_2", "TEXT", 0],
    ]
    assert _data_query(
        datasette_server, "select * from playwright_messy_headers order by person"
    ) == [["Ada", "x", 1, "first"], ["Bob", "y", 2, "second"]]


@pytest.mark.playwright
def test_create_table_from_json_blank_key_and_skipped_column(page, datasette_server):
    dialog = _open_create_table_from_data(page, datasette_server)
    dialog.locator(".table-create-table-name").fill("playwright_json_blank_key")
    dialog.locator(".table-create-data-textarea").fill(
        json.dumps([{"": "a", "n": 1, "x": "drop"}, {"": "b", "n": 2, "x": "me"}])
    )
    dialog.locator(".table-create-save").click()
    expect(dialog.locator(".table-create-save")).to_have_text("Create table")
    names = dialog.locator(".table-create-data-preview-column-name")
    assert [names.nth(i).input_value() for i in range(3)] == ["untitled_1", "n", "x"]
    assert dialog.locator(".table-create-data-preview-renamed").inner_text() == (
        "Column 1 has no header, so it is named untitled_1. "
        "You can change the name of any column below."
    )
    dialog.locator(".table-create-data-primary-key").select_option(
        "__datasette_automatic_pk__"
    )
    types = dialog.locator(".table-create-data-preview-type")
    for i in range(3):
        types.nth(i).select_option("skip")
    dialog.locator(".table-create-save").click()
    assert dialog.locator(".table-create-error").inner_text() == (
        "Every column is skipped. Choose at least one column to import."
    )
    types.nth(0).select_option("text")
    types.nth(1).select_option("integer")
    dialog.locator(".table-create-save").click()
    page.wait_for_url("**/data/playwright_json_blank_key")
    assert _data_query(
        datasette_server, "select * from playwright_json_blank_key order by id"
    ) == [[1, "a", 1], [2, "b", 2]]


@pytest.mark.playwright
def test_create_table_foreign_key_selection_updates_column_type(page, datasette_server):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    dialog.locator(".table-create-more-options").nth(1).click()

    column_name = dialog.locator(".table-create-column-name").nth(1)
    type_select = dialog.locator(".table-create-column-type").nth(1)
    foreign_key_select = dialog.locator(".table-create-foreign-key-target").nth(1)
    assert column_name.input_value() == ""
    assert type_select.input_value() == "text"

    foreign_key_select.select_option("projects\u001fid")
    assert column_name.input_value() == "projects_id"
    assert type_select.input_value() == "integer"
    assert foreign_key_select.input_value() == "projects\u001fid"


@pytest.mark.playwright
def test_create_table_unix_default_expression_updates_column_type(
    page, datasette_server
):
    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    row = dialog.locator(".table-create-column-row").nth(1)
    row.locator(".table-create-more-options").click()
    row.locator(".table-create-default-options summary").click()

    type_select = row.locator(".table-create-column-type")
    default_expr = row.locator(".table-create-default-expr")
    assert type_select.input_value() == "text"
    assert (
        "Current Unix time, integer milliseconds since the epoch"
        in default_expr.locator("option").last.inner_text()
    )

    default_expr.select_option("current_unixtime_ms")
    assert type_select.input_value() == "integer"


@pytest.mark.playwright
def test_alter_table_foreign_key_selection_updates_blank_column(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    dialog.locator(".table-alter-add-column").click()

    column_name = dialog.locator(".table-alter-column-name").last
    type_select = dialog.locator(".table-alter-column-type").last
    foreign_key_select = dialog.locator(".table-alter-foreign-key-target").last
    assert column_name.input_value() == ""
    assert type_select.input_value() == "text"

    foreign_key_select.select_option("projects\u001fid")
    assert column_name.input_value() == "projects_id"
    assert type_select.input_value() == "integer"
    assert foreign_key_select.input_value() == "projects\u001fid"


@pytest.mark.playwright
def test_alter_table_unix_default_expression_updates_column_type(
    page, datasette_server
):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    dialog.locator(".table-alter-add-column").click()
    row = dialog.locator(".table-alter-column-row").last
    row.locator(".table-alter-default-options summary").click()

    type_select = row.locator(".table-alter-column-type")
    default_expr = row.locator(".table-alter-default-expr")
    assert type_select.input_value() == "text"
    assert (
        "Current Unix time, integer seconds since the epoch"
        in default_expr.locator("option").all_inner_texts()
    )

    default_expr.select_option("current_unixtime")
    assert type_select.input_value() == "integer"


@pytest.mark.playwright
def test_alter_table_existing_default_expression_populates_select(
    page, datasette_server
):
    page.goto(f"{datasette_server}data/defaults_demo")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    row = dialog.locator(".table-alter-column-row").nth(1)
    row.locator(".table-alter-more-options").click()
    row.locator(".table-alter-default-options summary").click()

    assert row.locator(".table-alter-default-expr").input_value() == (
        "current_unixtime_ms"
    )
    assert row.locator(".table-alter-default").input_value() == ""


@pytest.mark.playwright
def test_alter_table_flow(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    assert dialog.locator(".modal-title").inner_text() == "Alter table projects"
    assert dialog.locator(".table-alter-save").is_disabled()
    assert (
        dialog.locator(".table-alter-column-name").first.get_attribute("placeholder")
        == "column name"
    )
    assert dialog.locator(".table-alter-column-main").first.evaluate("""node => {
            const inputHeight = node.querySelector(
                ".table-alter-column-name"
            ).getBoundingClientRect().height;
            const selectHeight = node.querySelector(
                ".table-alter-column-type"
            ).getBoundingClientRect().height;
            return Math.abs(inputHeight - selectHeight) <= 1;
        }""")
    type_options = dialog.locator(".table-alter-column-type").first.locator("option")
    assert type_options.all_inner_texts() == [
        "text",
        "integer",
        "floating point number",
        "blob - binary data",
    ]
    first_more_options = dialog.locator(".table-alter-more-options").first
    assert first_more_options.inner_text() == "> Advanced options"
    first_more_options.click()
    assert first_more_options.inner_text() == "v Hide options"
    expanded_options_text = dialog.locator(
        ".table-alter-column-details"
    ).first.inner_text()
    assert dialog.locator(".table-alter-fields").evaluate(
        "node => node.scrollWidth <= node.clientWidth + 1"
    )
    assert "Not null" in expanded_options_text
    assert "This value cannot be left unset" in expanded_options_text
    assert "Set a default value" in expanded_options_text
    assert "Primary key" in expanded_options_text
    assert "This ID uniquely identifies the record" in expanded_options_text
    assert "Foreign key" in expanded_options_text
    first_defaults = dialog.locator(".table-alter-default-options").first
    first_defaults.locator("summary").click()
    assert "or default to a specific value" in first_defaults.inner_text()
    first_default_expr = first_defaults.locator(".table-alter-default-expr")
    first_default_input = first_defaults.locator(".table-alter-default")
    assert (
        "Current timestamp in UTC, e.g. 2026-05-01 13:34:00"
        in first_default_expr.locator("option").nth(1).inner_text()
    )
    first_default_expr.select_option("current_timestamp")
    assert first_default_input.is_enabled()
    first_default_input.fill("manual")
    assert first_default_expr.input_value() == ""

    dialog.locator(".table-alter-add-column").click()
    assert dialog.locator(".table-alter-save").is_enabled()
    dialog.locator(".table-alter-column-name").last.fill("status")
    dialog.locator(".table-alter-column-type").last.select_option("text")
    dialog.locator(".table-alter-default-options").last.locator("summary").click()
    dialog.locator(".table-alter-default").last.fill("planned")
    dialog.locator(".table-alter-save").click()
    review = dialog.locator(".table-alter-review")
    review.wait_for()
    assert not dialog.locator(".table-alter-column-list").is_visible()
    review_text = review.inner_text()
    assert "Add column status as text, with default value planned." in review_text
    assert "Set column order to" not in review_text
    assert dialog.locator(".table-alter-back").is_visible()
    assert dialog.locator(".table-alter-save").inner_text() == "Apply changes"
    dialog.locator(".table-alter-save").click()

    columns = []
    for _ in range(20):
        response = httpx2.get(f"{datasette_server}data/projects.json?_extra=columns")
        response.raise_for_status()
        columns = response.json()["columns"]
        if "status" in columns:
            break
        time.sleep(0.1)
    assert "status" in columns


@pytest.mark.playwright
def test_alter_table_primary_key_columns_stay_at_top(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    rows = dialog.locator(".table-alter-column-row")
    assert rows.nth(0).locator(".table-alter-column-name").input_value() == "id"
    # Not the copy of a row that is shown while it is dragged
    column_list = dialog.locator(".table-alter-column-list")
    names = column_list.locator(".table-alter-column-name")
    handles = column_list.locator(".table-alter-drag-handle")
    # The move buttons were replaced by a drag handle
    assert dialog.locator(".table-alter-move-controls").count() == 0
    assert handles.count() == rows.count()
    assert handles.nth(0).is_disabled()
    assert (
        handles.nth(0).get_attribute("title")
        == "Primary key columns are always listed first"
    )
    assert handles.nth(1).is_enabled()
    assert handles.nth(1).get_attribute("aria-label") == "Reorder column"

    def column_names():
        return names.evaluate_all("inputs => inputs.map(input => input.value)")

    assert column_names() == ["id", "title", "metadata", "logo", "notes", "score"]
    assert dialog.locator(".table-alter-save").is_disabled()

    # Dragging the last column above the primary key leaves it just below
    handle = handles.nth(5).bounding_box()
    first_row = rows.nth(0).bounding_box()
    page.mouse.move(
        handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    )
    page.mouse.down()
    page.mouse.move(first_row["x"] + 40, first_row["y"] + 2, steps=5)
    expect(dialog.locator(".drag-reorder-ghost")).to_be_visible()
    expect(dialog.locator(".drag-reorder-indicator")).to_be_visible()
    page.mouse.up()
    assert column_names() == ["id", "score", "title", "metadata", "logo", "notes"]
    expect(dialog.locator(".drag-reorder-ghost")).to_have_count(0)
    assert dialog.locator(".table-alter-save").is_enabled()

    # Escape cancels a drag, without closing the dialog
    handle = handles.nth(1).bounding_box()
    last_row = rows.nth(5).bounding_box()
    page.mouse.move(
        handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    )
    page.mouse.down()
    page.mouse.move(last_row["x"] + 40, last_row["y"] + 2, steps=5)
    expect(dialog.locator(".drag-reorder-ghost")).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog.locator(".drag-reorder-ghost")).to_have_count(0)
    page.mouse.up()
    expect(dialog).to_be_visible()
    assert column_names() == ["id", "score", "title", "metadata", "logo", "notes"]

    # The arrow keys move the column of the focused handle
    handles.nth(1).focus()
    page.keyboard.press("ArrowUp")
    assert column_names() == ["id", "score", "title", "metadata", "logo", "notes"]
    page.keyboard.press("ArrowDown")
    assert column_names() == ["id", "title", "score", "metadata", "logo", "notes"]
    expect(handles.nth(2)).to_be_focused()
    expect(dialog.locator(".drag-reorder-status")).to_have_text(
        "Moved to position 3 of 6"
    )
    page.keyboard.press("End")
    assert column_names() == ["id", "title", "metadata", "logo", "notes", "score"]
    page.keyboard.press("Home")
    assert column_names() == ["id", "score", "title", "metadata", "logo", "notes"]

    # A column made a primary key joins the others at the top and is locked
    rows.nth(3).locator(".table-alter-more-options").click()
    rows.nth(3).locator(".table-alter-primary-key-input").check()
    assert column_names() == ["id", "metadata", "score", "title", "logo", "notes"]
    assert handles.nth(1).is_disabled()
    assert handles.nth(2).is_enabled()


@pytest.mark.playwright
def test_create_table_columns_reordered_with_drag_handles(page, datasette_server):
    from playwright.sync_api import expect

    requested = []
    page.on(
        "request",
        lambda request: (
            requested.append(request.url) if "/drag-reorder.js" in request.url else None
        ),
    )
    page.goto(f"{datasette_server}data")
    page.wait_for_load_state("networkidle")
    # Loaded on demand, with the rest of the dialog's code
    assert requested == []
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()

    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    assert len(requested) == 1
    column_list = dialog.locator(".table-create-column-list")
    names = column_list.locator(".table-create-column-name")
    handles = column_list.locator(".table-create-drag-handle")
    assert dialog.locator(".table-create-move-controls").count() == 0

    def column_names():
        return names.evaluate_all("inputs => inputs.map(input => input.value)")

    # The primary key column the dialog starts with stays first
    assert names.nth(0).input_value() == "id"
    assert handles.nth(0).is_disabled()
    dialog.locator(".table-create-add-column").click()
    assert names.count() == 3
    names.nth(1).fill("title")
    names.nth(2).fill("body")

    handles.nth(2).focus()
    page.keyboard.press("ArrowUp")
    assert column_names() == ["id", "body", "title"]
    page.keyboard.press("ArrowUp")
    assert column_names() == ["id", "body", "title"]

    handle = handles.nth(1).bounding_box()
    last_row = dialog.locator(".table-create-column-row").nth(2).bounding_box()
    page.mouse.move(
        handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    )
    page.mouse.down()
    page.mouse.move(last_row["x"] + 40, last_row["y"] + last_row["height"] - 2, steps=5)
    expect(dialog.locator(".drag-reorder-ghost")).to_be_visible()
    page.mouse.up()
    assert column_names() == ["id", "title", "body"]


@pytest.mark.playwright
def test_alter_table_review_rename_primary_key_column(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    save = dialog.locator(".table-alter-save")
    assert save.is_disabled()
    dialog.locator(".table-alter-column-name").first.fill("id3")
    assert save.is_enabled()
    save.click()

    review = dialog.locator(".table-alter-review")
    review.wait_for()
    review_text = review.inner_text()
    assert "Rename column id to id3." in review_text
    assert "Set primary key to" not in review_text
    assert dialog.locator(".table-alter-review-name").all_inner_texts() == [
        "id",
        "id3",
    ]


@pytest.mark.playwright
def test_alter_table_review_rename_table(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    save = dialog.locator(".table-alter-save")
    rename_details = dialog.locator(".table-alter-table-options")
    assert rename_details.locator("summary").inner_text() == "Rename table"
    assert not dialog.locator(".table-alter-table-name").is_visible()
    assert save.is_disabled()

    rename_details.locator("summary").click()
    table_name = dialog.locator(".table-alter-table-name")
    assert table_name.input_value() == "projects"
    assert table_name.get_attribute("placeholder") == "table name"
    table_name.fill("projects_archive")
    assert save.is_enabled()
    save.click()

    review = dialog.locator(".table-alter-review")
    review.wait_for()
    assert "Rename table to projects_archive." in review.inner_text()
    assert dialog.locator(".table-alter-review-name").all_inner_texts() == [
        "projects_archive",
    ]


@pytest.mark.playwright
def test_alter_table_review_not_null_wording(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    dialog.locator(".table-alter-more-options").first.click()
    dialog.locator(".table-alter-not-null-input").first.check()
    dialog.locator(".table-alter-save").click()

    review = dialog.locator(".table-alter-review")
    review.wait_for()
    assert "Change column id: not null (require values)." in review.inner_text()


@pytest.mark.playwright
def test_alter_table_review_warns_when_dropping_column(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()

    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    remove_buttons = dialog.locator(".table-alter-remove-column")
    remove_buttons.nth(remove_buttons.count() - 1).click()
    dialog.locator(".table-alter-save").click()

    review = dialog.locator(".table-alter-review")
    review.wait_for()
    assert not dialog.locator(".table-alter-column-list").is_visible()
    review_text = review.inner_text()
    assert "Warning: data in dropped columns will be permanently lost." in review_text
    assert "Drop column score." in review_text
    assert "Set column order to" not in review_text
    assert dialog.locator(".table-alter-review-damaging").inner_text() == (
        "Drop column score."
    )

    dialog.locator(".table-alter-back").click()
    assert dialog.locator(".table-alter-column-list").is_visible()
    assert dialog.locator(".table-alter-save").inner_text() == "Review changes"


@pytest.mark.playwright
def test_alter_table_cancel_skips_discard_prompt(page, datasette_server):
    def open_alter_dialog():
        page.locator("details.actions-menu-links").evaluate("node => node.open = true")
        page.locator('button[data-table-action="alter-table"]').click()
        dialog = page.locator("#table-alter-dialog")
        dialog.wait_for()
        return dialog

    page.goto(f"{datasette_server}data/projects")
    expose_datasette_modal(page)
    page.evaluate("""
        () => {
            window.__discardConfirmMessages = [];
            DatasetteModal.confirm = (options) => {
                window.__discardConfirmMessages.push(options.message);
                return Promise.resolve(false);
            };
        }
        """)

    dialog = open_alter_dialog()
    dialog.locator(".table-alter-add-column").click()
    dialog.locator(".table-alter-column-name").last.fill("cancel_me")
    dialog.locator(".table-alter-cancel").click()
    assert dialog.evaluate("node => node.open") is False
    assert page.evaluate("() => window.__discardConfirmMessages") == []

    dialog = open_alter_dialog()
    dialog.locator(".table-alter-add-column").click()
    dialog.locator(".table-alter-column-name").last.fill("escape_me")
    page.keyboard.press("Escape")
    page.wait_for_function("window.__discardConfirmMessages.length === 1")
    assert page.evaluate("() => window.__discardConfirmMessages") == [
        "Discard table changes?"
    ]
    assert dialog.evaluate("node => node.open") is True

    page.evaluate("() => window.__discardConfirmMessages = []")
    page.mouse.click(2, 2)
    assert page.evaluate("() => window.__discardConfirmMessages") == [
        "Discard table changes?"
    ]
    assert dialog.evaluate("node => node.open") is True


@pytest.mark.playwright
def test_alter_table_drop_table_confirms_in_dialog(page, datasette_server):
    # Embedded browsers can silently dismiss window.confirm(), so dropping a
    # table must be confirmed in the dialog without any native prompt
    native_prompts = []

    def dismiss(prompt):
        native_prompts.append(prompt.message)
        prompt.dismiss()

    page.on("dialog", dismiss)
    page.goto(f"{datasette_server}data/drop_demo")
    page.locator("details.actions-menu-links").evaluate("node => node.open = true")
    page.locator('button[data-table-action="alter-table"]').click()
    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    drop_button = dialog.locator(".table-alter-drop")
    confirm_button = dialog.locator(".table-alter-drop-confirm")
    assert drop_button.is_visible()
    assert confirm_button.is_hidden()

    drop_button.click()
    assert dialog.locator(".table-alter-review-title").inner_text() == "Drop table"
    assert dialog.locator(".table-alter-review-warning").inner_text() == (
        'Permanently delete the table "drop_demo"? '
        "This will delete all of its data and cannot be undone."
    )
    assert confirm_button.is_visible()
    assert confirm_button.inner_text() == "Drop table"
    assert drop_button.is_hidden()
    assert dialog.locator(".table-alter-save").is_hidden()
    assert dialog.locator(".table-alter-fields").is_hidden()
    # Nothing is dropped until the confirmation button is clicked
    assert httpx2.get(f"{datasette_server}data/drop_demo.json").status_code == 200

    dialog.locator(".table-alter-back").click()
    assert dialog.locator(".table-alter-fields").is_visible()
    assert dialog.locator(".table-alter-save").is_visible()
    assert drop_button.is_visible()
    assert confirm_button.is_hidden()
    assert httpx2.get(f"{datasette_server}data/drop_demo.json").status_code == 200

    drop_button.click()
    confirm_button.click()
    page.wait_for_url(f"{datasette_server}data")
    assert httpx2.get(f"{datasette_server}data/drop_demo.json").status_code == 404
    assert native_prompts == []


@pytest.mark.playwright
def test_navigation_search_tracks_and_renders_recent_items(page, datasette_server):
    page.goto(datasette_server)
    open_jump_menu(page)
    search = page.locator("navigation-search .search-input")
    search.fill("projects")
    result = page.locator("navigation-search .result-item", has_text="projects").first
    result.wait_for()
    result.click()
    page.wait_for_url("**/data/projects")

    page.goto(datasette_server)
    open_jump_menu(page)
    results = page.locator("navigation-search .results-container")
    results.locator(".results-heading", has_text="Recent").wait_for()
    assert "projects" in results.inner_text()

    page.locator("navigation-search [data-clear-recent-items]").click()
    page.locator("navigation-search .results-container", has_text="Recent").wait_for(
        state="detached"
    )


@pytest.mark.playwright
def test_navigation_search_renders_jump_sections_from_javascript_plugins(
    page, datasette_server
):
    page.goto(datasette_server)
    open_jump_menu(page)
    button = page.locator("navigation-search [data-playwright-agent-chat]")
    button.wait_for()
    assert button.inner_text() == "Start a new agent chat"
    button.click()
    page.wait_for_url("**/-/playwright-agent")


@pytest.mark.playwright
def test_navigation_search_created_from_javascript(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    page.evaluate("""async () => {
        // The element is defined the first time Jump to is used
        await import("datasette/navigation-search.js");
        const search = document.createElement('navigation-search');
        search.id = 'additional-search';
        search.setAttribute('items', JSON.stringify([
            {name: 'Projects', url: '/data/projects'}
        ]));
        document.body.append(search);
        const unrelated = document.createElement('div');
        unrelated.className = 'search-container';
        unrelated.id = 'outside-search';
        document.body.append(unrelated);
        search.openMenu();
    }""")
    search = page.locator("#additional-search")
    dialog = search.get_by_role("dialog", name="Jump to", exact=True)
    expect(dialog).to_be_visible()
    # Page styles and ordinary DOM queries can reach the component's controls.
    page.add_style_tag(
        content="#additional-search .search-input { border-top-color: rgb(1, 2, 3); }"
    )
    field = dialog.get_by_role("combobox", name="Jump to", exact=True)
    expect(field).to_have_css("border-top-color", "rgb(1, 2, 3)")
    assert field.evaluate("node => document.getElementById(node.id) === node")
    expect(page.locator("#outside-search")).to_have_css("display", "block")
    field.fill("projects")
    expect(dialog.get_by_role("option")).to_contain_text("Projects")
    field.press("Enter")
    page.wait_for_url("**/data/projects")


@pytest.mark.playwright
def test_column_chooser_selection_and_drag_in_document(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/projects")
    page.emulate_media(reduced_motion="reduce")
    page.evaluate("""async () => {
        await import("datasette/column-chooser.js");
        const chooser = document.createElement('column-chooser');
        chooser.id = 'additional-chooser';
        document.body.append(chooser);
        window.appliedColumns = null;
        chooser.open({
            columns: ['title', 'notes', 'score'],
            selected: ['title', 'notes'],
            onApply: columns => { window.appliedColumns = columns; }
        });
    }""")
    chooser = page.locator("#additional-chooser")
    dialog = chooser.get_by_role("dialog", name="Choose columns")
    expect(dialog).to_be_visible()
    assert dialog.evaluate("""node => {
        const id = node.getAttribute('aria-labelledby');
        return document.querySelectorAll(`#${id}`).length === 1 &&
            node.contains(document.getElementById(id));
    }""")
    expect(dialog.locator(".modal-meta")).to_have_text("2 of 3 selected")
    dialog.get_by_role("button", name="Deselect all", exact=True).click()
    expect(dialog.locator(".modal-meta")).to_have_text("0 of 3 selected")
    dialog.get_by_role("button", name="Select all", exact=True).click()
    expect(dialog.locator(".modal-meta")).to_have_text("3 of 3 selected")
    # Move title after score using the same pointer events as mouse/touch dragging.
    handle = dialog.locator(".drag-handle").first.bounding_box()
    target = dialog.locator(".drag-item").last.bounding_box()
    page.mouse.move(handle["x"] + handle["width"] / 2, handle["y"] + 24)
    page.mouse.down()
    page.mouse.move(target["x"] + 24, target["y"] + target["height"] - 4, steps=5)
    expect(dialog.locator(".drag-reorder-ghost")).to_be_visible()
    page.mouse.up()
    labels = dialog.locator(".drag-list .drag-item-label")
    expect(labels).to_have_text(["notes", "score", "title"])
    # The handles are buttons, which the arrow keys move
    handle = dialog.locator(".drag-list").get_by_role(
        "button", name="Reorder title", exact=True
    )
    handle.focus()
    page.keyboard.press("ArrowUp")
    expect(labels).to_have_text(["notes", "title", "score"])
    expect(handle).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(labels).to_have_text(["notes", "score", "title"])
    dialog.get_by_role("button", name="Apply", exact=True).click()
    expect(dialog).not_to_be_visible()
    assert page.evaluate("appliedColumns") == ["notes", "score", "title"]
    chooser.evaluate(
        "node => node.open({columns: ['title', 'notes'], selected: ['title']})"
    )
    dialog.get_by_role("button", name="Deselect all", exact=True).click()
    dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(dialog).not_to_be_visible()
    assert page.evaluate("appliedColumns") == ["notes", "score", "title"]


def _script_names(requests):
    return sorted(
        {
            url.split("?")[0].rsplit("/", 1)[1]
            for url in requests
            if url.split("?")[0].endswith(".js")
        }
    )


# What a table page loads before anything on it is used
TABLE_PAGE_SCRIPTS = [
    "copy-button.js",
    "datasette-manager.js",
    "ds-module.js",
    "json-column-field.js",
    "menus.js",
    "recent.js",
    "table-layout.js",
    "table.js",
]


@pytest.mark.playwright
def test_table_page_loads_javascript_when_it_is_needed(page, datasette_server):
    from playwright.sync_api import expect

    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{datasette_server}data/projects")
    page.wait_for_load_state("networkidle")
    assert _script_names(requests) == TABLE_PAGE_SCRIPTS
    form = page.locator("form.filters")
    # With no filters the Apply filters button is quiet from the start
    expect(form).to_have_class(re.compile(r"\bfilters-unchanged\b"))

    # A column's menu
    del requests[:]
    page.locator('th[data-column="title"] .column-menu-trigger').click()
    expect(page.locator("#column-actions-menu")).to_be_visible()
    assert "column-menu.js" in _script_names(requests)
    page.keyboard.press("Escape")

    # The filter form, when it is first used: here by a change to it, which
    # is handled once its JavaScript has arrived
    del requests[:]
    row = page.locator(".filter-controls-row").first
    row.locator("select").first.select_option("title")
    expect(row.locator(".filter-row-add")).to_be_visible()
    assert {"table-filters.js", "autocomplete.js"} <= set(_script_names(requests))
    expect(form).not_to_have_class(re.compile(r"\bfilters-unchanged\b"))

    # The Columns dialog
    del requests[:]
    page.locator(".table-tools .columns-button").click()
    expect(page.locator("column-chooser dialog")).to_be_visible()
    assert {"table-columns.js", "column-chooser.js"} <= set(_script_names(requests))


@pytest.mark.playwright
@pytest.mark.parametrize(
    "query,module",
    (
        ("?title__contains=a", "table-filters.js"),
        ("?_col=title&_col=score", "table-columns.js"),
    ),
)
def test_table_page_loads_what_it_shows_with_the_page(
    page, datasette_server, query, module
):

    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{datasette_server}data/projects{query}")
    # A page with filters, or chosen columns, shows what that module adds as
    # soon as it has loaded
    assert module in _script_names(requests)
    if module == "table-filters.js":
        assert page.locator(".filter-row-remove").first.is_visible()
    else:
        assert page.locator(".columns-button-source").inner_text() == "from link"


@pytest.mark.playwright
def test_phone_table_page_loads_column_actions_when_used(page, datasette_server):
    from playwright.sync_api import expect

    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.set_viewport_size({"width": 390, "height": 800})
    page.goto(f"{datasette_server}data/projects")
    page.wait_for_load_state("networkidle")
    assert _script_names(requests) == TABLE_PAGE_SCRIPTS
    button = page.locator(".column-actions-mobile")
    expect(button).to_have_attribute("aria-expanded", "false")
    button.click()
    dialog = page.locator("#mobile-column-actions-dialog")
    expect(dialog).to_be_visible()
    expect(button).to_have_attribute("aria-expanded", "true")
    assert "mobile-column-actions.js" in _script_names(requests)
    dialog.get_by_role("button", name="Done").click()
    expect(dialog).not_to_be_visible()


@pytest.mark.playwright
def test_edit_tools_js_loaded_on_demand(page, datasette_server):
    requested = []
    page.on(
        "request",
        lambda request: (
            requested.append(request.url) if "/edit-tools.js" in request.url else None
        ),
    )
    page.goto(f"{datasette_server}data/projects")
    page.wait_for_load_state("networkidle")
    assert requested == []

    page.locator('button[data-table-action="insert-row"]').click()
    page.locator("#row-edit-dialog").wait_for()
    assert len(requested) == 1


@pytest.mark.playwright
def test_insert_row_flow_uses_custom_column_field(page, datasette_server):
    page.add_init_script("""
        (() => {
            let clipboardText = "";
            Object.defineProperty(navigator, "clipboard", {
                configurable: true,
                get: () => ({
                    writeText: async (text) => {
                        clipboardText = String(text);
                    },
                    readText: async () => clipboardText,
                }),
            });
        })();
        """)
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    bulk_insert = dialog.locator(".row-edit-bulk-insert")
    bulk_insert.wait_for()
    assert bulk_insert.inner_text() == "Insert multiple rows"
    current_url = page.url
    bulk_insert.click()
    assert page.url == current_url
    assert dialog.evaluate("node => node.open")
    assert dialog.locator(".row-edit-fields").is_hidden()
    assert dialog.locator(".row-edit-bulk").is_visible()
    assert dialog.locator(".row-edit-save").inner_text() == "Preview rows"
    assert (
        dialog.locator(".row-edit-bulk-note").inner_text()
        == "Paste TSV, CSV, or JSON. You can also open a file or drop it onto this textarea"
    )
    assert dialog.locator(".row-edit-bulk-open-file").inner_text() == "open a file"
    assert (
        dialog.locator(".row-edit-bulk-editor").evaluate(
            """node => Array.from(node.children)
            .filter((child) => !child.hidden)
            .map((child) => child.className)
            .join(" ")"""
        )
        == (
            "row-edit-bulk-note row-edit-input row-edit-bulk-textarea "
            "row-edit-bulk-actions"
        )
    )
    copy_template = dialog.locator(".row-edit-copy-template")
    assert copy_template.inner_text() == "Copy spreadsheet template"
    assert (
        dialog.get_by_label("Paste TSV, CSV, or JSON").get_attribute("id")
        == "row-edit-bulk-textarea"
    )
    assert dialog.locator(".row-edit-copy-template-label-narrow").text_content() == (
        "Copy template"
    )
    assert dialog.locator(".row-edit-bulk-template-note").inner_text() == (
        "You can paste the template into Google Sheets or Excel."
    )
    assert dialog.locator(".row-edit-bulk-template-note-narrow").text_content() == (
        "Paste into Google Sheets or Excel"
    )
    copy_template.click()
    page.wait_for_function(
        """() => document.querySelector(".row-edit-copy-template").textContent === "Copied" """
    )
    assert page.evaluate("navigator.clipboard.readText()") == (
        "title\tmetadata\tlogo\tnotes\tscore"
    )
    textarea = dialog.locator(".row-edit-bulk-textarea")
    textarea.fill("title\tmetadata\nFrom TSV\t{}")
    assert textarea.input_value() == "title\tmetadata\nFrom TSV\t{}"
    dropped_value = textarea.evaluate("""node => new Promise((resolve) => {
            node.addEventListener("input", () => resolve(node.value), { once: true });
            const file = new File(["\\n\\ntitle,metadata\\nFrom CSV,{}\\n,\\n  ,  \\n"], "rows.csv", { type: "text/csv" });
            const dataTransfer = new DataTransfer();
            dataTransfer.items.add(file);
            node.dispatchEvent(new DragEvent("dragenter", { bubbles: true, cancelable: true, dataTransfer }));
            node.dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer }));
            node.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer }));
        })""")
    assert dropped_value == "\n\ntitle,metadata\nFrom CSV,{}\n,\n  ,  \n"
    dialog.locator(".row-edit-save").click()
    assert dialog.evaluate("node => node.open")
    assert dialog.locator(".row-edit-bulk-textarea").is_hidden()
    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    assert dialog.locator(".row-edit-bulk-preview-summary").inner_text() == (
        "Previewing 1 row."
    )
    preview_text = dialog.locator(".row-edit-bulk-preview-table").inner_text()
    assert "id" in preview_text
    assert "title" in preview_text
    assert "metadata" in preview_text
    assert "From CSV" in preview_text
    assert dialog.locator(".row-edit-bulk-preview-auto").first.text_content() == "auto"
    assert "null" not in preview_text
    assert "undefined" not in preview_text
    preview_cell_style = dialog.locator(
        ".row-edit-bulk-preview-table td"
    ).first.evaluate(
        """node => ({
            overflowWrap: getComputedStyle(node).overflowWrap,
            whiteSpace: getComputedStyle(node).whiteSpace
        })"""
    )
    assert preview_cell_style == {
        "overflowWrap": "anywhere",
        "whiteSpace": "normal",
    }
    assert dialog.locator(".row-edit-cancel").inner_text() == "Back"
    dialog.locator(".row-edit-cancel").click()
    assert dialog.evaluate("node => node.open")
    assert dialog.locator(".row-edit-bulk-textarea").is_visible()
    assert dialog.locator(".row-edit-bulk-textarea").input_value() == (
        "\n\ntitle,metadata\nFrom CSV,{}\n,\n  ,  \n"
    )
    assert dialog.locator(".row-edit-save").inner_text() == "Preview rows"
    single_insert = dialog.locator(".row-edit-single-insert")
    assert single_insert.inner_text() == "Insert single row"
    single_insert.click()
    assert dialog.locator(".row-edit-bulk").is_hidden()
    assert dialog.locator(".row-edit-fields").is_visible()
    assert dialog.locator(".row-edit-save").inner_text() == "Insert row"
    dialog.locator('input[name="title"]').fill("Launch Datasette Cloud")
    dialog.locator('textarea[name="metadata"]').fill(
        '{"ok": false, "source": "playwright"}'
    )
    dialog.locator('textarea[name="notes"]').fill("Inserted from Playwright")

    asset = dialog.locator(".playwright-asset-picker")
    asset.wait_for()
    assert asset.get_attribute("data-column") == "logo"
    assert asset.get_attribute("data-database") == "data"
    assert asset.get_attribute("data-table") == "projects"
    assert asset.get_attribute("data-mode") == "insert"
    asset.locator(".playwright-asset-select").click()
    assert asset.locator(".playwright-asset-value").inner_text() == "asset-from-plugin"

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Inserted row 2").wait_for()
    row = page.locator('tr[data-row="2"]')
    row.wait_for()
    assert "Launch Datasette Cloud" in row.inner_text()

    data = project_row(datasette_server, 2)
    assert data["title"] == "Launch Datasette Cloud"
    assert data["metadata"] == '{"ok": false, "source": "playwright"}'
    assert data["logo"] == "asset-from-plugin"
    assert data["notes"] == "Inserted from Playwright"
    assert data["score"] == 5


@pytest.mark.playwright
def test_bulk_insert_preview_inserts_rows(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator(".row-edit-bulk-insert").click()
    dialog.locator(".row-edit-bulk-textarea").fill(
        json.dumps(
            {
                "metadata": [{"title": "Ignored", "metadata": "{}"}],
                "projects": [
                    {"title": "Bulk one", "metadata": "{}"},
                    {"title": "Bulk two", "metadata": "{}"},
                ],
            }
        )
    )
    dialog.locator(".row-edit-save").click()
    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    dialog.locator(".row-edit-save").click()
    dialog.locator(
        ".row-edit-bulk-progress-status", has_text="2 rows inserted."
    ).wait_for()
    assert dialog.locator(".row-edit-cancel").inner_text() == "Close and view table"
    dialog.locator(".row-edit-cancel").click()
    page.wait_for_load_state("domcontentloaded")
    assert page.url == f"{datasette_server}data/projects"

    assert project_rows(datasette_server, title="Bulk one")
    assert project_rows(datasette_server, title="Bulk two")


@pytest.mark.playwright
def test_bulk_insert_upsert_option_updates_existing_and_inserts_new(
    page, datasette_server
):
    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/upsert_items")
    textarea = dialog.locator(".row-edit-bulk-textarea")
    conflict_field = dialog.locator(".row-edit-bulk-conflict")
    conflict_select = dialog.locator(".row-edit-bulk-conflict-mode")

    assert conflict_field.is_hidden()
    textarea.fill("title\nNo primary key")
    assert conflict_field.is_hidden()

    textarea.fill(
        "id,title,metadata\nexisting,Updated by upsert,{}\nnew,Inserted by upsert,{}"
    )
    assert conflict_field.is_visible()
    assert (
        dialog.locator(".row-edit-bulk-conflict-label").inner_text()
        == "If the row exists already"
    )
    assert conflict_select.input_value() == "ignore"
    assert (
        conflict_select.evaluate("""node => Array.from(node.options)
        .filter((option) => !option.hidden)
        .map((option) => option.textContent.trim())""")
        == [
            "Stop with an error",
            "Skip existing rows",
            "Update existing and insert new",
        ]
    )

    conflict_select.select_option("upsert")
    assert conflict_select.input_value() == "upsert"
    dialog.locator(".row-edit-save").click()

    assert dialog.locator(".row-edit-save").inner_text() == "Update or insert rows"
    preview_text = dialog.locator(".row-edit-bulk-preview-table").inner_text()
    assert "Updated by upsert" in preview_text
    assert "Inserted by upsert" in preview_text

    dialog.locator(".row-edit-save").click()
    dialog.locator(
        ".row-edit-bulk-progress-status", has_text="2 rows upserted."
    ).wait_for()

    assert upsert_item_row(datasette_server, "existing")["title"] == (
        "Updated by upsert"
    )
    assert upsert_item_row(datasette_server, "new")["title"] == "Inserted by upsert"


@pytest.mark.playwright
def test_bulk_insert_large_csv_file_upserts(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(f"{datasette_server}data/upsert_items")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    # The import tools are only fetched for inserting multiple rows
    assert not page.evaluate(IMPORT_TOOLS_LOADED)
    dialog.locator(".row-edit-bulk-insert").click()
    page.wait_for_function(IMPORT_TOOLS_LOADED)
    # Several batches, without needing a file of many megabytes
    set_import_batch_rows(page, 2500)

    def rows(padding):
        return [f"existing,Updated by file,{padding}"] + [
            f"new-{i},Title {i},{padding}" for i in range(1, 12001)
        ]

    dialog.locator(".row-edit-bulk-file-input").set_input_files(
        {
            "name": "items.csv",
            "mimeType": "text/csv",
            "buffer": _large_csv(rows, header="id,title,metadata"),
        }
    )
    # The file takes the place of the textarea, which stays empty
    expect(dialog.locator(".row-edit-bulk-file")).to_be_visible()
    assert (
        dialog.locator(".row-edit-bulk-file-name")
        .inner_text()
        .startswith("items.csv (1.")
    )
    assert dialog.locator(".row-edit-bulk-textarea").is_hidden()
    assert dialog.locator(".row-edit-bulk-textarea").input_value() == ""
    # Its header has the primary key, so what to do about existing rows
    conflict_select = dialog.locator(".row-edit-bulk-conflict-mode")
    assert dialog.locator(".row-edit-bulk-conflict").is_visible()
    conflict_select.select_option("upsert")

    dialog.locator(".row-edit-save").click()
    assert dialog.locator(".row-edit-save").inner_text() == "Update or insert rows"
    summary = dialog.locator(".row-edit-bulk-preview-summary").inner_text()
    assert summary.startswith("Previewing the first 100 rows of this 1.")
    assert summary.endswith(" MB file.")
    assert dialog.locator(".row-edit-bulk-preview-table tbody tr").count() == 100

    # Back shows the file again
    dialog.locator(".row-edit-cancel").click()
    assert dialog.locator(".row-edit-bulk-file").is_visible()
    dialog.locator(".row-edit-save").click()

    dialog.locator(".row-edit-save").click()
    dialog.locator(
        ".row-edit-bulk-progress-status", has_text="12,001 rows upserted."
    ).wait_for()
    assert dialog.locator(".row-edit-cancel").inner_text() == "Close and view table"
    assert dialog.locator(".row-edit-save").is_disabled()
    assert _data_query(
        datasette_server,
        "select count(*), sum(title = 'Updated by file') from upsert_items "
        "where id = 'existing' or id like 'new-%'",
    ) == [[12001, 1]]

    with page.expect_navigation():
        dialog.locator(".row-edit-cancel").click()


@pytest.mark.playwright
def test_bulk_insert_large_csv_file_bad_rows(page, datasette_server):
    from playwright.sync_api import expect

    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/bulk_defaults")
    before = _data_query(datasette_server, "select count(*) from bulk_defaults")[0][0]

    def rows(padding):
        result = []
        for i in range(1, 12001):
            score = "lots" if i == 3000 else i
            extra = ",extra" if i == 8000 else ""
            result.append(f"{padding} {i},{score}{extra}")
        return result

    dialog.locator(".row-edit-bulk-file-input").set_input_files(
        {
            "name": "defaults.csv",
            "mimeType": "text/csv",
            "buffer": _large_csv(rows, header="title,score"),
        }
    )
    expect(dialog.locator(".row-edit-bulk-file")).to_be_visible()
    # No primary key in the file, so nothing to ask about existing rows
    assert dialog.locator(".row-edit-bulk-conflict").is_hidden()
    dialog.locator(".row-edit-save").click()
    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    dialog.locator(".row-edit-save").click()

    question = dialog.locator(".import-progress-question")
    expect(question).to_be_visible()
    assert dialog.locator(".import-progress-message").inner_text() == (
        "Row 3,000, on line 3,001, score must be a number"
    )
    assert dialog.locator(".row-edit-cancel").is_disabled()
    question.get_by_text("Skip this row").click()

    expect(dialog.locator(".import-progress-message")).to_have_text(
        "Row 8,000, on line 8,001, has 3 values, but only 2 columns were provided."
    )
    question.get_by_text("Stop import").click()

    dialog.locator(
        ".row-edit-bulk-progress-status",
        has_text="Import stopped. 7,998 rows inserted, 1 skipped.",
    ).wait_for()
    assert dialog.locator(".row-edit-cancel").inner_text() == "Close and view table"
    # status was not in the file, so its default was used
    assert _data_query(
        datasette_server,
        "select count(*), sum(status = 'todo'), max(score) from bulk_defaults",
    ) == [[before + 7998, before + 7998, 7999]]


@pytest.mark.playwright
def test_bulk_insert_skip_existing_rows_reports_counts(page, datasette_server):
    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/upsert_items")
    dialog.locator(".row-edit-bulk-textarea").fill(
        "id,title\nexisting,Not used\nnew-1,One\nnew-2,Two\nnew-1,One again"
    )
    assert dialog.locator(".row-edit-bulk-conflict-mode").input_value() == "ignore"
    dialog.locator(".row-edit-save").click()
    dialog.locator(".row-edit-save").click()
    # How many were inserted, and how many were skipped as existing
    dialog.locator(
        ".row-edit-bulk-progress-status",
        has_text="2 rows inserted, 2 already existed.",
    ).wait_for()
    assert upsert_item_row(datasette_server, "existing")["title"] != "Not used"
    assert upsert_item_row(datasette_server, "new-1")["title"] == "One"


@pytest.mark.playwright
def test_bulk_insert_conflicts_hide_upsert_without_update_permission(
    page, datasette_server
):
    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/bulk_defaults")
    textarea = dialog.locator(".row-edit-bulk-textarea")
    conflict_field = dialog.locator(".row-edit-bulk-conflict")
    conflict_select = dialog.locator(".row-edit-bulk-conflict-mode")

    textarea.fill("title\nOnly title")
    assert conflict_field.is_hidden()

    textarea.fill("id,title\n1,Only title")
    assert conflict_field.is_visible()
    assert conflict_select.input_value() == "ignore"
    assert (
        conflict_select.evaluate("""node => Array.from(node.options)
        .filter((option) => !option.hidden)
        .map((option) => option.textContent.trim())""")
        == [
            "Stop with an error",
            "Skip existing rows",
        ]
    )
    assert conflict_select.locator('option[value="upsert"]').evaluate(
        "node => node.hidden && node.disabled"
    )


@pytest.mark.playwright
def test_bulk_insert_live_validation_reports_unknown_columns(page, datasette_server):
    dialog = open_bulk_insert_dialog(page, f"{datasette_server}data/projects")
    textarea = dialog.locator(".row-edit-bulk-textarea")
    error = dialog.locator(".row-edit-error")
    save = dialog.locator(".row-edit-save")

    textarea.fill(json.dumps([{"id2": 1, "title": "Unknown column"}]))
    error.wait_for()
    assert error.inner_text() == "JSON row 1 has unknown column id2."
    assert save.is_disabled()
    assert textarea.evaluate("node => document.activeElement === node")

    textarea.fill("id2,title\n1,Unknown column")
    assert error.inner_text() == "Unknown column id2 in header row."
    assert save.is_disabled()

    textarea.fill("[")
    assert error.is_hidden()
    assert not save.is_disabled()

    textarea.fill(json.dumps([{"id": 1, "title": "Known column"}]))
    assert error.is_hidden()
    assert not save.is_disabled()
    assert dialog.locator(".row-edit-bulk-conflict").is_visible()
    assert dialog.locator(".row-edit-bulk-conflict-mode").input_value() == "ignore"


@pytest.mark.playwright
def test_bulk_insert_omits_columns_absent_from_pasted_input(page, datasette_server):
    page.goto(f"{datasette_server}data/bulk_defaults")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator(".row-edit-bulk-insert").click()
    dialog.locator(".row-edit-bulk-textarea").fill("title\nOnly title")
    dialog.locator(".row-edit-save").click()

    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    preview_text = dialog.locator(".row-edit-bulk-preview-table").inner_text()
    assert "Only title" in preview_text
    assert "undefined" not in preview_text
    assert dialog.locator(".row-edit-bulk-preview-auto").inner_text() == "auto"

    dialog.locator(".row-edit-save").click()
    dialog.locator(
        ".row-edit-bulk-progress-status", has_text="1 row inserted."
    ).wait_for()

    rows = bulk_default_rows(datasette_server, title="Only title")
    assert rows == [
        {
            "id": 1,
            "title": "Only title",
            "status": "todo",
            "score": 5,
        }
    ]


@pytest.mark.playwright
def test_bulk_insert_preview_accepts_single_column_input(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator(".row-edit-bulk-insert").click()
    dialog.locator(".row-edit-bulk-textarea").fill("title\none\ntwo\nthree")
    dialog.locator(".row-edit-save").click()

    assert dialog.locator(".row-edit-save").inner_text() == "Insert these rows"
    assert dialog.locator(".row-edit-bulk-preview-summary").inner_text() == (
        "Previewing 3 rows."
    )
    preview_text = dialog.locator(".row-edit-bulk-preview-table").inner_text()
    assert "one" in preview_text
    assert "two" in preview_text
    assert "three" in preview_text
    assert "null" not in preview_text
    assert "undefined" not in preview_text


@pytest.mark.playwright
def test_edit_row_flow_validates_json_and_saves_changes(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    assert dialog.locator(".row-edit-bulk-insert").is_hidden()
    assert dialog.locator(".row-edit-single-insert").is_hidden()
    assert dialog.locator(".row-edit-bulk").is_hidden()
    title = dialog.locator('input[name="title"]')
    title.wait_for()
    title.fill("Build Datasette, edited")

    metadata = dialog.locator('textarea[name="metadata"]')
    metadata.fill("{")
    dialog.locator(
        ".row-edit-field-validation-error", has_text="Invalid JSON"
    ).wait_for()
    dialog.locator(".row-edit-save").click()
    assert dialog.evaluate("node => node.open")
    assert project_row(datasette_server, 1)["title"] == "Build Datasette"

    metadata.fill('{"ok": true, "edited": true}')
    dialog.locator(
        ".row-edit-field-validation-error", has_text="Invalid JSON"
    ).wait_for(state="hidden")
    dialog.locator('textarea[name="notes"]').fill("Edited from Playwright")
    asset = dialog.locator(".playwright-asset-picker")
    asset.wait_for()
    assert asset.get_attribute("data-mode") == "edit"
    asset.locator(".playwright-asset-select").click()

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Updated row 1").wait_for()
    row = page.locator('tr[data-row="1"]')
    assert "Build Datasette, edited" in row.inner_text()

    data = project_row(datasette_server, 1)
    assert data["title"] == "Build Datasette, edited"
    assert data["metadata"] == '{"ok": true, "edited": true}'
    assert data["logo"] == "asset-from-plugin"
    assert data["notes"] == "Edited from Playwright"


@pytest.mark.playwright
def test_edit_row_binary_control_shows_size_and_image_preview(page, datasette_server):
    page.goto(f"{datasette_server}data/binary_files")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    raw_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    raw_control.wait_for()
    assert (
        raw_control.locator(".row-edit-binary-size").inner_text() == "Binary: 4 bytes"
    )
    assert raw_control.locator(".row-edit-binary-preview img").count() == 0
    assert dialog.locator('textarea[name="data"]').count() == 0
    assert dialog.locator('input[type="hidden"][name="data"]').count() == 1

    dialog.locator(".row-edit-cancel").click()
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()

    image_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    image_control.wait_for()
    assert (
        image_control.locator(".row-edit-binary-size").inner_text()
        == f"Binary: {len(PNG_1X1_BYTES)} bytes"
    )
    image = image_control.locator(".row-edit-binary-preview img")
    image.wait_for()
    assert image.get_attribute("src").startswith("blob:")


@pytest.mark.playwright
def test_edit_row_binary_control_replaces_blob_from_file(page, datasette_server):
    replacement = b"Replacement \x00 bytes"

    page.goto(f"{datasette_server}data/binary_files")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()

    dialog = page.locator("#row-edit-dialog")
    binary_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    binary_control.wait_for()
    binary_control.locator('input[type="file"]').set_input_files(
        {
            "name": "replacement.bin",
            "mimeType": "application/octet-stream",
            "buffer": replacement,
        }
    )
    wait_for_binary_control_file(binary_control, len(replacement), "replacement.bin")

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Updated row 1").wait_for()
    assert binary_file_blob(datasette_server, 1) == replacement


@pytest.mark.playwright
def test_edit_row_binary_control_handles_null_blob(page, datasette_server):
    replacement = b"From NULL"

    page.goto(f"{datasette_server}data/binary_files")
    page.locator('tr[data-row="3"] button[data-row-action="edit"]').click()

    dialog = page.locator("#row-edit-dialog")
    binary_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    binary_control.wait_for()
    assert (
        binary_control.locator(".row-edit-binary-size").inner_text() == "No binary data"
    )
    binary_control.locator('input[type="file"]').set_input_files(
        {
            "name": "from-null.bin",
            "mimeType": "application/octet-stream",
            "buffer": replacement,
        }
    )
    wait_for_binary_control_file(binary_control, len(replacement), "from-null.bin")

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Updated row 3").wait_for()
    assert binary_file_blob(datasette_server, 3) == replacement


@pytest.mark.playwright
def test_insert_row_binary_control_accepts_pasted_file(page, datasette_server):
    pasted = b"Pasted \x00 bytes"

    page.goto(f"{datasette_server}data/binary_files")
    page.locator('button[data-table-action="insert-row"]').click()

    dialog = page.locator("#row-edit-dialog")
    dialog.wait_for()
    dialog.locator('input[name="name"]').fill("Pasted bytes")
    binary_control = dialog.locator('.row-edit-binary-control[data-column="data"]')
    binary_control.wait_for()
    binary_control.evaluate(
        """(node, bytes) => {
          const transfer = new DataTransfer();
          transfer.items.add(
            new File([new Uint8Array(bytes)], "pasted.bin", {
              type: "application/octet-stream"
            })
          );
          const event = new Event("paste", { bubbles: true, cancelable: true });
          Object.defineProperty(event, "clipboardData", { value: transfer });
          node.dispatchEvent(event);
        }""",
        list(pasted),
    )
    wait_for_binary_control_file(binary_control, len(pasted), "pasted.bin")

    dialog.locator(".row-edit-save").click()
    page.locator(".row-mutation-status", has_text="Inserted row 4").wait_for()
    assert binary_file_blob(datasette_server, 4) == pasted


@pytest.mark.playwright
def test_delete_row_flow_removes_row(page, datasette_server):
    page.goto(f"{datasette_server}data/projects")
    page.locator('tr[data-row="1"] button[data-row-action="delete"]').click()

    dialog = page.locator("#row-delete-dialog")
    dialog.wait_for()
    assert dialog.locator(".modal-title").inner_text() == "Delete row 1 from projects?"
    assert dialog.locator(".row-delete-label").inner_text() == "Build Datasette"
    # Enter does nothing until the lookup of what links to the row is done
    page.wait_for_function(
        "!document.querySelector('.row-delete-confirm')"
        ".hasAttribute('aria-disabled')"
    )
    dialog.locator(".row-delete-confirm").press("Enter")

    page.locator(".row-mutation-status", has_text="Deleted row 1").wait_for()
    page.locator('tr[data-row="1"]').wait_for(state="detached")
    assert project_rows(datasette_server, id=1) == []


@pytest.mark.playwright
def test_count_all(page, datasette_server):
    page.goto(datasette_server + "data/count_numbers?id__gt=1&_sort=id")
    assert page.locator(".table-count").inner_text() == "10,000+ rows"
    with page.expect_response("**/count_numbers/-/count?*") as response:
        page.get_by_role("button", name="count all", exact=True).click()
    assert response.value.request.method == "POST"
    assert response.value.request.post_data is None
    assert "content-type" not in response.value.request.headers
    assert response.value.json() == {"ok": True, "count": 10001}
    page.wait_for_function(
        'document.querySelector(".table-count").textContent === "10,001 rows"'
    )
    assert page.locator(".count-all").count() == 0
    assert "id" in page.locator("h3").first.inner_text()


@pytest.mark.playwright
@pytest.mark.parametrize("width", (390, 1280))
@pytest.mark.parametrize(
    "path",
    (
        "data/create-column-headings",
        "data/alter-column-headings",
        "data/create-column-label",
        "data/alter-column-label",
        "data/create-icon-button",
        "data/alter-icon-button",
        "data/tools",
        "data/schema",
        "data/row-toolbar",
        "data/row-detail",
        "data/card-sql",
        "data/row",
        "data/cards",
        "data/list-filters",
        "tag/items",
        "swatch/items",
        "table/items",
    ),
)
def test_resource_names_do_not_change_page_layout(
    page, name_collision_server, width, path
):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": width, "height": 664})
    page.goto(name_collision_server + path)
    expect(page.locator("h1")).to_be_visible()
    assert page.locator("body").bounding_box()["width"] == pytest.approx(width, abs=1)
    assert page.evaluate("document.documentElement.scrollWidth") <= width + 1
    page.mouse.move(width / 2, 550)
    page.mouse.wheel(0, 500)
    page.wait_for_function("scrollY > 0")


@pytest.mark.playwright
@pytest.mark.parametrize(
    "table",
    (
        "create-column-headings",
        "alter-column-headings",
        "create-column-label",
        "alter-column-label",
    ),
)
def test_row_pages_are_visible_with_component_table_names(
    page, name_collision_server, table
):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": 390, "height": 664})
    page.goto(f"{name_collision_server}data/{table}/1")
    expect(page.locator("h1")).to_be_visible()
    expect(page.locator(".row-fields")).to_be_visible()
    assert page.locator("body").bounding_box()["width"] == pytest.approx(390, abs=1)


@pytest.mark.playwright
def test_count_all_preserves_page_for_table_named_count(page, name_collision_server):
    from playwright.sync_api import expect

    page.goto(name_collision_server + "data/count?id__gt=1")
    page.get_by_role("button", name="count all", exact=True).click()
    expect(page.locator(".table-summary .table-count")).to_have_text("10,001 rows")
    expect(page.locator("h1")).to_be_visible()
    expect(page.locator("table.rows-and-columns")).to_be_visible()
    expect(page.locator(".count-all")).to_have_count(0)


@pytest.mark.playwright
def test_count_all_error_retry(page, datasette_server):
    page.goto(datasette_server + "data/count_numbers?id__gt=1")
    page.route(
        "**/count_numbers/-/count?*",
        lambda route: route.fulfill(
            status=400,
            content_type="application/json",
            body=json.dumps({"ok": False, "errors": ["Count query timed out"]}),
        ),
    )
    button = page.get_by_role("button", name="count all", exact=True)
    button.click()
    page.wait_for_function(
        'document.querySelector(".count-error").textContent === "Count query timed out"'
    )
    assert button.is_enabled()
    page.unroute("**/count_numbers/-/count?*")
    button.click()
    page.wait_for_function(
        'document.querySelector(".table-count").textContent === "10,001 rows"'
    )
    assert page.locator(".count-error").inner_text() == ""


@pytest.mark.playwright
def test_modal_lifecycle(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    expose_datasette_modal(page)
    page.evaluate(
        """() => {
            const trigger = document.createElement('button');
            trigger.id = 'modal-trigger';
            trigger.textContent = 'Open test modal';
            document.body.append(trigger);
            window.testModal = DatasetteModal.create();
            const dialog = testModal.dialog;
            dialog.id = 'test-modal';
            dialog.setAttribute('aria-labelledby', 'test-modal-title');
            dialog.innerHTML = `
                <h2 id="test-modal-title">Test modal</h2>
                <input aria-label="First field">
                <input aria-label="Second field">
                <button id="test-modal-cancel">Cancel</button>`;
            // Padding is part of the dialog, never a backdrop dismissal.
            dialog.style.padding = '30px';
            document.body.append(testModal);
            window.closeSources = [];
            testModal.beforeClose = source => {
                closeSources.push(source);
                return window.allowClose;
            };
            window.allowClose = false;
            trigger.onclick = () => testModal.show({
                returnFocusTo: trigger, initialFocus: dialog.querySelector('input')
            });
            dialog.querySelector('button').onclick = () => testModal.requestClose('cancel');
        }""",
    )
    trigger = page.locator("#modal-trigger")
    trigger.click()
    dialog = page.get_by_role("dialog", name="Test modal", exact=True)
    expect(dialog.get_by_role("textbox", name="First field")).to_be_focused()
    assert dialog.evaluate("node => node instanceof HTMLDialogElement")
    expect(dialog).to_have_css("display", "flex")
    # Native modality keeps background content inert and keyboard focus inside.
    page.keyboard.press("Tab")
    expect(dialog.get_by_role("textbox", name="Second field")).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(dialog.get_by_role("textbox", name="First field")).to_be_focused()
    trigger.evaluate("node => node.focus()")
    expect(dialog.get_by_role("textbox", name="First field")).to_be_focused()

    page.keyboard.down("Escape")
    assert page.evaluate("closeSources") == []
    page.keyboard.up("Escape")
    page.wait_for_function("closeSources.length === 1")
    assert page.evaluate("closeSources") == ["escape"]
    expect(dialog).to_be_visible()

    dialog.click(position={"x": 3, "y": 3})
    assert page.evaluate("closeSources") == ["escape"]
    # A drag which starts inside and ends on the backdrop must not dismiss.
    box = dialog.bounding_box()
    page.mouse.move(box["x"] + 3, box["y"] + 3)
    page.mouse.down()
    page.mouse.move(2, 2)
    page.mouse.up()
    assert page.evaluate("closeSources") == ["escape"]
    page.mouse.click(2, 2)
    assert page.evaluate("closeSources") == ["escape", "backdrop"]

    page.evaluate("testModal.busy = true; allowClose = true")
    expect(dialog).to_have_attribute("aria-busy", "true")
    page.keyboard.press("Escape")
    page.mouse.click(2, 2)
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_visible()
    assert page.evaluate("closeSources") == ["escape", "backdrop"]
    page.evaluate("testModal.busy = false")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()
    assert page.evaluate("closeSources") == ["escape", "backdrop", "cancel"]

    # Reopening, including an extra show() call, preserves the original return-focus target.
    trigger.click()
    page.evaluate("testModal.show()")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()

    # Completion bypasses busy/confirmation and must not steal a caller's focus.
    trigger.click()
    page.evaluate("""() => new Promise(resolve => {
        const next = document.createElement('button');
        next.id = 'after-save';
        next.textContent = 'Next action';
        document.body.append(next);
        testModal.dialog.addEventListener('close', resolve, {once: true});
        testModal.busy = true;
        testModal.close({restoreFocus: false});
        next.focus();
    })""")
    expect(dialog).not_to_be_visible()
    expect(page.locator("#after-save")).to_be_focused()


@pytest.mark.playwright
def test_modal_nested_escape_and_cleanup(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/projects")
    trigger = page.locator('tr[data-row="1"] button[data-row-action="edit"]')
    trigger.click()
    dialog = page.locator("#row-edit-dialog")
    field = dialog.locator('input[name="title"]')
    expect(field).to_be_visible()
    field.fill("Unsaved title")
    expose_datasette_modal(page)
    page.evaluate("""() => {
        window.confirmations = [];
        DatasetteModal.confirm = options => {
            confirmations.push(options.message);
            return Promise.resolve(false);
        };
    }""")
    # Plugin controls can consume Escape without closing their containing form.
    field.evaluate("""node => node.addEventListener('keydown', event => {
        if (event.key === 'Escape') event.preventDefault();
    }, {once: true})""")
    field.press("Escape")
    assert page.evaluate("confirmations") == []
    expect(dialog).to_be_visible()
    field.press("Escape")
    page.wait_for_function("confirmations.length === 1")
    assert page.evaluate("confirmations") == ["Discard unsaved changes to this row?"]

    # A nested native modal closes independently, then returns focus to its field.
    expose_datasette_modal(page)
    field.evaluate("""node => {
        node.focus();
        window.nestedModal = DatasetteModal.create();
        nestedModal.dialog.setAttribute('aria-label', 'Nested picker');
        nestedModal.dialog.innerHTML = '<button>Choose</button>';
        node.closest('dialog').append(nestedModal);
        nestedModal.show();
    }""")
    nested = page.get_by_role("dialog", name="Nested picker")
    page.keyboard.press("Escape")
    expect(nested).not_to_be_visible()
    expect(dialog).to_be_visible()
    expect(field).to_be_focused()
    assert page.evaluate("confirmations.length") == 1

    # Closing before keyup cancels the pending confirmation, including on reopen.
    page.keyboard.down("Escape")
    dialog.locator(".row-edit-cancel").click()
    expect(dialog).not_to_be_visible()
    trigger.click()
    page.keyboard.up("Escape")
    expect(field).to_be_visible()
    assert page.evaluate("confirmations.length") == 1
    expect(dialog).to_be_visible()
    # Native cancel (e.g. an accessibility action) does not wait for keyboard input.
    field.fill("Another edit")
    dialog.evaluate(
        "node => node.dispatchEvent(new Event('cancel', {cancelable: true}))"
    )
    assert page.evaluate("confirmations.length") == 2
    dialog.locator(".row-edit-cancel").click()
    expect(trigger).to_be_focused()


@pytest.mark.playwright
@pytest.mark.parametrize("name", ["jump", "columns", "type", "mobile"])
def test_modal_consumers_dismiss_and_restore_focus(page, datasette_server, name):
    from playwright.sync_api import expect

    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    if name == "mobile":
        page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    page.goto(datasette_server + "data/projects")
    if name == "jump":
        trigger = page.locator("details.nav-menu summary")
        trigger.click()
        page.locator("[data-navigation-search-open]").click()
        dialog = page.locator("navigation-search dialog")
    elif name == "columns":
        # Open through its public API with a real, focused page control.
        trigger = page.locator("details.actions-menu-links summary")
        trigger.focus()
        page.evaluate("""async () => {
            await import("datasette/column-chooser.js");
            document.querySelector("column-chooser").open(
                {columns: ["id", "title"], selected: ["id"]}
            );
        }""")
        dialog = page.locator("column-chooser dialog")
    elif name == "type":
        trigger = page.locator("details.actions-menu-links summary")
        trigger.focus()
        page.evaluate("""async () => {
            const dialog = await import("datasette/set-column-type.js");
            dialog.openSetColumnTypeDialog(
                document.querySelector("th[data-column=title]")
            );
        }""")
        dialog = page.locator("#set-column-type-dialog")
    else:
        trigger = page.locator(".column-actions-mobile")
        trigger.click()
        dialog = page.locator("#mobile-column-actions-dialog")
    expect(dialog).to_be_visible()
    expect(dialog).to_have_css("border-radius", "8px" if name == "mobile" else "12px")
    expect(dialog).to_have_css("animation-name", "none")
    assert dialog.evaluate("node => node.parentElement.localName") == "datasette-modal"
    assert dialog.evaluate("node => node.getRootNode() === document")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()
    assert page_errors == []


@pytest.mark.playwright
def test_modal_disconnect_cleans_up_pending_escape(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    expose_datasette_modal(page)
    page.evaluate("""() => {
        window.detachable = DatasetteModal.create();
        detachable.dialog.setAttribute('aria-label', 'Detachable');
        detachable.dialog.innerHTML = '<button>Focus</button>';
        window.closeAttempts = 0;
        detachable.beforeClose = () => { closeAttempts++; return false; };
        document.body.append(detachable);
        detachable.show();
    }""")
    dialog = page.get_by_role("dialog", name="Detachable")
    page.keyboard.down("Escape")
    page.evaluate("detachable.remove()")
    page.keyboard.up("Escape")
    assert page.evaluate("closeAttempts") == 0
    assert page.evaluate("detachable.dialog.open") is False
    page.evaluate("document.body.append(detachable); detachable.show()")
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    page.wait_for_function("closeAttempts === 1")
    expect(dialog).to_be_visible()


@pytest.mark.playwright
def test_modal_before_close_can_return_a_promise(page, datasette_server):
    page.goto(datasette_server)
    expose_datasette_modal(page)
    result = page.evaluate("""async () => {
        const modal = DatasetteModal.create();
        modal.dialog.innerHTML = "<button>Close</button>";
        document.body.append(modal);
        const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
        const calls = [];
        let answer;
        const pendingGuard = (source) => {
            calls.push(source);
            return new Promise((resolve) => { answer = resolve; });
        };
        const out = {};

        // The dialog stays open while the promise is pending
        modal.beforeClose = pendingGuard;
        modal.show();
        out.returnedWhilePending = modal.requestClose("escape");
        out.openWhilePending = modal.dialog.open;
        // ... and further requests do not call the guard again
        out.returnedForSecondRequest = modal.requestClose("backdrop");
        out.callsWhilePending = calls.slice();

        answer(false);
        await tick();
        out.openAfterFalse = modal.dialog.open;

        modal.requestClose("backdrop");
        out.callsAfterAnswer = calls.slice();
        answer(true);
        await tick();
        out.openAfterTrue = modal.dialog.open;

        // Like a synchronous guard, only false keeps the dialog open
        modal.beforeClose = async () => {};
        modal.show();
        modal.requestClose();
        await tick();
        out.openAfterUndefined = modal.dialog.open;

        // A rejected promise keeps the dialog open and is still reported
        const rejection = new Promise((resolve) => {
            window.addEventListener("unhandledrejection", (event) => {
                event.preventDefault();
                resolve(event.reason.message);
            }, { once: true });
        });
        modal.beforeClose = () => Promise.reject(new Error("guard failed"));
        modal.show();
        modal.requestClose();
        out.rejection = await rejection;
        out.openAfterRejection = modal.dialog.open;

        // Synchronous guards still close straight away
        modal.beforeClose = () => true;
        out.returnedForSyncGuard = modal.requestClose();
        out.openAfterSyncGuard = modal.dialog.open;

        // An answer that arrives after the dialog was closed and reopened is stale
        modal.beforeClose = pendingGuard;
        modal.show();
        modal.requestClose();
        modal.close();
        modal.show();
        answer(true);
        await tick();
        out.openAfterStaleAnswer = modal.dialog.open;

        // Busy dialogs stay open even if the guard then allows closing
        modal.requestClose();
        modal.busy = true;
        answer(true);
        await tick();
        out.openWhileBusy = modal.dialog.open;

        modal.close();
        modal.remove();
        return out;
    }""")
    assert result == {
        "returnedWhilePending": False,
        "openWhilePending": True,
        "returnedForSecondRequest": False,
        "callsWhilePending": ["escape"],
        "openAfterFalse": True,
        "callsAfterAnswer": ["escape", "backdrop"],
        "openAfterTrue": False,
        "openAfterUndefined": False,
        "rejection": "guard failed",
        "openAfterRejection": True,
        "returnedForSyncGuard": True,
        "openAfterSyncGuard": False,
        "openAfterStaleAnswer": True,
        "openWhileBusy": True,
    }


@pytest.mark.playwright
@pytest.mark.parametrize("kind", ["create", "alter"])
def test_schema_modal_escape_confirmation_and_focus(page, datasette_server, kind):
    from playwright.sync_api import expect

    path = "data" if kind == "create" else "data/projects"
    page.goto(datasette_server + path)
    menu = page.locator("details.actions-menu-links")
    menu.locator("summary").click()
    selector = "data-database-action" if kind == "create" else "data-table-action"
    menu.locator(f'button[{selector}="{kind}-table"]').click()
    dialog = page.locator(f"#table-{kind}-dialog")
    if kind == "create":
        dialog.locator('input[name="table"]').fill("unsaved_table")
    else:
        dialog.locator(".table-alter-add-column").click()
    # Embedded browsers can silently dismiss native prompts, so discarding is
    # confirmed with an in-page dialog and never with window.confirm()
    native_prompts = []

    def dismiss(prompt):
        native_prompts.append(prompt.message)
        prompt.dismiss()

    page.on("dialog", dismiss)
    confirmation = page.locator("dialog.modal-confirm-dialog[open]")
    page.keyboard.press("Escape")
    expect(confirmation).to_be_visible()
    expect(confirmation.locator(".modal-confirm-message")).to_have_text(
        "Discard this new table?" if kind == "create" else "Discard table changes?"
    )
    expect(confirmation.locator(".modal-confirm-cancel")).to_have_text("Keep editing")
    expect(confirmation.locator(".modal-confirm-ok")).to_have_text("Discard")
    expect(confirmation.locator(".modal-confirm-ok")).to_be_focused()

    # Escape answers the confirmation without closing the dialog behind it
    page.keyboard.press("Escape")
    expect(confirmation).to_have_count(0)
    expect(dialog).to_be_visible()

    page.keyboard.press("Escape")
    confirmation.locator(".modal-confirm-cancel").click()
    expect(confirmation).to_have_count(0)
    expect(dialog).to_be_visible()

    page.keyboard.press("Escape")
    confirmation.locator(".modal-confirm-ok").click()
    expect(confirmation).to_have_count(0)
    expect(dialog).not_to_be_visible()
    expect(menu.locator("summary")).to_be_focused()
    assert native_prompts == []


@pytest.mark.playwright
def test_row_edit_discard_is_confirmed_in_page(page, datasette_server):
    from playwright.sync_api import expect

    native_prompts = []

    def dismiss(prompt):
        native_prompts.append(prompt.message)
        prompt.dismiss()

    page.on("dialog", dismiss)
    page.goto(datasette_server + "data/projects")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    field = dialog.locator('input[name="title"]')
    expect(field).to_be_visible()
    original_title = field.input_value()
    field.fill("Unsaved title")

    confirmation = page.locator("dialog.modal-confirm-dialog[open]")
    page.keyboard.press("Escape")
    expect(confirmation.locator(".modal-confirm-message")).to_have_text(
        "Discard unsaved changes to this row?"
    )
    confirmation.locator(".modal-confirm-cancel").click()
    expect(dialog).to_be_visible()
    expect(field).to_have_value("Unsaved title")
    expect(field).to_be_focused()

    # Clicking outside the dialog asks too, and Discard closes it unsaved
    page.mouse.click(2, 2)
    confirmation.locator(".modal-confirm-ok").click()
    expect(dialog).not_to_be_visible()
    assert native_prompts == []
    assert project_row(datasette_server, 1)["title"] == original_title


def record_native_prompts(page):
    native_prompts = []

    def dismiss(prompt):
        native_prompts.append(prompt.message)
        prompt.dismiss()

    page.on("dialog", dismiss)
    return native_prompts


@pytest.mark.playwright
def test_modal_alert(page, datasette_server):
    from playwright.sync_api import expect

    native_prompts = record_native_prompts(page)
    page.goto(datasette_server)
    expose_datasette_modal(page)
    page.evaluate("""() => {
        const trigger = document.createElement('button');
        trigger.id = 'alert-trigger';
        trigger.textContent = 'Show alert';
        document.body.append(trigger);
        window.dismissed = 0;
        trigger.onclick = async () => {
            const result = await DatasetteModal.alert(window.alertOptions);
            window.alertResult = result;
            window.dismissed += 1;
        };
        window.alertOptions = {message: 'Could not save.\\nPlease try again.'};
    }""")
    trigger = page.locator("#alert-trigger")
    alert = page.locator("dialog.modal-alert-dialog[open]")
    ok = alert.locator(".modal-alert-ok")

    trigger.click()
    # A modal alertdialog named by its message, as a screen reader announces it
    expect(
        page.get_by_role("alertdialog", name="Could not save. Please try again.")
    ).to_be_visible()
    assert alert.evaluate("node => node.matches(':modal')")
    assert alert.evaluate("node => node.parentElement.localName") == "datasette-modal"
    # Line breaks in the message are kept, as they are by window.alert()
    message = alert.locator(".modal-confirm-message")
    assert message.evaluate("node => node.textContent") == (
        "Could not save.\nPlease try again."
    )
    assert message.evaluate("node => getComputedStyle(node).whiteSpace") == "pre-wrap"
    # OK is the only button and has focus, so Enter dismisses the alert
    expect(alert.locator("button")).to_have_count(1)
    expect(ok).to_have_text("OK")
    expect(ok).to_be_focused()
    assert page.evaluate("dismissed") == 0
    page.keyboard.press("Enter")
    expect(alert).to_have_count(0)
    page.wait_for_function("dismissed === 1")
    assert page.evaluate("alertResult") is None
    # ... and focus goes back to where it was
    expect(trigger).to_be_focused()
    # The dialog is removed from the page, not just closed
    expect(page.locator("dialog.modal-alert-dialog")).to_have_count(0)

    # Escape and a click outside the dialog dismiss it too
    trigger.click()
    expect(ok).to_be_focused()
    page.keyboard.press("Escape")
    expect(alert).to_have_count(0)
    page.wait_for_function("dismissed === 2")
    expect(trigger).to_be_focused()
    trigger.click()
    expect(alert).to_be_visible()
    page.mouse.click(2, 2)
    expect(alert).to_have_count(0)
    page.wait_for_function("dismissed === 3")

    # The button can be relabelled, and an Error is shown as its string
    page.evaluate("""() => {
        window.alertOptions = {message: new TypeError('Failed to fetch'), okLabel: 'Close'};
    }""")
    trigger.click()
    expect(message).to_have_text("TypeError: Failed to fetch")
    expect(ok).to_have_text("Close")
    ok.click()
    expect(alert).to_have_count(0)

    # A long message scrolls, leaving the button on screen
    page.evaluate("""() => {
        window.alertOptions = {message: 'A long line of text. '.repeat(2000)};
    }""")
    trigger.click()
    expect(ok).to_be_in_viewport(ratio=1)
    assert message.evaluate("node => node.scrollHeight > node.clientHeight")
    ok.click()
    expect(alert).to_have_count(0)
    assert native_prompts == []


@pytest.mark.playwright
def test_modal_alert_on_top_of_another_dialog(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    expose_datasette_modal(page)
    page.evaluate("""() => {
        window.outerModal = DatasetteModal.create();
        outerModal.dialog.id = 'outer-modal';
        outerModal.dialog.innerHTML = '<button id="outer-button">Save</button>';
        document.body.append(outerModal);
        outerModal.show();
        DatasetteModal.alert({message: 'Could not save'});
    }""")
    alert = page.locator("dialog.modal-alert-dialog[open]")
    expect(alert.locator(".modal-alert-ok")).to_be_focused()
    # Escape dismisses the alert and leaves the dialog behind it open
    page.keyboard.press("Escape")
    expect(alert).to_have_count(0)
    expect(page.locator("#outer-modal")).to_be_visible()
    expect(page.locator("#outer-button")).to_be_focused()


@pytest.mark.playwright
def test_edit_tools_load_failure_is_shown_in_page(page, datasette_server, browser_name):
    from playwright.sync_api import expect

    native_prompts = record_native_prompts(page)
    page.route("**/edit-tools.js*", lambda route: route.abort())
    page.goto(datasette_server + "data/projects")
    edit_button = page.locator('tr[data-row="1"] button[data-row-action="edit"]')
    edit_button.click()
    alert = page.locator("dialog.modal-alert-dialog[open]")
    expect(alert.locator(".modal-confirm-message")).to_have_text(
        "Could not load this feature. Check your connection, then try again or "
        "reload the page."
    )
    expect(page.locator("#row-edit-dialog")).to_have_count(0)
    alert.locator(".modal-alert-ok").click()
    expect(alert).to_have_count(0)
    expect(edit_button).not_to_have_attribute("aria-busy", "true")

    page.unroute("**/edit-tools.js*")
    edit_button.click()
    if browser_name == "webkit":
        # WebKit keeps the failed module for the life of the page, so the
        # error is shown again until the page is reloaded
        expect(alert.locator(".modal-confirm-message")).to_contain_text(
            "Could not load this feature"
        )
        alert.locator(".modal-alert-ok").click()
        page.reload()
        page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    # Trying again works once the script can be loaded
    expect(page.locator("#row-edit-dialog")).to_be_visible()
    assert native_prompts == []


@pytest.mark.playwright
def test_api_explorer_errors_are_shown_in_page(page, datasette_server):
    from playwright.sync_api import expect

    native_prompts = record_native_prompts(page)
    page.goto(datasette_server + "-/api")
    alert = page.locator("dialog.modal-alert-dialog[open]")
    message = alert.locator(".modal-confirm-message")
    ok = alert.locator(".modal-alert-ok")

    page.locator("summary", has_text="POST").click()
    post_form = page.locator("#api-explorer-post")
    post_form.locator("textarea").fill("{not json")
    format_button = page.locator("#json-format")
    format_button.click()
    expect(message).to_contain_text("Error parsing JSON: SyntaxError")
    ok.click()
    expect(alert).to_have_count(0)
    expect(format_button).to_be_focused()

    post_form.locator('input[name="path"]').fill("/data/projects/-/insert")
    post_form.locator('input[type="submit"]').click()
    expect(message).to_contain_text("Invalid JSON: SyntaxError")
    ok.click()

    # A response that is not JSON
    page.locator("summary", has_text="GET").click()
    get_form = page.locator("#api-explorer-get")
    get_form.locator('input[name="path"]').fill("/data/projects")
    get_form.locator('input[type="submit"]').click()
    expect(message).to_contain_text("SyntaxError")
    ok.click()
    expect(alert).to_have_count(0)
    assert native_prompts == []


MENU_CASES = [
    ("app", "", "details.nav-menu summary", "#app-menu-panel"),
    ("database", "data", "details.actions-menu-links summary", "#actions-menu-panel"),
    (
        "column",
        "data/projects",
        'th[data-column="title"] .column-menu-trigger',
        "#column-actions-menu",
    ),
]


@pytest.mark.playwright
@pytest.mark.parametrize("width", [390, 1280])
def test_menu_patterns_use_shared_menus(page, datasette_server, width):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": width, "height": 1000})
    page.goto(datasette_server + "-/patterns/menus")
    samples = page.locator('.menu-pattern-open [role="menu"]')
    expect(samples).to_have_count(3)
    for sample in samples.all():
        expect(sample).to_be_visible()
    for kind in ("app", "database", "column"):
        panel_id = f"closed-{kind}-panel"
        trigger = page.locator(f'[aria-controls="{panel_id}"]')
        trigger.click()
        panel = page.locator(f"#{panel_id}")
        expect(panel).to_be_visible()
        assert panel.evaluate(
            "node => node.classList.contains('datasette-menu-floating')"
        )
        expect(trigger).to_be_focused()
        page.keyboard.press("ArrowDown")
        expect(panel.get_by_role("menuitem").first).to_be_focused()
        panel.get_by_role("menuitem").first.click()
        expect(panel).not_to_be_visible()
        expect(page).to_have_url(datasette_server + "-/patterns/menus")
    trigger = page.locator(".menu-pattern-closed .column-menu-trigger")
    assert trigger.bounding_box()["height"] == 24
    expect(page.locator(".menu-pattern-closed details[open]")).to_have_count(0)


@pytest.mark.playwright
@pytest.mark.parametrize("width", [390, 1280])
def test_portfolio_uses_shared_menus(page, datasette_server, width):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": width, "height": 1000})
    page.goto(datasette_server + "-/patterns")
    for panel_id in (
        "app-menu-panel",
        "pattern-database-actions",
        "pattern-table-actions",
    ):
        trigger = page.locator(f'[aria-controls="{panel_id}"]')
        trigger.click()
        panel = page.locator(f"#{panel_id}")
        expect(panel).to_be_visible()
        assert panel.evaluate(
            "node => node.classList.contains('datasette-menu-floating')"
        )
        expect(trigger).to_be_focused()
        page.keyboard.press("ArrowDown")
        expect(panel.get_by_role("menuitem").first).to_be_focused()
        page.keyboard.press("Escape")
        expect(panel).not_to_be_visible()
        expect(trigger).to_be_focused()


@pytest.mark.playwright
@pytest.mark.parametrize("width", [390, 590])
@pytest.mark.parametrize(
    "path,trigger_selector,panel_selector",
    [
        ("", "details.nav-menu summary", "#app-menu-panel"),
        ("data", "details.actions-menu-links summary", "#actions-menu-panel"),
        ("data/projects", "details.actions-menu-links summary", "#actions-menu-panel"),
    ],
)
def test_narrow_menus_stay_near_trigger(
    page, datasette_server, width, path, trigger_selector, panel_selector
):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": width, "height": 1000})
    page.goto(datasette_server + path)
    trigger = page.locator(trigger_selector)
    trigger.click()
    panel = page.locator(panel_selector)
    expect(panel).to_be_visible()
    anchor = trigger.bounding_box()
    menu = panel.bounding_box()
    gap = 0 if panel_selector == "#app-menu-panel" else 8
    assert menu["y"] - (anchor["y"] + anchor["height"]) == pytest.approx(gap, abs=1)
    assert menu["x"] >= 12
    assert menu["x"] + menu["width"] <= width - 12


@pytest.mark.playwright
@pytest.mark.parametrize("kind,path,trigger_selector,panel_selector", MENU_CASES)
@pytest.mark.parametrize("width,height", [(1280, 800), (590, 500), (320, 240)])
def test_menus_fit_viewport(
    page, datasette_server, kind, path, trigger_selector, panel_selector, width, height
):
    from playwright.sync_api import expect

    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    # Open before resizing: at phone widths the table uses cards and a separate
    # column picker, while an already-open column menu should still fit.
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(datasette_server + path)
    trigger = page.locator(trigger_selector)
    trigger.click()
    panel = page.locator(panel_selector)
    expect(panel).to_be_visible()
    page.set_viewport_size({"width": width, "height": height})
    page.wait_for_function(
        """selector => {
        const r = document.querySelector(selector).getBoundingClientRect();
        return r.left >= 11 && r.top >= 11 &&
            r.right <= innerWidth - 11 && r.bottom <= innerHeight - 11;
    }""",
        arg=panel_selector,
    )
    assert panel.evaluate("node => node.scrollWidth <= node.clientWidth + 1")
    if kind == "column" and height == 240:
        assert panel.evaluate("node => node.scrollHeight > node.clientHeight")
        page.keyboard.press("End")
        assert panel.evaluate("node => node.contains(document.activeElement)")
        assert panel.evaluate("node => node.scrollTop > 0")
    if kind != "column":
        # These controls are available directly on phones, too.
        page.keyboard.press("Escape")
        trigger.click()
        expect(panel).to_be_visible()
        if width <= 600:
            minimum_height = 44 if kind == "app" else 48
            assert panel.locator("[role=menuitem]").first.evaluate(
                "(node, minimum) => node.getBoundingClientRect().height >= minimum",
                minimum_height,
            )
    page.keyboard.press("Escape")
    expect(panel).not_to_be_visible()
    expect(trigger).to_have_attribute("aria-expanded", "false")
    assert errors == []


@pytest.mark.playwright
@pytest.mark.parametrize("kind,path,trigger_selector,panel_selector", MENU_CASES)
@pytest.mark.parametrize("key", ["ArrowDown", "ArrowUp"])
def test_menu_pointer_open_waits_for_keyboard_navigation(
    page, datasette_server, kind, path, trigger_selector, panel_selector, key
):
    from playwright.sync_api import expect

    page.goto(datasette_server + path)
    trigger = page.locator(trigger_selector)
    panel = page.locator(panel_selector)
    trigger.click()
    expect(panel).to_be_visible()
    expect(trigger).to_be_focused()
    assert not panel.evaluate("node => node.contains(document.activeElement)")
    page.keyboard.press(key)
    items = panel.locator("[role=menuitem]")
    expect(items.first if key == "ArrowDown" else items.last).to_be_focused()
    page.keyboard.press("Escape")
    expect(panel).not_to_be_visible()
    expect(trigger).to_be_focused()


@pytest.mark.playwright
@pytest.mark.parametrize("kind,path,trigger_selector,panel_selector", MENU_CASES)
def test_menu_keyboard_and_dismissal(
    page, datasette_server, kind, path, trigger_selector, panel_selector
):
    from playwright.sync_api import expect

    page.goto(datasette_server + path)
    trigger = page.locator(trigger_selector)
    panel = page.locator(panel_selector)
    trigger.focus()
    page.keyboard.press("ArrowDown")
    expect(panel).to_be_visible()
    items = panel.locator("[role=menuitem]")
    expect(items.first).to_be_focused()
    page.keyboard.press("End")
    expect(items.last).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(items.first).to_be_focused()
    page.keyboard.press("Escape")
    expect(panel).not_to_be_visible()
    expect(trigger).to_be_focused()
    page.keyboard.press("ArrowUp")
    expect(items.last).to_be_focused()
    trigger.click()
    expect(panel).not_to_be_visible()
    expect(trigger).to_be_focused()
    trigger.click()
    page.locator("h1").click()
    expect(panel).not_to_be_visible()
    trigger.click()
    page.keyboard.press("Tab")
    expect(panel).not_to_be_visible()


@pytest.mark.playwright
def test_column_menu_actions_and_dialog_focus(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/projects")
    trigger = page.locator('th[data-column="title"] .column-menu-trigger')
    panel = page.locator("#column-actions-menu")
    # Choosing columns is the "Columns" button above the table, not an item
    # in each column's menu
    trigger.click()
    expect(panel).to_be_visible()
    expect(panel.get_by_role("menuitem", name="Choose columns")).to_have_count(0)
    page.keyboard.press("Escape")
    columns_button = page.locator(".table-tools .columns-button")
    columns_button.click()
    dialog = page.locator("column-chooser dialog")
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(columns_button).to_be_focused()
    trigger.click()
    panel.get_by_role("menuitem", name="Sort descending", exact=True).click()
    expect(page).to_have_url(datasette_server + "data/projects?_sort_desc=title")
    trigger.click()
    panel.get_by_role("menuitem", name="Hide this column", exact=True).click()
    expect(page.locator('th[data-column="title"]')).to_have_count(0)


@pytest.mark.playwright
@pytest.mark.parametrize(
    "path,first_column,column,expect_facet",
    (
        # The first column of a view is an ordinary column, see #2045
        ("fixtures/simple_view", "content", "content", True),
        # The first column of a table with a single primary key is that key
        ("fixtures/simple_primary_key", "id", "id", False),
        # A compound primary key table starts with a link column, which has
        # no menu, so its first primary key column can still be faceted
        ("fixtures/compound_primary_key", "Link", "pk1", True),
    ),
)
def test_column_menu_facet_by_this_for_first_column(
    page, datasette_server, path, first_column, column, expect_facet
):
    from playwright.sync_api import expect

    page.goto(datasette_server + path)
    first_th = page.locator("table.rows-and-columns thead th[data-column]").first
    expect(first_th).to_have_attribute("data-column", first_column)
    expect(
        page.locator('th[data-is-link-column="1"] .column-menu-trigger')
    ).to_have_count(0)
    page.locator(f'th[data-column="{column}"] .column-menu-trigger').click()
    panel = page.locator("#column-actions-menu")
    expect(panel).to_be_visible()
    facet_item = panel.get_by_role("menuitem", name="Facet by this", exact=True)
    if not expect_facet:
        expect(facet_item).to_have_count(0)
        return
    facet_item.click()
    expect(page).to_have_url(re.compile(rf"[?&]_facet={column}(&|$)"))
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/projects")
    # The signed-in label uses the same header layout as the anonymous fixture.
    page.locator("header.app-header nav").evaluate("""node => {
        const actor = document.createElement('div');
        actor.className = 'actor';
        actor.innerHTML = '<strong>root</strong>';
        node.append(actor);
    }""")
    assert page.locator("header.app-header").evaluate("""node => {
        const actor = node.querySelector('.actor').getBoundingClientRect();
        const icon = node.querySelector('summary svg').getBoundingClientRect();
        return Math.abs(actor.top + actor.height / 2 - icon.top - icon.height / 2) < 1;
    }""")
    app = page.locator("details.nav-menu summary")
    actions = page.locator("details.actions-menu-links summary")
    app.click()
    actions.click()
    expect(page.locator("#app-menu-panel")).not_to_be_visible()
    expect(page.locator("#actions-menu-panel")).to_be_visible()
    assert page.locator(".datasette-menu-floating").count() == 1
    page.keyboard.press("Escape")
    assert page.locator("header.app-header").evaluate("""node =>
        Math.abs(node.getBoundingClientRect().height -
            2.6 * parseFloat(getComputedStyle(document.documentElement).fontSize)) < 1
    """)


@pytest.mark.playwright
def test_menu_long_plugin_content_and_no_popover_fallback(page, datasette_server):
    from playwright.sync_api import expect

    page.add_init_script("HTMLElement.prototype.showPopover = undefined")
    page.set_viewport_size({"width": 390, "height": 360})
    page.goto(datasette_server)
    # Emulate plugin links with long, unbroken names and enough items to scroll.
    page.locator("#app-menu-panel ul").evaluate("""node => {
        for (let i = 0; i < 20; i++) {
            const li = document.createElement('li');
            const a = document.createElement('a');
            a.href = '#plugin';
            a.role = 'menuitem';
            a.textContent = 'Plugin-' + i + '-' + 'x'.repeat(100);
            li.append(a);
            node.append(li);
        }
    }""")
    page.locator("details.nav-menu summary").click()
    panel = page.locator("#app-menu-panel")
    expect(panel).to_be_visible()
    assert panel.evaluate("node => node.scrollWidth <= node.clientWidth + 1")
    assert panel.evaluate("node => node.scrollHeight > node.clientHeight")
    page.keyboard.press("End")
    expect(panel.get_by_role("menuitem").last).to_be_focused()
    assert panel.evaluate("node => node.scrollTop > 0")
    page.keyboard.press("Escape")
    expect(panel).not_to_be_visible()


@pytest.mark.playwright
def test_long_values_are_clamped_and_expand(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/long_notes")
    # Only the twelve-line value is clamped
    boxes = page.locator("table.rows-and-columns .long-value")
    expect(boxes).to_have_count(1)
    assert page.locator("td.col-body").nth(1).inner_text() == "A short note"
    cell_height = page.locator("td.col-body").first.evaluate(
        "td => td.getBoundingClientRect().height"
    )
    assert cell_height < 100

    toggle = page.locator(".long-value-toggle")
    expect(toggle).to_have_text("expand")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(toggle).to_have_attribute("aria-label", "expand: body, Long")
    column_toggle = page.locator('th[data-column="body"] .column-expand-toggle')
    expect(column_toggle).to_have_text("expand all")

    toggle.click()
    expect(toggle).to_have_text("collapse")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(boxes).to_have_class(re.compile(r"\bis-expanded\b"))
    expect(column_toggle).to_have_text("collapse all")
    assert (
        page.locator("td.col-body").first.evaluate(
            "td => td.getBoundingClientRect().height"
        )
        > 200
    )

    # The column header toggle collapses every long value
    column_toggle.click()
    expect(toggle).to_have_text("expand")
    expect(column_toggle).to_have_text("expand all")


@pytest.mark.playwright
@pytest.mark.parametrize("width", (320, 390, 576, 1280))
@pytest.mark.parametrize("query_name", ("𝐜𝐢𝐭𝐢𝐞𝐬", "long_sql_token"))
def test_saved_query_sql_fits_viewport(page, datasette_server, width, query_name):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": width, "height": 844})
    page.goto(datasette_server + "fixtures/" + query_name)
    sql = page.locator("pre#sql-query")
    expect(sql).to_be_visible()
    assert sql.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert page.evaluate("document.documentElement.scrollWidth") <= width + 1


@pytest.mark.playwright
def test_long_values_are_clamped_on_query_page(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/-/query?sql=select+title,+body+from+long_notes")
    expect(page.locator("table.rows-and-columns .long-value")).to_have_count(1)
    expect(page.locator(".long-value-toggle")).to_have_attribute(
        "aria-label", "expand: body, Long"
    )
    expect(page.locator("thead .column-expand-toggle")).to_have_text("expand all")


@pytest.mark.playwright
def test_freeze_pin_on_query_page_freezes_header_only(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/-/query?sql=select+title,+body+from+long_notes")
    table = page.locator("table.rows-and-columns")
    # Query results have no primary key: the pin goes in the first header
    pin = page.locator("thead th").first.locator(".freeze-toggle")
    expect(pin).to_have_attribute("aria-label", "Freeze the header row")
    pin.click()
    expect(pin).to_have_attribute("aria-pressed", "true")
    expect(table).to_have_attribute("data-freeze", "0")
    position = "el => getComputedStyle(el).position"
    assert page.locator("thead th").first.evaluate(position) == "sticky"
    assert page.locator("tbody td").first.evaluate(position) == "static"


@pytest.mark.playwright
def test_freeze_pin_freezes_header_and_key_column(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/long_notes")
    table = page.locator("table.rows-and-columns")
    pin = page.locator('th[data-column="id"] .freeze-toggle')
    expect(pin).to_have_attribute("aria-pressed", "false")
    expect(table).not_to_have_attribute("data-freeze", "1")

    pin.click()
    expect(pin).to_have_attribute("aria-pressed", "true")
    expect(table).to_have_attribute("data-freeze", "1")
    assert (
        page.locator("thead th").first.evaluate("th => getComputedStyle(th).position")
        == "sticky"
    )
    assert page.evaluate("localStorage.getItem('datasette-table-freeze')") == "1"

    # The choice applies to every table, and survives a reload
    page.goto(datasette_server + "data/projects")
    expect(page.locator('th[data-column="id"] .freeze-toggle')).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(table).to_have_attribute("data-freeze", "1")

    page.locator('th[data-column="id"] .freeze-toggle').click()
    expect(table).not_to_have_attribute("data-freeze", "1")
    assert page.evaluate("localStorage.getItem('datasette-table-freeze')") == "0"


def open_column_statistics(page, column):
    trigger = page.locator(f'th[data-column="{column}"] .column-menu-trigger')
    trigger.click()
    page.locator("#column-actions-menu").get_by_role(
        "menuitem", name="Column statistics", exact=True
    ).click()
    dialog = page.locator("#column-stats-dialog")
    dialog.wait_for()
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    return trigger, dialog


def column_stat(dialog, section, stat):
    return dialog.locator(
        f'[data-section="{section}"] [data-stat="{stat}"] .column-stats-tile-value'
    ).inner_text()


@pytest.mark.playwright
def test_column_statistics_numeric_column(page, datasette_server):
    from playwright.sync_api import expect

    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(datasette_server + "data/stats_demo")
    trigger, dialog = open_column_statistics(page, "score")
    # The pill for the current column is selected and focused
    selected = dialog.get_by_role("tab", selected=True)
    expect(selected).to_have_text("score integer")
    expect(selected).to_be_focused()
    assert column_stat(dialog, "overview", "rows") == "20"
    assert column_stat(dialog, "overview", "null") == "0"
    assert column_stat(dialog, "overview", "distinct") == "20"
    assert column_stat(dialog, "numeric", "min") == "1"
    assert column_stat(dialog, "numeric", "max") == "20"
    assert column_stat(dialog, "numeric", "mean") == "10.5"
    assert column_stat(dialog, "numeric", "median") == "10.5"
    assert column_stat(dialog, "numeric", "sum") == "210"
    # Sample standard deviation of 1..20
    assert column_stat(dialog, "numeric", "stddev") == "5.9161"
    percentiles = dialog.locator('[data-section="numeric"] .column-stats-percentile')
    assert dict(
        zip(
            percentiles.locator("dt").all_inner_texts(),
            percentiles.locator("dd").all_inner_texts(),
        )
    ) == {
        "p1": "1.19",
        "p5": "1.95",
        "p10": "2.9",
        "p25": "5.75",
        "median": "10.5",
        "p75": "15.25",
        "p90": "18.1",
        "p95": "19.05",
        "p99": "19.81",
    }
    # Integer columns with a small range get one bucket per value
    bars = dialog.locator('[data-section="numeric"] .column-stats-bar')
    expect(bars).to_have_count(20)
    assert bars.evaluate_all("bars => bars.map(bar => bar.dataset.count)") == (
        ["1"] * 20
    )
    expect(dialog.locator(".column-stats-boxplot")).to_be_visible()
    expect(dialog.locator(".column-stats-outliers")).to_contain_text("No outliers")
    expect(dialog.locator('[data-section="top"]')).to_contain_text(
        "All 20 non-null values are unique."
    )
    # Every query is listed with a link to the SQL editor
    dialog.locator(".column-stats-sql summary").click()
    links = dialog.locator(".column-stats-sql-list a")
    expect(links).to_have_count(5)
    assert all(
        "/data/-/query?sql=" in href
        for href in links.evaluate_all("links => links.map(link => link.href)")
    )
    expect(dialog.locator(".footer-info")).to_contain_text("5 queries in")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()
    assert page_errors == []


@pytest.mark.playwright
def test_column_statistics_text_column(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/stats_demo")
    _, dialog = open_column_statistics(page, "city")
    assert column_stat(dialog, "overview", "not_null") == "18"
    assert column_stat(dialog, "overview", "null") == "2"
    assert column_stat(dialog, "overview", "distinct") == "4"
    # Categorical text columns lead with their most common values
    assert dialog.locator(".column-stats-section h3").all_inner_texts() == [
        "Overview",
        "Most common values",
        "Text",
    ]
    top_values = dialog.locator(".column-stats-top-values li")
    assert top_values.locator(".column-stats-top-value").all_inner_texts() == [
        "London",
        "Paris",
        "Oslo",
        "<empty string>",
    ]
    assert top_values.locator(".column-stats-top-count").all_inner_texts() == [
        "8 · 44%",
        "5 · 28%",
        "3 · 17%",
        "2 · 11%",
    ]
    expect(top_values.first.locator("a")).to_have_attribute(
        "href", "/data/stats_demo?city=London"
    )
    assert column_stat(dialog, "text", "min_length") == "0"
    assert column_stat(dialog, "text", "max_length") == "6"
    expect(dialog.locator('[data-pattern="blank"]')).to_contain_text("2 (11%)")
    expect(dialog.locator('[data-range="first"] dd')).to_have_text("<empty string>")
    expect(dialog.locator('[data-range="last"] dd')).to_have_text("Paris")
    expect(dialog.locator('[data-section="numeric"]')).to_have_count(0)


@pytest.mark.playwright
def test_column_statistics_shows_query_errors(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/stats_demo")
    page.route(
        "**/data/-/query.json?*",
        lambda route: route.fulfill(
            status=400,
            content_type="application/json",
            body=json.dumps({"ok": False, "errors": ["SQL query took too long"]}),
        ),
    )
    _, dialog = open_column_statistics(page, "score")
    expect(
        dialog.locator('[data-section="overview"] .column-stats-error')
    ).to_have_text("SQL query took too long")
    expect(dialog.locator(".footer-info")).to_contain_text("1 failed")
    # The failed query can still be opened in the SQL editor
    dialog.locator(".column-stats-sql summary").click()
    expect(dialog.locator(".column-stats-sql-title")).to_have_count(1)
    expect(dialog.locator(".column-stats-sql-title")).to_contain_text("Overview")


@pytest.mark.playwright
def test_column_statistics_percentiles_match_python(page, datasette_server):
    import random
    import statistics

    page.goto(datasette_server + "data/stats_demo")
    sql = page.evaluate("""async () => {
        const { sql } = await import("datasette/column-stats.js");
        return sql.percentiles(
        sql.source("t", "v", null),
        '"v"',
        `typeof("v") in ('integer', 'real')`
    )}""")
    rng = random.Random(0)
    values = [rng.gauss(50, 20) for _ in range(997)] + [
        rng.randint(0, 9) for _ in range(5)
    ]
    conn = sqlite3.connect(":memory:")
    conn.execute("create table t (v)")
    conn.executemany("insert into t values (?)", [(v,) for v in values + [None, "x"]])
    results = dict(conn.execute(sql).fetchall())
    # statistics.quantiles(method="inclusive") uses the same linear interpolation
    cuts = statistics.quantiles(values, n=100, method="inclusive")
    for p, value in results.items():
        if p == 0:
            expected = min(values)
        elif p == 1:
            expected = max(values)
        else:
            expected = cuts[round(p * 100) - 1]
        assert value == pytest.approx(expected), p


@pytest.mark.playwright
def test_column_statistics_use_current_filters(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/stats_demo?score__gt=10&_where=score+<=+18")
    _, dialog = open_column_statistics(page, "score")
    scope = dialog.locator(".column-stats-scope")
    expect(scope).to_have_attribute("data-scope", "filtered")
    expect(scope).to_contain_text("Filtered rows where score <= 18 and score > 10")
    assert column_stat(dialog, "overview", "rows") == "8"
    assert column_stat(dialog, "numeric", "min") == "11"
    assert column_stat(dialog, "numeric", "max") == "18"
    assert column_stat(dialog, "numeric", "median") == "14.5"
    # The filter is inlined into every query, with numbers as numbers
    dialog.locator(".column-stats-sql summary").click()
    assert 'where "score" > 10 and score <= 18' in (
        dialog.locator(".column-stats-sql-list pre").first.inner_text()
    )
    # Switch to statistics for the whole table and back again
    scope.get_by_role("button", name="Use all rows").click()
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    expect(scope).to_have_attribute("data-scope", "all")
    expect(dialog.locator('[data-stat="rows"] .column-stats-tile-value')).to_have_text(
        "20"
    )
    expect(scope.get_by_role("button", name="Use filtered rows")).to_be_focused()
    scope.get_by_role("button", name="Use filtered rows").click()
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    expect(dialog.locator('[data-stat="rows"] .column-stats-tile-value')).to_have_text(
        "8"
    )


@pytest.mark.playwright
def test_column_statistics_filter_links_and_typed_params(page, datasette_server):
    from playwright.sync_api import expect

    # A view column with no type affinity: a string parameter would match
    # nothing, so the filter's numeric parameter must be used as a number
    page.goto(datasette_server + "data/stats_demo_view?score_expr__gte=15")
    expect(page.locator(".table-summary")).to_contain_text("6 rows")
    _, dialog = open_column_statistics(page, "city")
    assert column_stat(dialog, "overview", "rows") == "6"
    top_values = dialog.locator(".column-stats-top-values li")
    assert top_values.locator(".column-stats-top-value").all_inner_texts() == [
        "Oslo",
        "<empty string>",
    ]
    # Value links add to the current filters
    expect(top_values.first.locator("a")).to_have_attribute(
        "href", "/data/stats_demo_view?score_expr__gte=15&city=Oslo"
    )


@pytest.mark.playwright
def test_column_statistics_inline_params(page, datasette_server):
    page.goto(datasette_server + "data/stats_demo")
    inline = """async ([sql, params]) => {
        const stats = await import("datasette/column-stats.js");
        try {
            return stats.sql.inlineParams(sql, params);
        } catch (error) {
            return "Error: " + error.message;
        }
    }"""
    assert page.evaluate(
        inline,
        [
            (
                "\"a:p0\" = :p0 and [b:p1] = :p1 and ':p0' = `c:p0` -- :p1\n"
                "and /* :p0 */ x in (:p0, :p1, :p2)"
            ),
            {"p0": "it's", "p1": 2.5, "p2": None},
        ],
    ) == (
        "\"a:p0\" = 'it''s' and [b:p1] = 2.5 and ':p0' = `c:p0` -- :p1\n"
        "and /* :p0 */ x in ('it''s', 2.5, null)"
    )
    assert page.evaluate(inline, ["'it''s :p0' = :p0", {"p0": 7}]) == "'it''s :p0' = 7"
    assert (
        page.evaluate(inline, ["x = :missing", {}])
        == "Error: No value for parameter :missing in the filter"
    )


@pytest.mark.playwright
def test_column_statistics_switch_columns(page, datasette_server):
    from playwright.sync_api import expect

    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    # city is hidden from the table but still has a pill
    page.goto(datasette_server + "data/stats_demo?score__gt=10&_nocol=city")
    trigger, dialog = open_column_statistics(page, "score")
    tabs = dialog.get_by_role("tab")
    assert tabs.evaluate_all("tabs => tabs.map(tab => tab.textContent)") == [
        "id integer",
        "score integer",
        "city text",
    ]
    expect(dialog.get_by_role("tab", selected=True)).to_have_text("score integer")
    expect(dialog.locator(".modal-meta")).to_be_hidden()
    # Switch to the hidden city column with a click; the filter still applies
    dialog.get_by_role("tab", name="city text").click()
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    expect(dialog).to_have_attribute("data-column", "city")
    expect(dialog.get_by_role("tab", selected=True)).to_have_text("city text")
    expect(dialog.get_by_role("tab", name="city text")).to_be_focused()
    assert column_stat(dialog, "overview", "rows") == "10"
    expect(dialog.locator('[data-section="text"]')).to_be_visible()
    expect(dialog.locator('[data-section="numeric"]')).to_have_count(0)
    # Switching to all rows is remembered when switching column
    dialog.get_by_role("button", name="Use all rows").click()
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    # Arrow keys move between pills without switching; Enter switches
    dialog.get_by_role("tab", name="city text").focus()
    page.keyboard.press("ArrowLeft")
    expect(dialog.get_by_role("tab", name="score integer")).to_be_focused()
    expect(dialog.get_by_role("tab", selected=True)).to_have_text("city text")
    page.keyboard.press("Home")
    expect(dialog.get_by_role("tab", name="id integer")).to_be_focused()
    page.keyboard.press("ArrowLeft")
    expect(dialog.get_by_role("tab", name="city text")).to_be_focused()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("Enter")
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    expect(dialog).to_have_attribute("data-column", "score")
    expect(dialog.locator(".column-stats-scope")).to_have_attribute("data-scope", "all")
    assert column_stat(dialog, "overview", "rows") == "20"
    assert column_stat(dialog, "numeric", "median") == "10.5"
    # Only one pill is a tab stop: the selected one
    assert tabs.evaluate_all("tabs => tabs.map(tab => tab.tabIndex)") == [-1, 0, -1]
    # Closing returns focus to the column menu that first opened the dialog
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()
    assert page_errors == []


@pytest.mark.playwright
def test_column_statistics_more_columns_toggle(page, datasette_server):
    from playwright.sync_api import expect

    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.set_viewport_size({"width": 800, "height": 900})
    names = [f"column_{i:02d}" for i in range(1, 31)]
    sql = "select " + ", ".join(f"score as {name}" for name in names)
    sql += " from stats_demo"
    page.goto(datasette_server + "data/-/query?" + urllib.parse.urlencode({"sql": sql}))
    dialog = page.locator("#column-stats-dialog")
    tabs = dialog.get_by_role("tab")
    more = dialog.locator(".column-stats-more")

    def open_first_column():
        page.locator("table.rows-and-columns th").nth(0).locator(
            ".column-menu-trigger"
        ).click()
        page.locator("#column-actions-menu").get_by_role(
            "menuitem", name="Column statistics", exact=True
        ).click()
        page.locator('#column-stats-dialog[data-loading="false"]').wait_for()

    def visible_tabs():
        return tabs.evaluate_all(
            "tabs => tabs.filter(tab => !tab.hidden).map(tab => tab.dataset.column)"
        )

    def row_count():
        return dialog.locator(".column-stats-columns").evaluate("""columns => new Set(
                Array.from(columns.querySelectorAll(
                    '.column-stats-column:not([hidden]), .column-stats-more'
                )).map(node => node.offsetTop)
            ).size""")

    open_first_column()
    # Collapsed: the first pills in three rows, ending in "+N more"
    shown = visible_tabs()
    hidden_count = len(names) - len(shown)
    assert hidden_count > 0
    assert shown == names[: len(shown)]
    expect(more).to_have_text(f"+{hidden_count} more")
    expect(more).to_have_attribute("aria-expanded", "false")
    assert row_count() == 3
    # The pill list never scrolls on its own
    assert dialog.locator(".column-stats-columns").evaluate(
        "columns => columns.scrollHeight <= columns.clientHeight"
    )
    # Arrow keys only move between the pills on show
    expect(dialog.get_by_role("tab", name="column_01 integer")).to_be_focused()
    page.keyboard.press("ArrowLeft")
    expect(dialog.get_by_role("tab", name=f"{shown[-1]} integer")).to_be_focused()
    # Expanded: every pill, and switching column stays expanded
    more.click()
    expect(more).to_have_text("Show fewer")
    expect(more).to_have_attribute("aria-expanded", "true")
    assert visible_tabs() == names
    dialog.get_by_role("tab", name="column_30 integer").click()
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    expect(dialog).to_have_attribute("data-column", "column_30")
    assert visible_tabs() == names
    # Collapsing keeps the selected pill, after the others
    more.click()
    expect(more).to_have_attribute("aria-expanded", "false")
    shown = visible_tabs()
    assert shown[-1] == "column_30"
    assert shown[:-1] == names[: len(shown) - 1]
    expect(more).to_have_text(f"+{len(names) - len(shown)} more")
    assert row_count() == 3
    # Reopening starts collapsed
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    open_first_column()
    expect(more).to_have_attribute("aria-expanded", "false")
    assert "column_30" not in visible_tabs()
    assert page_errors == []


CLIPBOARD_STUB = """
(() => {
    window.clipboardText = null;
    Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        get: () => ({
            writeText: async (text) => {
                window.clipboardText = String(text);
            },
            write: async (items) => {
                const blob = await items[0].getType("text/plain");
                window.clipboardText = await blob.text();
            },
        }),
    });
})();
"""


@pytest.mark.playwright
def test_export_data_dialog(page, datasette_server):
    from playwright.sync_api import expect

    page.add_init_script(CLIPBOARD_STUB)
    page.goto(datasette_server + "fixtures/facetable?state=CA")
    trigger = page.get_by_role("button", name="Export data")
    dialog = page.locator("#export-dialog")
    expect(dialog).not_to_be_visible()

    trigger.click()
    expect(dialog).to_be_visible()
    expect(dialog.locator(".modal-title")).to_have_text("Export data")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()

    trigger.click()
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()

    trigger.click()
    # Copy comes first, and TSV is the first format
    tsv = dialog.get_by_role("group", name="TSV", exact=True)
    expect(tsv.get_by_role("button", name="Copy", exact=True)).to_be_focused()
    array = dialog.get_by_role("group", name="JSON array", exact=True)
    # View pretty-prints the JSON
    expect(array.get_by_role("link", name="View")).to_have_attribute(
        "href", "/fixtures/facetable.json?state=CA&_labels=on&_shape=array&_pretty=1"
    )

    # Copy URL copies the absolute URL, without ?_pretty=1
    array.get_by_role("button", name="Copy URL").click()
    expect(array.get_by_role("button", name="Copied")).to_be_visible()
    assert page.evaluate("clipboardText") == (
        datasette_server + "fixtures/facetable.json?state=CA&_labels=on&_shape=array"
    )
    expect(array.get_by_role("button", name="Copy URL")).to_be_visible()

    # ...including for plugin formats with no View (binary) or no Download
    # (web pages)
    for name, extension in (("Gzipped data", "gz"), ("Chart", "chart")):
        group = dialog.get_by_role("group", name=name, exact=True)
        group.get_by_role("button", name="Copy URL").click()
        expect(group.locator('[data-export-action="copy-url"]')).to_have_attribute(
            "data-state", "done"
        )
        assert page.evaluate("clipboardText") == (
            datasette_server + f"fixtures/facetable.{extension}?state=CA&_labels=on"
        )

    # Copy fetches the data and copies it
    array.get_by_role("button", name="Copy", exact=True).click()
    expect(array.get_by_role("button", name="Copied")).to_be_visible()
    copied = json.loads(page.evaluate("clipboardText"))
    assert {row["state"] for row in copied} == {"CA"}
    expect(array.get_by_role("button", name="Copy", exact=True)).to_be_visible()

    # Download is the browser's own download of the export URL
    with page.expect_download() as download_info:
        array.get_by_role("link", name="Download").click()
    download = download_info.value
    assert download.url == (
        datasette_server + "fixtures/facetable.json?state=CA&_labels=on&_shape=array"
    )
    assert download.suggested_filename == "facetable.json"
    assert json.loads(pathlib_read(download.path())) == copied
    expect(dialog).to_be_visible()

    # TSV and CSV build their URLs from the form they share, so its options
    # apply to both
    csv = dialog.get_by_role("group", name="CSV", exact=True)
    dialog.get_by_label("Expand labels").uncheck()
    tsv.get_by_role("button", name="Copy URL").click()
    assert page.evaluate("clipboardText") == (
        datasette_server + "fixtures/facetable.tsv?state=CA&_size=max"
    )
    tsv.get_by_role("button", name="Copy", exact=True).click()
    # Copy URL may still say "Copied", so wait for Copy itself
    expect(tsv.locator('[data-export-action="copy"]')).to_have_attribute(
        "data-state", "done"
    )
    tsv_lines = page.evaluate("clipboardText").split("\r\n")
    assert tsv_lines[0].split("\t")[:5] == [
        "pk",
        "created",
        "planet_int",
        "on_earth",
        "state",
    ]
    assert "_city_id_label" not in tsv_lines[0]
    assert len([line for line in tsv_lines if line]) == 11
    with page.expect_download() as download_info:
        tsv.get_by_role("button", name="Download").click()
    assert download_info.value.suggested_filename == "facetable.tsv"
    assert pathlib_read(download_info.value.path()).startswith("pk\tcreated\t")
    csv.get_by_role("button", name="Copy URL").click()
    assert page.evaluate("clipboardText") == (
        datasette_server + "fixtures/facetable.csv?state=CA&_size=max"
    )
    with page.expect_download() as download_info:
        csv.get_by_role("button", name="Download").click()
    download = download_info.value
    download_url = urllib.parse.urlsplit(download.url)
    assert download_url.path == "/fixtures/facetable.csv"
    assert sorted(urllib.parse.parse_qsl(download_url.query)) == [
        ("_dl", "on"),
        ("_size", "max"),
        ("state", "CA"),
    ]
    assert download.suggested_filename == "facetable.csv"
    assert pathlib_read(download.path()).startswith("pk,created,planet_int")
    expect(dialog).to_be_visible()
    csv.get_by_role("button", name="View").click()
    page.wait_for_url(re.compile(r"/fixtures/facetable\.csv\?"))
    assert "state=CA" in page.url
    assert "_labels" not in page.url
    assert "_dl" not in page.url

    # Old links to the "Advanced export" box open the dialog, and closing it
    # drops the #export so a reload doesn't reopen it
    page.goto(datasette_server + "fixtures/facetable#export")
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    # The dialog's close event fires just after it is hidden
    page.wait_for_function("location.hash === ''")
    assert page.url == datasette_server + "fixtures/facetable"


def pathlib_read(path):
    with open(path, encoding="utf-8") as fp:
        return fp.read()


@pytest.mark.playwright
def test_export_data_dialog_fetches_full_count(page, datasette_server):
    from playwright.sync_api import expect

    # count_numbers has 10,002 rows, past the 10,000 row count limit
    page.goto(datasette_server + "data/count_numbers?id__gt=1")
    dialog = page.locator("#export-dialog")
    assert dialog.get_attribute("data-count-url") == "/data/count_numbers/-/count"
    stream = dialog.locator('input[name="_stream"]')
    csv_rows = dialog.locator('[data-export-format="csv"] [data-export-rows]')
    json_rows = dialog.locator('[data-export-format="json"] [data-export-rows]')
    expect(json_rows).to_have_text("First 100 rows")
    expect(csv_rows).to_have_text("Up to 1,000 rows")

    with page.expect_request(
        lambda request: "/-/count" in request.url and request.method == "POST"
    ) as count_request:
        page.get_by_role("button", name="Export data").click()
    assert "id__gt=1" in count_request.value.url
    expect(dialog.locator(".export-stream-label")).to_have_text(
        "Include all 10,001 rows"
    )
    expect(json_rows).to_have_text("First 100 of 10,001 rows")
    expect(json_rows).to_have_attribute("data-partial", "true")
    expect(csv_rows).to_have_text("First 1,000 of 10,001 rows")

    stream.check()
    expect(csv_rows).to_have_text("All 10,001 rows")
    expect(csv_rows).to_have_attribute("data-partial", "false")

    # A streamed download goes straight to disk, with every row
    csv = dialog.get_by_role("group", name="CSV", exact=True)
    with page.expect_download() as download_info:
        csv.get_by_role("button", name="Download").click()
    download = download_info.value
    assert "_stream=on" in download.url
    assert "_dl=on" in download.url
    assert download.suggested_filename == "count_numbers.csv"
    assert len(pathlib_read(download.path()).splitlines()) == 10_002

    stream.uncheck()
    expect(csv_rows).to_have_text("First 1,000 of 10,001 rows")

    # The count is only fetched once
    page.keyboard.press("Escape")
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.get_by_role("button", name="Export data").click()
    expect(dialog).to_be_visible()
    assert not [url for url in requests if "/-/count" in url]


@pytest.mark.playwright
def test_count_all_and_export_dialog_share_one_count(page, datasette_server):
    from playwright.sync_api import expect

    count_requests = []
    page.on(
        "request",
        lambda request: (
            count_requests.append(request.url) if "/-/count" in request.url else None
        ),
    )
    dialog = page.locator("#export-dialog")
    stream_label = dialog.locator(".export-stream-label")

    # "count all" in the page header first, then the export dialog
    page.goto(datasette_server + "data/count_numbers")
    expect(page.locator(".table-count")).to_have_text("10,000+ rows")
    page.locator("button.count-all").click()
    expect(page.locator(".table-count")).to_have_text("10,002 rows")
    page.get_by_role("button", name="Export data").click()
    expect(stream_label).to_have_text("Include all 10,002 rows")
    assert len(count_requests) == 1

    # The export dialog first: its count updates the page header too
    count_requests.clear()
    page.goto(datasette_server + "data/count_numbers?id__gt=1")
    page.get_by_role("button", name="Export data").click()
    expect(stream_label).to_have_text("Include all 10,001 rows")
    expect(page.locator(".table-count")).to_have_text("10,001 rows")
    expect(page.locator("button.count-all")).to_have_count(0)
    assert len(count_requests) == 1


@pytest.mark.playwright
def test_export_data_dialog_retries_a_failed_count(page, datasette_server):
    from playwright.sync_api import expect

    def time_out(route):
        route.fulfill(
            status=400,
            content_type="application/json",
            body='{"ok": false, "errors": ["Count query timed out"]}',
        )

    page.route("**/-/count*", time_out)
    page.goto(datasette_server + "data/count_numbers")
    dialog = page.locator("#export-dialog")
    stream_label = dialog.locator(".export-stream-label")
    with page.expect_request("**/-/count*"):
        page.get_by_role("button", name="Export data").click()
    expect(dialog).to_be_visible()
    expect(stream_label).to_have_text("Include all rows")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()

    # Opening the dialog again tries the count again
    page.unroute("**/-/count*")
    page.get_by_role("button", name="Export data").click()
    expect(stream_label).to_have_text("Include all 10,002 rows")
    expect(page.locator(".table-count")).to_have_text("10,002 rows")


@pytest.mark.playwright
def test_export_data_dialog_hides_include_all_when_csv_has_every_row(
    page, datasette_server
):
    from playwright.sync_api import expect

    # 202 rows: more than a page, but fewer than max_returned_rows (1,000).
    # With a count the option is never rendered.
    page.goto(datasette_server + "data/count_numbers?id__gt=9800")
    dialog = page.locator("#export-dialog")
    expect(dialog.locator('input[name="_stream"]')).to_have_count(0)

    # Without one it is hidden once the dialog has counted the rows
    page.goto(datasette_server + "data/count_numbers?id__gt=9800&_nocount=1")
    stream = dialog.locator('input[name="_stream"]')
    expect(stream).to_be_attached()
    csv_rows = dialog.locator('[data-export-format="csv"] [data-export-rows]')
    expect(csv_rows).to_have_text("Up to 1,000 rows")
    page.get_by_role("button", name="Export data").click()
    expect(csv_rows).to_have_text("All 202 rows")
    expect(stream).to_be_hidden()
    expect(stream).to_be_disabled()
    expect(dialog.locator(".export-csv-options")).to_be_hidden()


@pytest.mark.playwright
def test_export_data_dialog_on_a_later_page(page, datasette_server):
    from playwright.sync_api import expect

    page.add_init_script(CLIPBOARD_STUB)
    page.goto(datasette_server + "data/count_numbers.json?_size=10")
    next_token = page.evaluate("JSON.parse(document.body.innerText).next")
    page.goto(datasette_server + f"data/count_numbers?_size=10&_next={next_token}")
    page.get_by_role("button", name="Export data").click()
    dialog = page.locator("#export-dialog")
    expect(dialog.locator("#export-page-note")).to_contain_text(
        "These exports start from this page"
    )
    json_rows = dialog.locator('[data-export-format="json"] [data-export-rows]')
    expect(json_rows).to_have_text("10 rows on this page")

    # The exports are this page's rows: ids 11 to 20
    json_group = dialog.get_by_role("group", name="JSON array", exact=True)
    json_group.get_by_role("button", name="Copy", exact=True).click()
    expect(json_group.get_by_role("button", name="Copied")).to_be_visible()
    assert [row["id"] for row in json.loads(page.evaluate("clipboardText"))] == list(
        range(11, 21)
    )
    csv = dialog.get_by_role("group", name="CSV", exact=True)
    csv.get_by_role("button", name="Copy URL").click()
    assert f"_next={next_token}" in page.evaluate("clipboardText")

    # "Include all rows" drops the cursor and starts from the first row
    stream = dialog.locator('input[name="_stream"]')
    expect(dialog.locator(".export-stream-label")).to_have_text(
        "Include all 10,002 rows from the first page"
    )
    stream.check()
    csv.get_by_role("button", name="Copy URL").click()
    assert page.evaluate("clipboardText") == (
        datasette_server + "data/count_numbers.csv?_stream=on&_size=max"
    )
    with page.expect_download() as download_info:
        csv.get_by_role("button", name="Download").click()
    lines = pathlib_read(download_info.value.path()).splitlines()
    assert lines[:3] == ["id", "1", "2"]
    assert len(lines) == 10_003
    # Unchecking it puts the cursor back
    stream.uncheck()
    csv.get_by_role("button", name="Copy URL").click()
    assert f"_next={next_token}" in page.evaluate("clipboardText")


@pytest.mark.playwright
def test_export_data_dialog_long_table_name_on_a_phone(page, datasette_server):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(datasette_server + "fixtures/facetable")
    page.get_by_role("button", name="Export data").click()
    dialog = page.locator("#export-dialog")
    expect(dialog).to_be_visible()
    long_name = "this_is_a_very_long_table_name_that_has_no_spaces_in_it_at_all"
    layout = dialog.evaluate(
        """(dialog, name) => {
            const meta = dialog.querySelector(".modal-meta");
            meta.textContent = name;
            const title = dialog.querySelector(".modal-title");
            const scope = dialog.querySelector(".export-scope");
            return {
                titleHeight: title.getBoundingClientRect().height,
                metaTruncated: meta.scrollWidth > meta.clientWidth,
                metaInside: meta.getBoundingClientRect().right
                    <= dialog.querySelector(".modal-header").getBoundingClientRect().right,
                scopeClipped: scope.scrollHeight > scope.clientHeight + 1,
            };
        }""",
        long_name,
    )
    # The title stays on one line and the name is cut off with an ellipsis,
    # rather than squeezing the title into a column of single letters
    assert layout["titleHeight"] < 30
    assert layout["metaTruncated"]
    assert layout["metaInside"]
    assert not layout["scopeClipped"]


@pytest.mark.playwright
@pytest.mark.parametrize("width,display", [(320, "grid"), (375, "flex")])
def test_export_data_dialog_actions_fit_narrow_screens(
    page, datasette_server, width, display
):
    from playwright.sync_api import expect

    page.add_init_script(CLIPBOARD_STUB)
    page.set_viewport_size({"width": width, "height": 700})
    page.goto(datasette_server + "fixtures/facetable")
    page.get_by_role("button", name="Export data").click()
    dialog = page.locator("#export-dialog")
    expect(dialog).to_be_visible()
    groups = dialog.evaluate(
        """dialog => [...dialog.querySelectorAll(".export-option")].map(row => {
            const group = row.querySelector(".export-actions");
            const visible = [...group.children].filter(el => !el.hidden);
            return {
                name: row.querySelector(".export-option-name").textContent,
                display: getComputedStyle(group).display,
                clipped: group.scrollWidth - group.clientWidth,
                visible: visible.map(el => el.dataset.exportAction),
                firstBorder: getComputedStyle(visible[0]).borderLeftWidth,
            };
        })"""
    )
    # Four actions in a row where they fit, two by two where they don't,
    # and never cut off
    assert {group["display"] for group in groups} == {display}
    assert {group["clipped"] for group in groups} == {0}
    assert {group["firstBorder"] for group in groups} == {"0px"}
    # Plugin formats can offer fewer actions
    actions = {group["name"]: group["visible"] for group in groups}
    assert actions.pop("Chart") == ["view", "copy-url"]
    assert actions.pop("Gzipped data") == ["download", "copy-url"]
    assert {tuple(visible) for visible in actions.values()} == {
        ("copy", "view", "download", "copy-url")
    }


RECORD_FETCH_SIGNALS = """
(() => {
    window.fetchSignals = [];
    const fetch = window.fetch;
    window.fetch = (url, init = {}) => {
        if (init.signal) window.fetchSignals.push(init.signal);
        return fetch(url, init);
    };
})();
"""


@pytest.mark.playwright
def test_export_data_dialog_copy_refused_or_cancelled(page, datasette_server):
    from playwright.sync_api import expect

    # The export request never finishes
    page.route("**/facetable.json?*_shape=array*", lambda route: None)
    page.add_init_script(RECORD_FETCH_SIGNALS)
    page.add_init_script("""
        Object.defineProperty(navigator, "clipboard", {
            configurable: true,
            get: () => ({
                write: async (items) => {
                    if (window.refuseClipboard) {
                        throw new DOMException(
                            "Write permission denied.", "NotAllowedError"
                        );
                    }
                    // Like a real clipboard, wait for the data
                    await items[0].getType("text/plain");
                },
                writeText: async () => {},
            }),
        });
    """)
    page.goto(datasette_server + "fixtures/facetable")
    page.get_by_role("button", name="Export data").click()
    dialog = page.locator("#export-dialog")
    group = dialog.get_by_role("group", name="JSON array", exact=True)

    # A clipboard that refuses straight away is reported straight away, and
    # the stalled request for the data is cancelled
    page.evaluate("window.refuseClipboard = true")
    group.get_by_role("button", name="Copy", exact=True).click()
    expect(group.get_by_role("button", name="Failed")).to_be_visible()
    expect(dialog.locator(".export-status")).to_have_text(
        "Could not copy JSON array: Write permission denied."
    )
    assert page.evaluate("fetchSignals.map(signal => signal.aborted)") == [True]

    # Closing the dialog cancels a copy that is still waiting for its data
    page.evaluate("window.refuseClipboard = false")
    group.get_by_role("button", name=re.compile("^(Copy|Failed)$")).click()
    expect(group.get_by_role("button", name="Copying…")).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    page.wait_for_function("fetchSignals.length === 2 && fetchSignals[1].aborted")
    page.get_by_role("button", name="Export data").click()
    expect(group.get_by_role("button", name="Copy", exact=True)).to_be_visible()


@pytest.mark.playwright
def test_export_data_dialog_copy_failure(page, datasette_server):
    from playwright.sync_api import expect

    page.add_init_script(CLIPBOARD_STUB)
    page.goto(datasette_server + "fixtures/facetable")
    page.get_by_role("button", name="Export data").click()
    dialog = page.locator("#export-dialog")
    # A failed fetch shows "Failed", then resets
    page.route(
        "**/facetable.json?*_shape=array*", lambda route: route.fulfill(status=500)
    )
    group = dialog.get_by_role("group", name="JSON array", exact=True)
    group.get_by_role("button", name="Copy", exact=True).click()
    expect(group.get_by_role("button", name="Failed")).to_be_visible()
    expect(dialog.locator(".export-status")).to_have_text(
        "Could not copy JSON array: HTTP 500"
    )
    # "Failed" stays, with the reason shown under the row
    error = dialog.locator('[data-export-format="json-array"] .export-option-error')
    expect(error).to_be_visible()
    expect(error).to_have_text("Could not copy JSON array: HTTP 500")
    page.wait_for_timeout(2000)
    expect(group.get_by_role("button", name="Failed")).to_be_visible()
    # Copy URL working in the same row leaves the Copy failure alone
    group.get_by_role("button", name="Copy URL").click()
    expect(group.get_by_role("button", name="Copied")).to_be_visible()
    expect(error).to_be_visible()
    # Trying again clears it
    page.unroute("**/facetable.json?*_shape=array*")
    group.get_by_role("button", name="Failed").click()
    expect(group.get_by_role("button", name="Copied")).to_have_count(1)
    expect(error).to_have_count(0)
    # So does closing and reopening the dialog
    page.route(
        "**/facetable.json?*_shape=array*", lambda route: route.fulfill(status=500)
    )
    page.wait_for_timeout(1600)
    group.get_by_role("button", name="Copy", exact=True).click()
    expect(error).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Export data").click()
    expect(error).to_have_count(0)
    expect(group.get_by_role("button", name="Copy", exact=True)).to_be_visible()

    # Anything over 10 MB is left to Download, without reading all of it
    clipboard_before = page.evaluate("clipboardText")
    page.route(
        "**/facetable.csv*",
        lambda route: route.fulfill(
            status=200,
            content_type="text/csv; charset=utf-8",
            body="x" * (11 * 1024 * 1024),
        ),
    )
    csv = dialog.get_by_role("group", name="CSV", exact=True)
    csv.get_by_role("button", name="Copy", exact=True).click()
    expect(csv.get_by_role("button", name="Failed")).to_be_visible()
    expect(dialog.locator(".export-status")).to_have_text(
        "Could not copy CSV: over 10 MB is too much to copy, use Download"
    )
    expect(
        dialog.locator('[data-export-format="csv"] .export-option-error')
    ).to_have_text("Could not copy CSV: over 10 MB is too much to copy, use Download")
    assert page.evaluate("clipboardText") == clipboard_before

    # A plugin format that returns a web page without saying so (with
    # is_webpage) is not copied as HTML
    htmlpage = dialog.get_by_role("group", name="htmlpage", exact=True)
    htmlpage.get_by_role("button", name="Copy", exact=True).click()
    expect(htmlpage.get_by_role("button", name="Failed")).to_be_visible()
    expect(
        dialog.locator('[data-export-format="format-1"] .export-option-error')
    ).to_have_text("Could not copy htmlpage: this format is a web page, use View")
    assert page.evaluate("clipboardText") == clipboard_before


@pytest.mark.playwright
def test_export_data_dialog_on_query_page(page, datasette_server):
    from playwright.sync_api import expect

    page.add_init_script(CLIPBOARD_STUB)
    page.goto(datasette_server + "fixtures/-/query?sql=select+:name+as+n&name=hello")
    trigger = page.get_by_role("button", name="Export data")
    dialog = page.locator("#export-dialog")
    trigger.click()
    expect(dialog).to_be_visible()
    expect(dialog.locator(".export-option-name").first).to_have_text("TSV")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()

    trigger.click()
    csv = dialog.get_by_role("group", name="CSV", exact=True)
    csv.get_by_role("button", name="Copy", exact=True).click()
    expect(csv.get_by_role("button", name="Copied")).to_be_visible()
    assert page.evaluate("clipboardText").splitlines() == ["n", "hello"]
    tsv = dialog.get_by_role("group", name="TSV", exact=True)
    tsv.get_by_role("button", name="Copy", exact=True).click()
    expect(tsv.get_by_role("button", name="Copied")).to_be_visible()
    assert page.evaluate("clipboardText").splitlines() == ["n", "hello"]
    csv.get_by_role("button", name="View").click()
    page.wait_for_url(re.compile(r"/fixtures/-/query\.csv\?"))
    assert "name=hello" in page.url
    assert "hello" in page.locator("body").inner_text()


@pytest.mark.playwright
def test_export_data_dialog_on_row_page(page, datasette_server):
    from playwright.sync_api import expect

    page.add_init_script(CLIPBOARD_STUB)
    page.goto(datasette_server + "fixtures/simple_primary_key/1")
    trigger = page.get_by_role("button", name="Export data")
    dialog = page.locator("#export-dialog")
    trigger.click()
    expect(dialog).to_be_visible()
    expect(dialog.locator(".export-scope")).to_have_text("This row where id = 1")
    tsv = dialog.get_by_role("group", name="TSV", exact=True)
    expect(tsv.get_by_role("button", name="Copy", exact=True)).to_be_focused()
    tsv.get_by_role("button", name="Copy", exact=True).click()
    expect(tsv.get_by_role("button", name="Copied")).to_be_visible()
    assert page.evaluate("clipboardText") == "id\tcontent\r\n1\thello\r\n"
    # A single row needs no _size=max, or any other arguments
    tsv.get_by_role("button", name="Copy URL").click()
    expect(tsv.locator('[data-export-action="copy-url"]')).to_have_attribute(
        "data-state", "done"
    )
    assert page.evaluate("clipboardText") == (
        datasette_server + "fixtures/simple_primary_key/1.tsv"
    )
    json_group = dialog.get_by_role("group", name="JSON", exact=True)
    json_group.get_by_role("button", name="Copy", exact=True).click()
    expect(json_group.get_by_role("button", name="Copied")).to_be_visible()
    assert json.loads(page.evaluate("clipboardText"))["row"] == {
        "id": 1,
        "content": "hello",
    }
    csv = dialog.get_by_role("group", name="CSV", exact=True)
    with page.expect_download() as download_info:
        csv.get_by_role("button", name="Download").click()
    assert download_info.value.suggested_filename == "simple_primary_key.csv"
    assert download_info.value.url == (
        datasette_server + "fixtures/simple_primary_key/1.csv?_dl=on"
    )
    assert pathlib_read(download_info.value.path()) == "id,content\n1,hello\n"
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()


def data_module(source):
    return "data:text/javascript," + urllib.parse.quote(source)


# Counts how often it is imported and called
COUNTING_MODULE = data_module("""
window.imports = (window.imports || 0) + 1;
export default function (element, event) {
  window.calls = (window.calls || []).concat([[element.id, event.type]]);
}
""")


def add_module_button(page, module, attrs=""):
    page.evaluate(
        """([module, attrs]) => {
            document.querySelector("h1").insertAdjacentHTML(
                "afterend",
                `<button type="button" id="lazy" ${attrs}>Lazy</button>`
            );
            document.querySelector("#lazy").dataset.dsModule = module;
        }""",
        [module, attrs],
    )
    return page.locator("#lazy")


@pytest.mark.playwright
def test_ds_module_imports_on_click(page, datasette_server):
    page.goto(datasette_server + "fixtures")
    button = add_module_button(page, COUNTING_MODULE)
    button.focus()
    # Focusing it starts the import, without calling the module
    page.wait_for_function("window.imports === 1")
    assert page.evaluate("window.calls") is None
    button.click()
    page.wait_for_function("window.calls && window.calls.length === 1")
    button.click()
    page.wait_for_function("window.calls.length === 2")
    assert page.evaluate("[window.imports, window.calls]") == [
        1,
        [["lazy", "click"], ["lazy", "click"]],
    ]
    assert button.get_attribute("aria-busy") is None


@pytest.mark.playwright
def test_ds_module_preloads_on_hover(page, datasette_server):
    page.goto(datasette_server + "fixtures")
    add_module_button(page, COUNTING_MODULE).hover()
    page.wait_for_function("window.imports === 1")
    assert page.evaluate("window.calls") is None


@pytest.mark.playwright
def test_ds_module_shows_an_error_if_it_cannot_load(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "fixtures")
    add_module_button(page, "datasette/does-not-exist.js").click()
    alert = page.get_by_role("alertdialog")
    expect(alert).to_contain_text("Could not load this feature")


@pytest.mark.playwright
def test_ds_module_link_is_followed_if_it_cannot_load(page, datasette_server):
    page.goto(datasette_server + "fixtures")
    page.evaluate("""() => {
        document.querySelector("h1").insertAdjacentHTML(
            "afterend",
            '<a id="lazy" href="/fixtures/facetable" data-ds-module="datasette/nope.js">Go</a>'
        );
    }""")
    page.locator("#lazy").click()
    page.wait_for_url(re.compile(r"/fixtures/facetable$"))


@pytest.mark.playwright
def test_export_data_dialog_loads_its_script_on_first_open(page, datasette_server):
    from playwright.sync_api import expect

    requests = []
    page.on(
        "request",
        lambda request: "export-dialog.js" in request.url and requests.append(request),
    )
    page.add_init_script(CLIPBOARD_STUB)
    page.goto(datasette_server + "fixtures/facetable")
    page.wait_for_load_state("networkidle")
    assert requests == []
    trigger = page.get_by_role("button", name="Export data")
    dialog = page.locator("#export-dialog")
    trigger.click()
    expect(dialog).to_be_visible()
    # The script has taken over: Copy is shown, and focused
    tsv = dialog.get_by_role("group", name="TSV", exact=True)
    expect(tsv.get_by_role("button", name="Copy", exact=True)).to_be_focused()
    assert len(requests) == 1
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    trigger.click()
    expect(dialog).to_be_visible()
    assert len(requests) == 1


@pytest.mark.playwright
def test_export_data_dialog_opens_if_its_script_fails(page, datasette_server):
    from playwright.sync_api import expect

    page.route("**/export-dialog.js*", lambda route: route.abort())
    page.goto(datasette_server + "fixtures/facetable")
    page.get_by_role("button", name="Export data").click()
    dialog = page.locator("#export-dialog")
    # The button's commandfor opens it instead, without the Copy actions
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("button", name="Copy", exact=True)).to_have_count(0)
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).not_to_be_visible()


@pytest.mark.playwright
def test_export_data_dialog_without_javascript(browser, datasette_server):
    from playwright.sync_api import expect

    context = browser.new_context(java_script_enabled=False)
    try:
        page = context.new_page()
        page.goto(datasette_server + "fixtures/facetable")
        dialog = page.locator("#export-dialog")
        page.get_by_role("button", name="Export data").click()
        expect(dialog).to_be_visible()
        # Copy needs JavaScript, so it stays hidden, and View is first with
        # no divider before it
        expect(dialog.get_by_role("button", name="Copy", exact=True)).to_have_count(0)
        assert (
            dialog.evaluate(
                """dialog => [...dialog.querySelectorAll(".export-actions")].map(
                group => getComputedStyle(
                    group.querySelector(".export-action:not([hidden])")
                ).borderLeftWidth
            )"""
            )
            == ["0px"] * dialog.locator(".export-actions").count()
        )
        # Download is a link with a download attribute
        group = dialog.get_by_role("group", name="JSON", exact=True)
        with page.expect_download() as download_info:
            group.get_by_role("link", name="Download").click()
        assert download_info.value.suggested_filename == "facetable.json"
        # TSV's View submits the shared form to .tsv
        dialog.get_by_role("group", name="TSV", exact=True).get_by_role(
            "button", name="View"
        ).click()
        page.wait_for_url(re.compile(r"/fixtures/facetable\.tsv\?"))
        assert "_labels=on" in page.url
        assert page.locator("body").inner_text().startswith("pk\tcreated")
    finally:
        context.close()


@pytest.mark.playwright
def test_sql_editor_format_sql(page, datasette_server):
    from playwright.sync_api import expect

    formatter_requests = []
    page.on(
        "request",
        lambda request: (
            formatter_requests.append(request.url)
            if "sql-formatter" in request.url
            else None
        ),
    )
    page.goto(datasette_server + "fixtures/-/query?sql=select+1+as+a,+2+as+b")
    editor = page.locator(".cm-content")
    expect(editor).to_have_text("select 1 as a, 2 as b")
    page.wait_for_load_state("networkidle")
    # The formatter is only loaded when it is used
    assert formatter_requests == []
    page.get_by_role("button", name="Format SQL").click()
    page.wait_for_function(
        "window.editor.state.doc.toString() === 'select\\n  1 as a,\\n  2 as b'"
    )
    assert len(formatter_requests) == 1


@pytest.mark.playwright
def test_read_only_sql_format_sql(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/project_titles")
    sql = page.locator("pre#sql-query")
    expect(sql).to_have_text("select title from projects")
    page.get_by_role("button", name="Format SQL").click()
    expect(sql).to_have_text("select\n  title\nfrom\n  projects")


TEXT_CONTROL_FONT_SIZES_JS = """
() => {
  const nonText = new Set([
    "button", "checkbox", "color", "file", "hidden", "image",
    "radio", "range", "reset", "submit",
  ]);
  return Array.from(document.querySelectorAll("input, select, textarea"))
    .filter((el) => !(el.tagName === "INPUT" && nonText.has(el.type)))
    .map((el) => ({
      control: el.outerHTML.split(">")[0] + ">",
      fontSize: parseFloat(getComputedStyle(el).fontSize),
    }));
}
"""


@pytest.fixture
def touch_page(browser):
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True
    )
    page = context.new_page()
    if not page.evaluate("matchMedia('(pointer: coarse)').matches"):
        context.close()
        pytest.skip("Browser does not emulate a coarse pointer")
    yield page
    context.close()


def assert_text_controls_at_least_16px(page):
    # Mobile Safari zooms the page when a text control with a font-size
    # smaller than 16px is focused
    controls = page.evaluate(TEXT_CONTROL_FONT_SIZES_JS)
    assert controls
    too_small = [control for control in controls if control["fontSize"] < 16]
    assert too_small == []


@pytest.mark.playwright
@pytest.mark.parametrize(
    "path",
    [
        "fixtures/searchable?_filter_column_1=text1&_filter_op_1=contains&_filter_value_1=a",
        "data/-/execute-write",
        "-/api",
        "-/messages",
        "-/debug/autocomplete?database=fixtures&table=facetable",
    ],
)
def test_text_controls_do_not_trigger_mobile_safari_zoom(
    touch_page, datasette_server, path
):
    response = touch_page.goto(datasette_server + path)
    assert response.ok
    assert_text_controls_at_least_16px(touch_page)


@pytest.mark.playwright
def test_edit_dialog_text_controls_do_not_trigger_mobile_safari_zoom(
    touch_page, datasette_server
):
    page = touch_page
    page.goto(f"{datasette_server}data/projects")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('textarea[name="notes"]').wait_for()
    assert_text_controls_at_least_16px(page)
    dialog.locator(".row-edit-bulk-insert").click()
    dialog.locator(".row-edit-bulk-textarea").wait_for()
    assert_text_controls_at_least_16px(page)

    page.goto(f"{datasette_server}data")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()
    page.locator(".table-create-from-data").click()
    page.locator(".table-create-data-textarea").wait_for()
    assert_text_controls_at_least_16px(page)


@pytest.mark.playwright
def test_column_statistics_names_do_not_collide_with_tables(page, datasette_server):
    from playwright.sync_api import expect

    # The filter mentions "vals" and a table called "positions", both of which
    # are also names used inside the generated SQL, as is the "stats" table
    page.goto(
        datasette_server
        + "data/stats?vals__gt=1&_where=id+in+(select+id+from+positions)"
    )
    _, dialog = open_column_statistics(page, "vals")
    expect(dialog.locator(".column-stats-error")).to_have_count(0)
    assert column_stat(dialog, "overview", "rows") == "5"
    assert column_stat(dialog, "numeric", "median") == "4"
    expect(dialog.locator(".column-stats-outliers")).to_contain_text("No outliers")
    dialog.locator(".column-stats-sql summary").click()
    assert "with filtered_rows as" in (
        dialog.locator(".column-stats-sql-list pre").first.inner_text()
    )
    # Without the filter the "stats" table itself is the source
    dialog.get_by_role("button", name="Use all rows").click()
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    expect(dialog.locator(".column-stats-error")).to_have_count(0)
    assert column_stat(dialog, "overview", "rows") == "10"
    assert column_stat(dialog, "numeric", "median") == "4.5"
    # A column called "bucket" is grouped correctly in the dates chart
    dialog.get_by_role("tab", name="bucket text").click()
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    expect(dialog.locator(".column-stats-error")).to_have_count(0)
    bars = dialog.locator('[data-section="text"] .column-stats-bar')
    expect(bars).to_have_count(3)
    assert bars.evaluate_all("bars => bars.map(bar => bar.title)") == [
        "2020: 3 values (30%)",
        "2021: 3 values (30%)",
        "2022: 4 values (40%)",
    ]


@pytest.mark.playwright
def test_column_statistics_limits_concurrent_queries(page, datasette_server):
    from playwright.sync_api import expect

    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(datasette_server + "data/stats_demo")
    # Replace fetch so the test decides when each query finishes
    page.evaluate("""() => {
        window.queryCalls = [];
        window.fetch = (url) => new Promise((resolve) => {
            window.queryCalls.push({
                sql: new URL(url, location.href).searchParams.get("sql"),
                finish: (rows) => resolve(new Response(
                    JSON.stringify({ok: true, rows: rows}),
                    {headers: {"content-type": "application/json"}}
                )),
            });
        });
    }""")

    def calls():
        return page.evaluate("queryCalls.map(call => call.sql)")

    page.evaluate("""async () => {
        const menu = await import("datasette/column-menu.js");
        menu.openColumnStatistics(document.querySelector("th[data-column=score]"));
    }""")
    page.wait_for_function("queryCalls.length === 1")
    assert "count(distinct" in calls()[0]
    page.evaluate("""queryCalls[0].finish([{
        total_rows: 20, not_null: 20, distinct_values: 20, integer_values: 20,
        real_values: 0, text_values: 0, blob_values: 0,
        min_number: 1, max_number: 20
    }])""")
    # Summary, percentiles and histogram are wanted; only two run at once
    dialog = page.locator("#column-stats-dialog")
    expect(dialog.locator(".column-stats-sql-list > li")).to_have_count(4)
    page.wait_for_function("queryCalls.length === 3")
    page.wait_for_timeout(100)
    assert len(calls()) == 3
    assert "avg(v) as mean" in calls()[1]
    assert "row_number()" in calls()[2]
    # Switching column drops the queued histogram query. The two queries
    # already running are left to finish, so the new overview waits for a slot
    dialog.get_by_role("tab", name="city text").click()
    page.wait_for_timeout(100)
    assert len(calls()) == 3
    page.evaluate("queryCalls[1].finish([])")
    page.wait_for_function("queryCalls.length === 4")
    assert 'count(distinct "city")' in calls()[3]
    page.evaluate("queryCalls[2].finish([])")
    page.wait_for_timeout(100)
    assert len(calls()) == 4
    # The histogram query for score was never sent
    assert not any("as bucket" in sql for sql in calls())
    assert page_errors == []


@pytest.mark.playwright
def test_column_statistics_query_page(page, datasette_server):
    from playwright.sync_api import expect

    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    # A query with its own WITH clause, a parameter, duplicate "id" columns
    # and a trailing comment and semicolon
    sql = (
        "with s as (select id, score, city from stats_demo where score > :min)\n"
        "select s.id, s.score, t.id, s.city from s join stats_demo t on t.id = s.id\n"
        "order by s.score desc limit 5 -- top five\n;"
    )
    page.goto(
        datasette_server
        + "data/-/query?"
        + urllib.parse.urlencode({"sql": sql, "min": "10"})
    )
    trigger = (
        page.locator("table.rows-and-columns th").nth(1).locator(".column-menu-trigger")
    )
    trigger.click()
    page.locator("#column-actions-menu").get_by_role(
        "menuitem", name="Column statistics", exact=True
    ).click()
    dialog = page.locator("#column-stats-dialog")
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    expect(dialog.locator(".column-stats-error")).to_have_count(0)
    tabs = dialog.get_by_role("tab")
    assert tabs.evaluate_all("tabs => tabs.map(tab => tab.textContent)") == [
        "id integer",
        "score integer",
        "id_2 integer",
        "city text",
    ]
    expect(dialog.get_by_role("tab", selected=True)).to_have_text("score integer")
    expect(dialog.locator(".column-stats-scope")).to_have_count(0)
    assert column_stat(dialog, "overview", "rows") == "5"
    assert column_stat(dialog, "numeric", "min") == "16"
    assert column_stat(dialog, "numeric", "max") == "20"
    assert column_stat(dialog, "numeric", "median") == "18"
    dialog.locator(".column-stats-sql summary").click()
    first_sql = dialog.locator(".column-stats-sql-list pre").first.inner_text()
    assert first_sql.startswith(
        'with query_rows("id", "score", "id_2", "city") as (\n'
        "with s as (select id, score, city from stats_demo where score > '10')"
    )
    # Most common values link to the query in the SQL editor, narrowed down
    dialog.get_by_role("tab", name="city text").click()
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    link = dialog.locator(".column-stats-top-values a").first
    expect(link).to_have_text("Oslo")
    href = link.get_attribute("href")
    assert href.startswith("/data/-/query?sql=")
    linked_sql = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)["sql"][0]
    assert linked_sql.endswith("select * from query_rows\nwhere \"city\" = 'Oslo'")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()
    assert page_errors == []


@pytest.mark.playwright
def test_column_statistics_query_page_covers_all_rows(page, datasette_server):
    from playwright.sync_api import expect

    # The page shows max_returned_rows rows; the statistics use them all.
    # On a narrow screen the dialog opens from a button above the results.
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(datasette_server + "data/-/query?sql=select+id+from+count_numbers")
    page.get_by_role("button", name="Column statistics").click()
    dialog = page.locator("#column-stats-dialog")
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    assert column_stat(dialog, "overview", "rows") == "10,002"
    expect(dialog.locator(".column-stats-query-note")).to_have_text(
        "Statistics cover all 10,002 rows returned by the query, not only the"
        " 1,000 shown on the page."
    )


@pytest.mark.playwright
@pytest.mark.parametrize(
    "path,trigger_selector,column",
    (
        ("data/stats_demo", 'th[data-column="score"] .column-menu-trigger', "score"),
        (
            "data/-/query?sql=select+score,+city+from+stats_demo",
            "th:nth-child(2) .column-menu-trigger",
            "city",
        ),
    ),
)
def test_column_statistics_script_loads_on_first_open(
    page, datasette_server, path, trigger_selector, column
):
    from playwright.sync_api import expect

    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    script_requests = []
    page.on(
        "request",
        lambda request: (
            script_requests.append(request.url)
            if "/column-stats." in request.url
            else None
        ),
    )
    page.goto(datasette_server + path)
    page.wait_for_load_state("networkidle")
    # The column menus are ready, but the dialog's script and styles are not
    # loaded yet
    assert script_requests == []
    trigger = page.locator(trigger_selector)
    trigger.click()
    page.get_by_role("menuitem", name="Column statistics", exact=True).click()
    dialog = page.locator("#column-stats-dialog")
    page.locator('#column-stats-dialog[data-loading="false"]').wait_for()
    expect(dialog.get_by_role("tab", selected=True)).to_contain_text(column)
    assert sorted(url.split("?")[0].rsplit("/", 1)[1] for url in script_requests) == [
        "column-stats.css",
        "column-stats.js",
    ]
    # Its stylesheet goes right after app.css, before any custom CSS
    assert (
        page.evaluate("""() => [...document.querySelectorAll(
        'link[rel=stylesheet]')].slice(0, 2).map(
        link => new URL(link.href).pathname)""")
        == [
            "/-/static/app.css",
            "/-/static/column-stats.css",
        ]
    )
    # column-stats.css sets its width
    assert dialog.evaluate("node => getComputedStyle(node).width") == "720px"
    # Opening it again does not load anything a second time
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    trigger.click()
    page.get_by_role("menuitem", name="Column statistics", exact=True).click()
    expect(dialog).to_be_visible()
    assert len(script_requests) == 2
    assert page_errors == []


@pytest.mark.playwright
def test_homepage_recently_visited(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    recent = page.locator("[data-homepage-recent]")
    expect(recent).to_be_hidden()
    page.goto(datasette_server + "data/projects")
    page.goto(datasette_server + "data")
    page.goto(datasette_server + "data/projects")
    page.goto(datasette_server)
    expect(recent).to_be_visible()
    names = recent.locator(".recent-item-name")
    # Visited twice, so it ranks above the database page
    expect(names.first).to_have_text("projects")
    expect(names.nth(1)).to_have_text("data")
    expect(recent.locator(".recent-item").nth(1).locator(".type-tag")).to_have_text(
        "database"
    )
    # Jump to's Recent list reads the same visit history
    page.keyboard.press("/")
    results = page.locator("navigation-search .results-container")
    results.locator(".results-heading", has_text="Recent").wait_for()
    assert "data: projects" in results.inner_text()
    page.keyboard.press("Escape")
    recent.get_by_role("button", name="Clear").click()
    expect(recent).to_be_hidden()


@pytest.mark.playwright
def test_homepage_search_keyboard_navigation(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    search = page.locator("#homepage-search-input")
    # Focused on load, so typing searches straight away
    expect(search).to_be_focused()
    page.keyboard.type("proj")
    page.wait_for_url("**/?q=proj")
    root = page.locator("[data-homepage]")
    expect(root).to_have_class(re.compile("homepage-searching"))
    expect(page.locator(".homepage-sections")).to_be_hidden()
    links = page.locator(
        "[data-homepage-results] .catalog-item-name, [data-homepage-results] .query-row-name"
    )
    expect(links.first).to_be_visible()
    active = page.locator("[data-homepage-results] .is-active")
    # The top hit is highlighted first
    expect(active).to_have_count(1)
    first_href = links.first.get_attribute("href")
    expect(active.locator("a").first).to_have_attribute("href", first_href)
    if links.count() > 1:
        page.keyboard.press("ArrowDown")
        expect(active.locator("a").first).to_have_attribute(
            "href", links.nth(1).get_attribute("href")
        )
        page.keyboard.press("ArrowUp")
        expect(active.locator("a").first).to_have_attribute("href", first_href)
    # Escape clears the search and brings the other sections back
    page.keyboard.press("Escape")
    expect(search).to_have_value("")
    expect(root).not_to_have_class(re.compile("homepage-searching"))
    # Enter opens the highlighted result
    page.keyboard.type("proj")
    page.wait_for_url("**/?q=proj")
    expect(active).to_have_count(1)
    page.keyboard.press("Enter")
    page.wait_for_url("**" + first_href)


@pytest.mark.playwright
def test_query_list_live_search_keyboard_navigation(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "-/queries")
    search = page.locator("#query-search")
    expect(search).to_be_focused()
    links = page.locator("[data-homepage-results] .query-row-name")
    expect(links).to_have_count(4)
    active = page.locator("[data-homepage-results] .is-active")
    # Nothing is highlighted until an arrow key is pressed, which works even
    # with an empty search box
    expect(active).to_have_count(0)
    page.keyboard.press("ArrowDown")
    expect(active.locator("a")).to_have_text(links.first.inner_text())
    page.keyboard.press("ArrowDown")
    expect(active.locator("a")).to_have_text(links.nth(1).inner_text())
    page.keyboard.press("ArrowUp")
    expect(active.locator("a")).to_have_text(links.first.inner_text())
    page.keyboard.type("project by")
    page.wait_for_url("**/-/queries?q=project+by")
    expect(links).to_have_count(1)
    expect(page.locator(".homepage-summary")).to_contain_text("1 query")
    expect(active).to_have_count(1)
    expect(active.locator("a")).to_have_text("Project by title")
    # Escape clears the search and shows every query again
    page.keyboard.press("Escape")
    expect(search).to_have_value("")
    expect(links).to_have_count(4)
    # Down moves the highlight, Enter opens it
    page.keyboard.type("project")
    page.wait_for_url("**/-/queries?q=project")
    expect(active.locator("a")).to_have_text(links.first.inner_text())
    page.keyboard.press("ArrowDown")
    second_href = links.nth(1).get_attribute("href")
    expect(active.locator("a")).to_have_attribute("href", second_href)
    page.keyboard.press("Enter")
    page.wait_for_url("**" + second_href)


@pytest.mark.playwright
def test_homepage_slash_opens_jump_menu(page, datasette_server):
    page.goto(datasette_server)
    open_jump_menu(page)
    assert page.locator("#homepage-search-input").input_value() == ""


@pytest.mark.playwright
def test_homepage_sections_from_javascript_plugins(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    section = page.locator(
        '.homepage-section[data-homepage-section-id="playwright-homepage"]'
    )
    expect(section.locator(".homepage-section-heading h2")).to_have_text(
        "Playwright section"
    )
    expect(section.locator("[data-playwright-homepage-section]")).to_have_text(
        "Hello from a plugin"
    )
    # Hidden while searching
    page.keyboard.type("proj")
    expect(section).to_be_hidden()


def stub_clipboard(page):
    # navigator.clipboard.readText() then returns whatever was last copied
    page.add_init_script("""
        (() => {
            let clipboardText = "";
            Object.defineProperty(navigator, "clipboard", {
                configurable: true,
                get: () => ({
                    writeText: async (text) => {
                        clipboardText = String(text);
                    },
                    readText: async () => clipboardText,
                }),
            });
        })();
        """)


@pytest.mark.playwright
def test_copy_button_copies_schema(page, datasette_server):
    from playwright.sync_api import expect

    stub_clipboard(page)
    page.goto(f"{datasette_server}fixtures/-/schema")
    button = page.get_by_role("button", name="Copy fixtures schema")
    expect(button).to_have_attribute("title", "Copy to clipboard")
    button.click()
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(1)
    expect(button).to_have_attribute("title", "Copied")
    expect(page.locator(".datasette-copy-button-status")).to_have_text(
        "Copied fixtures schema to clipboard"
    )
    copied = page.evaluate("navigator.clipboard.readText()")
    assert "CREATE TABLE simple_primary_key" in copied
    assert copied == page.locator("pre code").text_content()
    # The tick goes away again
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(0)
    expect(button).to_have_attribute("title", "Copy to clipboard")

    # Schema for a single table
    page.goto(f"{datasette_server}fixtures/simple_primary_key/-/schema")
    page.get_by_role("button", name="Copy simple_primary_key schema").click()
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(1)
    table_schema = page.evaluate("navigator.clipboard.readText()")
    assert table_schema.startswith("CREATE TABLE simple_primary_key (")

    # The collapsed schema at the bottom of the table page
    page.goto(f"{datasette_server}fixtures/simple_primary_key")
    button = page.get_by_role("button", name="Copy table schema")
    expect(button).to_be_hidden()
    page.locator("details.table-schema > summary").click()
    button.click()
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(1)
    # The table page adds a trailing semicolon
    assert page.evaluate("navigator.clipboard.readText()") == table_schema + ";"

    page.goto(f"{datasette_server}fixtures/simple_view")
    page.locator("details.table-schema > summary").click()
    page.get_by_role("button", name="Copy view definition").click()
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(1)
    assert page.evaluate("navigator.clipboard.readText()").startswith(
        "CREATE VIEW simple_view AS"
    )


@pytest.mark.playwright
def test_copy_button_value_and_failure(page, datasette_server):
    from playwright.sync_api import expect

    stub_clipboard(page)
    page.goto(f"{datasette_server}fixtures/simple_primary_key/1")
    field = page.locator('.row-field[data-column="content"]')
    button = field.get_by_role("button", name="Copy content")
    status = page.locator(".datasette-copy-button-status")
    button.click()
    expect(status).to_have_text("Copied content to clipboard")
    assert page.evaluate("navigator.clipboard.readText()") == "hello"

    # The value can be changed from JavaScript
    field.locator("datasette-copy-button").evaluate("el => el.value = 'changed'")
    button.click()
    expect(status).to_have_text("Copied content to clipboard")
    assert page.evaluate("navigator.clipboard.readText()") == "changed"

    # Neither the clipboard API nor the execCommand fallback works
    page.evaluate("""() => {
        Object.defineProperty(navigator, "clipboard", {
            configurable: true,
            get: () => ({ writeText: async () => { throw new Error("no"); } }),
        });
        document.execCommand = () => false;
    }""")
    page.locator("datasette-copy-button[copied]").wait_for(state="detached")
    button.click()
    expect(status).to_have_text("Could not copy content")
    expect(page.locator("datasette-copy-button[copied]")).to_have_count(0)


@pytest.mark.playwright
def test_copy_button_for_plugins(page, datasette_server):
    from playwright.sync_api import expect

    stub_clipboard(page)
    # Available on every page, here the homepage
    page.goto(datasette_server)
    page.evaluate("""() => {
        document.querySelector("section.content").insertAdjacentHTML(
            "beforeend",
            `<input id="copy-input" value="initial">
            <datasette-copy-button for="copy-input" name="input">
            </datasette-copy-button>
            <ol><li id="copy-li">list item</li></ol>
            <datasette-copy-button for="copy-li"></datasette-copy-button>`
        );
    }""")
    status = page.locator(".datasette-copy-button-status")
    # for= reads the current value of a form field when clicked
    page.locator("#copy-input").fill("typed later")
    page.get_by_role("button", name="Copy input").click()
    expect(status).to_have_text("Copied input to clipboard")
    assert page.evaluate("navigator.clipboard.readText()") == "typed later"
    # and the text content of anything else
    page.get_by_role("button", name="Copy to clipboard").click()
    expect(status).to_have_text("Copied to clipboard")
    assert page.evaluate("navigator.clipboard.readText()") == "list item"
    # copy() resolves to whether the text was copied
    assert (
        page.evaluate("document.querySelector('datasette-copy-button').copy()") is True
    )


@pytest.mark.playwright
def test_row_page_json_pretty_print_toggle(page, datasette_server):
    stub_clipboard(page)
    page.goto(f"{datasette_server}fixtures/facetable/1")
    toggles = page.locator(".row-field-json")
    # Only object/array JSON values get a toggle: not "CA", not "n1"
    assert [
        toggle.evaluate("el => el.closest('.row-field').dataset.column")
        for toggle in toggles.all()
    ] == ["tags", "complex_array"]

    field = page.locator('.row-field[data-column="complex_array"]')
    toggle = field.locator(".row-field-json")
    value = field.locator(".row-field-value")
    copy = field.locator("datasette-copy-button")
    pretty = '[\n  {\n    "foo": "bar"\n  }\n]'
    assert toggle.get_attribute("aria-pressed") == "false"
    assert value.text_content() == '[{"foo": "bar"}]'

    toggle.click()
    assert toggle.get_attribute("aria-pressed") == "true"
    assert value.text_content() == pretty
    copy.click()
    assert page.evaluate("navigator.clipboard.readText()") == pretty

    toggle.click()
    assert toggle.get_attribute("aria-pressed") == "false"
    assert value.text_content() == '[{"foo": "bar"}]'
    copy.click()
    assert page.evaluate("navigator.clipboard.readText()") == '[{"foo": "bar"}]'

    # "[]" is already as pretty as it gets, so no toggle
    page.goto(f"{datasette_server}fixtures/facetable/3")
    assert page.locator(".row-field-json").count() == 0


@pytest.mark.playwright
def test_row_page_json_pretty_print_expands_long_value(
    page, datasette_server, tmp_path
):
    # datasette_server shares this tmp_path, so this writes to its data.db
    conn = sqlite3.connect(tmp_path / "data.db")
    try:
        conn.execute("create table json_docs (id integer primary key, doc text)")
        conn.execute(
            "insert into json_docs values (1, ?)",
            [json.dumps({f"key{i}": "value " * 5 for i in range(30)})],
        )
        conn.commit()
    finally:
        conn.close()
    page.goto(f"{datasette_server}data/json_docs/1")
    field = page.locator('.row-field[data-column="doc"]')
    toggle = field.locator(".row-field-json")
    wrap = field.locator(".row-field-long")
    expand = field.locator(".row-field-expand")

    def is_expanded():
        return "is-expanded" in wrap.get_attribute("class").split()

    assert not is_expanded()
    # Pretty-printing reveals the whole value, switching back collapses it
    toggle.click()
    assert is_expanded()
    assert expand.get_attribute("aria-expanded") == "true"
    toggle.click()
    assert not is_expanded()
    assert expand.get_attribute("aria-expanded") == "false"

    # A value the user expanded themselves stays expanded
    expand.click()
    toggle.click()
    toggle.click()
    assert is_expanded()


@pytest.mark.playwright
def test_row_page_long_value_replaced_by_plugin_is_not_clamped(
    page, datasette_server, tmp_path
):
    from playwright.sync_api import expect

    # datasette_server shares this tmp_path, so this writes to its data.db
    conn = sqlite3.connect(tmp_path / "data.db")
    try:
        conn.execute("create table long_text (id integer primary key, body text)")
        conn.execute("insert into long_text values (1, ?)", ["word " * 2000])
        conn.commit()
    finally:
        conn.close()
    page.goto(f"{datasette_server}data/long_text/1")
    field = page.locator('.row-field[data-column="body"]')
    wrap = field.locator(".row-field-long")
    value = field.locator(".row-field-value")
    expand = field.locator(".row-field-expand")

    # A long text value is clamped, with a toggle to show the rest
    expect(wrap).not_to_have_class(re.compile(r"\bis-rich\b"))
    expect(expand).to_be_visible()
    clamped_height = value.bounding_box()["height"]
    assert clamped_height < 300

    # Marked-up text is still text
    value.evaluate(
        "el => { el.innerHTML = 'word '.repeat(2000) + '<a href=\"/\">link</a>'; }"
    )
    expect(expand).to_be_visible()
    expect(wrap).not_to_have_class(re.compile(r"\bis-rich\b"))

    # A plugin replaces the text with something that is not text, as
    # a plugin that draws a map or a chart would
    value.evaluate("""el => {
        const div = document.createElement("div");
        div.style.height = "400px";
        el.replaceChildren(div);
    }""")
    expect(wrap).to_have_class(re.compile(r"\bis-rich\b"))
    expect(expand).to_be_hidden()
    assert value.bounding_box()["height"] == 400
    assert value.evaluate("el => getComputedStyle(el).overflowY") == "visible"

    # Back to text, back to being clamped
    value.evaluate("el => { el.textContent = 'word '.repeat(2000); }")
    expect(wrap).not_to_have_class(re.compile(r"\bis-rich\b"))
    expect(expand).to_be_visible()
    assert value.bounding_box()["height"] == clamped_height


PANEL_PLUGIN_SCRIPT = """
document.addEventListener("datasette_init", function (event) {
  event.detail.registerPlugin("panel-plugin", {
    version: 0.1,
    makeAboveTablePanelConfigs: () => ["First", "Second", "Third"].map((name) => ({
      id: name.toLowerCase() + "-panel",
      label: name + " panel",
      render: (node) => {
        node.innerHTML = "<p>" + name + " panel content</p>";
      },
    })),
  });
});
"""


@pytest.mark.playwright
def test_above_table_panel_tabs_show_selected_state(page, datasette_server):
    from playwright.sync_api import expect

    page.add_init_script(PANEL_PLUGIN_SCRIPT)
    page.goto(f"{datasette_server}data/projects")

    tablist = page.get_by_role("tablist")
    expect(tablist).to_have_count(1)
    expect(tablist).to_have_accessible_name("Panels")
    tabs = tablist.get_by_role("tab")
    expect(tabs).to_have_count(3)
    first, second, third = tabs.nth(0), tabs.nth(1), tabs.nth(2)

    def expect_selected(selected):
        for tab in (first, second, third):
            is_selected = tab == selected
            expect(tab).to_have_attribute(
                "aria-selected", "true" if is_selected else "false"
            )
            # Only the selected tab is in the tab order
            expect(tab).to_have_attribute("tabindex", "0" if is_selected else "-1")
            panel = page.locator(f"#{tab.get_attribute('aria-controls')}")
            expect(panel).to_have_attribute("role", "tabpanel")
            expect(panel).to_have_attribute("aria-labelledby", tab.get_attribute("id"))
            if is_selected:
                expect(panel).to_be_visible()
                expect(panel).to_have_accessible_name(tab.inner_text())
            else:
                expect(panel).to_be_hidden()

    def underline(tab):
        return tab.evaluate("el => getComputedStyle(el).borderBottomWidth")

    # The first panel is selected by default
    expect_selected(first)
    expect(page.get_by_role("tabpanel")).to_have_text("First panel content")
    # ... and the selected state is visible without relying on colour
    assert underline(first) == "3px"
    assert underline(second) == "0px"

    second.click()
    expect_selected(second)
    assert underline(first) == "0px"
    assert underline(second) == "3px"

    # Arrow keys move between the tabs, wrapping at either end
    page.keyboard.press("ArrowRight")
    expect(third).to_be_focused()
    expect_selected(third)
    page.keyboard.press("ArrowRight")
    expect(first).to_be_focused()
    expect_selected(first)
    page.keyboard.press("ArrowLeft")
    expect(third).to_be_focused()
    expect_selected(third)
    page.keyboard.press("Home")
    expect(first).to_be_focused()
    expect_selected(first)
    page.keyboard.press("End")
    expect(third).to_be_focused()
    expect_selected(third)

    # Tab leaves the tablist for the selected panel
    page.keyboard.press("Tab")
    expect(page.get_by_role("tabpanel")).to_be_focused()
    expect(page.get_by_role("tabpanel")).to_have_text("Third panel content")


@pytest.mark.playwright
def test_above_table_panel_keeps_selection_when_plugin_registers_later(
    page, datasette_server
):
    from playwright.sync_api import expect

    page.add_init_script(PANEL_PLUGIN_SCRIPT)
    page.goto(f"{datasette_server}data/projects")
    tabs = page.get_by_role("tab")
    tabs.nth(1).click()
    page.evaluate("""
        window.__DATASETTE__.registerPlugin("late-plugin", {
          version: 0.1,
          makeAboveTablePanelConfigs: () => [
            {id: "late", label: "Late panel", render: (node) => {}},
          ],
        });
        """)
    expect(page.get_by_role("tablist")).to_have_count(1)
    expect(tabs).to_have_count(4)
    expect(tabs.nth(1)).to_have_attribute("aria-selected", "true")
    expect(tabs.nth(3)).to_have_attribute("aria-selected", "false")
    expect(page.get_by_role("tabpanel")).to_have_text("Second panel content")


@pytest.fixture
def m2m_server(tmp_path):
    db_path = tmp_path / "m2m.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table movies (id integer primary key, title text);
        create table genres (slug text primary key, name text);
        create table people (id integer primary key, name text);
        create table movie_genres (
            movie_id integer not null references movies(id),
            genre_slug text not null references genres(slug),
            primary key (movie_id, genre_slug)
        );
        create table movie_actors (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            role text,
            primary key (movie_id, person_id)
        );
        -- Junction tables with extra columns: one required, and one that
        -- can link the same pair more than once
        create table users (id integer primary key, name text);
        create table movie_crew (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            job text not null,
            department text,
            credited integer not null default 1,
            primary key (movie_id, person_id)
        );
        create table reviews (
            id integer primary key,
            movie_id integer references movies(id),
            user_id integer references users(id),
            stars integer,
            body text
        );
        -- So that reviews is detected on users, read-only
        create index reviews_user on reviews(user_id);
        -- Self-referential, on people
        create table follows (
            follower_id integer references people(id),
            followed_id integer references people(id),
            primary key (follower_id, followed_id)
        );
        -- Not junction tables. The delete dialog offers to clear
        -- trailers.movie_id; screenings.movie_id can't be blank, and
        -- posters can't be updated, so it warns about those
        create table trailers (
            id integer primary key,
            movie_id integer references movies(id),
            url text
        );
        create table screenings (
            id integer primary key,
            movie_id integer not null references movies(id),
            cinema text
        );
        create table posters (
            id integer primary key,
            movie_id integer references movies(id),
            url text
        );
        insert into movies values (1, 'Alien'), (2, 'Brazil');
        insert into trailers values (1, 1, 'https://example.com/1'),
            (2, 1, 'https://example.com/2');
        insert into screenings values (1, 1, 'Odeon');
        insert into posters values (1, 1, 'https://example.com/p1');
        insert into genres values ('horror', 'Horror'), ('comedy', 'Comedy'),
            ('drama', 'Drama');
        insert into movie_genres values (1, 'horror');
        with recursive n(i) as (select 1 union all select i + 1 from n where i < 300)
        insert into people select i, 'Person ' || i from n;
        with recursive n(i) as (select 1 union all select i + 1 from n where i < 300)
        insert into movie_actors (movie_id, person_id) select 2, i from n;
        insert into movie_actors values (1, 1, 'Lead'), (1, 2, null);
        insert into movie_crew (movie_id, person_id, job, department)
            values (1, 3, 'Editor', 'Editorial');
        -- Longer than the 100 characters shown on the table and row pages
        insert into movie_crew (movie_id, person_id, job, department)
            values (2, 4, 'Grip', 'The department of '
                || replace(hex(zeroblob(40)), '00', 'very ') || 'long names');
        -- Person 5 follows themself, so (5, 5) is in both directions
        insert into follows values (5, 5), (5, 6), (7, 5);
        insert into users values (1, 'ursula'), (2, 'victor');
        insert into reviews values
            (1, 1, 1, 2, 'First impression: not for me.'),
            (2, 1, 1, 5, 'Second viewing: I was wrong.'),
            (3, 1, 2, 4, 'A long review that goes on and on about the '
                || 'lighting, the sound design and the ending.');
        """)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "m2m": {
                        "permissions": {
                            "insert-row": True,
                            "update-row": True,
                            "delete-row": True,
                        },
                        "tables": {
                            "movies": {
                                "m2m": [
                                    "movie_genres",
                                    "movie_actors",
                                    "movie_crew",
                                    "reviews",
                                ]
                            },
                            "posters": {"permissions": {"update-row": False}},
                        },
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def m2m_linked(m2m_server, path):
    return [
        item["value"]
        for item in httpx2.get(f"{m2m_server}m2m/movies/{path}.json?_extra=m2m").json()[
            "m2m"
        ]["movie_genres"]["rows"][path]["items"]
    ]


@pytest.mark.playwright
def test_m2m_row_page_edit_dialog_stages_and_saves(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    genres.locator(".m2m-chip").first.wait_for()
    genres.locator(".m2m-editor-input").click()
    page.keyboard.type("com")
    genres.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    new_chip = genres.locator(".m2m-chip-new")
    new_chip.wait_for()
    # genres is labelled by its name column
    assert new_chip.inner_text().startswith("Comedy")
    # Adding one that is already linked is a visible no-op
    page.keyboard.type("hor")
    option = genres.locator(".datasette-autocomplete-option").first
    option.wait_for()
    assert "linked" in option.inner_text()
    page.keyboard.press("Enter")
    assert "already linked" in genres.locator(".m2m-editor-message").inner_text()
    assert genres.locator(".m2m-chip-new").count() == 1
    # Remove, undo (focus stays on the chip), remove again
    genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-remove").click()
    assert page.evaluate("document.activeElement.dataset.chipAction") == "undo"
    genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-undo").click()
    genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-remove").click()
    assert "1 to add, 1 to remove" in genres.locator(".m2m-editor-summary").inner_text()
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    # The row page reloads, with the new links in Related rows
    section = page.locator('.row-m2m-relationship[data-m2m="movie_genres"]')
    assert section.locator(".m2m-item").all_inner_texts() == ["Comedy"]
    assert m2m_linked(m2m_server, "1") == ["comedy"]


@pytest.mark.playwright
def test_m2m_row_edit_dialog_saves_row_and_links(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    # 300 linked, 20 shown, more on request
    assert actors.locator(".m2m-chip").count() == 20
    assert "300 linked" in actors.locator(".m2m-editor-summary").inner_text()
    actors.locator(".m2m-editor-more").click()
    page.wait_for_function(
        "document.querySelectorAll('[data-m2m=movie_actors] .m2m-chip').length == 70"
    )
    dialog.locator('input[name="title"]').fill("Brazil (1985)")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    genres.locator(".m2m-editor-input").click()
    page.keyboard.type("dram")
    genres.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    genres.locator(".m2m-chip-new").wait_for()
    posted = []
    page.on(
        "request",
        lambda request: request.method == "POST"
        and posted.append(
            (urllib.parse.urlparse(request.url).path, json.loads(request.post_data))
        ),
    )
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert m2m_linked(m2m_server, "2") == ["drama"]
    row = page.locator('tr[data-row="2"]')
    assert "Brazil (1985)" in row.inner_text()
    assert row.locator('td[data-m2m="movie_genres"] .m2m-item').all_inner_texts() == [
        "Drama"
    ]
    # One request for the row and its links, with only the changed
    # relationship
    assert posted == [
        (
            "/m2m/movies/2/-/update",
            {
                "return": True,
                "update": {"title": "Brazil (1985)"},
                "m2m": {"movie_genres": {"add": ["drama"]}},
            },
        )
    ]
    assert page.locator(".row-mutation-status").inner_text() == (
        "Updated row 2. genres: added 1."
    )


@pytest.mark.playwright
def test_m2m_editor_filter_keeps_staged_changes_visible(page, m2m_server):
    # Movie 2 has 300 actors, shown from Person 300 down. Persons 250 and 251
    # are only found by filtering; changes staged on them stay in view once
    # the filter is cleared, and the summary matches what is shown
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    assert actors.locator(".m2m-chip[data-key='250']").count() == 0
    filter_input = actors.locator(".m2m-editor-filter-input")
    filter_input.fill("Person 25")
    filter_input.press("Enter")
    actors.locator(".m2m-chip[data-key='250']").wait_for()
    actors.locator(".m2m-chip[data-key='250'] .m2m-chip-remove").click()
    actors.locator(".m2m-chip[data-key='251'] .m2m-chip-edit").click()
    actors.locator(".m2m-chip-form input[name=role]").fill("Cameo")
    page.keyboard.press("Enter")
    actors.locator(".m2m-chip-edited[data-key='251']").wait_for()
    summary = actors.locator(".m2m-editor-summary")
    assert "1 to remove, 1 to change" in summary.inner_text()

    # A filter that matches neither of them
    filter_input.fill("Person 30")
    filter_input.press("Enter")
    actors.locator(".m2m-chip[data-key='252']").wait_for(state="detached")
    for state in ("filtered", "cleared"):
        if state == "cleared":
            filter_input.fill("")
            filter_input.press("Enter")
            actors.locator(".m2m-chip[data-key='300']").wait_for()
        removed = actors.locator(".m2m-chip[data-key='250']")
        edited = actors.locator(".m2m-chip[data-key='251']")
        assert removed.is_visible(), state
        assert "m2m-chip-removed" in removed.get_attribute("class"), state
        assert edited.is_visible(), state
        assert "m2m-chip-edited" in edited.get_attribute("class"), state
        assert "1 to remove, 1 to change" in summary.inner_text(), state
        # Each shown once
        assert actors.locator(".m2m-chip[data-key='250']").count() == 1
    # Undo still works on a chip that is only shown because it is staged
    actors.locator(".m2m-chip[data-key='251'] .m2m-chip-unedit").click()
    assert actors.locator(".m2m-chip[data-key='251']").count() == 0
    assert "1 to remove" in summary.inner_text()
    assert "to change" not in summary.inner_text()

    posted = []
    page.on(
        "request",
        lambda request: request.method == "POST"
        and posted.append(json.loads(request.post_data)),
    )
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert posted == [{"return": True, "m2m": {"movie_actors": {"remove": [250]}}}]


@pytest.mark.playwright
def test_m2m_editor_shows_m2m_through_error(page, m2m_server):
    # The extra column values of the next page could not be read: the field
    # says so rather than showing chips without them
    def degrade(route):
        response = route.fetch()
        data = response.json()
        data["m2m_through"] = {}
        data["m2m_through_error"] = (
            "Could not read the junction rows for m2m_through: it took too long"
        )
        route.fulfill(response=response, json=data)

    page.route(lambda url: "_extra=m2m_through" in url, degrade)
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    actors.locator(".m2m-editor-more").click()
    message = actors.locator(".m2m-editor-message-error")
    message.wait_for()
    assert message.inner_text() == (
        "Could not load more links: Could not read the junction rows for "
        "m2m_through: it took too long"
    )
    assert actors.locator(".m2m-chip").count() == 20
    filter_input = actors.locator(".m2m-editor-filter-input")
    filter_input.fill("Person 25")
    filter_input.press("Enter")
    expect(message).to_contain_text("Could not filter links: Could not read")


CONTRAST_JS = """
(element) => {
    function rgb(value) {
        const parts = value.match(/[\\d.]+/g).map(Number);
        return {rgb: parts.slice(0, 3), alpha: parts.length > 3 ? parts[3] : 1};
    }
    function luminance([r, g, b]) {
        const [R, G, B] = [r, g, b].map((c) => {
            c = c / 255;
            return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * R + 0.7152 * G + 0.0722 * B;
    }
    let node = element;
    let background = null;
    while (node) {
        const color = rgb(getComputedStyle(node).backgroundColor);
        if (color.alpha > 0) {
            background = color.rgb;
            break;
        }
        node = node.parentElement;
    }
    const style = getComputedStyle(element);
    const foreground = rgb(style.color).rgb;
    const [a, b] = [luminance(foreground), luminance(background || [255, 255, 255])];
    return {
        color: style.color,
        outline: `${style.outlineStyle} ${style.outlineWidth}`,
        contrast: (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05),
    };
}
"""


@pytest.mark.playwright
def test_m2m_editor_show_more_readable_on_hover_and_focus(page, m2m_server):
    # The link-style "Show 50 more" button stays readable on the white dialog
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    more = actors.locator(".m2m-editor-more")
    more.hover()
    hovered = more.evaluate(CONTRAST_JS)
    assert hovered["contrast"] >= 4.5, hovered
    page.mouse.move(0, 0)
    # Focus from the keyboard, so the focus ring shows
    more.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    assert more.evaluate(
        "e => e === document.activeElement && e.matches(':focus-visible')"
    )
    focused = more.evaluate(CONTRAST_JS)
    assert focused["contrast"] >= 4.5, focused
    assert focused["outline"] == "solid 2px"


@pytest.mark.playwright
@pytest.mark.parametrize("outcome", ("success", "failure"))
def test_m2m_editor_disabled_while_saving(page, m2m_server, outcome):
    # Nothing can be changed between pressing Save and the response: such
    # a change would not be sent, and would be lost on success
    held = []
    page.route("**/-/update", lambda route: held.append(route))
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="2"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    actors.locator(".m2m-chip[data-key='300'] .m2m-chip-remove").click()
    dialog.locator(".row-edit-save").click()
    while not held:
        page.wait_for_timeout(50)
    controls = actors.locator("button, input")
    assert controls.count() > 5
    for i in range(controls.count()):
        control = controls.nth(i)
        assert control.is_disabled(), control.evaluate("node => node.outerHTML")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    assert genres.locator(".m2m-editor-input").is_disabled()
    body = json.loads(held[0].request.post_data)
    assert body["m2m"] == {"movie_actors": {"remove": [300]}}
    if outcome == "failure":
        held[0].fulfill(
            status=400,
            json={"ok": False, "errors": ["m2m.movie_actors: Nope"], "status": 400},
        )
        actors.locator(".m2m-editor-message-error").wait_for()
        # Everything is still staged, and can be changed again
        assert actors.locator(".m2m-chip-removed[data-key='300']").count() == 1
        assert actors.locator(".m2m-chip[data-key='299'] .m2m-chip-remove").is_enabled()
        assert actors.locator(".m2m-editor-filter-input").is_enabled()
        assert actors.locator(".m2m-editor-more").is_enabled()
        assert genres.locator(".m2m-editor-input").is_enabled()
        assert "m2m-editor-busy" not in actors.locator(".m2m-editor").get_attribute(
            "class"
        )
    else:
        held[0].continue_()
        dialog.wait_for(state="hidden")
        assert page.locator(".row-mutation-status").inner_text() == (
            "Updated row 2. people: removed 1."
        )


@pytest.mark.playwright
@pytest.mark.parametrize("action", ("choose", "escape"))
def test_autocomplete_late_response_does_not_reopen(page, m2m_server, action):
    # A search response that arrives after a choice, or after the box was
    # cleared or the list closed, must not open the list again, where a
    # second Enter would pick another row
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    genres.locator(".m2m-chip").first.wait_for()
    listbox = genres.locator(".datasette-autocomplete-list")
    genres.locator(".m2m-editor-input").click()
    page.keyboard.type("d")
    genres.locator(".datasette-autocomplete-option").first.wait_for()
    held = []
    page.route("**/-/autocomplete*", lambda route: held.append(route))
    page.keyboard.type("r")
    while not held:
        page.wait_for_timeout(20)
    if action == "choose":
        page.keyboard.press("Enter")
        genres.locator(".m2m-chip-new").wait_for()
    else:
        page.keyboard.press("Escape")
    assert listbox.is_hidden()
    for route in held:
        route.continue_()
    page.unroute("**/-/autocomplete*")
    page.wait_for_timeout(500)
    assert listbox.is_hidden(), action
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    assert genres.locator(".m2m-chip-new").count() == (1 if action == "choose" else 0)


@pytest.mark.playwright
def test_autocomplete_late_response_after_clearing(page, m2m_server):
    # The filter form's related table value box: clearing it while a search
    # is on its way leaves the list closed
    page.goto(f"{m2m_server}m2m/movies")
    page.locator(
        "select.filter-column, select[name^=_filter_column]"
    ).first.select_option("_m2m.movie_genres")
    wrapper = page.locator("datasette-autocomplete.filter-value-relation")
    wrapper.wait_for()
    box = wrapper.locator("input.filter-value")
    listbox = wrapper.locator(".datasette-autocomplete-list")
    box.click()
    page.keyboard.type("d")
    wrapper.locator(".datasette-autocomplete-option").first.wait_for()
    held = []
    page.route("**/-/autocomplete*", lambda route: held.append(route))
    page.keyboard.type("r")
    while not held:
        page.wait_for_timeout(20)
    box.fill("")
    page.wait_for_timeout(300)
    assert listbox.is_hidden()
    for route in held:
        route.continue_()
    page.unroute("**/-/autocomplete*")
    page.wait_for_timeout(500)
    assert listbox.is_hidden()
    # The element removed while a search is pending: no list, and nothing
    # left listening for resizes
    page.keyboard.type("d")
    held.clear()
    page.route("**/-/autocomplete*", lambda route: held.append(route))
    while not held:
        page.wait_for_timeout(20)
    page.evaluate("""() => {
        const element = document.querySelector('datasette-autocomplete.filter-value-relation');
        window.__removedAutocomplete = element;
        element.remove();
    }""")
    for route in held:
        route.continue_()
    page.unroute("**/-/autocomplete*")
    page.wait_for_timeout(500)
    assert page.evaluate("""() => window.__removedAutocomplete.listbox.hidden
        && !window.__removedAutocomplete.listening""")


@pytest.mark.playwright
def test_m2m_row_edit_dialog_failure_saves_nothing(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    genres = dialog.locator('.row-edit-m2m-field[data-m2m="movie_genres"]')
    genres.locator(".m2m-chip").first.wait_for()
    dialog.locator('input[name="title"]').fill("Alien (1979)")
    genres.locator(".m2m-editor-input").click()
    page.keyboard.type("dram")
    genres.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    genres.locator(".m2m-chip-new").wait_for()
    genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-remove").click()
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip[data-key='1'] .m2m-chip-edit").click()
    actors.locator(".m2m-chip-form input[name=role]").fill("Star")
    page.keyboard.press("Enter")

    # The server refuses the request: one of the values it is sent does not
    # exist, so the valid changes are not saved either
    def add_missing_genre(route):
        body = json.loads(route.request.post_data)
        body["m2m"]["movie_genres"]["add"].append("missing")
        route.continue_(post_data=json.dumps(body))

    page.route("**/movies/1/-/update*", add_missing_genre)
    posted = m2m_posts(page)
    dialog.locator(".row-edit-save").click()
    error = dialog.locator(".row-edit-error")
    error.wait_for()
    assert posted == ["/m2m/movies/1/-/update"]
    assert error.inner_text() == (
        "Could not save genres via movie_genres: Values not found in "
        'genres.slug: "missing"'
    )
    # Next to the relationship too
    assert genres.locator(".m2m-editor-message").inner_text() == (
        'Values not found in genres.slug: "missing"'
    )
    # Nothing was written
    assert m2m_sql(m2m_server, "select title from movies where id = 1") == [["Alien"]]
    assert m2m_linked(m2m_server, "1") == ["horror"]
    assert m2m_through(m2m_server, 1, "movie_actors")[1] == {"role": "Lead"}
    # Everything is still staged
    assert dialog.is_visible()
    assert dialog.locator('input[name="title"]').input_value() == "Alien (1979)"
    assert genres.locator(".m2m-chip-new").inner_text().startswith("Drama")
    assert genres.locator(".m2m-chip[data-key='\"horror\"'] .m2m-chip-undo").count()
    assert (
        actors.locator(".m2m-chip[data-key='1'] .m2m-chip-label").inner_text()
        == "Person 1 · Star"
    )
    # Saving again, without the bad value, saves everything in one request
    page.unroute("**/movies/1/-/update*")
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert posted == ["/m2m/movies/1/-/update", "/m2m/movies/1/-/update"]
    assert m2m_sql(m2m_server, "select title from movies where id = 1") == [
        ["Alien (1979)"]
    ]
    assert m2m_linked(m2m_server, "1") == ["drama"]
    assert m2m_through(m2m_server, 1, "movie_actors")[1] == {"role": "Star"}


@pytest.mark.playwright
def test_m2m_edit_dialog_extra_columns(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-chip").first.wait_for()
    # Chips show the junction table's extra columns, all of them in the title
    assert actors.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 2",
        "Person 1 · Lead",
    ]
    lead = actors.locator(".m2m-chip[data-key='1']")
    assert lead.locator(".m2m-chip-label").get_attribute("title") == (
        "Person 1\nrole: Lead"
    )
    assert lead.locator(".m2m-visually-hidden").inner_text() == "role: Lead"
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    assert crew.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 3 · Editor · Editorial · credited: 1"
    ]
    # job is required, and is filled in when adding, see
    # test_m2m_edit_dialog_sets_extra_columns
    assert crew.locator(".m2m-editor-input").count() == 1
    # A pair linked by two junction rows is one chip with a count, and long
    # text is truncated in the chip but not in the title
    reviews = dialog.locator('.row-edit-m2m-field[data-m2m="reviews"]')
    labels = reviews.locator(".m2m-chip-label").all_inner_texts()
    assert labels[0].startswith("victor · stars: 4 · A long review")
    assert labels[0].endswith("…")
    assert labels[1] == "ursula · 2 rows"
    title = reviews.locator(".m2m-chip[data-key='1'] .m2m-chip-label").get_attribute(
        "title"
    )
    assert title == (
        "ursula\n2 reviews rows:\n"
        "1. stars: 2, body: First impression: not for me.\n"
        "2. stars: 5, body: Second viewing: I was wrong."
    )
    # Removing says what goes with it
    reviews.locator(".m2m-chip[data-key='1'] .m2m-chip-remove").click()
    assert reviews.locator(".m2m-editor-message").inner_text() == (
        "ursula will be removed when you save, deleting 2 reviews rows: "
        "(1) stars: 2, body: First impression: not for me. "
        "(2) stars: 5, body: Second viewing: I was wrong."
    )
    reviews.locator(".m2m-chip[data-key='1'] .m2m-chip-undo").click()
    assert reviews.locator(".m2m-chip-removed").count() == 0
    assert reviews.locator(".m2m-editor-message").inner_text() == (
        "ursula will stay linked."
    )
    lead.locator(".m2m-chip-remove").click()
    assert actors.locator(".m2m-editor-message").inner_text() == (
        "Person 1 will be removed when you save, deleting role: Lead."
    )
    assert "Lead" in actors.locator(".m2m-chip-removed").inner_text()
    # A link with no extra values says nothing more
    actors.locator(".m2m-chip[data-key='2'] .m2m-chip-remove").click()
    assert actors.locator(".m2m-editor-message").inner_text() == (
        "Person 2 will be removed when you save."
    )
    actors.locator(".m2m-chip[data-key='2'] .m2m-chip-undo").click()
    # Adding opens a form for the extra columns; an optional one can be
    # left empty
    actors.locator(".m2m-editor-input").click()
    page.keyboard.type("Person 5")
    actors.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    actors.locator(".m2m-chip-new").wait_for()
    assert page.evaluate("document.activeElement.name") == "role"
    page.keyboard.press("Enter")
    assert actors.locator(".m2m-chip-form").count() == 0
    # Reviews can link a pair more than once, so their values are not
    # editable here
    assert reviews.locator(".m2m-chip-edit").count() == 0
    assert "can link the same rows more than once" in (
        reviews.locator(".m2m-editor-pair-note").inner_text()
    )
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    data = httpx2.get(f"{m2m_server}m2m/movies/1.json?_extra=m2m").json()["m2m"]
    items = data["movie_actors"]["rows"]["1"]["items"]
    # Person 1 and its role are gone, the new link has no role
    assert len(items) == 2
    assert 1 not in [i["value"] for i in items]
    assert [i["links"][0]["through"] for i in items] == [
        {"role": None},
        {"role": None},
    ]
    assert data["reviews"]["rows"]["1"]["total"] == 2


@pytest.mark.playwright
def test_m2m_edit_dialog_adds_another_link_to_a_linked_row(page, m2m_server):
    # reviews can link the same movie and user more than once. A user who
    # has reviewed the movie can be chosen again, to add another review
    # with values of its own.
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    reviews = dialog.locator('.row-edit-m2m-field[data-m2m="reviews"]')
    reviews.locator(".m2m-chip").first.wait_for()
    assert reviews.locator(".m2m-chip[data-key='1'] .m2m-chip-label").inner_text() == (
        "ursula · 2 rows"
    )
    reviews.locator(".m2m-editor-input").click()
    page.keyboard.type("ursula")
    option = reviews.locator(".datasette-autocomplete-option").first
    option.wait_for()
    assert "linked, choose to add another link" in option.inner_text()
    page.keyboard.press("Enter")
    new = reviews.locator(".m2m-chip-new")
    new.wait_for()
    assert reviews.locator(".m2m-editor-message").inner_text() == (
        "Another link to ursula will be added when you save."
    )
    # The existing chip is still there, and the new link has a form
    assert reviews.locator(".m2m-chip[data-key='1']").count() == 1
    form = reviews.locator(".m2m-chip-form")
    form.locator("[name=stars]").fill("3")
    form.locator("[name=body]").fill("Third time lucky")
    form.locator(".m2m-chip-form-done").click()
    assert "Third time lucky" in new.locator(".m2m-chip-label").inner_text()
    # And again, in the same dialog
    reviews.locator(".m2m-editor-input").click()
    page.keyboard.type("ursula")
    option = reviews.locator(".datasette-autocomplete-option").first
    option.wait_for()
    assert "choose to add another link" in option.inner_text()
    page.keyboard.press("Enter")
    reviews.locator(".m2m-chip-form [name=stars]").fill("1")
    reviews.locator(".m2m-chip-form .m2m-chip-form-done").click()
    assert reviews.locator(".m2m-chip-new").count() == 2
    with (
        page.expect_request(
            lambda request: request.method == "POST" and "/-/update" in request.url
        ) as request,
        page.expect_navigation(),
    ):
        dialog.locator(".row-edit-save").click()
    assert json.loads(request.value.post_data)["m2m"] == {
        "reviews": {
            "add": [
                {"value": 1, "through": {"stars": 3, "body": "Third time lucky"}},
                {"value": 1, "through": {"stars": 1}},
            ]
        }
    }
    data = httpx2.get(f"{m2m_server}m2m/movies/1.json?_extra=m2m").json()["m2m"]
    (ursula,) = [
        item for item in data["reviews"]["rows"]["1"]["items"] if item["value"] == 1
    ]
    assert sorted(link["through"]["stars"] for link in ursula["links"]) == [1, 2, 3, 5]


@pytest.mark.playwright
def test_m2m_edit_dialog_cannot_stage_a_hidden_link(page, m2m_server):
    # movie_crew.job is required. Picking another row while a new link's
    # form is open and invalid must not stage a link that is not shown,
    # which would then be sent without its job.
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/1")
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    search = crew.locator(".m2m-editor-input")

    def pick(text):
        search.fill("")
        search.click()
        page.keyboard.type(text)
        page.wait_for_function(
            """(text) => {
                const option = document.querySelector(
                    '[data-m2m="movie_crew"] .datasette-autocomplete-option'
                );
                return option && option.textContent.startsWith(text);
            }""",
            arg=text,
        )
        page.keyboard.press("Enter")

    posts = []
    page.on(
        "request",
        lambda request: posts.append(request) if request.method == "POST" else None,
    )
    pick("Person 5")
    crew.locator(".m2m-chip-form").wait_for()
    pick("Person 6")
    # Nothing staged for Person 6: Person 5's form stays open with its error
    assert crew.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 5",
        "Person 3 · Editor · Editorial · credited: 1",
    ]
    assert crew.locator(".m2m-chip-form-heading").all_inner_texts() == [
        "New link to Person 5"
    ]
    assert crew.locator(".m2m-editor-message").inner_text() == (
        "Person 5: job is required. Finish or cancel Person 5 before adding "
        "Person 6."
    )
    assert page.evaluate("document.activeElement.name") == "job"
    # The text is kept, to pick it again
    assert search.input_value() == "Person 6"
    page.keyboard.type("Grip")
    page.keyboard.press("Enter")
    assert crew.locator(".m2m-chip-form").count() == 0
    assert crew.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 5 · Grip",
        "Person 3 · Editor · Editorial · credited: 1",
    ]
    # Now Person 6 can be added, with its own form
    pick("Person 6")
    assert crew.locator(".m2m-chip-form-heading").all_inner_texts() == [
        "New link to Person 6"
    ]
    page.keyboard.type("Gaffer")
    page.keyboard.press("Enter")
    assert crew.locator(".m2m-chip-label").all_inner_texts() == [
        "Person 5 · Grip",
        "Person 6 · Gaffer",
        "Person 3 · Editor · Editorial · credited: 1",
    ]

    # Every staged link is checked at save, not just an open form: a link
    # whose form was never confirmed stops the save and gets its form
    page.evaluate("""async () => {
        const { rowEditDialogState } = await import("datasette/edit-tools-rows.js");
        const { m2mStageAdd } = await import("datasette/edit-tools-links.js");
        const item = rowEditDialogState.m2mEditors.find(
            (item) => item.relation.junction === "movie_crew"
        );
        m2mStageAdd(item.editor, {
            value: 7, label: "Person 7", url: null, throughRows: [],
            junctionRows: 1,
        }, true);
    }""")
    dialog.locator(".row-edit-save").click()
    crew.locator(".m2m-chip-form").wait_for()
    assert crew.locator(".m2m-chip-form-heading").all_inner_texts() == [
        "New link to Person 7"
    ]
    assert "Fill in the missing values for Person 7" in (
        dialog.locator(".row-edit-error").inner_text()
    )
    assert posts == []
    crew.locator(".m2m-chip-form").get_by_role("button", name="Cancel").click()
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    assert len(posts) == 1
    assert json.loads(posts[0].post_data)["m2m"] == {
        "movie_crew": {
            "add": [
                {"value": 5, "through": {"job": "Grip"}},
                {"value": 6, "through": {"job": "Gaffer"}},
            ]
        }
    }


def m2m_dialog(page, url):
    page.goto(url)
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator(".m2m-chip").first.wait_for()
    return dialog


def m2m_through(m2m_server, movie, name):
    data = httpx2.get(
        f"{m2m_server}m2m/movies/{movie}.json?_extra=m2m&_m2m_size=100"
    ).json()["m2m"][name]["rows"][str(movie)]
    return {i["value"]: i["links"][0]["through"] for i in data["items"]}


@pytest.mark.playwright
def test_m2m_edit_dialog_sets_extra_columns(page, m2m_server):
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/1")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    lead = actors.locator(".m2m-chip[data-key='1']")
    # Edit a role: the form opens under the chip with the current value
    edit = lead.locator(".m2m-chip-edit")
    assert edit.get_attribute("aria-label") == "Edit role for Person 1"
    edit.click()
    form = actors.locator(".m2m-chip-form")
    assert form.locator("input[name=role]").input_value() == "Lead"
    assert page.evaluate("document.activeElement.name") == "role"
    form.locator("input[name=role]").fill("Narrator")
    form.locator(".m2m-chip-form-done").click()
    assert form.count() == 0
    assert lead.locator(".m2m-chip-label").inner_text() == "Person 1 · Narrator"
    assert "edited" in lead.locator(".m2m-chip-badge").inner_text().lower()
    assert "1 to change" in actors.locator(".m2m-editor-summary").inner_text()
    # Removing an edited link describes what is in the database, and wins
    lead.locator(".m2m-chip-remove").click()
    assert actors.locator(".m2m-editor-message").inner_text() == (
        "Person 1 will be removed when you save, deleting role: Lead."
    )
    assert "1 to remove" in actors.locator(".m2m-editor-summary").inner_text()
    assert "to change" not in actors.locator(".m2m-editor-summary").inner_text()
    # Undoing the removal brings the edit back
    lead.locator(".m2m-chip-undo").click()
    assert lead.locator(".m2m-chip-label").inner_text() == "Person 1 · Narrator"
    # Undo the edit, then edit again
    lead.locator(".m2m-chip-unedit").click()
    assert lead.locator(".m2m-chip-label").inner_text() == "Person 1 · Lead"
    lead.locator(".m2m-chip-edit").click()
    form.locator("input[name=role]").fill("Narrator")
    page.keyboard.press("Enter")

    # Add an actor with a role
    actors.locator(".m2m-editor-input").click()
    page.keyboard.type("Person 9")
    actors.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    new_form = actors.locator(".m2m-chip-form")
    new_form.wait_for()
    new_key = actors.locator(".m2m-chip-new").get_attribute("data-key")
    page.keyboard.type("Cameo")
    page.keyboard.press("Enter")
    assert (
        actors.locator(".m2m-chip-new .m2m-chip-label")
        .inner_text()
        .endswith(" · Cameo")
    )

    # Add crew: job is required, credited has a default
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    crew.locator(".m2m-editor-input").click()
    page.keyboard.type("Person 4")
    crew.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    crew_form = crew.locator(".m2m-chip-form")
    crew_form.wait_for()
    crew_key = crew.locator(".m2m-chip-new").get_attribute("data-key")
    assert page.evaluate("document.activeElement.name") == "job"
    crew_form.locator(".m2m-chip-form-done").click()
    # Not confirmed: the error is shown on the field
    assert crew_form.count() == 1
    assert crew_form.locator(
        ".row-edit-field-validation-error:not([hidden])"
    ).inner_text() == ("job is required")
    assert "job is required" in crew.locator(".m2m-editor-message").inner_text()
    # Saving is not possible either
    posted = []
    page.on("request", lambda r: r.method == "POST" and posted.append(r.url))
    dialog.locator(".row-edit-save").click()
    page.wait_for_timeout(300)
    assert posted == []
    assert crew_form.count() == 1
    crew_form.locator("input[name=job]").fill("Gaffer")
    crew_form.locator(".m2m-chip-form-done").click()
    assert crew_form.count() == 0
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    actors_through = m2m_through(m2m_server, 1, "movie_actors")
    assert actors_through[1] == {"role": "Narrator"}
    assert actors_through[int(new_key)] == {"role": "Cameo"}
    crew_through = m2m_through(m2m_server, 1, "movie_crew")
    # The default applied to credited
    assert crew_through[int(crew_key)] == {
        "job": "Gaffer",
        "department": None,
        "credited": 1,
    }


@pytest.mark.playwright
def test_m2m_edit_dialog_edits_paged_in_link(page, m2m_server):
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/2")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-editor-more").click()
    page.wait_for_function(
        "document.querySelectorAll('[data-m2m=movie_actors] .m2m-chip').length == 70"
    )
    # Person 231 was loaded by "Show 50 more"
    chip = actors.locator(".m2m-chip[data-key='231']")
    chip.locator(".m2m-chip-edit").click()
    actors.locator(".m2m-chip-form input[name=role]").fill("Extra")
    page.keyboard.press("Enter")
    assert chip.locator(".m2m-chip-label").inner_text() == "Person 231 · Extra"
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    # The 100 highest keys include 231
    assert m2m_through(m2m_server, 2, "movie_actors")[231] == {"role": "Extra"}


@pytest.mark.playwright
def test_m2m_editor_paged_in_links_show_extra_columns(page, m2m_server, tmp_path):
    # Links loaded by "Show 50 more" and "Filter linked" come from the
    # m2m_through extra, with the same chips as the links shown at first
    conn = sqlite3.connect(tmp_path / "m2m.db")
    with conn:
        conn.executescript("""
            update movie_actors set role = 'Stunt double'
                where movie_id = 2 and person_id = 240;
            with recursive n(i) as (select 3 union all select i + 1 from n where i < 62)
            insert into users select i, 'user ' || i from n;
            insert into reviews (movie_id, user_id, stars, body)
                select 2, id, 3, 'Fine' from users where id >= 3;
            -- More junction rows than are read for one pair, and two
            with recursive n(i) as (select 1 union all select i + 1 from n where i < 11)
            insert into reviews (movie_id, user_id, stars, body)
                select 2, 40, i, 'Again' from n;
            insert into reviews (movie_id, user_id, stars, body)
                values (2, 41, 1, 'Twice');
        """)
    conn.close()
    requested = []
    page.on(
        "request",
        lambda request: "_extra=m2m_through" in request.url
        and requested.append(request.url),
    )
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/2")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    actors.locator(".m2m-editor-more").click()
    chip = actors.locator(".m2m-chip[data-key='240'] .m2m-chip-label")
    chip.wait_for()
    assert chip.inner_text() == "Person 240 · Stunt double"
    assert chip.get_attribute("title") == "Person 240\nrole: Stunt double"
    assert (
        actors.locator(".m2m-chip[data-key='239'] .m2m-chip-label").inner_text()
        == "Person 239"
    )
    reviews = dialog.locator('.row-edit-m2m-field[data-m2m="reviews"]')
    reviews.locator(".m2m-editor-more").click()
    many = reviews.locator(".m2m-chip[data-key='40'] .m2m-chip-label")
    many.wait_for()
    assert many.inner_text() == "user 40 · 10+ rows"
    title = many.get_attribute("title").split("\n")
    assert title[:3] == [
        "user 40",
        "10+ reviews rows:",
        "1. stars: 3, body: Fine",
    ]
    assert title[-1] == "and more"
    two = reviews.locator(".m2m-chip[data-key='41'] .m2m-chip-label")
    assert two.inner_text() == "user 41 · 2 rows"
    assert (
        reviews.locator(".m2m-chip[data-key='42'] .m2m-chip-label").inner_text()
        == "user 42 · stars: 3 · Fine"
    )
    # Filtering asks the server, as not every actor is loaded
    filter_input = actors.locator(".m2m-editor-filter-input")
    filter_input.fill("Person 24")
    filter_input.press("Enter")
    actors.locator(".m2m-chip[data-key='24']").wait_for()
    expect(actors.locator(".m2m-chip[data-key='300']")).to_have_count(0)
    assert actors.locator(".m2m-chip-label").all_inner_texts()[:3] == [
        "Person 249",
        "Person 248",
        "Person 247",
    ]
    assert chip.inner_text() == "Person 240 · Stunt double"
    assert len(requested) == 3


@pytest.mark.playwright
def test_m2m_insert_dialog_sets_extra_columns(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('input[name="title"]').fill("Cube")
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    crew.locator(".m2m-editor-input").click()
    page.keyboard.type("Person 7")
    crew.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    crew.locator(".m2m-chip-form").wait_for()
    key = crew.locator(".m2m-chip-new").get_attribute("data-key")
    page.keyboard.type("Grip")
    page.keyboard.press("Enter")
    posted = m2m_posts(page)
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    # The row and its links are inserted by one request
    assert posted == ["/m2m/movies/-/insert"]
    assert m2m_through(m2m_server, 3, "movie_crew") == {
        int(key): {"job": "Grip", "department": None, "credited": 1}
    }


@pytest.mark.playwright
def test_m2m_edit_dialog_extra_columns_permissions(page, m2m_server):
    # Without can_update there is no way to edit values, and without
    # can_add no way to add links (and so no form for new ones)
    def without_permissions(route):
        response = route.fetch()
        data = response.json()
        for name in ("movie_actors", "movie_crew"):
            data["m2m"][name]["can_update"] = False
        data["m2m"]["movie_crew"]["can_add"] = False
        route.fulfill(response=response, json=data)

    page.route("**/m2m/movies/1.json*", without_permissions)
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/1")
    actors = dialog.locator('.row-edit-m2m-field[data-m2m="movie_actors"]')
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    assert actors.locator(".m2m-chip-edit").count() == 0
    assert actors.locator(".m2m-chip-extra-editable").count() == 0
    assert crew.locator(".m2m-chip-edit").count() == 0
    assert crew.locator(".m2m-editor-input").count() == 0
    # Adding still works where can_add is true, with the form
    assert actors.locator(".m2m-editor-input").count() == 1


@pytest.fixture
def m2m_create_server(tmp_path):
    # Relationships whose other table rows can, and cannot, be created from
    # the row edit and insert dialogs
    db_path = tmp_path / "m2m.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table movies (id integer primary key, title text);
        create table tags (id integer primary key, name text);
        -- weight is required, so a topics row cannot be created from a name
        create table topics (
            id integer primary key, name text, weight integer not null
        );
        create table genres (slug text primary key);
        create table people (id integer primary key, name text);
        create table movie_tags (
            movie_id integer not null references movies(id),
            tag_id integer not null references tags(id),
            primary key (movie_id, tag_id)
        );
        create table movie_topics (
            movie_id integer not null references movies(id),
            topic_id integer not null references topics(id),
            primary key (movie_id, topic_id)
        );
        create table movie_genres (
            movie_id integer not null references movies(id),
            genre_slug text not null references genres(slug),
            primary key (movie_id, genre_slug)
        );
        create table movie_crew (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            job text not null,
            primary key (movie_id, person_id)
        );
        insert into movies values (1, 'Alien');
        insert into tags values (1, 'python'), (2, 'sqlite');
        insert into topics values (1, 'Space', 1);
        insert into genres values ('horror');
        insert into people values (1, 'Ripley');
        insert into movie_tags values (1, 1);
        """)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "m2m": {
                        "permissions": {
                            "insert-row": True,
                            "update-row": True,
                            "delete-row": True,
                        },
                        "tables": {
                            "movies": {
                                "m2m": [
                                    "movie_tags",
                                    "movie_topics",
                                    "movie_genres",
                                    "movie_crew",
                                ]
                            }
                        },
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def m2m_sql(server, sql):
    return httpx2.get(
        f"{server}m2m/-/query.json",
        params={"sql": sql, "_shape": "arrays"},
    ).json()["rows"]


def m2m_field(dialog, name):
    return dialog.locator(f'.row-edit-m2m-field[data-m2m="{name}"]')


def m2m_type(page, field, text):
    field.locator(".m2m-editor-input").click()
    page.keyboard.type(text)
    # The suggestion list opens, whether or not anything matches
    field.locator(".datasette-autocomplete-list:not([hidden])").wait_for()


def m2m_posts(page):
    posted = []
    page.on(
        "request",
        lambda request: request.method == "POST"
        and posted.append(urllib.parse.urlparse(request.url).path),
    )
    return posted


@pytest.mark.playwright
def test_m2m_leftover_search_text_blocks_edit_dialog_save(page, m2m_create_server):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    tags = m2m_field(dialog, "movie_tags")
    topics = m2m_field(dialog, "movie_topics")
    tags.locator(".m2m-chip").first.wait_for()
    posted = m2m_posts(page)
    m2m_type(page, tags, "No-match")
    page.keyboard.press("Escape")
    m2m_type(page, topics, "zzz")
    page.keyboard.press("Escape")
    dialog.locator(".row-edit-save").click()
    error = tags.locator(".m2m-editor-input-error")
    error.wait_for()
    assert error.inner_text() == (
        'No tags row matches "No-match". Pick a suggestion, create it, or '
        "clear this box."
    )
    # topics rows cannot be created from a name
    assert topics.locator(".m2m-editor-input-error").inner_text() == (
        'No topics row matches "zzz". Pick a suggestion or clear this box.'
    )
    # The first box has focus, and says it is invalid
    tags_input = tags.locator(".m2m-editor-input")
    assert tags_input.evaluate("el => el === document.activeElement")
    assert tags_input.get_attribute("aria-invalid") == "true"
    assert error.get_attribute("id") in tags_input.get_attribute("aria-describedby")
    assert dialog.is_visible()
    assert posted == []
    # Text that matches something does not claim that nothing matches
    tags_input.fill("pyth")
    dialog.locator(".row-edit-save").click()
    page.wait_for_function(
        "document.querySelector('[data-m2m=movie_tags] .m2m-editor-input-error')"
        ".textContent === 'Pick a suggestion or clear this box.'"
    )
    # Emptying a box clears its error
    tags_input.fill("")
    assert error.is_hidden()
    assert tags_input.get_attribute("aria-invalid") is None
    # Picking a suggestion clears it too
    topics.locator(".m2m-editor-input").fill("")
    m2m_type(page, topics, "Spa")
    topics.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    topics.locator(".m2m-chip-new").wait_for()
    assert topics.locator(".m2m-editor-input-error").is_hidden()
    assert posted == []
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert posted == ["/m2m/movies/1/-/update"]
    assert m2m_sql(m2m_create_server, "select * from movie_topics") == [[1, 1]]
    assert m2m_sql(m2m_create_server, "select count(*) from tags") == [[2]]


@pytest.mark.playwright
def test_m2m_leftover_search_text_blocks_insert_dialog_save(page, m2m_create_server):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('input[name="title"]').fill("Cube")
    tags = m2m_field(dialog, "movie_tags")
    posted = m2m_posts(page)
    m2m_type(page, tags, "No-match")
    page.keyboard.press("Escape")
    dialog.locator(".row-edit-save").click()
    error = tags.locator(".m2m-editor-input-error")
    error.wait_for()
    assert error.inner_text() == (
        'No tags row matches "No-match". Pick a suggestion, create it, or '
        "clear this box."
    )
    assert posted == []
    assert m2m_sql(m2m_create_server, "select count(*) from movies") == [[1]]
    # Clearing the box lets the row be saved
    tags.locator(".m2m-editor-input").fill("")
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert m2m_sql(m2m_create_server, "select title from movies order by id") == [
        ["Alien"],
        ["Cube"],
    ]
    assert m2m_sql(m2m_create_server, "select count(*) from tags") == [[2]]


@pytest.mark.playwright
def test_m2m_no_matching_rows_and_create_item(page, m2m_create_server):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    tags = m2m_field(dialog, "movie_tags")
    topics = m2m_field(dialog, "movie_topics")
    tags.locator(".m2m-chip").first.wait_for()
    # No create item for topics, which needs a weight
    m2m_type(page, topics, "zzz")
    topics_list = topics.locator(".datasette-autocomplete-list")
    assert topics_list.locator(".datasette-autocomplete-empty").inner_text() == (
        "No matching topics rows"
    )
    assert topics_list.locator(".datasette-autocomplete-action").count() == 0
    page.keyboard.press("Escape")
    topics.locator(".m2m-editor-input").fill("")
    # tags rows can be created
    m2m_type(page, tags, "No-match")
    tags_list = tags.locator(".datasette-autocomplete-list")
    tags_list.locator(".datasette-autocomplete-action").wait_for()
    assert tags_list.inner_text().split("\n") == [
        "No matching tags rows",
        '+ Create tags row "No-match"',
    ]
    # Enter alone does not create it: nothing is highlighted
    assert (
        tags.locator(".m2m-editor-input").get_attribute("aria-activedescendant") is None
    )
    # Not offered when a suggestion has exactly that label, ignoring case
    tags.locator(".m2m-editor-input").fill("")
    m2m_type(page, tags, "PYTHON")
    tags_list.locator(".datasette-autocomplete-option").first.wait_for()
    page.wait_for_timeout(300)
    assert tags_list.locator(".datasette-autocomplete-action").count() == 0
    # Offered after the matches when only some of the label matches
    tags.locator(".m2m-editor-input").fill("")
    m2m_type(page, tags, "pyt")
    tags_list.locator(".datasette-autocomplete-action").wait_for()
    assert tags_list.inner_text().split("\n") == [
        "python (1) linked",
        '+ Create tags row "pyt"',
    ]


@pytest.mark.playwright
def test_m2m_create_row_from_edit_dialog(page, m2m_create_server):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    tags = m2m_field(dialog, "movie_tags")
    tags.locator(".m2m-chip").first.wait_for()
    # With the keyboard
    m2m_type(page, tags, "No-match")
    tags.locator(".datasette-autocomplete-action").wait_for()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    new_chip = tags.locator(".m2m-chip-new")
    new_chip.wait_for()
    assert new_chip.locator(".m2m-chip-name").inner_text() == "No-match"
    assert new_chip.locator(".m2m-chip-badge").inner_text().lower() == "new"
    assert tags.locator(".m2m-editor-input").input_value() == ""
    assert tags.locator(".m2m-editor-message").inner_text() == (
        'A new tags row "No-match" will be created and linked when you save.'
    )
    # The same text again, with the mouse: still one chip
    m2m_type(page, tags, "No-match")
    tags.locator(".datasette-autocomplete-action").click()
    assert tags.locator(".m2m-chip-new").count() == 1
    assert "already going to be created" in (
        tags.locator(".m2m-editor-message").inner_text()
    )
    # Undo, and stage it again
    new_chip.locator(".m2m-chip-unadd").click()
    assert tags.locator(".m2m-chip-new").count() == 0
    m2m_type(page, tags, "No-match")
    tags.locator(".datasette-autocomplete-action").click()
    new_chip.wait_for()
    # A text primary key: the label is the key
    genres = m2m_field(dialog, "movie_genres")
    m2m_type(page, genres, "noir")
    genres.locator(".datasette-autocomplete-action").click()
    genres.locator(".m2m-chip-new").wait_for()
    # Nothing is written until the dialog is saved
    assert m2m_sql(m2m_create_server, "select count(*) from tags") == [[2]]
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert m2m_sql(m2m_create_server, "select * from tags order by id") == [
        [1, "python"],
        [2, "sqlite"],
        [3, "No-match"],
    ]
    assert m2m_sql(m2m_create_server, "select * from movie_tags order by 2") == [
        [1, 1],
        [1, 3],
    ]
    assert m2m_sql(m2m_create_server, "select * from movie_genres") == [[1, "noir"]]
    status = page.locator(".row-mutation-status").inner_text()
    assert "tags: created 1, added 1" in status


@pytest.mark.playwright
def test_m2m_create_row_from_insert_dialog_with_required_extra_column(
    page, m2m_create_server
):
    page.goto(f"{m2m_create_server}m2m/movies")
    page.locator('button[data-table-action="insert-row"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('input[name="title"]').fill("Cube")
    tags = m2m_field(dialog, "movie_tags")
    m2m_type(page, tags, "cult")
    tags.locator(".datasette-autocomplete-action").click()
    tags.locator(".m2m-chip-new").wait_for()
    # movie_crew.job is required: the form for it opens first
    crew = m2m_field(dialog, "movie_crew")
    m2m_type(page, crew, "Kazan")
    crew.locator(".datasette-autocomplete-action").click()
    crew.locator(".m2m-chip-form").wait_for()
    assert crew.locator(".m2m-chip-form-heading").inner_text() == (
        "New people row Kazan"
    )
    page.keyboard.type("Director")
    page.keyboard.press("Enter")
    assert crew.locator(".m2m-chip-new .m2m-chip-name").inner_text() == "Kazan"
    dialog.locator(".row-edit-save").click()
    dialog.wait_for(state="hidden")
    assert m2m_sql(
        m2m_create_server, "select * from movie_tags where movie_id = 2"
    ) == [[2, 3]]
    assert m2m_sql(m2m_create_server, "select name from tags where id = 3") == [
        ["cult"]
    ]
    assert m2m_sql(
        m2m_create_server,
        "select people.name, job from movie_crew join people on people.id = person_id",
    ) == [["Kazan", "Director"]]


@pytest.mark.playwright
def test_m2m_create_item_at_phone_width(browser, m2m_create_server):
    context = browser.new_context(
        viewport={"width": 390, "height": 664}, has_touch=True
    )
    page = context.new_page()
    try:
        page.goto(f"{m2m_create_server}m2m/movies")
        page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
        dialog = page.locator("#row-edit-dialog")
        # The last field, nearest the bottom of the dialog
        crew = m2m_field(dialog, "movie_crew")
        m2m_type(page, crew, "Somebody")
        action = crew.locator(".datasette-autocomplete-action")
        action.wait_for()
        # Inside the dialog's scrolling body, and inside the viewport
        box = action.bounding_box()
        body = dialog.locator(".row-edit-fields").first.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
        assert box["y"] >= body["y"] - 1
        assert box["y"] + box["height"] <= min(body["y"] + body["height"], 664) + 1
        action.tap()
        crew.locator(".m2m-chip-form").wait_for()
    finally:
        context.close()


def filter_pill_labels(row):
    "The pills in a filter row's value box"
    return row.locator(".filter-value-pill-label").all_inner_texts()


def m2m_filter_query(page):
    # The filter form also submits the sort order, ?_sort=id
    parsed = urllib.parse.urlparse(page.url)
    assert parsed.path == "/m2m/movies"
    return [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parsed.query)
        if key != "_sort"
    ]


@pytest.mark.playwright
def test_m2m_filter_form_label_follows_key(page, m2m_server):
    from playwright.sync_api import expect

    # The related rows of a filter are pills, labelled by the server for
    # the keys in the URL
    page.goto(f"{m2m_server}m2m/movies?_m2m.movie_actors=7")
    row = page.locator(".filter-row-m2m")
    search = row.locator("input.filter-value")
    key = row.locator("input.filter-value-key")
    op = row.locator(".filter-op select")
    options = row.locator(".datasette-autocomplete-option")
    assert filter_pill_labels(row) == ["Person 7"]
    assert (search.input_value(), key.input_value()) == ("", "7")
    assert search.get_attribute("name") is None
    # The pill is split into the key and the label
    assert row.locator(".filter-value-pill-key").inner_text() == "7"

    # "has" takes one row: choosing another replaces it
    search.click()
    page.keyboard.type("Person 12")
    options.filter(has_text="Person 12 (12)").click()
    assert filter_pill_labels(row) == ["Person 12"]
    assert (search.input_value(), key.input_value()) == ("", "12")

    # "has any of" takes several
    op.select_option("in")
    assert filter_pill_labels(row) == ["Person 12"]
    search.click()
    page.keyboard.type("Person 7")
    options.filter(has_text="Person 7 (7)").click()
    assert filter_pill_labels(row) == ["Person 12", "Person 7"]
    assert key.input_value() == "12,7"
    # Backspace in the empty box removes the last pill
    search.press("Backspace")
    assert filter_pill_labels(row) == ["Person 12"]
    assert key.input_value() == "12"
    page.keyboard.type("Person 7")
    options.filter(has_text="Person 7 (7)").click()
    # ...and each pill has a button that removes it
    row.get_by_role("button", name="Remove Person 12").click()
    assert filter_pill_labels(row) == ["Person 7"]
    assert key.input_value() == "7"

    # Text typed for a pill stays when the operator changes, and is looked
    # up when the form is submitted
    search.fill("person 13")
    expect(options.first).to_be_visible()
    page.keyboard.press("Escape")
    op.select_option("not")
    assert search.input_value() == "person 13"
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_actors__not", "13")]
    assert filter_pill_labels(page.locator(".filter-row-m2m")) == ["Person 13"]


@pytest.mark.playwright
def test_m2m_filter_form_has_any_of_completes_a_list(page, m2m_server):
    from playwright.sync_api import expect

    page.goto(f"{m2m_server}m2m/movies?_m2m.movie_actors=7")
    row = page.locator(".filter-row-m2m")
    search = row.locator("input.filter-value")
    op = row.locator(".filter-op select")
    options = row.locator(".datasette-autocomplete-option")
    multiple = row.locator("datasette-autocomplete.filter-value-relation-multiple")

    op.select_option("in")
    expect(multiple).to_have_count(1)
    assert filter_pill_labels(row) == ["Person 7"]
    search.click()
    page.keyboard.type("Person 12")
    options.filter(has_text="Person 12 (12)").click()
    assert filter_pill_labels(row) == ["Person 7", "Person 12"]
    # Rows that already have a pill are not suggested again
    page.keyboard.type("Person 1")
    expect(options.first).to_be_visible()
    expect(options.filter(has_text="Person 12 (12)")).to_have_count(0)
    search.fill("")
    page.keyboard.press("Escape")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_actors__in", "7,12")]
    # The page describes the filter with the same rows, as pills
    assert filter_pill_labels(page.locator(".filter-row-m2m")) == [
        "Person 7",
        "Person 12",
    ]
    assert page.locator(".table-summary .filter-pill").all_inner_texts() == [
        "7 Person 7",
        "12 Person 12",
    ]

    # Back to "has", which takes one row: the first of them
    page.locator(".filter-row-m2m .filter-op select").select_option("exact")
    expect(multiple).to_have_count(0)
    assert filter_pill_labels(row) == ["Person 7"]
    assert row.locator("input.filter-value-key").input_value() == "7"


@pytest.mark.playwright
def test_m2m_filter_form_add_change_remove(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies")
    blank = page.locator(".filter-row").filter(
        has=page.locator("select[name=_filter_column]")
    )
    column = blank.locator("select[name=_filter_column]")
    column.focus()
    column.select_option("_m2m.movie_genres")
    # The row switched to the many-to-many operators and a search of genres,
    # leaving focus on the column select
    assert blank.locator(".filter-op option").all_inner_texts() == [
        "has",
        "does not have",
        "has any of",
        "has none of",
    ]
    assert page.evaluate("document.activeElement.name") == "_filter_column"
    search = blank.locator("datasette-autocomplete input.filter-value")
    assert search.get_attribute("aria-label") == "Filter value: search genres"
    search.click()
    page.keyboard.type("dram")
    blank.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    # The value shows genres' label, its name column, and submits the key
    assert filter_pill_labels(blank) == ["Drama"]
    assert blank.locator("input.filter-value-key").input_value() == "drama"
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_genres", "drama")]
    assert "where genres has" in page.locator("h3.table-summary").inner_text()

    # The filter is now a row showing the label, submitting the key
    row = page.locator(".filter-row-m2m")
    assert row.count() == 1
    assert row.locator("select").first.input_value() == "_m2m.movie_genres"
    assert row.locator(".filter-op select").input_value() == "exact"
    assert filter_pill_labels(row) == ["Drama"]
    assert row.locator("input.filter-value-key").get_attribute("name") == (
        "_filter_value_1"
    )

    # Change it to "does not have" horror, typed without choosing a
    # suggestion: an exact label or key match is looked up on submit
    row.locator(".filter-op select").select_option("not")
    row.locator("input.filter-value").fill("horror")
    row.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Escape")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_genres__not", "horror")]

    # Text that matches nothing is not submitted
    row = page.locator(".filter-row-m2m")
    row.locator("input.filter-value").fill("nothing like this")
    page.locator(".filters input[type=submit]").click()
    error = row.locator(".filter-value-error")
    error.wait_for()
    assert "No genres matches" in error.inner_text()
    assert m2m_filter_query(page) == [("_m2m.movie_genres__not", "horror")]

    # Add a second relationship from the blank row, then remove it again
    page.goto(f"{m2m_server}m2m/movies?_m2m.movie_genres=drama&_m2m.movie_actors=7")
    rows = page.locator(".filter-row-m2m")
    assert rows.count() == 2
    assert filter_pill_labels(rows.nth(1)) == ["Person 7"]
    # A typed label, ignoring case
    rows.nth(1).locator("input.filter-value").fill("person 12")
    rows.nth(1).locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Escape")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [
        ("_m2m.movie_genres", "drama"),
        ("_m2m.movie_actors", "12"),
    ]
    rows = page.locator(".filter-row-m2m")
    assert filter_pill_labels(rows.nth(1)) == ["Person 12"]
    rows.nth(1).locator(".filter-row-remove").click()
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert m2m_filter_query(page) == [("_m2m.movie_genres", "drama")]

    # Switching the row back to a column restores the column operators
    row = page.locator(".filters .filter-controls-row").first
    row.locator("select").first.select_option("title")
    assert "contains" in row.locator(".filter-op option").all_inner_texts()
    # It no longer searches the related table: it suggests the column's
    # values instead, with no hidden input for a key
    assert row.locator("datasette-autocomplete.filter-value-relation").count() == 0
    assert row.locator("input.filter-value-key").count() == 0
    assert row.locator("datasette-autocomplete.filter-value-column-values").count() == 1
    assert row.locator("input.filter-value").get_attribute("name") == (
        "_filter_value_1"
    )


def m2m_movie_references(m2m_server, movie_id):
    "Junction and other rows that point at a movie, by table"
    sql = (
        "select (select count(*) from movies where id = :id) as movies, "
        "(select count(*) from movie_genres where movie_id = :id) as movie_genres, "
        "(select count(*) from movie_actors where movie_id = :id) as movie_actors, "
        "(select count(*) from movie_crew where movie_id = :id) as movie_crew, "
        "(select count(*) from reviews where movie_id = :id) as reviews, "
        "(select count(*) from trailers where movie_id = :id) as trailers, "
        "(select count(*) from screenings where movie_id = :id) as screenings, "
        "(select count(*) from posters where movie_id = :id) as posters, "
        "(select count(*) from reviews) as all_reviews, "
        "(select count(*) from trailers) as all_trailers"
    )
    return httpx2.get(
        f"{m2m_server}m2m/-/query.json",
        params={"sql": sql, "id": movie_id, "_shape": "array"},
    ).json()[0]


MOVIE_1_REFERENCES = {
    "movies": 1,
    "movie_genres": 1,
    "movie_actors": 2,
    "movie_crew": 1,
    "reviews": 3,
    "trailers": 2,
    "screenings": 1,
    "posters": 1,
    "all_reviews": 3,
    "all_trailers": 2,
}


def open_m2m_delete_dialog(page, m2m_server, movie_id):
    page.goto(f"{m2m_server}m2m/movies?id={movie_id}")
    page.locator(f'tr[data-row="{movie_id}"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    dialog.wait_for()
    return dialog


def wait_for_delete_references(page):
    page.wait_for_function(
        "document.querySelector('#row-delete-dialog .row-delete-references')"
        " && !document.querySelector("
        "'#row-delete-dialog .row-delete-references-loading')"
    )


def visible_delete_options(dialog):
    return dialog.locator(
        ".row-delete-links-option:visible, .row-delete-data-option:visible"
    ).count()


MOVIE_1_DEFAULT_LABEL = "Delete row and 4 linked rows, clear 5 references"


@pytest.mark.playwright
def test_row_delete_dialog_lists_links_and_deletes_them(page, m2m_server):
    assert m2m_movie_references(m2m_server, 1) == MOVIE_1_REFERENCES
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    # One line, collapsed, that opens to a line per relationship
    linked = dialog.locator("details.row-delete-linked")
    assert linked.locator("summary").inner_text() == "Linked to 6 rows via 4 tables"
    assert linked.get_attribute("open") is None
    # Focus stays on the Delete button while it loads, which says what it
    # will do
    assert page.evaluate("document.activeElement.textContent") == (
        MOVIE_1_DEFAULT_LABEL
    )
    linked.locator("summary").click()
    assert dialog.locator(".row-delete-links li").all_inner_texts() == [
        "1 genres row via movie_genres",
        "2 people rows via movie_actors, including role",
        "1 people row via movie_crew, including job, department and credited",
        "2 users rows via reviews (3 reviews rows), including stars and body",
    ]
    # References that can't be cleared: a warning each, with a link and the
    # reason
    warnings = dialog.locator(".row-delete-warnings li")
    assert warnings.all_inner_texts() == [
        (
            "1 posters row references this row through movie_id, which you "
            "don't have permission to change, and will be left pointing at "
            "this deleted row's old ID."
        ),
        (
            "1 screenings row references this row through movie_id, which "
            "can't be blank, and will be left pointing at this deleted row's "
            "old ID."
        ),
    ]
    assert (
        warnings.nth(1).locator("a").get_attribute("href")
        == "/m2m/screenings?movie_id=1"
    )
    assert warnings.nth(1).locator("code").inner_text() == "movie_id"
    # What leaving a checkbox unticked does is said once, above them all
    assert dialog.locator("#row-delete-options-intro").inner_text() == (
        "Anything left unticked stays behind, pointing at this deleted row's " "old ID."
    )
    checkbox = dialog.get_by_role("checkbox", name="Also delete 4 linked rows")
    assert checkbox.is_checked()
    assert checkbox.get_attribute("aria-describedby") == (
        "row-delete-options-intro row-delete-links-note"
    )
    assert dialog.locator("#row-delete-links-note").inner_text() == (
        "1 movie_genres row, 2 movie_actors rows and 1 movie_crew row."
    )
    # reviews is configured, but its rows hold data of their own: a choice,
    # keeping them and clearing their movie_id by default
    group = dialog.get_by_role("group", name="3 reviews rows")
    assert group.locator("legend").inner_text() == (
        "3 reviews rows (each has its own stars and body)"
    )
    assert group.locator("label").all_inner_texts() == [
        "Keep them, and clear their movie_id",
        "Delete them",
        "Leave them pointing at this deleted row's old ID",
    ]
    assert group.get_by_role(
        "radio", name="Keep them, and clear their movie_id"
    ).is_checked()
    # trailers is an ordinary reference that can be cleared: ticked
    clear = dialog.get_by_role("checkbox", name="Clear movie_id in 2 trailers rows")
    assert clear.is_checked()
    assert dialog.locator("#row-delete-clear-note-0").inner_text() == (
        "The rows are kept, but will no longer say which movies row they "
        "belonged to."
    )
    # The notes are not live regions: they never change
    assert dialog.locator(".row-delete-links-note[aria-live]").count() == 0
    # The warning is part of the dialog's description
    assert dialog.get_attribute("aria-describedby") == "row-delete-message"
    assert dialog.locator("#row-delete-message .row-delete-links").count() == 1

    with page.expect_request("**/1/-/delete") as request:
        dialog.locator(".row-delete-confirm").click()
    assert json.loads(request.value.post_data) == {
        "delete_m2m": ["movie_genres", "movie_actors", "movie_crew"],
        "clear_references": ["reviews.movie_id", "trailers.movie_id"],
    }
    page.locator(
        ".row-mutation-status",
        has_text="Deleted row 1 and 4 links, cleared 5 references.",
    ).wait_for()
    page.locator('tr[data-row="1"]').wait_for(state="detached")
    assert m2m_movie_references(m2m_server, 1) == {
        **MOVIE_1_REFERENCES,
        "movies": 0,
        "movie_genres": 0,
        "movie_actors": 0,
        "movie_crew": 0,
        # Kept, no longer pointing at the movie
        "reviews": 0,
        "trailers": 0,
    }


@pytest.mark.playwright
def test_row_delete_dialog_rows_with_their_own_data(page, m2m_server):
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    confirm = dialog.locator(".row-delete-confirm")
    outcome = dialog.locator(".row-delete-outcome")
    notes = dialog.locator(".row-delete-options")
    notes_before = notes.inner_text()
    group = dialog.get_by_role("group", name="3 reviews rows")
    assert confirm.inner_text() == MOVIE_1_DEFAULT_LABEL
    # Delete them: they count as linked rows, and are not cleared
    group.get_by_role("radio", name="Delete them").check()
    assert confirm.inner_text() == "Delete row and 7 linked rows, clear 2 references"
    assert outcome.inner_text() == ("Delete row and 7 linked rows, clear 2 references.")
    # Leave them
    group.get_by_role("radio", name="Leave them pointing").check()
    assert confirm.inner_text() == "Delete row and 4 linked rows, clear 2 references"
    dialog.get_by_role("checkbox", name="Also delete 4 linked rows").uncheck()
    assert confirm.inner_text() == "Delete row, clear 2 references"
    dialog.get_by_role("checkbox", name="Clear movie_id in 2 trailers rows").uncheck()
    assert confirm.inner_text() == "Delete row"
    group.get_by_role("radio", name="Keep them, and clear their movie_id").check()
    assert confirm.inner_text() == "Delete row, clear 3 references"
    # The notes and labels say the same whatever is chosen
    assert notes.inner_text() == notes_before
    group.get_by_role("radio", name="Delete them").check()
    assert confirm.inner_text() == "Delete row and 3 linked rows"
    with page.expect_request("**/1/-/delete") as request:
        dialog.locator(".row-delete-confirm").click()
    assert json.loads(request.value.post_data) == {"delete_m2m": ["reviews"]}
    page.locator(
        ".row-mutation-status", has_text="Deleted row 1 and 3 links."
    ).wait_for()
    assert m2m_movie_references(m2m_server, 1) == {
        **MOVIE_1_REFERENCES,
        "movies": 0,
        "reviews": 0,
        "all_reviews": 0,
    }


@pytest.mark.playwright
def test_row_delete_dialog_unchecked_leaves_links(page, m2m_server):
    # From the row page, with Row actions
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    dialog.wait_for()
    wait_for_delete_references(page)
    checkbox = dialog.get_by_role("checkbox", name="Also delete 4 linked rows")
    note = dialog.locator("#row-delete-links-note")
    note_before = note.inner_text()
    confirm = dialog.locator(".row-delete-confirm")
    assert confirm.inner_text() == MOVIE_1_DEFAULT_LABEL
    checkbox.uncheck()
    dialog.get_by_role("checkbox", name="Clear movie_id in 2 trailers rows").uncheck()
    dialog.get_by_role("radio", name="Leave them pointing").check()
    assert note.inner_text() == note_before
    assert confirm.inner_text() == "Delete row"
    with page.expect_request("**/1/-/delete?_redirect_to_table=1") as request:
        dialog.locator(".row-delete-confirm").click()
    # Exactly the request the dialog sent before
    assert request.value.post_data is None
    page.wait_for_url(f"{m2m_server}m2m/movies")
    assert m2m_movie_references(m2m_server, 1) == {**MOVIE_1_REFERENCES, "movies": 0}


@pytest.mark.playwright
def test_row_delete_dialog_row_page_deletes_links(page, m2m_server):
    page.goto(f"{m2m_server}m2m/movies/1")
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    dialog.wait_for()
    wait_for_delete_references(page)
    dialog.locator(".row-delete-confirm").click()
    page.wait_for_url(f"{m2m_server}m2m/movies")
    assert (
        "Deleted row 1 (Alien) and 4 links, cleared 5 references"
        in page.locator(".message-info").inner_text()
    )
    references = m2m_movie_references(m2m_server, 1)
    assert (references["movie_actors"], references["trailers"]) == (0, 0)


@pytest.mark.playwright
def test_row_delete_dialog_linked_list_collapsed_by_default(page, m2m_server):
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    linked = dialog.locator("details.row-delete-linked")
    summary = linked.locator("summary")
    # Inside the dialog's description, collapsed, the lines not shown
    assert dialog.locator("#row-delete-message details.row-delete-linked").count() == 1
    assert linked.get_attribute("open") is None
    assert dialog.locator(".row-delete-links li").first.is_hidden()
    # The warnings about rows left dangling are never collapsed
    assert dialog.locator(".row-delete-warnings li").first.is_visible()
    # Opens with a click, or from the keyboard
    summary.click()
    assert linked.get_attribute("open") == ""
    assert dialog.locator(".row-delete-links li").nth(3).is_visible()
    summary.click()
    assert linked.get_attribute("open") is None
    summary.focus()
    page.keyboard.press("Enter")
    assert linked.get_attribute("open") == ""
    # Opening it changes nothing that would be deleted
    assert dialog.locator(".row-delete-confirm").inner_text() == (MOVIE_1_DEFAULT_LABEL)


def scrollable_regions_in_delete_dialog(page):
    return page.evaluate(
        """() => [...document.querySelectorAll('#row-delete-dialog, #row-delete-dialog *')]
        .filter(el => {
            const style = getComputedStyle(el);
            return /(auto|scroll)/.test(style.overflowY)
                && el.scrollHeight > el.clientHeight + 1;
        })
        .map(el => el.className)"""
    )


@pytest.mark.playwright
@pytest.mark.parametrize("height", [844, 600])
def test_row_delete_dialog_options_scroll_into_view_on_a_phone(
    page, m2m_server, height
):
    page.set_viewport_size({"width": 390, "height": height})
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    # Measure after the dialog's opening animation
    dialog.evaluate(
        "d => Promise.all(d.getAnimations({subtree: true}).map(a => a.finished))"
    )
    # Open the list too, so there is the most to scroll past
    dialog.locator(".row-delete-linked-summary").click()
    # One scrolling area at most: the body, with the options inside it
    regions = scrollable_regions_in_delete_dialog(page)
    assert regions in ([], ["row-delete-body"])
    if height == 600:
        assert regions == ["row-delete-body"]
    assert dialog.locator(".row-delete-body .row-delete-options").count() == 1
    body = dialog.locator(".row-delete-body").bounding_box()
    footer = dialog.locator(".modal-footer").bounding_box()
    dialog_box = dialog.bounding_box()
    assert footer["y"] + footer["height"] <= height
    # Every control and note can be scrolled into view above the buttons,
    # and none is cut off at the sides
    for selector in (
        "#row-delete-options-intro",
        "#row-delete-links-note",
        ".row-delete-data-option label >> nth=2",
        ".row-delete-clear-checkbox",
        "#row-delete-clear-note-0",
    ):
        locator = dialog.locator(selector)
        locator.evaluate("el => el.scrollIntoView({block: 'nearest'})")
        box = locator.bounding_box()
        assert box["y"] >= body["y"] - 1
        assert box["y"] + box["height"] <= body["y"] + body["height"] + 1
        assert box["x"] >= dialog_box["x"]
        assert box["x"] + box["width"] <= dialog_box["x"] + dialog_box["width"]
        # The buttons have not moved
        assert dialog.locator(".modal-footer").bounding_box() == footer
    # The longest Delete label fits, with Cancel, inside the dialog
    dialog.get_by_role("radio", name="Delete them").check()
    assert dialog.locator(".row-delete-confirm").inner_text() == (
        "Delete row and 7 linked rows, clear 2 references"
    )
    box = dialog.bounding_box()
    for selector in (".row-delete-cancel", ".row-delete-confirm"):
        button = dialog.locator(selector)
        button_box = button.bounding_box()
        assert button_box["x"] >= box["x"]
        assert button_box["x"] + button_box["width"] <= box["x"] + box["width"]
        assert button_box["y"] + button_box["height"] <= box["y"] + box["height"]
        assert page.evaluate(
            "el => el.scrollWidth <= el.clientWidth", button.element_handle()
        )


@pytest.mark.playwright
def test_row_delete_dialog_counts_a_self_link_once(page, m2m_server):
    page.goto(f"{m2m_server}m2m/people?id=5")
    page.locator('tr[data-row="5"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    wait_for_delete_references(page)
    summary = dialog.locator(".row-delete-linked-summary")
    assert summary.inner_text() == "Linked to 5 rows via 2 tables"
    summary.click()
    assert dialog.locator(".row-delete-links li").all_inner_texts() == [
        "2 people rows via follows (followed_id)",
        "2 people rows via follows (follower_id)",
        "1 movies row via movie_actors, including role",
    ]
    # (5, 5), (5, 6) and (7, 5): three follows rows, not four
    checkbox = dialog.get_by_role("checkbox", name="Also delete 4 linked rows")
    assert checkbox.is_checked()
    assert dialog.locator("#row-delete-links-note").inner_text() == (
        "3 follows rows and 1 movie_actors row."
    )
    assert (
        dialog.locator(".row-delete-confirm").inner_text()
        == "Delete row and 4 linked rows"
    )
    with page.expect_response("**/5/-/delete") as response:
        dialog.locator(".row-delete-confirm").click()
    assert response.value.json()["m2m_deleted"] == {
        "movie_actors": 1,
        "follows.followed_id": 2,
        "follows.follower_id": 1,
    }


@pytest.mark.playwright
def test_m2m_repeatable_junction_relationship_has_no_link_field(page, m2m_server):
    # reviews is detected on users, but it is a repeatable junction table,
    # and not configured there: shown, with no link
    # field and no links deleted with the row
    page.goto(f"{m2m_server}m2m/users")
    page.locator('th[data-m2m="reviews"]').wait_for()
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator('input[name="name"]').wait_for()
    page.wait_for_timeout(200)
    assert dialog.locator(".row-edit-m2m-field").count() == 0
    page.keyboard.press("Escape")
    dialog.wait_for(state="hidden")
    page.locator('tr[data-row="1"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    wait_for_delete_references(page)
    # An ordinary reference, which is never deleted, but can be cleared
    assert dialog.locator(".row-delete-links li").count() == 0
    assert dialog.locator(".row-delete-warnings li").count() == 0
    assert dialog.locator(".row-delete-references").is_hidden()
    clear = dialog.get_by_role("checkbox", name="Clear user_id in 2 reviews rows")
    assert clear.is_checked()
    assert dialog.locator("#row-delete-clear-note-0").inner_text() == (
        "The rows are kept, but will no longer say which users row they " "belonged to."
    )
    # With only one checkbox, the sentence above it is about that one
    assert dialog.locator("#row-delete-options-intro").inner_text() == (
        "If the box below is left unticked, those rows keep pointing at this "
        "deleted row's old ID."
    )
    confirm = dialog.locator(".row-delete-confirm")
    assert confirm.inner_text() == "Delete row, clear 2 references"
    clear.uncheck()
    assert confirm.inner_text() == "Delete row"
    assert dialog.locator(".row-delete-outcome").inner_text() == "Delete row."
    clear.check()
    with page.expect_response("**/1/-/delete") as response:
        confirm.click()
    assert json.loads(response.value.request.post_data) == {
        "clear_references": ["reviews.user_id"]
    }
    assert response.value.json()["references_cleared"] == {"reviews.user_id": 2}
    page.locator(
        ".row-mutation-status", has_text="Deleted row 1, cleared 2 references."
    ).wait_for()


@pytest.fixture
def m2m_hidden_junction_server(tmp_path):
    # posts shows only post_cats: post_tags and post_refs are plain junction
    # tables hidden by the m2m configuration, and the anonymous
    # actor cannot delete post_refs rows
    db_path = tmp_path / "hidden.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table posts (id integer primary key, title text);
        create table tags (id integer primary key, name text);
        create table cats (id integer primary key, name text);
        create table post_tags (
            id integer primary key,
            post_id integer references posts(id),
            tag_id integer references tags(id)
        );
        create table post_refs (
            id integer primary key,
            post_id integer references posts(id),
            ref_id integer references posts(id)
        );
        create table post_cats (
            post_id integer references posts(id),
            cat_id integer references cats(id),
            primary key (post_id, cat_id)
        );
        create table comments (
            id integer primary key,
            post_id integer references posts(id),
            body text
        );
        insert into posts values (1, 'One'), (2, 'Two');
        insert into tags values (1, 'a'), (2, 'b');
        insert into cats values (1, 'x');
        insert into post_tags (post_id, tag_id) values (1, 1), (1, 2);
        insert into post_refs (post_id, ref_id) values (1, 2);
        insert into post_cats values (1, 1);
        insert into comments (post_id, body) values (1, 'Hi');
        """)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "hidden": {
                        "permissions": {"update-row": True, "delete-row": True},
                        "tables": {
                            "posts": {"m2m": ["post_cats"]},
                            "post_refs": {"permissions": {"delete-row": False}},
                        },
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@pytest.mark.playwright
@pytest.mark.parametrize("m2m_unavailable", (False, True))
def test_row_delete_dialog_hidden_junction_is_deleted_not_cleared(
    page, m2m_hidden_junction_server, m2m_unavailable
):
    # A junction table that the m2m extra does not list, because the m2m
    # configuration hides it, or because relationships could not be worked
    # out at all (m2m_error), is still offered as linked rows to delete,
    # never as a foreign key to clear
    server = m2m_hidden_junction_server
    if m2m_unavailable:

        def degrade(route):
            response = route.fetch()
            data = response.json()
            data["m2m"] = {}
            data["m2m_error"] = "Could not detect many-to-many relationships"
            route.fulfill(response=response, json=data)

        page.route(lambda url: "_extra=m2m" in url, degrade)
    page.goto(f"{server}hidden/posts?id=1")
    page.locator('tr[data-row="1"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    wait_for_delete_references(page)
    # post_cats (1 row) and post_tags (2 rows); comments is an ordinary
    # reference, so it can still be cleared
    assert dialog.locator(".row-delete-links-checkbox-label").inner_text() == (
        "Also delete 3 linked rows"
    )
    assert dialog.locator(".row-delete-links-checkbox").is_checked()
    assert [
        checkbox.get_attribute("value")
        for checkbox in dialog.locator(".row-delete-clear-checkbox").all()
    ] == ["comments.post_id"]
    # post_refs rows cannot be deleted by this actor: a warning, no Clear
    left = dialog.locator(".row-delete-links-left li").all_inner_texts()
    assert len(left) == 1 and "via post_refs" in left[0]
    with page.expect_request(
        lambda request: request.method == "POST" and "/-/delete" in request.url
    ) as request:
        dialog.locator(".row-delete-confirm").click()
    body = json.loads(request.value.post_data)
    assert sorted(body["delete_m2m"]) == ["post_cats", "post_tags"]
    assert body["clear_references"] == ["comments.post_id"]
    dialog.wait_for(state="hidden")
    counts = httpx2.get(
        f"{server}hidden/-/query.json",
        params={
            "sql": "select (select count(*) from post_tags) as post_tags, "
            "(select count(*) from post_refs where post_id = 1) as post_refs",
            "_shape": "array",
        },
    ).json()[0]
    assert counts == {"post_tags": 0, "post_refs": 1}


@pytest.mark.playwright
def test_row_delete_dialog_junction_unknown_clears_are_unticked(
    page, m2m_hidden_junction_server
):
    # When the server could not work out which tables are junction tables,
    # a junction table's foreign key arrives as an ordinary reference.
    # Clearing it would leave junction rows with a null key, so no Clear
    # checkbox starts ticked
    server = m2m_hidden_junction_server

    def degrade(route):
        response = route.fetch()
        data = response.json()
        data["m2m"] = {}
        data["m2m_error"] = "Could not detect many-to-many relationships"
        for item in data["foreign_key_details"]:
            item.update(
                {
                    "junction": False,
                    "m2m": None,
                    "m2m_table": None,
                    "m2m_column": None,
                    "junction_kind": None,
                    "can_remove": None,
                    "junction_unknown": True,
                }
            )
        route.fulfill(response=response, json=data)

    page.route(lambda url: "_extra=m2m" in url, degrade)
    page.goto(f"{server}hidden/posts?id=1")
    page.locator('tr[data-row="1"] button[data-row-action="delete"]').click()
    dialog = page.locator("#row-delete-dialog")
    wait_for_delete_references(page)
    checkboxes = dialog.locator(".row-delete-clear-checkbox")
    values = [checkbox.get_attribute("value") for checkbox in checkboxes.all()]
    assert "post_tags.post_id" in values and "comments.post_id" in values
    assert not any(checkbox.is_checked() for checkbox in checkboxes.all())
    # The note is the usual one
    assert "will no longer say which posts row" in (
        dialog.locator(".row-delete-clear-option").first.inner_text()
    )
    # Only what the user ticks is cleared
    dialog.locator('.row-delete-clear-checkbox[value="comments.post_id"]').check()
    with page.expect_request(
        lambda request: request.method == "POST" and "/-/delete" in request.url
    ) as request:
        dialog.locator(".row-delete-confirm").click()
    body = json.loads(request.value.post_data)
    assert body["clear_references"] == ["comments.post_id"]
    dialog.wait_for(state="hidden")


@pytest.mark.playwright
def test_row_delete_dialog_with_nothing_pointing_at_the_row(page, m2m_server):
    response = httpx2.post(
        f"{m2m_server}m2m/movies/-/insert",
        json={"row": {"id": 3, "title": "Cube"}},
    )
    assert response.status_code == 201, response.text
    dialog = open_m2m_delete_dialog(page, m2m_server, 3)
    wait_for_delete_references(page)
    assert dialog.locator(".row-delete-references").is_hidden()
    assert visible_delete_options(dialog) == 0
    assert dialog.locator(".row-delete-options-intro").is_hidden()
    assert dialog.locator(".row-delete-message").inner_text() == (
        "Cube\n\nThis can't be undone."
    )
    assert dialog.locator(".row-delete-confirm").inner_text() == "Delete row"


@pytest.mark.playwright
def test_row_delete_dialog_lookup_failure_still_deletes(page, m2m_server):
    page.route("**/m2m/movies/1.json?*", lambda route: route.abort())
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    dialog.locator(".row-delete-warning").wait_for()
    assert dialog.locator(".row-delete-warning").inner_text() == (
        "Links and references to this row could not be checked. Deleting it "
        "may leave rows in other tables pointing at this deleted row's old ID."
    )
    assert visible_delete_options(dialog) == 0
    # Nothing to say about links it could not check
    assert dialog.locator(".row-delete-confirm").inner_text() == "Delete"
    with page.expect_request("**/1/-/delete") as request:
        dialog.locator(".row-delete-confirm").click()
    # Neither delete_m2m nor clear_references
    assert request.value.post_data is None
    page.locator(".row-mutation-status", has_text="Deleted row 1.").wait_for()
    assert m2m_movie_references(m2m_server, 1) == {**MOVIE_1_REFERENCES, "movies": 0}


@pytest.mark.playwright
@pytest.mark.parametrize("lookup", ("succeeds", "fails"))
def test_row_delete_dialog_cannot_confirm_before_lookup(page, m2m_server, lookup):
    # Confirming before the lookup returns would send no body, deleting the
    # row and leaving its links behind
    held = []
    page.route("**/m2m/movies/1.json?*", lambda route: held.append(route))
    deletes = []
    page.on(
        "request",
        lambda request: deletes.append(request) if "/-/delete" in request.url else None,
    )
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    while not held:
        page.wait_for_timeout(20)
    confirm = dialog.locator(".row-delete-confirm")
    # The loading state, with the Delete button focused but unavailable
    dialog.locator(".row-delete-references-loading").wait_for()
    assert confirm.get_attribute("aria-disabled") == "true"
    assert page.evaluate(
        "document.activeElement === document.querySelector('.row-delete-confirm')"
    )
    page.keyboard.press("Enter")
    # Playwright's click() waits for an aria-disabled button to be enabled
    confirm.dispatch_event("click")
    page.wait_for_timeout(300)
    assert deletes == []
    assert dialog.is_visible()
    assert m2m_movie_references(m2m_server, 1) == MOVIE_1_REFERENCES
    # Cancel still works while it loads
    assert dialog.locator(".row-delete-cancel").is_enabled()
    if lookup == "fails":
        held[0].abort()
        dialog.locator(".row-delete-warning").wait_for()
        expected_label = "Delete"
    else:
        held[0].continue_()
        wait_for_delete_references(page)
        expected_label = MOVIE_1_DEFAULT_LABEL
    page.wait_for_function(
        "!document.querySelector('.row-delete-confirm')"
        ".hasAttribute('aria-disabled')"
    )
    # Focus has not moved, and screen readers are told it can now be used
    assert page.evaluate(
        "document.activeElement === document.querySelector('.row-delete-confirm')"
    )
    assert confirm.inner_text() == expected_label
    assert dialog.locator(".row-delete-outcome").inner_text() == expected_label + "."
    with page.expect_request("**/1/-/delete*") as request:
        page.keyboard.press("Enter")
    if lookup == "fails":
        # The documented behaviour when the lookup fails: no link options
        assert request.value.post_data is None
    else:
        assert json.loads(request.value.post_data)["delete_m2m"] == [
            "movie_genres",
            "movie_actors",
            "movie_crew",
        ]
    assert len(deletes) == 1


@pytest.mark.playwright
@pytest.mark.parametrize("counts", ("capped", "timed_out"))
def test_row_delete_dialog_capped_and_uncounted_references(page, m2m_server, counts):
    # foreign_key_tables counts stop at 10,000, and are all null if counting
    # times out. The dialog joins them to foreign_key_details.
    def rewrite(route):
        response = route.fetch()
        data = response.json()
        assert "foreign_key_details" in data
        for item in data["foreign_key_tables"]:
            if counts == "capped":
                if item["count"]:
                    item["count"] = 10000
                    item["count_capped"] = True
            else:
                item["count"] = None
                item["count_capped"] = False
        route.fulfill(response=response, json=data)

    page.route(
        lambda url: "/m2m/movies/1.json" in url and "foreign_key_tables" in url,
        rewrite,
    )
    dialog = open_m2m_delete_dialog(page, m2m_server, 1)
    wait_for_delete_references(page)
    linked = dialog.locator("details.row-delete-linked")
    assert linked.locator("summary").inner_text() == "Linked to 6 rows via 4 tables"
    linked.locator("summary").click()
    links = dialog.locator(".row-delete-links li").all_inner_texts()
    warnings = dialog.locator(".row-delete-warnings li").all_inner_texts()
    clear = dialog.locator(".row-delete-clear-checkbox")
    assert clear.count() == 1
    assert clear.get_attribute("value") == "trailers.movie_id"
    assert clear.is_checked()
    assert dialog.get_by_role(
        "checkbox", name="Clear movie_id in all trailers rows that reference it"
    ).is_checked()
    if counts == "capped":
        assert links == [
            "1 genres row via movie_genres (10,000+ movie_genres rows)",
            (
                "2 people rows via movie_actors (10,000+ movie_actors rows), "
                "including role"
            ),
            (
                "1 people row via movie_crew (10,000+ movie_crew rows), including "
                "job, department and credited"
            ),
            (
                "2 users rows via reviews (10,000+ reviews rows), including stars "
                "and body"
            ),
        ]
        assert warnings == [
            (
                "10,000+ posters rows reference this row through movie_id, which "
                "you don't have permission to change, and will be left pointing "
                "at this deleted row's old ID."
            ),
            (
                "10,000+ screenings rows reference this row through movie_id, "
                "which can't be blank, and will be left pointing at this deleted "
                "row's old ID."
            ),
        ]
        assert dialog.locator(".row-delete-links-checkbox-label").inner_text() == (
            "Also delete all linked rows"
        )
        assert dialog.locator("#row-delete-links-note").inner_text() == (
            "All its movie_genres rows, all its movie_actors rows and all its "
            "movie_crew rows."
        )
        assert dialog.locator(".row-delete-confirm").inner_text() == (
            "Delete row and all linked rows, clear all references"
        )
    else:
        # The m2m extra still counts the related rows
        assert links == [
            "1 genres row via movie_genres",
            "2 people rows via movie_actors, including role",
            "1 people row via movie_crew, including job, department and credited",
            "2 users rows via reviews, including stars and body",
        ]
        assert warnings == [
            (
                "posters rows may reference this row through movie_id, which you "
                "don't have permission to change, and would be left pointing at "
                "this deleted row's old ID. They could not be counted."
            ),
            (
                "screenings rows may reference this row through movie_id, which "
                "can't be blank, and would be left pointing at this deleted row's "
                "old ID. They could not be counted."
            ),
        ]
        assert dialog.locator(".row-delete-links-checkbox-label").inner_text() == (
            "Also delete 4 linked rows"
        )
        assert dialog.locator(".row-delete-confirm").inner_text() == (
            "Delete row and 4 linked rows, clear all references"
        )
        # reviews can link the same pair of rows twice, so the 2 users the
        # m2m extra counted do not say how many reviews rows there are
        legend = dialog.locator(".row-delete-data-legend")
        assert legend.inner_text() == (
            "All its reviews rows (each has its own stars and body)"
        )
        dialog.get_by_role("radio", name="Delete them").check()
        assert dialog.locator(".row-delete-confirm").inner_text() == (
            "Delete row and all linked rows, clear all references"
        )
        dialog.get_by_role("radio", name="Keep them").check()
    with page.expect_request("**/1/-/delete") as request:
        dialog.locator(".row-delete-confirm").click()
    assert json.loads(request.value.post_data) == {
        "delete_m2m": ["movie_genres", "movie_actors", "movie_crew"],
        "clear_references": ["reviews.movie_id", "trailers.movie_id"],
    }


@pytest.fixture
def m2m_schema_server(tmp_path):
    # For the Relationships sections of the create and alter table dialogs
    yield from _m2m_schema_server(tmp_path)


@pytest.fixture
def m2m_schema_server_hidden(tmp_path):
    # The same, with movies_tags hidden from the anonymous actor
    yield from _m2m_schema_server(tmp_path, {"movies_tags": {"allow": False}})


@pytest.fixture
def m2m_schema_server_two_databases(tmp_path):
    # The same, with a pairs table that has a compound primary key, and a
    # second database that also has a tags table
    yield from _m2m_schema_server(
        tmp_path,
        extra_sql="create table pairs (a integer, b integer, primary key (a, b));",
        other_database=True,
    )


def _m2m_schema_server(tmp_path, extra_tables=None, extra_sql="", other_database=False):
    db_path = tmp_path / "m2m.db"
    extra_paths = []
    if other_database:
        other_path = tmp_path / "other.db"
        conn = sqlite3.connect(other_path)
        conn.executescript("""
        create table tags (id integer primary key, tag text);
        create table only_other (id integer primary key);
        """)
        conn.close()
        extra_paths.append(str(other_path))
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table movies (id integer primary key, title text);
        create table tags (id integer primary key, tag text);
        create table genres (slug text primary key, name text);
        create table people (id integer primary key, name text);
        create table movie_actors (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            role text,
            primary key (movie_id, person_id)
        );
        -- A repeatable junction table: listed, but can't be removed there
        create table reviews (
            id integer primary key,
            movie_id integer references movies(id),
            person_id integer references people(id),
            stars integer
        );
        create index reviews_movie on reviews(movie_id);
        create table movies_tags (id integer primary key);
        insert into movies values (1, 'Alien'), (2, 'Brazil');
        insert into tags values (1, 'space'), (2, 'dystopia');
        insert into people values (1, 'Ann'), (2, 'Bo');
        insert into movie_actors values (1, 1, 'Lead'), (2, 1, null), (2, 2, null);
        """ + extra_sql)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "m2m": {
                        "permissions": {
                            "insert-row": True,
                            "update-row": True,
                            "delete-row": True,
                            "create-table": True,
                            "alter-table": True,
                            "drop-table": True,
                        },
                        "tables": {
                            "people": {"m2m": ["movie_actors"]},
                            **(extra_tables or {}),
                        },
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            *extra_paths,
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def open_alter_dialog(page, url):
    page.goto(url)
    page.locator("details.actions-menu-links summary").first.click()
    page.locator('button[data-table-action="alter-table"]').click()
    dialog = page.locator("#table-alter-dialog")
    dialog.locator(".m2m-schema-section .m2m-schema-add").wait_for()
    return dialog


def pick_m2m_other(dialog, prefix, table):
    """
    Chooses the table to link to in a Relationships form: "self" or "new"
    for those choices, or a table, found by typing its name in the search
    box and clicking its suggestion. prefix is "table-alter" or
    "table-create".
    """
    if table in ("self", "new"):
        dialog.locator(f"#{prefix}-m2m-kind-{table}").check()
        return
    search = dialog.locator(f"#{prefix}-m2m-other")
    search.fill(table)
    dialog.locator(
        f'#{prefix}-m2m-other-listbox [role="option"][data-value="{table}"]'
    ).click()
    expect(search).to_have_value(table)
    assert dialog.locator(f"#{prefix}-m2m-kind-existing").is_checked()


def m2m_names(server, table):
    return list(httpx2.get(f"{server}m2m/{table}.json?_extra=m2m").json()["m2m"])


def m2m_table_names(server):
    return {
        row[0]
        for row in httpx2.get(
            f"{server}m2m/-/query.json",
            params={"sql": "select name from sqlite_master", "_shape": "arrays"},
        ).json()["rows"]
    }


def expect(locator):
    from playwright.sync_api import expect

    return expect(locator)


def review_lines(dialog):
    return [
        " ".join(text.split())
        for text in dialog.locator(".table-alter-review-list > li").all_inner_texts()
    ]


def hold_m2m_lookups(page):
    """
    Holds the dialogs' /-/schema.json name lookups until the test answers
    them: returns a dict of held routes by table name
    """
    held = {}

    def hold(route):
        held[route.request.url.split("/")[-3]] = route

    page.route("**/-/schema.json", hold)
    return held


def wait_for_held(page, held, name):
    while name not in held:
        page.wait_for_timeout(20)
    return held.pop(name)


def settle_m2m_lookups(page):
    # Lets the dialog act on a lookup response that has arrived
    page.evaluate("() => new Promise((resolve) => setTimeout(resolve, 50))")


def fulfill_lookup(page, route, status):
    with page.expect_response(route.request.url):
        route.fulfill(
            status=status,
            content_type="application/json",
            body=json.dumps({"ok": status == 200}),
        )
    settle_m2m_lookups(page)


@pytest.mark.playwright
def test_m2m_dialog_lookup_suggests_next_free_name(page, m2m_schema_server):
    # The suggested name shows at once, and is looked up: movies_tags is
    # taken, so it becomes movies_tags_2 once that is found to be free
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    held = hold_m2m_lookups(page)
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    junction = dialog.locator("#table-alter-m2m-junction")
    first = wait_for_held(page, held, "movies_tags")
    assert junction.input_value() == "movies_tags"
    first.continue_()
    second = wait_for_held(page, held, "movies_tags_2")
    second.continue_()
    expect(junction).to_have_value("movies_tags_2")
    settle_m2m_lookups(page)
    assert held == {}
    # A name typed in a text field is looked up once typing stops
    pick_m2m_other(dialog, "table-alter", "new")
    dialog.locator("#table-alter-m2m-new-table").press_sequentially("awards")
    expect(junction).to_have_value("awards_movies")
    route = wait_for_held(page, held, "awards_movies")
    fulfill_lookup(page, route, 404)
    assert junction.input_value() == "awards_movies"


@pytest.mark.playwright
@pytest.mark.parametrize("failure", ["403", "network"])
def test_m2m_dialog_lookup_failure_keeps_name(page, m2m_schema_server, failure):
    # A lookup that cannot tell leaves the suggested name as it is. The
    # request leaves the name out, so the server chooses: movies_tags is
    # taken, so it creates movies_tags_2
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    held = hold_m2m_lookups(page)
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    route = wait_for_held(page, held, "movies_tags")
    if failure == "403":
        fulfill_lookup(page, route, 403)
    else:
        with page.expect_event("requestfailed"):
            route.abort()
        settle_m2m_lookups(page)
    junction = dialog.locator("#table-alter-m2m-junction")
    assert junction.input_value() == "movies_tags"
    assert held == {}
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    with (
        page.expect_request("**/m2m/movies/-/alter") as request,
        page.expect_navigation(),
    ):
        dialog.locator(".table-alter-save").click()
    assert json.loads(request.value.post_data)["operations"] == [
        {"op": "add_m2m", "args": {"other_table": "tags"}}
    ]
    assert "movies_tags_2" in m2m_names(m2m_schema_server, "movies")


@pytest.mark.playwright
def test_m2m_dialog_index_name_clash_reported_by_server(page, m2m_schema_server):
    # Indexes are not looked up: the server refuses the name
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "genres")
    dialog.locator("#table-alter-m2m-junction").fill("reviews_movie")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    dialog.locator(".table-alter-save").click()
    error = dialog.locator(".table-alter-error")
    error.wait_for()
    assert (
        "Cannot create junction table reviews_movie: an index named reviews_movie "
        "already exists"
    ) in error.inner_text()
    dialog.get_by_role("button", name="Back").click()
    assert section.locator('.m2m-schema-item[data-junction="reviews_movie"]').count()


@pytest.mark.playwright
def test_m2m_dialog_lookup_keeps_typed_name(page, m2m_schema_server):
    # A name typed while the suggestion is being looked up is kept
    page.goto(f"{m2m_schema_server}m2m")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()
    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    held = hold_m2m_lookups(page)
    dialog.locator("#table-create-name").fill("movies")
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-create", "tags")
    junction = dialog.locator("#table-create-m2m-junction")
    route = wait_for_held(page, held, "movies_tags")
    assert junction.input_value() == "movies_tags"
    junction.fill("my_links")
    fulfill_lookup(page, route, 200)
    assert junction.input_value() == "my_links"


@pytest.mark.playwright
def test_m2m_dialog_lookup_latest_choice_wins(page, m2m_schema_server):
    # Choosing another table while the first suggestion is being looked up:
    # the late answer for the first one does not replace the second
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    held = hold_m2m_lookups(page)
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    first = wait_for_held(page, held, "movies_tags")
    pick_m2m_other(dialog, "table-alter", "genres")
    junction = dialog.locator("#table-alter-m2m-junction")
    assert junction.input_value() == "genres_movies"
    second = wait_for_held(page, held, "genres_movies")
    fulfill_lookup(page, second, 404)
    fulfill_lookup(page, first, 200)
    assert junction.input_value() == "genres_movies"
    assert held == {}


@pytest.mark.playwright
def test_m2m_alter_dialog_hidden_name(page, m2m_schema_server_hidden):
    # movies_tags is hidden, so looking it up gives a 403 and the dialog
    # suggests it. The server chooses the next free name
    server = m2m_schema_server_hidden
    dialog = open_alter_dialog(page, f"{server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    with page.expect_response("**/m2m/movies_tags/-/schema.json") as response:
        pick_m2m_other(dialog, "table-alter", "tags")
    assert response.value.status == 403
    junction = dialog.locator("#table-alter-m2m-junction")
    settle_m2m_lookups(page)
    assert junction.input_value() == "movies_tags"
    section.locator(".m2m-schema-inline-add").click()
    # The first click shows the review, the second applies the changes
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    with page.expect_navigation():
        dialog.locator(".table-alter-save").click()
    assert "movies_tags_2" in m2m_table_names(server)
    # Typed, a hidden name is refused with the server's error, and the
    # changes stay in the dialog
    dialog = open_alter_dialog(page, f"{server}m2m/movies")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "genres")
    junction.fill("movies_tags")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    dialog.locator(".table-alter-save").click()
    error = dialog.locator(".table-alter-error")
    error.wait_for()
    assert (
        "Cannot create junction table movies_tags: a table named movies_tags "
        "already exists"
    ) in error.inner_text()
    dialog.get_by_role("button", name="Back").click()
    assert section.locator('.m2m-schema-item[data-junction="movies_tags"]').count()


@pytest.mark.playwright
def test_m2m_alter_dialog_stages_added_relationship(page, m2m_schema_server):
    names_before = m2m_table_names(m2m_schema_server)
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    items = section.locator(".m2m-schema-item")
    assert items.count() == 2
    actors = section.locator('.m2m-schema-item[data-junction="movie_actors"]')
    assert "people via movie_actors" in actors.inner_text()
    assert "3 links" in actors.inner_text()
    assert "Extra columns: role." in actors.inner_text()
    reviews = section.locator('.m2m-schema-item[data-junction="reviews"]')
    assert "Edit or remove this on the reviews table." in reviews.inner_text()
    assert (
        reviews.locator("a", has_text="reviews")
        .last.get_attribute("href")
        .endswith("/m2m/reviews")
    )
    assert reviews.locator("button").count() == 0
    save = dialog.locator(".table-alter-save")
    assert save.is_disabled()

    section.locator(".m2m-schema-add").click()
    other = dialog.locator("#table-alter-m2m-other")
    assert other.evaluate("node => document.activeElement === node")
    # The search box suggests the database's tables, the table itself among
    # them; it and a new table are also choices of their own
    expect(dialog.locator("#table-alter-m2m-other-listbox")).to_contain_text(
        "movies (this table)"
    )
    assert dialog.locator(".m2m-schema-self-label").inner_text() == (
        "movies (this table)"
    )
    assert dialog.locator('label[for="table-alter-m2m-kind-new"]').inner_text() == (
        "A new table…"
    )
    pick_m2m_other(dialog, "table-alter", "tags")
    # movies_tags is taken, so the suggestion is the next free name
    junction = dialog.locator("#table-alter-m2m-junction")
    expect(junction).to_have_value("movies_tags_2")
    assert (
        "movies_id and tags_id"
        in dialog.locator(".m2m-schema-junction-hint").inner_text()
    )
    # A name the dialog has found to exist is refused
    junction.fill("movies_tags")
    section.locator(".m2m-schema-inline-add").click()
    assert (
        "movies_tags already exists"
        in dialog.locator(".m2m-schema-field-error").inner_text()
    )
    section.locator(".m2m-schema-inline-add").click()
    junction.fill("movie_tag_links")
    section.locator(".m2m-schema-inline-add").click()
    added = section.locator('.m2m-schema-item[data-junction="movie_tag_links"]')
    assert " ".join(added.locator(".m2m-schema-item-main").text_content().split()) == (
        "tags via movie_tag_links New"
    )
    assert "It is created when you apply the changes" in (
        section.locator(".m2m-schema-status").inner_text()
    )
    assert save.is_enabled()
    # Nothing has been created yet
    assert m2m_table_names(m2m_schema_server) == names_before

    # A second one: its suggested name avoids the one already added
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    expect(junction).to_have_value("movies_tags_2")
    junction.fill("movie_tag_links")
    section.locator(".m2m-schema-inline-add").click()
    assert "movie_tag_links already exists" in (
        dialog.locator(".m2m-schema-field-error").inner_text()
    )
    section.locator(".m2m-schema-inline-cancel").click()

    # Undo takes it off the list
    added.locator(".m2m-schema-undo").click()
    assert added.count() == 0
    assert save.is_disabled()
    # Cancel discards everything
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "genres")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-cancel").click()
    expect(dialog).to_be_hidden()
    assert m2m_table_names(m2m_schema_server) == names_before
    # And it is gone when the dialog is opened again
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    assert dialog.locator(".m2m-schema-item").count() == 2
    assert dialog.locator(".table-alter-save").is_disabled()


@pytest.mark.playwright
def test_m2m_alter_dialog_applies_relationship_with_column_change(
    page, m2m_schema_server
):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    requests = []
    page.on(
        "request",
        lambda request: (
            requests.append(request.url) if request.method == "POST" else None
        ),
    )
    dialog.locator(".table-alter-add-column").click()
    dialog.locator(".table-alter-column-name").last.fill("year")
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "new")
    new_table = dialog.locator("#table-alter-m2m-new-table")
    assert new_table.evaluate("node => document.activeElement === node")
    new_table.fill("awards")
    dialog.locator("#table-alter-m2m-label-column").fill("award")
    assert dialog.locator("#table-alter-m2m-junction").input_value() == (
        "awards_movies"
    )
    assert "text award column" in dialog.locator(".m2m-schema-new-hint").inner_text()
    # Enter in a field adds it, it does not submit the dialog
    dialog.locator("#table-alter-m2m-junction").press("Enter")
    item = dialog.locator('.m2m-schema-item[data-junction="awards_movies"]')
    assert " ".join(item.locator(".m2m-schema-item-main").text_content().split()) == (
        "awards via awards_movies new table New"
    )
    dialog.locator(".table-alter-save").click()
    lines = review_lines(dialog)
    assert lines[-2:] == [
        "Create table awards with columns id, award.",
        "Create junction table awards_movies linking movies to awards.",
    ]
    assert any(line.startswith("Add column year") for line in lines)
    assert "If one of them fails, none of them are" in (
        dialog.locator(".table-alter-review-intro").inner_text()
    )
    assert requests == []
    with page.expect_navigation():
        dialog.locator(".table-alter-save").click()
    # One request did everything
    assert [url for url in requests if "/-/alter" in url] == requests
    assert len(requests) == 1
    page.locator('th[data-m2m="awards_movies"]').wait_for()
    assert "awards_movies" in m2m_names(m2m_schema_server, "movies")
    data = httpx2.get(f"{m2m_schema_server}m2m/awards.json?_extra=columns").json()
    assert data["columns"] == ["id", "award"]
    data = httpx2.get(f"{m2m_schema_server}m2m/movies.json?_extra=columns").json()
    assert "year" in data["columns"]


@pytest.mark.playwright
def test_m2m_alter_dialog_explicit_config_says_not_shown(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/people")
    note = dialog.locator(".m2m-schema-note")
    assert "lists the relationships its pages show" in note.inner_text()
    dialog.locator(".m2m-schema-add").click()
    save = dialog.locator(".table-alter-save")
    assert save.is_disabled()
    pick_m2m_other(dialog, "table-alter", "tags")
    # Chosen but not added yet: Review changes adds it
    assert save.is_enabled()
    dialog.locator(".m2m-schema-inline-cancel").click()
    assert save.is_disabled()
    dialog.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "tags")
    dialog.locator(".m2m-schema-inline-add").click()
    item = dialog.locator('.m2m-schema-item[data-junction="people_tags"]')
    expected = (
        "Not shown on this table's pages, because its m2m configuration "
        "lists the relationships to show: add people_tags to that list to "
        "show it."
    )
    assert expected in item.inner_text()
    dialog.locator(".table-alter-save").click()
    assert review_lines(dialog) == [
        "Create junction table people_tags linking people to tags. " + expected
    ]
    with page.expect_navigation():
        dialog.locator(".table-alter-save").click()
    assert "people_tags" in m2m_table_names(m2m_schema_server)
    # Not shown, because people lists its relationships
    assert m2m_names(m2m_schema_server, "people") == ["movie_actors"]


@pytest.mark.playwright
def test_m2m_alter_dialog_removes_relationship(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    item = dialog.locator('.m2m-schema-item[data-junction="movie_actors"]')
    item.locator(".m2m-schema-remove").click()
    assert "Will be removed" in item.text_content()
    undo = item.locator(".m2m-schema-undo")
    assert undo.evaluate("node => document.activeElement === node")
    # Undo puts it back
    undo.click()
    assert "Will be removed" not in item.text_content()
    assert dialog.locator(".table-alter-save").is_disabled()
    item.locator(".m2m-schema-remove").click()
    save = dialog.locator(".table-alter-save")
    save.click()
    checkbox = dialog.locator(".m2m-schema-confirm-input")
    confirm = dialog.locator(".m2m-schema-confirm")
    expect(confirm).to_have_text("Confirm: delete movie_actors and its 3 rows")
    assert review_lines(dialog)[0].startswith(
        "Drop junction table movie_actors, deleting 3 rows and its role data."
    )
    assert "Removing a relationship drops its junction table and deletes its rows" in (
        dialog.locator(".table-alter-review-warning").inner_text()
    )
    # Nothing is ticked or enabled until the user says so
    assert not checkbox.is_checked()
    assert save.is_disabled()
    # Back leaves it alone
    dialog.locator(".table-alter-back").click()
    assert "movie_actors" in m2m_names(m2m_schema_server, "movies")
    assert "Will be removed" in item.text_content()
    save.click()
    expect(confirm).to_have_text("Confirm: delete movie_actors and its 3 rows")
    assert save.is_disabled()
    checkbox.check()
    assert save.is_enabled()
    checkbox.uncheck()
    assert save.is_disabled()
    checkbox.check()
    with page.expect_navigation():
        save.click()
    assert page.locator('th[data-m2m="movie_actors"]').count() == 0
    assert "movie_actors" not in m2m_names(m2m_schema_server, "movies")
    assert "movie_actors" not in m2m_table_names(m2m_schema_server)
    assert (
        "dropped the table and its 3 rows"
        in page.locator(".message-warning").inner_text()
    )


@pytest.mark.playwright
def test_m2m_alter_dialog_removal_when_rows_cannot_be_counted(page, m2m_schema_server):
    # The rows are counted with the drop table API, without confirm
    requests = []

    def refuse(route):
        requests.append(route.request.post_data_json)
        route.fulfill(
            status=403,
            content_type="application/json",
            body=json.dumps({"ok": False, "errors": ["Permission denied"]}),
        )

    page.route("**/m2m/movie_actors/-/drop", refuse)
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    dialog.locator(
        '.m2m-schema-item[data-junction="movie_actors"] .m2m-schema-remove'
    ).click()
    save = dialog.locator(".table-alter-save")
    save.click()
    confirm = dialog.locator(".m2m-schema-confirm")
    expect(confirm).to_have_text("Confirm: delete movie_actors and all its rows")
    assert requests == [{}]
    assert review_lines(dialog)[0].startswith(
        "Drop junction table movie_actors, deleting all its rows and its role "
        "data. Could not count its rows: Permission denied"
    )
    assert save.is_disabled()
    dialog.locator(".m2m-schema-confirm-input").check()
    assert save.is_enabled()
    page.unroute("**/m2m/movie_actors/-/drop")
    dialog.locator(".table-alter-cancel").click()
    assert "movie_actors" in m2m_table_names(m2m_schema_server)


@pytest.mark.playwright
def test_m2m_alter_dialog_cancel_keeps_staged_removal_unapplied(
    page, m2m_schema_server
):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    dialog.locator(
        '.m2m-schema-item[data-junction="movie_actors"] .m2m-schema-remove'
    ).click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".m2m-schema-confirm-input").check()
    dialog.locator(".table-alter-cancel").click()
    expect(dialog).to_be_hidden()
    assert "movie_actors" in m2m_table_names(m2m_schema_server)


@pytest.mark.playwright
def test_m2m_create_table_dialog_with_relationships(page, m2m_schema_server):
    page.goto(f"{m2m_schema_server}m2m")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-database-action="create-table"]').click()
    dialog = page.locator("#table-create-dialog")
    dialog.wait_for()
    dialog.locator("#table-create-name").fill("books")
    dialog.locator(".table-create-column-name").nth(1).fill("title")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    assert dialog.locator(".m2m-schema-self-label").inner_text() == (
        "books (this new table)"
    )
    pick_m2m_other(dialog, "table-create", "genres")
    assert dialog.locator("#table-create-m2m-junction").input_value() == (
        "books_genres"
    )
    section.locator(".m2m-schema-inline-add").click()
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-create", "new")
    dialog.locator("#table-create-m2m-new-table").fill("authors")
    # Enter adds the relationship, it does not create the table
    dialog.locator("#table-create-m2m-new-table").press("Enter")
    items = section.locator(".m2m-schema-item")
    texts = [
        " ".join(text.split())
        for text in items.locator(".m2m-schema-item-main").all_inner_texts()
    ]
    assert texts == [
        "genres via books_genres",
        "authors via authors_books new table",
    ]
    # Junction names follow the table name
    dialog.locator("#table-create-name").fill("novels")
    assert "genres via genres_novels" in items.nth(0).inner_text()
    with page.expect_navigation():
        dialog.locator(".table-create-save").click()
    assert page.url.endswith("/m2m/novels")
    page.locator('th[data-m2m="genres_novels"]').wait_for()
    page.locator('th[data-m2m="authors_novels"]').wait_for()
    assert sorted(m2m_names(m2m_schema_server, "novels")) == [
        "authors_novels",
        "genres_novels",
    ]


@pytest.mark.playwright
def test_m2m_alter_dialog_links_table_to_itself(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/tags")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "self")
    assert dialog.locator(".m2m-schema-new").is_hidden()
    junction = dialog.locator("#table-alter-m2m-junction").input_value()
    assert junction
    section.locator(".m2m-schema-inline-add").click()
    assert "Added a relationship with this table" in (
        section.locator(".m2m-schema-status").inner_text()
    )
    dialog.locator(".table-alter-save").click()
    assert review_lines(dialog) == [
        f"Create junction table {junction} linking tags to itself."
    ]
    with (
        page.expect_request("**/m2m/tags/-/alter") as request,
        page.expect_navigation(),
    ):
        dialog.locator(".table-alter-save").click()
    assert json.loads(request.value.post_data)["operations"] == [
        {"op": "add_m2m", "args": {"other_table": "tags"}}
    ]
    # Both directions of the relationship are shown
    assert sorted(m2m_names(m2m_schema_server, "tags")) == [
        f"{junction}.related_tags_id",
        f"{junction}.tags_id",
    ]


@pytest.mark.playwright
def test_m2m_dialog_choices_work_from_the_keyboard(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    search = dialog.locator("#table-alter-m2m-other")
    expect(search).to_be_focused()
    listbox = dialog.locator("#table-alter-m2m-other-listbox")
    # Suggestions are shown without typing; Escape closes them, not the form
    expect(listbox.locator('[data-value="tags"]')).to_be_visible()
    search.press("Escape")
    expect(listbox).to_be_hidden()
    expect(section.locator(".m2m-schema-inline")).to_be_visible()
    # The arrow keys and Enter choose a suggestion, without adding it yet
    search.press_sequentially("genre")
    expect(listbox.locator('[data-value="genres"]')).to_be_visible()
    search.press("Enter")
    expect(search).to_have_value("genres")
    expect(dialog.locator("#table-alter-m2m-junction")).to_have_value("genres_movies")
    assert section.locator(".m2m-schema-item-new").count() == 0
    # Shift+Tab goes back to the choices, and the arrow keys move from a
    # table in this database to this table, then to a new table, which
    # moves on to its name
    search.press("Shift+Tab")
    existing = dialog.locator("#table-alter-m2m-kind-existing")
    expect(existing).to_be_focused()
    assert existing.is_checked()
    existing.press("ArrowDown")
    self_choice = dialog.locator("#table-alter-m2m-kind-self")
    expect(self_choice).to_be_checked()
    expect(dialog.locator("#table-alter-m2m-junction")).to_have_value("movies_movies")
    self_choice.press("ArrowDown")
    new_table = dialog.locator("#table-alter-m2m-new-table")
    expect(new_table).to_be_focused()
    assert dialog.locator("#table-alter-m2m-kind-new").is_checked()
    new_table.press_sequentially("awards")
    new_table.press("Enter")
    item = section.locator('.m2m-schema-item[data-junction="awards_movies"]')
    assert " ".join(item.locator(".m2m-schema-item-main").text_content().split()) == (
        "awards via awards_movies new table New"
    )


@pytest.mark.playwright
def test_m2m_dialog_search_offers_only_this_databases_tables(
    page, m2m_schema_server_two_databases
):
    server = m2m_schema_server_two_databases
    dialog = open_alter_dialog(page, f"{server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    search = dialog.locator("#table-alter-m2m-other")
    listbox = dialog.locator("#table-alter-m2m-other-listbox")
    # only_other is in the other database
    with page.expect_response("**/-/jump.json?*q=only_other*") as response:
        search.fill("only_other")
    assert "database=m2m" in response.value.url
    assert "type=table" in response.value.url
    expect(listbox).to_contain_text("No matching tables")
    assert listbox.locator('[role="option"]').count() == 0
    # Both databases have a tags table: only this database's is offered
    with page.expect_response("**/-/jump.json?*q=tags*"):
        search.fill("tags")
    options = listbox.locator('[role="option"]')
    expect(options).to_have_count(2)
    assert [option.get_attribute("data-value") for option in options.all()] == [
        "tags",
        "movies_tags",
    ]
    options.first.click()
    expect(dialog.locator("#table-alter-m2m-junction")).to_have_value("movies_tags_2")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    with page.expect_navigation():
        dialog.locator(".table-alter-save").click()
    assert "movies_tags_2" in m2m_names(server, "movies")
    junctions = httpx2.get(f"{server}m2m/movies/-/m2m").json()["junctions"]
    assert any(
        item["junction"] == "movies_tags_2" and item["other_table"] == "tags"
        for item in junctions
    )


@pytest.mark.playwright
def test_m2m_dialog_compound_primary_key_refused_by_server(
    page, m2m_schema_server_two_databases
):
    # The search offers pairs, which has a compound primary key: the server
    # refuses it and the changes stay in the dialog
    server = m2m_schema_server_two_databases
    dialog = open_alter_dialog(page, f"{server}m2m/movies")
    section = dialog.locator(".m2m-schema-section")
    section.locator(".m2m-schema-add").click()
    pick_m2m_other(dialog, "table-alter", "pairs")
    section.locator(".m2m-schema-inline-add").click()
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review-intro").wait_for()
    dialog.locator(".table-alter-save").click()
    error = dialog.locator(".table-alter-error")
    error.wait_for()
    assert error.inner_text().startswith(
        "Cannot create a many-to-many relationship with pairs: it has a "
        "compound primary key (a, b)"
    )
    dialog.get_by_role("button", name="Back").click()
    assert section.locator('.m2m-schema-item[data-junction="movies_pairs"]').count()
    assert dialog.locator(".table-alter-save").is_enabled()
    assert "movies_pairs" not in m2m_table_names(server)


@pytest.mark.playwright
def test_m2m_dialog_search_waits_for_typing_to_stop(page, m2m_schema_server):
    dialog = open_alter_dialog(page, f"{m2m_schema_server}m2m/movies")
    queries = []
    page.on(
        "request",
        lambda request: (
            queries.append(request.url.split("q=")[-1].split("&")[0])
            if "/-/jump.json" in request.url
            else None
        ),
    )
    with page.expect_response("**/-/jump.json?*_initial=1*"):
        dialog.locator(".m2m-schema-add").click()
    with page.expect_response("**/-/jump.json?*q=genres*"):
        dialog.locator("#table-alter-m2m-other").press_sequentially("genres")
    typed = [query for query in queries if query]
    assert typed[-1] == "genres"
    assert len(typed) < len("genres")


@pytest.fixture
def m2m_pill_server(tmp_path):
    """
    movies with actors (role shown by default) and crew (job configured on
    movies; on people, the default: job and department, then "+1")
    """
    db_path = tmp_path / "pills.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table movies (id integer primary key, title text);
        create table people (id integer primary key, name text);
        create table movie_actors (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            role text,
            primary key (movie_id, person_id)
        );
        create table movie_crew (
            movie_id integer not null references movies(id),
            person_id integer not null references people(id),
            job text not null,
            department text,
            credited integer not null default 1,
            primary key (movie_id, person_id)
        );
        -- No extra columns: plain pills only
        create table genres (id integer primary key, name text);
        create table movie_genres (
            movie_id integer not null references movies(id),
            genre_id integer not null references genres(id),
            primary key (movie_id, genre_id)
        );
        insert into genres values (1, 'Horror'), (2, 'Science fiction');
        insert into movie_genres values (1, 1), (1, 2);
        insert into movies values (1, 'Alien'), (2, 'Brazil');
        insert into people values (1, 'Ada Lovelace'), (2, 'Grace Hopper'),
            (3, 'Margaret Hamilton-Smythe');
        insert into movie_actors values (1, 1, 'Lead'), (1, 2, null),
            (2, 3, 'The second assistant to the deputy director of '
                || 'night-time photography, uncredited');
        insert into movie_crew values (1, 1, 'Editor', 'Editing', 1),
            (2, 3, 'Second unit director of photography',
                'Cinematography and lighting for the night-time exteriors', 0),
            (2, 1, '', null, 1);
        """)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "pills": {
                        "tables": {
                            "movies": {
                                "m2m": [
                                    "movie_actors",
                                    {"name": "movie_crew", "pill_columns": ["job"]},
                                    "movie_genres",
                                ]
                            }
                        }
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _pill_heights(scope):
    """
    Heights of every pill in ``scope``: plain pills, split pills, and the two
    halves of each split pill
    """
    return scope.evaluate("""(scope) => {
        const height = (el) => el.getBoundingClientRect().height;
        return {
            plain: [...scope.querySelectorAll("a.m2m-item")].map(height),
            split: [...scope.querySelectorAll(".m2m-item-split")].map(height),
            halves: [...scope.querySelectorAll(
                ".m2m-item-split > .m2m-item-label, .m2m-item-split > .m2m-item-extra"
            )].map(height),
        };
    }""")


def assert_one_phone_pill_size(heights, plain=True):
    # Every pill the same height, at least 27px, with each half of a split
    # pill filling it inside its 1px border
    pills = heights["plain"] + heights["split"]
    assert heights["split"] and (heights["plain"] or not plain), heights
    assert max(pills) - min(pills) < 0.5, heights
    assert min(pills) >= 27, heights
    assert all(abs(half - (pills[0] - 2)) < 0.5 for half in heights["halves"]), heights


def _pill_widths(pill):
    "Rendered and full widths, and styles, of the two halves of a split pill"
    return pill.evaluate("""(pill) => {
        const label = pill.querySelector(".m2m-item-label");
        const extra = pill.querySelector(".m2m-item-extra");
        // The values are cut inside their own span, before any "+N"
        const values = extra.querySelector(".m2m-item-values") || extra;
        const cell = pill.closest("td, .row-m2m-items");
        const style = (el) => getComputedStyle(el);
        return {
            pill: pill.getBoundingClientRect().toJSON(),
            cell: cell.getBoundingClientRect().toJSON(),
            label: label.getBoundingClientRect().toJSON(),
            extra: extra.getBoundingClientRect().toJSON(),
            labelShown: label.clientWidth,
            labelFull: label.scrollWidth,
            extraShown: values.clientWidth,
            extraFull: values.scrollWidth,
            extraColor: style(extra).color,
            extraBackground: style(extra).backgroundColor,
            divider: style(extra).borderLeftWidth + " " + style(extra).borderLeftColor,
            labelColor: style(label).color,
            labelBackground: style(label).backgroundColor,
            radius: style(pill).borderTopLeftRadius,
        };
    }""")


@pytest.mark.playwright
@pytest.mark.parametrize("width", (1280, 390))
def test_m2m_pills_show_extra_column_values(page, m2m_pill_server, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{m2m_pill_server}pills/movies")
    cell = page.locator('td[data-m2m="movie_actors"][data-row-path="1"]')
    # Highest key first; a null role gets a plain pill
    assert cell.locator(".m2m-item").all_text_contents() == [
        "Grace Hopper",
        "Ada LovelaceLead",
    ]
    assert cell.locator("a.m2m-item").all_text_contents() == ["Grace Hopper"]
    ada = cell.locator(".m2m-item-split")
    label = ada.locator(".m2m-item-label")
    extra = ada.locator(".m2m-item-extra")
    assert label.get_attribute("title") == "Ada Lovelace"
    assert extra.get_attribute("title") == "movie_actors row: role: Lead"
    assert ada.is_visible()
    # Configured to show just job: "+2" counts the other two columns
    crew = page.locator('td[data-m2m="movie_crew"][data-row-path="1"] .m2m-item')
    assert crew.all_text_contents() == ["Ada LovelaceEditor+2"]
    assert crew.locator(".m2m-item-extra").get_attribute("title") == (
        "movie_crew row: job: Editor, department: Editing, credited: 1"
    )
    widths = _pill_widths(ada)
    assert widths["labelShown"] == widths["labelFull"]
    assert widths["labelColor"] == "rgb(30, 79, 143)"
    assert widths["labelBackground"] == "rgb(238, 245, 253)"
    assert widths["extraColor"] == "rgb(74, 101, 133)"
    assert widths["extraBackground"] == "rgb(248, 251, 255)"
    assert widths["divider"] == "1px rgb(197, 217, 242)"
    # The two halves side by side inside one rounded outline
    assert widths["label"]["right"] <= widths["extra"]["left"] + 1
    assert widths["radius"] == "999px"
    if width == 390:
        # One pill size on phones, plain or split, in every relationship on
        # the card, and nothing wider than the screen
        card = page.locator('tr[data-row="1"]')
        assert card.locator('td[data-m2m="movie_genres"] a.m2m-item').count() == 2
        assert_one_phone_pill_size(_pill_heights(card))
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    # The halves link to the related row and to the junction row
    with page.expect_navigation():
        label.click()
    assert page.url == f"{m2m_pill_server}pills/people/1"
    page.go_back()
    with page.expect_navigation():
        extra.click()
    assert page.url == f"{m2m_pill_server}pills/movie_actors/1,1"


@pytest.mark.playwright
def test_m2m_split_pill_halves_highlight_on_their_own(page, m2m_pill_server):
    page.goto(f"{m2m_pill_server}pills/movies/1")
    pill = page.locator('.row-m2m-items[data-m2m="movie_actors"] .m2m-item-split')
    label = pill.locator(".m2m-item-label")
    extra = pill.locator(".m2m-item-extra")

    def styles():
        return pill.evaluate("""(pill) => [".m2m-item-label", ".m2m-item-extra"]
            .map((s) => {
                const style = getComputedStyle(pill.querySelector(s));
                return [style.backgroundColor, style.textDecorationLine,
                    style.outlineStyle];
            })""")

    label.hover()
    assert styles() == [
        ["rgb(219, 233, 251)", "underline", "none"],
        ["rgb(248, 251, 255)", "none", "none"],
    ]
    extra.hover()
    assert styles() == [
        ["rgb(238, 245, 253)", "none", "none"],
        ["rgb(219, 233, 251)", "underline", "none"],
    ]
    page.mouse.move(0, 0)
    # Each half is its own link, with a focus ring when focused from the
    # keyboard. (WebKit on macOS does not Tab to links by default, so this
    # focuses them after a key press.)
    page.keyboard.press("Shift")
    label.focus()
    assert page.evaluate("document.activeElement.className") == "m2m-item-label"
    assert styles()[0] == ["rgb(219, 233, 251)", "underline", "solid"]
    extra.focus()
    assert page.evaluate("document.activeElement.className") == "m2m-item-extra"
    assert styles() == [
        ["rgb(238, 245, 253)", "none", "none"],
        ["rgb(219, 233, 251)", "underline", "solid"],
    ]


@pytest.mark.playwright
@pytest.mark.parametrize("width", (1280, 390))
def test_m2m_pill_long_extra_value_truncates_before_label(page, m2m_pill_server, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{m2m_pill_server}pills/movies")
    pill = page.locator(
        'td[data-m2m="movie_actors"][data-row-path="2"] .m2m-item-split'
    )
    widths = _pill_widths(pill)
    # The value is cut, with the full text in the title
    assert widths["extraShown"] < widths["extraFull"]
    assert "night-time photography, uncredited" in pill.locator(
        ".m2m-item-extra"
    ).get_attribute("title")
    # The pill stays inside its cell
    assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    if width == 1280:
        # The label is shown in full
        assert widths["labelShown"] == widths["labelFull"]
    else:
        # At phone width the label keeps more room than the value
        assert widths["labelShown"] > widths["extraShown"]
        assert page.evaluate("document.documentElement.scrollWidth") <= width
    # The row page shows the same pill
    page.goto(f"{m2m_pill_server}pills/movies/2")
    pill = page.locator('.row-m2m-items[data-m2m="movie_actors"] .m2m-item-split')
    assert pill.locator(".m2m-item-label").text_content() == (
        "Margaret Hamilton-Smythe"
    )
    widths = _pill_widths(pill)
    assert widths["extraShown"] < widths["extraFull"]
    assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    if width == 390:
        assert page.evaluate("document.documentElement.scrollWidth") <= width


def _more_widths(pill):
    "Boxes of the halves of a split pill, its values and its '+N'"
    return pill.evaluate("""(pill) => {
        const box = (s) => {
            const el = pill.querySelector(s);
            return el && {...el.getBoundingClientRect().toJSON(),
                shown: el.clientWidth, full: el.scrollWidth,
                weight: getComputedStyle(el).fontWeight};
        };
        return {
            pill: pill.getBoundingClientRect().toJSON(),
            cell: pill.closest("td, .row-m2m-items").getBoundingClientRect().toJSON(),
            label: box(".m2m-item-label"),
            extra: box(".m2m-item-extra"),
            values: box(".m2m-item-values"),
            more: box(".m2m-item-more"),
        };
    }""")


@pytest.mark.playwright
@pytest.mark.parametrize("width", (1280, 390))
def test_m2m_pill_more_for_a_three_column_junction(page, m2m_pill_server, width):
    page.set_viewport_size({"width": width, "height": 900})
    # people shows movie_crew with the default rule: job and department,
    # then "+1" for credited
    page.goto(f"{m2m_pill_server}pills/people")
    cell = page.locator('td[data-m2m="movie_crew"][data-row-path="1"]')
    pills = cell.locator(".m2m-item-split")
    assert pills.all_text_contents() == ["Brazil+1", "AlienEditor · Editing+1"]
    alien = pills.nth(1)
    extra = alien.locator(".m2m-item-extra")
    assert extra.get_attribute("title") == (
        "movie_crew row: job: Editor, department: Editing, credited: 1"
    )
    widths = _more_widths(alien)
    # "+N" in a lighter weight, after the values, inside the right half
    assert widths["more"]["weight"] == "300"
    # Half a pixel of slack: browsers report these edges as floats
    assert widths["values"]["right"] <= widths["more"]["left"] + 0.5
    assert widths["more"]["right"] <= widths["extra"]["right"] + 0.5
    # A link with no values to show: just "+1", a comfortable target
    brazil = pills.nth(0)
    widths = _more_widths(brazil)
    assert widths["values"] is None
    assert widths["extra"]["width"] >= 30
    assert brazil.locator(".m2m-item-extra").get_attribute("title") == (
        "movie_crew row: job: (empty), department: null, credited: 1"
    )
    if width == 390:
        # The "+1"-only half is the same height as the other pills
        assert_one_phone_pill_size(
            _pill_heights(page.locator('tr[data-row="1"]')), plain=False
        )
        assert page.evaluate("document.documentElement.scrollWidth") <= width
    # Long values are cut, but "+1" stays visible at the end
    cell = page.locator('td[data-m2m="movie_crew"][data-row-path="3"]')
    pill = cell.locator(".m2m-item-split")
    widths = _more_widths(pill)
    assert widths["values"]["shown"] < widths["values"]["full"]
    assert widths["more"]["shown"] == widths["more"]["full"]
    assert widths["more"]["width"] > 0
    assert widths["more"]["right"] <= widths["extra"]["right"] + 0.5
    assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    assert widths["label"]["shown"] == widths["label"]["full"] or width == 390
    if width == 390:
        assert page.evaluate("document.documentElement.scrollWidth") <= width
    # The right half goes to the junction row, "+1" only too
    with page.expect_navigation():
        alien.locator(".m2m-item-extra").click()
    assert page.url == f"{m2m_pill_server}pills/movie_crew/1,1"
    page.go_back()
    with page.expect_navigation():
        page.locator(
            'td[data-m2m="movie_crew"][data-row-path="1"] .m2m-item-extra-more'
        ).click()
    assert page.url == f"{m2m_pill_server}pills/movie_crew/2,1"


@pytest.mark.playwright
@pytest.mark.parametrize("width", (1280, 390))
def test_m2m_pill_more_on_the_row_page(page, m2m_pill_server, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{m2m_pill_server}pills/people/3")
    pill = page.locator('.row-m2m-items[data-m2m="movie_crew"] .m2m-item-split')
    widths = _more_widths(pill)
    assert widths["more"]["shown"] == widths["more"]["full"]
    assert widths["more"]["right"] <= widths["extra"]["right"] + 0.5
    assert widths["pill"]["right"] <= widths["cell"]["right"] + 1
    if width == 390:
        assert widths["values"]["shown"] < widths["values"]["full"]
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        # Related rows: genres (plain pills), actors and crew (split) all
        # the same size
        page.goto(f"{m2m_pill_server}pills/movies/1")
        assert_one_phone_pill_size(_pill_heights(page.locator(".row-m2m")))


def _via_link_styles(link):
    return link.evaluate("""(a) => {
        const style = getComputedStyle(a);
        return [style.color, style.textDecorationLine, style.outlineStyle];
    }""")


@pytest.mark.playwright
def test_m2m_via_link_on_row_page(page, m2m_pill_server):
    page.goto(f"{m2m_pill_server}pills/movies/1")
    heading = page.locator('.row-m2m-relationship[data-m2m="movie_actors"] h3')
    via = heading.locator("a.row-m2m-via")
    assert via.text_content() == "through movie_actors"
    # A quiet link: the muted grey, underlined only on hover and focus
    grey = "rgb(107, 107, 107)"
    assert _via_link_styles(via) == [grey, "none", "none"]
    via.hover()
    assert _via_link_styles(via) == [grey, "underline", "none"]
    page.mouse.move(0, 0)
    page.keyboard.press("Shift")
    via.focus()
    assert _via_link_styles(via) == [grey, "underline", "solid"]
    # It goes to the junction table, filtered to this movie's links
    with page.expect_navigation():
        via.click()
    assert page.url == f"{m2m_pill_server}pills/movie_actors?movie_id=1"
    assert page.locator("table.rows-and-columns tbody tr").count() == 2
    # Visited, it is still the same grey: never the green of visited links
    page.go_back()
    via = page.locator(
        '.row-m2m-relationship[data-m2m="movie_actors"] h3 a.row-m2m-via'
    )
    assert _via_link_styles(via)[0] == grey
    via.hover()
    assert _via_link_styles(via)[0] == grey


@pytest.mark.playwright
def test_m2m_via_link_in_table_heading(page, m2m_pill_server):
    page.goto(f"{m2m_pill_server}pills/movies")
    via = page.locator('th[data-m2m="movie_crew"] a.m2m-via')
    # The link does not make the heading look like a column with a menu
    assert page.locator("th[data-m2m] .column-menu-trigger").count() == 0
    assert page.locator('th[data-column="title"] .column-menu-trigger').count() == 1
    grey = "rgb(92, 92, 92)"
    assert _via_link_styles(via) == [grey, "none", "none"]
    via.hover()
    assert _via_link_styles(via) == [grey, "underline", "none"]
    page.mouse.move(0, 0)
    page.keyboard.press("Shift")
    via.focus()
    assert _via_link_styles(via) == [grey, "underline", "solid"]
    with page.expect_navigation():
        via.click()
    assert page.url == f"{m2m_pill_server}pills/movie_crew"
    page.go_back()
    via = page.locator('th[data-m2m="movie_crew"] a.m2m-via')
    assert _via_link_styles(via)[0] == grey


@pytest.mark.playwright
def test_m2m_split_pills_for_a_repeated_pair(page, m2m_server):
    # ursula reviewed movie 1 twice: a pill for each review, counted once
    page.goto(f"{m2m_server}m2m/movies/1")
    section = page.locator('.row-m2m-relationship[data-m2m="reviews"]')
    pills = section.locator(".m2m-item-split")
    assert pills.count() == 3
    assert pills.locator(".m2m-item-label").all_text_contents() == [
        "victor",
        "ursula",
        "ursula",
    ]
    assert [
        pills.nth(i).locator(".m2m-item-extra").get_attribute("href") for i in range(3)
    ] == ["/m2m/reviews/3", "/m2m/reviews/1", "/m2m/reviews/2"]
    assert pills.nth(1).locator(".m2m-item-extra").text_content() == (
        "2 · First impression: not for me."
    )
    assert section.locator(".row-m2m-total").text_content() == "2 total"
    with page.expect_navigation():
        pills.nth(2).locator(".m2m-item-extra").click()
    assert page.url == f"{m2m_server}m2m/reviews/2"
    # The same on the table page
    page.goto(f"{m2m_server}m2m/movies")
    cell = page.locator('td[data-m2m="reviews"][data-row-path="1"]')
    assert cell.locator(".m2m-item-split").count() == 3
    assert cell.get_attribute("data-m2m-total") == "2"


@pytest.mark.playwright
def test_m2m_edit_dialog_keeps_long_values(page, m2m_server):
    # The department is longer than the 100 characters the table and row
    # pages show, so the edit form must get it in full, or saving a change
    # to the job would cut it short
    def crew_row():
        return httpx2.get(f"{m2m_server}m2m/movie_crew/2,4.json?_shape=objects").json()[
            "rows"
        ][0]

    department = crew_row()["department"]
    assert len(department) > 100
    # The row page shows it cut short
    page.goto(f"{m2m_server}m2m/movies/2")
    assert department not in page.content()
    dialog = m2m_dialog(page, f"{m2m_server}m2m/movies/2")
    crew = dialog.locator('.row-edit-m2m-field[data-m2m="movie_crew"]')
    chip = crew.locator(".m2m-chip[data-key='4']")
    chip.locator(".m2m-chip-edit").click()
    form = crew.locator(".m2m-chip-form")
    assert form.locator("[name=department]").input_value() == department
    form.locator("input[name=job]").fill("Best boy")
    form.locator(".m2m-chip-form-done").click()
    dialog.locator('input[name="title"]').fill("Brazil (1985)")
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    row = crew_row()
    assert (row["job"], row["department"]) == ("Best boy", department)
    title = httpx2.get(f"{m2m_server}m2m/movies/2.json?_shape=objects").json()
    assert title["rows"][0]["title"] == "Brazil (1985)"


@pytest.fixture
def m2m_class_server(tmp_path):
    "Real columns called m2m and m2m-post_tags next to a post_tags relationship"
    db_path = tmp_path / "classes.db"
    conn = sqlite3.connect(db_path)
    long_value = "\n".join(f"Line {i} of a long value" for i in range(12))
    try:
        conn.executescript("""
        create table posts (
            id integer primary key, m2m text, [m2m-post_tags] text
        );
        create table tags (id integer primary key, name text);
        create table post_tags (
            post_id integer references posts(id),
            tag_id integer references tags(id),
            primary key (post_id, tag_id)
        );
        insert into tags values (1, 'red');
        insert into post_tags values (1, 1);
        """)
        conn.execute("insert into posts values (1, ?, ?)", [long_value, long_value])
        conn.commit()
    finally:
        conn.close()
    port = find_free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "datasette", str(db_path), "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        process.wait()


@pytest.mark.playwright
def test_m2m_classes_do_not_style_real_columns(page, m2m_class_server):
    page.goto(f"{m2m_class_server}classes/posts")

    def border(selector):
        return page.locator(selector).first.evaluate(
            "node => getComputedStyle(node).borderLeftStyle"
        )

    relationship = 'td[data-m2m="post_tags"]'
    assert border(relationship) == "dashed"
    assert border('th[data-m2m="post_tags"]') == "dashed"
    for column in ("m2m", "m2m-post_tags"):
        assert border(f'td[data-column="{column}"], td.col-{column}') != "dashed"
        assert border(f'th[data-column="{column}"]') != "dashed"
    # Both real columns are clamped like any long value, the relationship
    # is not
    expect(page.locator("table.rows-and-columns .long-value")).to_have_count(2)
    assert page.locator(f"{relationship} .long-value").count() == 0
    # Phone-sized cards: each cell is labelled with its own name
    page.set_viewport_size({"width": 390, "height": 800})
    labels = page.evaluate(
        """() => [...document.querySelectorAll('tr[data-row="1"] td')].map(
            td => getComputedStyle(td, '::before').content)"""
    )
    assert '"m2m"' in labels
    assert '"m2m-post_tags"' in labels
    assert '"tags (via post_tags)"' in labels
    assert page.locator(f"{relationship} .m2m-item").inner_text() == "red"


@pytest.fixture
def m2m_memberships_server(tmp_path):
    # A junction table with extra columns whose primary key is its own id,
    # with a unique index on the pair
    db_path = tmp_path / "teams.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
        create table users (id integer primary key, name text);
        create table teams (id integer primary key, name text);
        create table memberships (
            id integer primary key,
            user_id integer not null references users(id),
            team_id integer not null references teams(id),
            role text,
            unique (user_id, team_id)
        );
        insert into users values (1, 'ada');
        insert into teams values (1, 'red'), (2, 'blue');
        insert into memberships values (10, 1, 1, 'lead');
        """)
        conn.commit()
    finally:
        conn.close()
    config_path = tmp_path / "datasette.json"
    config_path.write_text(
        json.dumps(
            {
                "databases": {
                    "teams": {
                        "permissions": {
                            "insert-row": True,
                            "update-row": True,
                            "delete-row": True,
                        }
                    }
                }
            }
        )
    )
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            "--config",
            str(config_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@pytest.mark.playwright
def test_m2m_edit_dialog_unique_pair_junction_with_its_own_id(
    page, m2m_memberships_server
):
    server = m2m_memberships_server
    dialog = m2m_dialog(page, f"{server}teams/users/1")
    field = dialog.locator('.row-edit-m2m-field[data-m2m="memberships"]')
    chip = field.locator(".m2m-chip[data-key='1']")
    assert chip.locator(".m2m-chip-label").inner_text() == "red · lead"
    # Change the role of the existing link
    chip.locator(".m2m-chip-edit").click()
    form = field.locator(".m2m-chip-form")
    form.locator("input[name=role]").fill("owner")
    form.locator(".m2m-chip-form-done").click()
    # And add a link with a role
    field.locator(".m2m-editor-input").click()
    page.keyboard.type("blu")
    field.locator(".datasette-autocomplete-option").first.wait_for()
    page.keyboard.press("Enter")
    field.locator(".m2m-chip-form").wait_for()
    page.keyboard.type("guest")
    page.keyboard.press("Enter")
    with page.expect_navigation():
        dialog.locator(".row-edit-save").click()
    rows = httpx2.get(
        f"{server}teams/memberships.json",
        params={"_shape": "array", "_sort": "id"},
    ).json()
    assert [(r["id"], r["team_id"], r["role"]) for r in rows] == [
        (10, 1, "owner"),
        (11, 2, "guest"),
    ]


@pytest.mark.playwright
def test_set_label_column_dialog(page, datasette_server_set_label_column):
    from playwright.sync_api import expect

    server = datasette_server_set_label_column
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(server + "data/projects")
    page.locator("details.actions-menu-links summary").click()
    page.get_by_role("menuitem", name="Set label column for projects").click()
    dialog = page.locator("#set-label-column-dialog")
    expect(dialog).to_be_visible()
    # projects has label_column: title in its configuration
    expect(dialog.get_by_role("radio", name="Default")).to_be_checked()
    expect(dialog).to_contain_text("From the table configuration: title")
    expect(dialog.locator(".set-label-column-preview li").first).to_have_text(
        "Build Datasette"
    )
    # Build a template with the insert buttons and typing
    dialog.get_by_role("button", name="Insert {title}").click()
    page.keyboard.type(" #")
    dialog.get_by_role("button", name="Insert {id}").click()
    expect(dialog.get_by_role("radio", name="A template")).to_be_checked()
    expect(dialog.get_by_label("Label template")).to_have_value("{title} #{id}")
    expect(dialog.locator(".set-label-column-preview li").first).to_have_text(
        "Build Datasette #1"
    )
    # Columns inserted next to each other get a space between them, but
    # not after text that was typed between them
    dialog.get_by_label("Label template").fill("")
    dialog.get_by_role("button", name="Insert {title}").click()
    dialog.get_by_role("button", name="Insert {notes}").click()
    expect(dialog.get_by_label("Label template")).to_have_value("{title} {notes}")
    page.keyboard.type(".")
    dialog.get_by_role("button", name="Insert {id}").click()
    expect(dialog.get_by_label("Label template")).to_have_value("{title} {notes}.{id}")
    # Inserting just before a column adds the space after it instead
    page.keyboard.press("Home")
    dialog.get_by_role("button", name="Insert {score}").click()
    expect(dialog.get_by_label("Label template")).to_have_value(
        "{score} {title} {notes}.{id}"
    )
    # A literal }} is not a column
    dialog.get_by_label("Label template").fill("{{x}}")
    dialog.get_by_role("button", name="Insert {id}").click()
    expect(dialog.get_by_label("Label template")).to_have_value("{{x}}{id}")
    # A column that does not exist is reported next to the template
    dialog.get_by_label("Label template").fill("{nope}")
    expect(dialog.locator(".set-label-column-template-error")).to_have_text(
        "Column not found: nope"
    )
    dialog.get_by_label("Label template").fill("{title} #{id}")
    with page.expect_navigation():
        dialog.get_by_role("button", name="Save").click()
    current = page.evaluate("window._setLabelColumnData.current")
    assert current["label_template"] == "{title} #{id}"
    assert current["source"] == "saved"
    # Back to the configured label column
    page.locator("details.actions-menu-links summary").click()
    page.get_by_role("menuitem", name="Set label column for projects").click()
    expect(dialog.get_by_label("Label template")).to_have_value("{title} #{id}")
    dialog.get_by_role("radio", name="Default").check()
    with page.expect_navigation():
        dialog.get_by_role("button", name="Save").click()
    assert page.evaluate("window._setLabelColumnData.saved") is None
    assert page.evaluate("window._setLabelColumnData.current.label_column") == "title"
    assert page_errors == []


def _shown_columns(page):
    return page.evaluate("""() => Array.from(
        document.querySelectorAll("table.rows-and-columns thead th")
    ).map(th => th.dataset.colValue)""")


LAYOUT_KEY = "datasette:columns:/data/projects"


@pytest.mark.playwright
def test_chosen_columns_are_remembered(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    default = _shown_columns(page)
    assert default == ["id", "title", "metadata", "logo", "notes", "score"]
    # Nothing to reset yet
    open_column_chooser(page)
    dialog = page.locator("column-chooser dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("button", name="Reset to default")).to_be_hidden()
    # Untick three columns and apply
    for column in ("metadata", "logo", "notes"):
        dialog.locator(".drag-item", has_text=column).locator("input").uncheck()
    dialog.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(table_url + "?_col=title&_col=score")
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","score"]'
    )
    # A link to the table that says nothing about columns shows them again:
    # a row page's breadcrumbs, and with the page's other arguments kept
    page.goto(datasette_server + "data/projects/1")
    page.locator("p.crumbs a", has_text="projects").click()
    expect(page).to_have_url(table_url + "?_col=title&_col=score")
    assert _shown_columns(page) == ["id", "title", "score"]
    page.goto(table_url + "?_sort_desc=title")
    expect(page).to_have_url(table_url + "?_sort_desc=title&_col=title&_col=score")
    # Going back does not land on the URL that was replaced
    page.go_back()
    expect(page).to_have_url(table_url + "?_col=title&_col=score")


@pytest.mark.playwright
def test_links_with_columns_are_obeyed_and_not_remembered(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    page.evaluate(f'localStorage.setItem({LAYOUT_KEY!r}, \'["title","score"]\')')
    # Someone else's link: its columns, and the remembered ones are kept
    page.goto(table_url + "?_col=notes")
    expect(page).to_have_url(table_url + "?_col=notes")
    assert _shown_columns(page) == ["id", "notes"]
    page.goto(table_url + "?_nocol=notes")
    expect(page).to_have_url(table_url + "?_nocol=notes")
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","score"]'
    )


@pytest.mark.playwright
def test_remembered_columns_that_are_gone(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    # A column that no longer exists is dropped, not a 400 error
    page.evaluate(f'localStorage.setItem({LAYOUT_KEY!r}, \'["title","gone","score"]\')')
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_col=title&_col=score")
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","score"]'
    )
    # If none of them exist the table shows its default columns
    page.evaluate(f"localStorage.setItem({LAYOUT_KEY!r}, '[\"gone\"]')")
    page.goto(table_url)
    expect(page).to_have_url(table_url)
    assert len(_shown_columns(page)) == 6
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None


@pytest.mark.playwright
def test_reset_and_column_menu_update_remembered_columns(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    # "Hide this column" in the column menu is remembered too
    page.locator('th[data-column="notes"] .column-menu-trigger').click()
    panel = page.locator("#column-actions-menu")
    panel.get_by_role("menuitem", name="Hide this column", exact=True).click()
    expect(page).to_have_url(
        table_url + "?_col=title&_col=metadata&_col=logo&_col=score"
    )
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","metadata","logo","score"]'
    )
    # Reset to default forgets them
    open_column_chooser(page)
    dialog = page.locator("column-chooser dialog")
    dialog.get_by_role("button", name="Reset to default").click()
    expect(page).to_have_url(table_url)
    assert len(_shown_columns(page)) == 6
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None
    # ...and so does "Show all columns"
    page.evaluate(f"localStorage.setItem({LAYOUT_KEY!r}, '[\"title\"]')")
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_col=title")
    page.locator('th[data-column="title"] .column-menu-trigger').click()
    panel.get_by_role("menuitem", name="Show all columns", exact=True).click()
    expect(page).to_have_url(table_url)
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None


@pytest.mark.playwright
def test_hiding_a_column_does_not_load_the_page(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url + "?_size=1")
    page.evaluate("window.notReloaded = true")
    page.locator('th[data-column="notes"] .column-menu-trigger').click()
    page.locator("#column-actions-menu").get_by_role(
        "menuitem", name="Hide this column", exact=True
    ).click()
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)
    expect(page).to_have_url(
        table_url + "?_size=1&_col=title&_col=metadata&_col=logo&_col=score"
    )
    assert page.evaluate("window.notReloaded") is True
    # Every row lost its cell too
    assert page.evaluate("""() => Array.from(
        document.querySelectorAll("table.rows-and-columns tr")
    ).every(tr => tr.children.length === 5)""")
    # Links the server wrote with the old columns have the new ones
    sort = page.locator('th[data-column="title"] a')
    assert sort.get_attribute("href") == (
        "/data/projects?_size=1&_sort=title&_col=title&_col=metadata"
        "&_col=logo&_col=score"
    )
    sort.click()
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)
    expect(page.locator('th[data-column="title"]')).to_have_count(1)


@pytest.mark.playwright
def test_show_all_columns_after_hiding_one_in_place(page, datasette_server):
    # Starting from the default columns, the "Show all columns" link has no
    # columns in it, the same as the page as it loaded: it must not be given
    # the columns from after the change
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url + "?_size=1")
    panel = page.locator("#column-actions-menu")
    page.locator('th[data-column="notes"] .column-menu-trigger').click()
    panel.get_by_role("menuitem", name="Hide this column", exact=True).click()
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)
    page.locator('th[data-column="title"] .column-menu-trigger').click()
    panel.get_by_role("menuitem", name="Show all columns", exact=True).click()
    expect(page).to_have_url(table_url + "?_size=1")
    expect(page.locator('th[data-column="notes"]')).to_have_count(1)
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None


KNOWN_KEY = "datasette:columns-known:/data/projects"


@pytest.mark.playwright
def test_remembered_columns_show_columns_added_since(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    # Remembered when the table had no notes column: it was not hidden, it
    # was not there. metadata, logo and score were there, and were hidden
    page.evaluate(f"""() => {{
        localStorage.setItem({LAYOUT_KEY!r}, '["title"]');
        localStorage.setItem(
            {KNOWN_KEY!r}, '["id","title","metadata","logo","score"]'
        );
    }}""")
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_col=title&_col=notes")
    assert _shown_columns(page) == ["id", "title", "notes"]
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["title","notes"]'
    )
    # Hiding it now is remembered: it does not come back
    page.locator('th[data-column="notes"] .column-menu-trigger').click()
    page.locator("#column-actions-menu").get_by_role(
        "menuitem", name="Hide this column", exact=True
    ).click()
    expect(page.locator('th[data-column="notes"]')).to_have_count(0)
    page.goto(table_url)
    expect(page).to_have_url(table_url + "?_col=title")


@pytest.mark.playwright
def test_alter_table_with_chosen_columns(page, datasette_server):
    # Renaming a column that the URL lists must not reload onto a 400 error,
    # and a column that is added is shown
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.goto(table_url)
    page.locator('th[data-column="metadata"] .column-menu-trigger').click()
    page.locator("#column-actions-menu").get_by_role(
        "menuitem", name="Hide this column", exact=True
    ).click()
    expect(page).to_have_url(table_url + "?_col=title&_col=logo&_col=notes&_col=score")
    page.locator("details.actions-menu-links summary").click()
    page.locator('button[data-table-action="alter-table"]').click()
    dialog = page.locator("#table-alter-dialog")
    dialog.wait_for()
    names = dialog.locator(".table-alter-column-name")
    index = [names.nth(i).input_value() for i in range(names.count())].index("notes")
    names.nth(index).fill("remarks")
    dialog.locator(".table-alter-add-column").click()
    dialog.locator(".table-alter-column-name").last.fill("status")
    dialog.locator(".table-alter-save").click()
    dialog.locator(".table-alter-review").wait_for()
    dialog.locator(".table-alter-save").click()
    # The remembered columns, without the one that is gone and with the two
    # that are new
    expect(page).to_have_url(
        table_url + "?_col=title&_col=logo&_col=score&_col=remarks&_col=status"
    )
    assert _shown_columns(page) == ["id", "title", "logo", "score", "remarks", "status"]


def _drag_handle(page, column):
    return page.locator(f'th[data-column="{column}"] .column-drag-handle')


@pytest.mark.playwright
def test_drag_a_column_heading_to_move_and_hide(page, datasette_server):
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.set_viewport_size({"width": 1400, "height": 800})
    page.goto(table_url)
    page.evaluate("window.notReloaded = true")

    def centre(locator):
        box = locator.bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    # Drag notes to before title
    x, y = centre(_drag_handle(page, "notes"))
    target_x, _ = centre(page.locator('th[data-column="title"]'))
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 20, y, steps=2)
    page.mouse.move(target_x - 30, y, steps=8)
    expect(page.locator(".column-remove-zone.is-shown")).to_be_visible()
    page.mouse.up()
    expect(page).to_have_url(
        table_url + "?_col=notes&_col=title&_col=metadata&_col=logo&_col=score"
    )
    assert _shown_columns(page) == ["id", "notes", "title", "metadata", "logo", "score"]
    # Drop logo on the "Hide column" strip at the left of the window
    x, y = centre(_drag_handle(page, "logo"))
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 20, y, steps=2)
    page.mouse.move(20, y, steps=8)
    expect(page.locator(".column-remove-zone.is-active")).to_be_visible()
    page.mouse.up()
    expect(page.locator('th[data-column="logo"]')).to_have_count(0)
    expect(page).to_have_url(
        table_url + "?_col=notes&_col=title&_col=metadata&_col=score"
    )
    # Hold score and press D
    x, y = centre(_drag_handle(page, "score"))
    page.mouse.move(x, y)
    page.mouse.down()
    page.keyboard.press("d")
    page.mouse.up()
    expect(page.locator('th[data-column="score"]')).to_have_count(0)
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") == (
        '["notes","title","metadata"]'
    )
    assert page.evaluate("window.notReloaded") is True
    expect(page.locator(".column-remove-zone.is-shown")).to_have_count(0)


@pytest.mark.playwright
def test_clicking_a_drag_handle_near_the_left_edge_hides_nothing(
    page, datasette_server
):
    # A handle that is already over where the "Hide column" strip appears:
    # pressing and releasing it without moving is not a drop on the strip
    from playwright.sync_api import expect

    table_url = datasette_server + "data/projects"
    page.set_viewport_size({"width": 1400, "height": 800})
    page.goto(table_url)
    handle = _drag_handle(page, "title")
    handle.evaluate("""handle => {
        const wrapper = handle.closest(".table-wrapper");
        wrapper.style.width = "300px";
        wrapper.style.overflowX = "auto";
        wrapper.scrollLeft += handle.getBoundingClientRect().right - 60;
    }""")
    box = handle.bounding_box()
    assert box["x"] < 96
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.up()
    page.wait_for_timeout(400)
    expect(page.locator('th[data-column="title"]')).to_have_count(1)
    expect(page).to_have_url(table_url)
    assert page.evaluate(f"localStorage.getItem({LAYOUT_KEY!r})") is None


@pytest.fixture
def filter_values_server(tmp_path):
    db_path = tmp_path / "city.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript("""
            create table agencies (id integer primary key, name text);
            create table requests (
                id integer primary key,
                category text,
                reference text,
                agency_id integer references agencies(id)
            );
            create index requests_agency_id on requests(agency_id);
            insert into agencies values
                (1, 'Public Works'), (2, 'Parks'), (3, 'Unused');
            """)
        categories = ["Graffiti"] * 20 + ["Pothole"] * 15 + ["Tree"] * 5
        conn.executemany(
            "insert into requests (category, reference, agency_id) values (?, ?, ?)",
            [
                (category, f"REF-{i:03d}", 1 if i % 2 else 2)
                for i, category in enumerate(categories)
            ],
        )
        conn.commit()
    finally:
        conn.close()
    port = find_free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datasette",
            str(db_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        wait_for_server(process, url)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def filter_values_query(page):
    # The filter form also submits the sort order, ?_sort=id
    return [
        (key, value)
        for key, value in urllib.parse.parse_qsl(urllib.parse.urlparse(page.url).query)
        if key != "_sort"
    ]


@pytest.mark.playwright
def test_filter_form_suggests_column_values(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")
    options = row.locator(".datasette-autocomplete-option")
    wrapper = row.locator("datasette-autocomplete.filter-value-column-values")

    # A column with few values lists them all, most common first
    column.select_option("category")
    value.click()
    expect(options).to_have_text(["Graffiti 20", "Pothole 15", "Tree 5"])
    page.keyboard.type("po")
    expect(options).to_have_text(["Pothole 15"])
    page.keyboard.press("Enter")
    assert value.input_value() == "Pothole"

    # Only = and != suggest values
    op.select_option("contains")
    expect(wrapper).to_have_count(0)
    assert value.input_value() == "Pothole"
    assert value.get_attribute("name") == "_filter_value"
    assert value.get_attribute("role") is None
    op.select_option("not")
    expect(wrapper).to_have_count(1)

    # A column with many values lists nothing until something is typed
    column.select_option("reference")
    value.fill("")
    with page.expect_response(re.compile(r"/-/column-values\?column=reference")):
        value.click()
    expect(options).to_have_count(0)
    page.keyboard.type("REF-01")
    expect(options).to_have_count(10)
    expect(options.first).to_have_text("REF-010 1")
    page.keyboard.press("Escape")

    column.select_option("category")
    op.select_option("exact")
    value.fill("Tree")
    page.keyboard.press("Escape")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert filter_values_query(page) == [("category__exact", "Tree")]
    # The row for the filter in the URL suggests values too
    expect(
        page.locator(".filter-controls-row").first.locator(
            "datasette-autocomplete.filter-value-column-values"
        )
    ).to_have_count(1)


@pytest.mark.playwright
def test_filter_form_foreign_key_shows_label_and_submits_key(
    page, filter_values_server
):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")
    key = row.locator("input.filter-value-key")
    options = row.locator(".datasette-autocomplete-option")

    # A foreign key column searches the table it points at, and says how
    # many rows of this table point at each row
    column.select_option("agency_id")
    value.click()
    page.keyboard.type("par")
    expect(options).to_have_text(["Parks (2) 20"])
    page.keyboard.press("Enter")
    # The row is a pill, and its key is submitted
    assert filter_pill_labels(row) == ["Parks"]
    assert (value.input_value(), key.input_value()) == ("", "2")
    assert value.get_attribute("name") is None
    assert key.get_attribute("name") == "_filter_value"

    # Other operators compare the key, so the input holds it
    op.select_option("gt")
    assert value.input_value() == "2"
    assert value.get_attribute("name") == "_filter_value"
    assert key.count() == 0
    assert filter_pill_labels(row) == []
    # Back to =: a pill again
    op.select_option("exact")
    assert filter_pill_labels(row) == ["Parks"]
    assert key.input_value() == "2"

    # Text that matches nothing is not submitted
    value.fill("nothing like this")
    page.locator(".filters input[type=submit]").click()
    expect(row.locator(".filter-value-error")).to_contain_text(
        "No row matches “nothing like this”"
    )
    assert filter_values_query(page) == []

    # A label typed without choosing a suggestion is looked up
    value.fill("public works")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert filter_values_query(page) == [("agency_id__exact", "1")]
    # The row for the filter in the URL has a pill for its key, and so
    # does the sentence that describes the filters
    assert filter_pill_labels(row) == ["Public Works"]
    assert key.input_value() == "1"
    assert key.get_attribute("name") == "_filter_value_1"
    summary = page.locator(".table-summary-description")
    assert summary.inner_text() == "where agency_id = 1 Public Works sorted by id"
    assert summary.locator(".filter-pill-key").inner_text().strip() == "1"
    assert summary.locator(".filter-pill-label").inner_text() == "Public Works"

    # A key means nothing in another column
    column.select_option("category")
    assert value.input_value() == ""
    assert key.count() == 0
    assert value.get_attribute("name") == "_filter_value_1"


@pytest.mark.playwright
def test_filter_form_in_and_not_in_complete_a_list(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")
    key = row.locator("input.filter-value-key")
    options = row.locator(".datasette-autocomplete-option")
    submit = page.locator(".filters input[type=submit]")

    column.select_option("category")
    op.select_option("in")
    value.click()
    expect(options).to_have_text(["Graffiti 20", "Pothole 15", "Tree 5"])
    page.keyboard.type("po")
    expect(options).to_have_text(["Pothole 15"])
    page.keyboard.press("Enter")
    assert value.input_value() == "Pothole, "
    # The next item is completed, without values already in the list
    page.keyboard.press("ArrowDown")
    expect(options).to_have_text(["Graffiti 20", "Tree 5"])
    page.keyboard.type("tr")
    expect(options).to_have_text(["Tree 5"])
    page.keyboard.press("Enter")
    assert value.input_value() == "Pothole, Tree, "
    # The trailing comma is not submitted as an empty value
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("category__in", "Pothole,Tree")]
    expect(page.locator("table.rows-and-columns tbody tr")).to_have_count(20)

    # A list stays as it is when the operator changes to a single value
    op.select_option("exact")
    assert value.input_value() == "Pothole,Tree"
    expect(row.locator("datasette-autocomplete[multiple]")).to_have_count(0)

    # A foreign key column takes a list of rows, as pills
    column.select_option("agency_id")
    value.click()
    page.keyboard.type("par")
    expect(options).to_have_text(["Parks (2) 20"])
    page.keyboard.press("Enter")
    assert filter_pill_labels(row) == ["Parks"]
    op.select_option("notin")
    assert filter_pill_labels(row) == ["Parks"]
    assert key.get_attribute("name") == "_filter_value_1"
    value.click()
    page.keyboard.type("unu")
    expect(options).to_have_text(["Unused (3) 0"])
    page.keyboard.press("Enter")
    assert filter_pill_labels(row) == ["Parks", "Unused"]
    assert (value.input_value(), key.input_value()) == ("", "2,3")
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("agency_id__notin", "2,3")]
    expect(page.locator("table.rows-and-columns tbody tr")).to_have_count(20)
    assert filter_pill_labels(row) == ["Parks", "Unused"]
    summary = page.locator(".table-summary-description")
    assert summary.inner_text() == (
        "where agency_id not in 2 Parks 3 Unused sorted by id"
    )


@pytest.mark.playwright
def test_filter_form_value_input_suits_the_operator(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")
    date = row.locator(".filter-value-date")
    submit = page.locator(".filters input[type=submit]")

    column.select_option("reference")
    expect(date).to_have_count(0)
    # "date" is typed as yyyy-mm-dd, with a button for the browser's date
    # picker, which would show the date in the browser's own format
    op.select_option("date")
    expect(date).to_have_count(1)
    assert value.get_attribute("type") == "text"
    assert value.get_attribute("placeholder") == "yyyy-mm-dd"
    expect(date.get_by_role("button", name="Choose a date")).to_be_visible()
    # Choosing a day in the picker writes it in the box
    date.locator("input.filter-date-picker").evaluate("""(picker) => {
        picker.value = "2024-01-02";
        picker.dispatchEvent(new Event("change", { bubbles: true }));
    }""")
    assert value.input_value() == "2024-01-02"
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("reference__date", "2024-01-02")]
    expect(date).to_have_count(1)
    assert value.input_value() == "2024-01-02"
    op.select_option("contains")
    expect(date).to_have_count(0)
    assert value.get_attribute("placeholder") is None

    # Operators that take no value have no input
    op.select_option("notnull__1")
    expect(value).to_be_hidden()
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("reference__notnull", "1")]
    expect(value).to_be_hidden()
    op.select_option("exact")
    expect(value).to_be_visible()


@pytest.mark.playwright
def test_filter_form_apply_button_is_quiet_until_something_changes(
    page, filter_values_server
):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests?agency_id=2")
    form = page.locator("form.filters")
    unchanged = re.compile(r"\bfilters-unchanged\b")
    row = page.locator(".filter-controls-row").first
    value = row.locator("input.filter-value")
    blank = page.locator(".filter-controls-row").last

    # The pill that stands for the key is not a change
    assert filter_pill_labels(row) == ["Parks"]
    expect(form).to_have_class(unchanged)

    # A new filter is a change once it has a value
    blank.locator("select").first.select_option("category")
    expect(form).to_have_class(unchanged)
    blank.locator("input.filter-value").fill("Tree")
    expect(form).not_to_have_class(unchanged)
    blank.locator("input.filter-value").fill("")
    expect(form).to_have_class(unchanged)
    # ...or straight away, if its operator takes no value
    blank.locator(".filter-op select").select_option("isnull__1")
    expect(form).not_to_have_class(unchanged)
    blank.locator("select").first.select_option("")
    expect(form).to_have_class(unchanged)

    value.fill("Public")
    expect(form).not_to_have_class(unchanged)
    value.fill("")
    expect(form).to_have_class(unchanged)
    page.keyboard.press("Escape")

    page.locator("input[name=_sort_by_desc]").check()
    expect(form).not_to_have_class(unchanged)
    page.locator("input[name=_sort_by_desc]").uncheck()
    expect(form).to_have_class(unchanged)

    row.locator(".filter-row-remove").click()
    expect(form).not_to_have_class(unchanged)


@pytest.mark.playwright
def test_filter_form_apply_button_counts_rows(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/requests?agency_id=2")
    submit = page.locator(".filters input[type=submit]")
    blank = page.locator(".filter-controls-row").last
    expect(submit).to_have_value("Apply filters")

    # 20 rows have agency 2, 10 of them are Graffiti
    blank.locator("select").first.select_option("category")
    blank.locator("input.filter-value").fill("Graffiti")
    expect(submit).to_have_value("Apply filters · 10 rows")
    blank.locator(".filter-op select").select_option("not")
    expect(submit).to_have_value("Apply filters · 10 rows")
    blank.locator(".filter-op select").select_option("isnull__1")
    expect(submit).to_have_value("Apply filters · 0 rows")
    blank.locator(".filter-op select").select_option("in")
    blank.locator("input.filter-value").fill("Graffiti, Tree, ")
    expect(submit).to_have_value("Apply filters · 12 rows")
    page.keyboard.press("Escape")

    # Back to the filters on the page: nothing to apply, so no count
    blank.locator("select").first.select_option("")
    expect(submit).to_have_value("Apply filters")

    # The count is the number of rows the button leads to
    first = page.locator(".filter-controls-row").first
    first.locator(".filter-op select").select_option("not")
    expect(submit).to_have_value("Apply filters · 20 rows")
    with page.expect_navigation():
        submit.click()
    assert filter_values_query(page) == [("agency_id__not", "2")]
    expect(page.locator("table.rows-and-columns tbody tr")).to_have_count(20)
    expect(page.locator(".filters input[type=submit]")).to_have_value("Apply filters")


@pytest.mark.playwright
def test_filter_form_suggestions_count_rows_the_other_filters_leave(
    page, filter_values_server
):
    from playwright.sync_api import expect

    # 5 rows are Tree: 3 for agency 1 and 2 for agency 2
    page.goto(f"{filter_values_server}city/requests?category=Tree")
    blank = page.locator(".filter-controls-row").last
    options = blank.locator(".datasette-autocomplete-option")
    blank.locator("select").first.select_option("agency_id")
    blank.locator("input.filter-value").click()
    expect(options.filter(has_text="Public Works (1)")).to_have_text(
        "Public Works (1) 3"
    )
    expect(options.filter(has_text="Parks (2)")).to_have_text("Parks (2) 2")
    page.keyboard.press("Escape")
    # A filter that has not been applied yet counts too
    first = page.locator(".filter-controls-row").first
    first.locator("input.filter-value").fill("Graffiti")
    page.keyboard.press("Escape")
    blank.locator("input.filter-value").click()
    page.keyboard.type("par")
    expect(options).to_have_text(["Parks (2) 10"])
    page.keyboard.press("Enter")

    # The values of a column are counted the same way, without that
    # column's own filter
    first.locator("input.filter-value").fill("")
    first.locator("input.filter-value").click()
    expect(first.locator(".datasette-autocomplete-option")).to_have_text(
        ["Graffiti 10", "Pothole 8", "Tree 2"]
    )


@pytest.mark.playwright
def test_filter_form_tables_that_link_here(page, filter_values_server):
    from playwright.sync_api import expect

    page.goto(f"{filter_values_server}city/agencies")
    row = page.locator(".filter-controls-row").first
    column = row.locator("select").first
    op = row.locator(".filter-op select")
    value = row.locator("input.filter-value")

    # The same words as the heading of the column for those rows
    assert column.locator(
        'optgroup[label="Tables that link here"] option'
    ).all_inner_texts() == ["requests (where agency_id = this)"]
    column.select_option("_ref.requests.agency_id")
    # The filter form's JavaScript is loaded when the form is first used
    expect(op.locator("option")).to_have_text(["has any", "has none"])
    # There is no value to type, and nothing to suggest: a note says what
    # the filter means instead
    expect(value).to_be_hidden()
    assert row.locator("datasette-autocomplete").count() == 0
    note = row.locator(".filter-value-note")
    expect(note).to_have_text("agencies with at least one row in requests")

    op.select_option(label="has none")
    expect(note).to_have_text("agencies with no rows in requests")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert filter_values_query(page) == [("_ref.requests.agency_id", "0")]
    assert page.locator("table.rows-and-columns tbody tr").count() == 1
    # The filter in the URL is a row of the form
    assert column.input_value() == "_ref.requests.agency_id"
    assert op.input_value() == "exact__0"
    expect(value).to_be_hidden()

    op.select_option(label="has any")
    with page.expect_navigation():
        page.locator(".filters input[type=submit]").click()
    assert filter_values_query(page) == [("_ref.requests.agency_id", "1")]
    assert page.locator("table.rows-and-columns tbody tr").count() == 2

    # Back to a column: its operators and a value to type
    column.select_option("name")
    assert "contains" in op.locator("option").all_inner_texts()
    assert op.input_value() == "exact"
    expect(value).to_be_visible()
    assert value.input_value() == ""
