"""Helper functions shared by the Playwright tests in this directory.

Nothing here imports Playwright at module level, so these tests can be
collected (and skipped) without the playwright dependency group installed.
"""

import base64
import json
import socket
import subprocess
import sys
import time
import urllib.parse

import httpx2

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


def start_datasette_server(tmp_path, data_permissions=None):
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
        create table related_notes (
            id integer primary key,
            project_id integer references projects(id) default 7,
            other_project_id integer references projects(id),
            prior_id integer references related_notes(id),
            title text not null
        );
        create table related_large_keys (
            id integer primary key,
            large_project_id references projects(id)
        );
        create table variant_parents (id integer primary key, name text, code unique);
        create table variant_notes (
            id integer primary key,
            parent_code references variant_parents(code),
            metadata blob default X'12'
        );
        insert into variant_parents values
            (1, 'Integer', 1), (2, 'Text', '1'), (3, 'Real', 1.5),
            (4, 'Blob', X'0A'), (5, 'Null', null), (6, 'Integral real', 2.0);
        create table variant_pk_parents (code primary key, name text);
        create table variant_pk_notes (
            id integer primary key,
            parent_code references variant_pk_parents(code)
        );
        insert into variant_pk_parents values
            (1, 'Integer key'), ('1', 'Text key'), (2.0, 'Real key');
        create table related_read_only (
            project_id integer references projects(id)
        );
        create table note_tags (id integer primary key, label text);
        create table related_note_tags (
            note_id integer references related_notes(id),
            tag_id integer references note_tags(id),
            primary key (note_id, tag_id)
        );
        insert into note_tags values (1, 'Important');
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
                            "related_read_only": {
                                "permissions": {"insert-row": False},
                            },
                            "note_tags": {"label_column": "label"},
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


def large_csv(rows, header="name,score,note"):
    # More than the 1MB that is put in the textarea
    padding = "x" * 100
    lines = [header] + rows(padding)
    content = "\n".join(lines) + "\n"
    assert len(content) > 1024 * 1024
    return content.encode("utf-8")


def data_query(datasette_server, sql):
    response = httpx2.get(
        f"{datasette_server}data/-/query.json",
        params={"sql": sql, "_shape": "arrays"},
    )
    response.raise_for_status()
    return response.json()["rows"]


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


def m2m_dialog(page, url):
    page.goto(url)
    page.locator(".row-page-actions summary").first.click()
    page.locator('button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    dialog.locator(".m2m-chip").first.wait_for()
    return dialog


def m2m_sql(server, sql):
    return httpx2.get(
        f"{server}m2m/-/query.json",
        params={"sql": sql, "_shape": "arrays"},
    ).json()["rows"]


def m2m_posts(page):
    posted = []
    page.on(
        "request",
        lambda request: request.method == "POST"
        and posted.append(urllib.parse.urlparse(request.url).path),
    )
    return posted


def filter_pill_labels(row):
    "The pills in a filter row's value box"
    return row.locator(".filter-value-pill-label").all_inner_texts()


def expect(locator):
    from playwright.sync_api import expect

    return expect(locator)
