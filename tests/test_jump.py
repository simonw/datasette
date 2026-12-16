import pytest
import pytest_asyncio

from datasette import hookimpl
from datasette.app import Datasette
from datasette.jump import JumpSQL
from datasette.plugins import pm
from datasette.views.special import JumpView


@pytest_asyncio.fixture
async def ds_for_jump():
    ds = Datasette(
        config={
            "databases": {
                "content": {
                    "allow": {"id": "*"},
                    "tables": {
                        "articles": {"allow": {"id": "editor"}},
                        "comments": {"allow": True},
                    },
                    "queries": {
                        "recent_comments": {
                            "sql": "select * from comments",
                            "allow": {"id": "*"},
                            "title": "Recent comments",
                        },
                        "release_notes": {
                            "sql": "select 1",
                            "allow": {"id": "*"},
                            "title": "Recent Datasette releases",
                        },
                        "editor_report": {
                            "sql": "select * from articles",
                            "allow": {"id": "editor"},
                        },
                    },
                },
                "private": {
                    "allow": False,
                    "queries": {
                        "private_report": "select 1",
                    },
                },
            }
        }
    )
    await ds.invoke_startup()

    content_db = ds.add_memory_database("jump_test_content", name="content")
    await content_db.execute_write(
        "CREATE TABLE IF NOT EXISTS articles (id INTEGER PRIMARY KEY, title TEXT)"
    )
    await content_db.execute_write(
        "CREATE TABLE IF NOT EXISTS comments (id INTEGER PRIMARY KEY, body TEXT)"
    )
    await content_db.execute_write(
        "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT)"
    )
    await content_db.execute_write(
        "CREATE VIEW IF NOT EXISTS comment_summary AS SELECT body FROM comments"
    )

    private_db = ds.add_memory_database("jump_test_private", name="private")
    await private_db.execute_write(
        "CREATE TABLE IF NOT EXISTS secrets (id INTEGER PRIMARY KEY, data TEXT)"
    )

    public_db = ds.add_memory_database("jump_test_public", name="public")
    await public_db.execute_write(
        "CREATE TABLE IF NOT EXISTS articles (id INTEGER PRIMARY KEY, content TEXT)"
    )

    await ds._refresh_schemas()
    return ds


async def test_jump_homepage_and_paths_with_base_url():
    ds = Datasette(settings={"base_url": "/demo/"})
    db = ds.add_memory_database("jump_routes", name="news room", route="my news")
    await db.execute_write('CREATE TABLE "posts/tags" (id INTEGER)')
    await ds.invoke_startup()
    await ds._refresh_schemas()

    # A bare slash is reserved for the homepage, even if an item contains "/".
    for args in ("q=/", "q=home", "type=instance"):
        response = await ds.client.get(f"/-/jump.json?{args}")
        assert response.json()["matches"] == [
            {
                "type": "instance",
                "name": "Homepage",
                "url": "/demo/",
                "description": None,
            }
        ]
    for args in ("type=table", "database=news+room"):
        response = await ds.client.get(f"/-/jump.json?q=/&{args}")
        assert response.json()["matches"] == []

    # Search by raw names, then navigate using the mounted, encoded route.
    response = await ds.client.get("/-/jump.json?q=/news+room&type=database")
    assert [m["url"] for m in response.json()["matches"]] == ["/demo/my+news"]
    for q in ("posts/tags", "/news room/posts/tags"):
        response = await ds.client.get("/-/jump.json", params={"q": q})
        assert [m["url"] for m in response.json()["matches"]] == [
            "/demo/my+news/posts~2Ftags"
        ]


async def test_jump_homepage_requires_view_instance():
    ds = Datasette(config={"allow": {"id": "reader"}})
    await ds.invoke_startup()
    for q in ("/", "home"):
        response = await ds.client.get(f"/-/jump.json?q={q}")
        assert response.json()["matches"] == []


@pytest.mark.parametrize(
    "q,expected",
    (
        ("/content/comm", ["/content/comments", "/content/comment_summary"]),
        ("content/comm", ["/content/comments", "/content/comment_summary"]),
        ("/content/recent_", ["/content/recent_comments"]),
        ("/content/comm_nts", []),  # _ is literal in paths
        ("/content/articles", []),  # only visible to the editor
        ("/private/", []),
    ),
)
async def test_jump_searches_paths(ds_for_jump, q, expected):
    response = await ds_for_jump.client.get(
        "/-/jump.json", params={"q": q}, actor={"id": "user"}
    )
    assert [m["url"] for m in response.json()["matches"]] == expected


async def test_jump_ranks_paths_before_limit(ds_for_jump):
    class JumpPlugin:
        @hookimpl
        def jump_items_sql(self):
            return [
                JumpSQL.menu_item(
                    label="All projects", url="/-/directory", search_path="/projects"
                ),
                JumpSQL.menu_item(label="New project", url="/projects/new"),
                # Six-column fragments fall back to their literal URL. The
                # shorter labels would otherwise crowd out both top hits.
                JumpSQL(sql="""
                    WITH RECURSIVE ids(id) AS (
                        SELECT 1 UNION ALL SELECT id + 1 FROM ids WHERE id < 110
                    )
                    SELECT 'menu' AS type, '#' || id AS label, NULL AS description,
                        '/team/projects/' || id AS url, '' AS search_text,
                        NULL AS display_name
                    FROM ids
                """),
            ]

    pm.register(JumpPlugin(), name="test-jump-paths")
    try:
        response = await ds_for_jump.client.get("/-/jump.json?q=/projects")
    finally:
        pm.unregister(name="test-jump-paths")
    data = response.json()
    assert data["truncated"] is True
    assert [m["url"] for m in data["matches"][:2]] == ["/-/directory", "/projects/new"]
    assert data["matches"][2]["url"].startswith("/team/projects/")


async def test_jump_searches_tables_databases_views_and_stored_queries(ds_for_jump):
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=content", actor={"id": "user"}
    )
    assert response.status_code == 200
    data = response.json()

    matches_by_type_and_name = {
        (match["type"], match["name"]): match for match in data["matches"]
    }
    assert ("database", "content") in matches_by_type_and_name
    assert ("table", "content: comments") in matches_by_type_and_name
    assert ("view", "content: comment_summary") in matches_by_type_and_name
    assert ("query", "content: recent_comments") in matches_by_type_and_name
    assert matches_by_type_and_name[("database", "content")]["url"] == "/content"
    assert (
        matches_by_type_and_name[("query", "content: recent_comments")]["url"]
        == "/content/recent_comments"
    )


@pytest.mark.parametrize(
    "type_args,expected_types",
    (
        ("", {"database", "table", "view", "query"}),
        ("&type=table", {"table"}),
        ("&type=table&type=database", {"table", "database"}),
        ("&type=view&type=query", {"view", "query"}),
        ("&type=nonexistent", set()),
    ),
)
async def test_jump_filter_by_type(ds_for_jump, type_args, expected_types):
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=content" + type_args, actor={"id": "user"}
    )
    assert response.status_code == 200
    types = {match["type"] for match in response.json()["matches"]}
    assert types == expected_types


async def test_jump_includes_url_fields(ds_for_jump):
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=comment", actor={"id": "user"}
    )
    assert response.status_code == 200
    matches = {match["name"]: match for match in response.json()["matches"]}
    assert matches["content: comments"] == {
        "name": "content: comments",
        "url": "/content/comments",
        "type": "table",
        "description": None,
        "database": "content",
        "table": "comments",
    }
    assert matches["content: comment_summary"]["table"] == "comment_summary"
    assert matches["content: recent_comments"] == {
        "name": "content: recent_comments",
        "display_name": "Recent comments",
        "url": "/content/recent_comments",
        "type": "query",
        "description": None,
        "database": "content",
        "query": "recent_comments",
    }
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=content&type=database", actor={"id": "user"}
    )
    assert response.json()["matches"] == [
        {
            "name": "content",
            "url": "/content",
            "type": "database",
            "description": None,
            "database": "content",
        }
    ]


async def test_jump_excludes_hidden_tables(ds_for_jump):
    content_db = ds_for_jump.get_database("content")
    await content_db.execute_write(
        "CREATE VIRTUAL TABLE IF NOT EXISTS comments_fts USING fts5(body)"
    )
    await ds_for_jump._refresh_schemas()
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=comments_fts", actor={"id": "user"}
    )
    assert response.status_code == 200
    # The FTS shadow tables such as comments_fts_data are hidden
    assert [match["name"] for match in response.json()["matches"]] == [
        "content: comments_fts"
    ]


async def test_jump_excludes_tables_hidden_in_config():
    ds = Datasette(
        config={"databases": {"data": {"tables": {"secret_stuff": {"hidden": True}}}}}
    )
    db = ds.add_memory_database("jump_test_hidden_config", name="data")
    await db.execute_write("CREATE TABLE IF NOT EXISTS secret_stuff (id INTEGER)")
    await db.execute_write("CREATE TABLE IF NOT EXISTS visible_stuff (id INTEGER)")
    await ds.invoke_startup()
    await ds._refresh_schemas()
    response = await ds.client.get("/-/jump.json?q=stuff")
    assert [match["name"] for match in response.json()["matches"]] == [
        "data: visible_stuff"
    ]


async def test_jump_uses_stored_query_names_not_titles(ds_for_jump):
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=datasette", actor={"id": "user"}
    )
    assert response.status_code == 200
    assert response.json()["matches"] == []

    response = await ds_for_jump.client.get(
        "/-/jump.json?q=release", actor={"id": "user"}
    )
    assert response.status_code == 200
    assert response.json()["matches"] == [
        {
            "name": "content: release_notes",
            "display_name": "Recent Datasette releases",
            "url": "/content/release_notes",
            "type": "query",
            "description": None,
            "database": "content",
            "query": "release_notes",
        }
    ]


async def test_jump_respects_resource_permissions(ds_for_jump):
    regular = await ds_for_jump.client.get(
        "/-/jump.json?q=articles", actor={"id": "regular"}
    )
    editor = await ds_for_jump.client.get(
        "/-/jump.json?q=articles", actor={"id": "editor"}
    )
    private = await ds_for_jump.client.get(
        "/-/jump.json?q=secrets", actor={"id": "editor"}
    )

    assert {match["name"] for match in regular.json()["matches"]} == {
        "public: articles"
    }
    assert {match["name"] for match in editor.json()["matches"]} == {
        "content: articles",
        "public: articles",
    }
    assert private.json()["matches"] == []


async def test_jump_sql_menu_item_helper(ds_for_jump):
    assert JumpSQL("SELECT 1").database is None
    assert JumpSQL("SELECT 1", database="content").database == "content"
    assert JumpSQL("SELECT 1", None, "content").database == "content"

    fragment = JumpSQL.menu_item(
        label="Plugin dashboard",
        url="/-/plugin-dashboard",
        description="Plugin tool",
        search_text="dashboard plugin",
        display_name="Plugin Dashboard",
        item_type="plugin",
    )
    result = await ds_for_jump.get_internal_database().execute(
        fragment.sql, fragment.params
    )
    assert dict(result.first()) == {
        "type": "plugin",
        "label": "Plugin dashboard",
        "description": "Plugin tool",
        "url": "/-/plugin-dashboard",
        "search_text": "dashboard plugin",
        "display_name": "Plugin Dashboard",
    }


async def test_debug_menu_items_are_in_jump_for_debug_menu_permission():
    ds = Datasette(
        config={
            "permissions": {
                "debug-menu": {"id": "debugger"},
            }
        }
    )
    await ds.invoke_startup()
    response = await ds.client.get("/-/jump.json?q=debug", actor={"id": "debugger"})
    assert response.status_code == 200
    debug_matches = [
        match for match in response.json()["matches"] if match["type"] == "debug"
    ]
    assert {match["name"]: match["url"] for match in debug_matches} == {
        "Databases": "/-/databases",
        "Installed plugins": "/-/plugins",
        "Version info": "/-/versions",
        "Settings": "/-/settings",
        "Debug permissions": "/-/permissions",
        "Debug messages": "/-/messages",
        "Debug allow rules": "/-/allow-debug",
        "Debug autocomplete": "/-/debug/autocomplete",
        "Debug threads": "/-/threads",
        "Debug actor": "/-/actor",
        "Pattern portfolio": "/-/patterns",
    }
    descriptions_by_name = {
        match["name"]: match["description"] for match in debug_matches
    }
    assert all(descriptions_by_name.values())
    assert descriptions_by_name["Databases"] == (
        "List of databases known to this Datasette instance."
    )
    response = await ds.client.get(
        "/-/jump.json?q=/-/plugins", actor={"id": "debugger"}
    )
    assert [m["name"] for m in response.json()["matches"]] == ["Installed plugins"]


async def test_debug_menu_items_are_hidden_without_debug_menu_permission():
    ds = Datasette()
    await ds.invoke_startup()
    response = await ds.client.get("/-/jump.json?q=debug", actor={"id": "regular"})
    assert response.status_code == 200
    assert [
        match for match in response.json()["matches"] if match["type"] == "debug"
    ] == []


async def test_jump_uses_plugin_sql_with_namespaced_parameters(ds_for_jump):
    class JumpPlugin:
        @hookimpl
        def jump_items_sql(self, datasette, actor, request):
            return JumpSQL(
                sql="""
                SELECT
                    'plugin' AS type,
                    'plugin-dashboard: ' || :actor_id AS label,
                    'Plugin supplied item' AS description,
                    '/-/plugin-dashboard' AS url,
                    'plugin dashboard ' || :actor_id AS search_text,
                    'Plugin dashboard for ' || :actor_id AS display_name
                """,
                params={"actor_id": actor["id"] if actor else "anonymous"},
            )

    plugin = JumpPlugin()
    pm.register(plugin, name="test-jump-plugin")
    try:
        response = await ds_for_jump.client.get(
            "/-/jump.json?q=dashboard", actor={"id": "alice"}
        )
    finally:
        pm.unregister(name="test-jump-plugin")

    assert response.status_code == 200
    plugin_matches = [
        match for match in response.json()["matches"] if match["type"] == "plugin"
    ]
    assert plugin_matches == [
        {
            "name": "plugin-dashboard: alice",
            "display_name": "Plugin dashboard for alice",
            "url": "/-/plugin-dashboard",
            "type": "plugin",
            "description": "Plugin supplied item",
        }
    ]


async def test_jump_sql_unions_fragments_by_database(ds_for_jump, monkeypatch):
    class JumpPlugin:
        @hookimpl
        def jump_items_sql(self, datasette, actor, request):
            return [
                JumpSQL(sql="""
                    SELECT
                        'plugin' AS type,
                        'first-unioned-item' AS label,
                        NULL AS description,
                        '/-/first-unioned-item' AS url,
                        'unioned item' AS search_text,
                        NULL AS display_name
                    """),
                JumpSQL(sql="""
                    SELECT
                        'plugin' AS type,
                        'second-unioned-item' AS label,
                        NULL AS description,
                        '/-/second-unioned-item' AS url,
                        'unioned item' AS search_text,
                        NULL AS display_name
                    """),
                JumpSQL(
                    """
                    SELECT
                        'plugin' AS type,
                        'content-first-unioned-item' AS label,
                        NULL AS description,
                        '/-/content-first-unioned-item' AS url,
                        'unioned item' AS search_text,
                        NULL AS display_name
                    """,
                    None,
                    "content",
                ),
                JumpSQL(
                    database="content",
                    sql="""
                    SELECT
                        'plugin' AS type,
                        'content-second-unioned-item' AS label,
                        NULL AS description,
                        '/-/content-second-unioned-item' AS url,
                        'unioned item' AS search_text,
                        NULL AS display_name
                    """,
                ),
            ]

    internal_db = ds_for_jump.get_internal_database()
    original_execute = internal_db.execute
    internal_jump_query_sql = []

    async def internal_execute_with_recording(sql, *args, **kwargs):
        if "unioned-item" in sql:
            internal_jump_query_sql.append(sql)
        return await original_execute(sql, *args, **kwargs)

    monkeypatch.setattr(internal_db, "execute", internal_execute_with_recording)

    content_db = ds_for_jump.get_database("content")
    original_content_execute = content_db.execute
    content_jump_query_sql = []

    async def content_execute_with_recording(sql, *args, **kwargs):
        if "unioned-item" in sql:
            content_jump_query_sql.append(sql)
        return await original_content_execute(sql, *args, **kwargs)

    monkeypatch.setattr(content_db, "execute", content_execute_with_recording)

    plugin = JumpPlugin()
    pm.register(plugin, name="test-jump-union-plugin")
    try:
        response = await ds_for_jump.client.get(
            "/-/jump.json?q=unioned", actor={"id": "alice"}
        )
    finally:
        pm.unregister(name="test-jump-union-plugin")

    assert response.status_code == 200
    assert len(internal_jump_query_sql) == 1
    assert " UNION ALL " in internal_jump_query_sql[0]
    assert len(content_jump_query_sql) == 1
    assert " UNION ALL " in content_jump_query_sql[0]
    assert {match["name"] for match in response.json()["matches"]} == {
        "content-first-unioned-item",
        "content-second-unioned-item",
        "first-unioned-item",
        "second-unioned-item",
    }


@pytest.mark.parametrize("q", ("named+database", "/discussion/1001"))
async def test_jump_sql_can_query_named_database(ds_for_jump, q):
    content_db = ds_for_jump.get_database("content")
    await content_db.execute_write(
        "INSERT INTO comments (id, body) VALUES (1001, 'Named database jump target')"
    )

    class JumpPlugin:
        @hookimpl
        def jump_items_sql(self, datasette, actor, request):
            return JumpSQL(
                database="content",
                has_search_path=True,
                sql="""
                SELECT
                    'comment' AS type,
                    body AS label,
                    'Comment from content database' AS description,
                    json_object(
                        'method', 'table',
                        'database', 'content',
                        'table', 'comments'
                    ) AS url,
                    body AS search_text,
                    body AS display_name,
                    '/discussion/' || id AS search_path
                FROM comments
                WHERE id = :comment_id
                """,
                params={"comment_id": 1001},
            )

    plugin = JumpPlugin()
    pm.register(plugin, name="test-jump-content-db-plugin")
    try:
        response = await ds_for_jump.client.get(
            f"/-/jump.json?q={q}", actor={"id": "alice"}
        )
    finally:
        pm.unregister(name="test-jump-content-db-plugin")

    assert response.status_code == 200
    plugin_matches = [
        match for match in response.json()["matches"] if match["type"] == "comment"
    ]
    assert plugin_matches == [
        {
            "name": "Named database jump target",
            "display_name": "Named database jump target",
            "url": "/content/comments",
            "type": "comment",
            "description": "Comment from content database",
            "database": "content",
            "table": "comments",
        }
    ]


@pytest.mark.parametrize("q", ("descriptor", "comments/all"))
async def test_jump_resolves_url_descriptors_from_sql(ds_for_jump, q):
    class JumpPlugin:
        @hookimpl
        def jump_items_sql(self, datasette, actor, request):
            return JumpSQL(sql="""
                SELECT
                    'plugin' AS type,
                    'Table descriptor' AS label,
                    NULL AS description,
                    json_object(
                        'method', 'table',
                        'database', 'content',
                        'table', 'comments'
                    ) AS url,
                    'table descriptor comments/all' AS search_text,
                    NULL AS display_name
                """)

    plugin = JumpPlugin()
    pm.register(plugin, name="test-jump-url-descriptor-plugin")
    try:
        response = await ds_for_jump.client.get(
            f"/-/jump.json?q={q}", actor={"id": "alice"}
        )
    finally:
        pm.unregister(name="test-jump-url-descriptor-plugin")

    assert response.status_code == 200
    plugin_matches = [
        match for match in response.json()["matches"] if match["type"] == "plugin"
    ]
    assert plugin_matches == [
        {
            "name": "Table descriptor",
            "url": "/content/comments",
            "type": "plugin",
            "description": None,
            "database": "content",
            "table": "comments",
        }
    ]


async def test_jump_url_descriptor_errors(ds_for_jump):
    view = JumpView(ds_for_jump)
    with pytest.raises(AttributeError):
        view._resolve_url('{"method": "not_a_url_method"}')
    with pytest.raises(TypeError):
        view._resolve_url(
            '{"method": "table", "database_name": "content", "table_name": "comments"}'
        )


async def test_tables_endpoint_removed(ds_for_jump):
    response = await ds_for_jump.client.get("/-/tables.json")
    assert response.status_code == 404


@pytest.mark.parametrize(
    "args,expected",
    (
        # Every item belonging to the database: itself, tables, views, queries
        (
            "",
            {
                "content",
                "content: articles",
                "content: comments",
                "content: users",
                "content: comment_summary",
                "content: recent_comments",
                "content: release_notes",
                "content: editor_report",
            },
        ),
        (
            "&q=comment",
            {
                "content: comments",
                "content: comment_summary",
                "content: recent_comments",
            },
        ),
        ("&type=table", {"content: articles", "content: comments", "content: users"}),
        ("&q=comment&type=table", {"content: comments"}),
        ("&q=/content/comm&type=view", {"content: comment_summary"}),
        ("&q=/public/articles", set()),
        (
            "&type=table&type=database",
            {"content", "content: articles", "content: comments", "content: users"},
        ),
        ("&q=nothing-matches-this", set()),
    ),
)
async def test_jump_filter_by_database(ds_for_jump, args, expected):
    response = await ds_for_jump.client.get(
        "/-/jump.json?database=content" + args, actor={"id": "editor"}
    )
    assert response.status_code == 200
    matches = response.json()["matches"]
    assert {match["name"] for match in matches} == expected
    assert {match["database"] for match in matches} <= {"content"}


async def test_jump_filter_by_database_same_table_name_in_two_databases(ds_for_jump):
    for database, expected in (
        ("content", ["content: articles"]),
        ("public", ["public: articles"]),
    ):
        response = await ds_for_jump.client.get(
            f"/-/jump.json?q=articles&type=table&database={database}",
            actor={"id": "editor"},
        )
        assert [match["name"] for match in response.json()["matches"]] == expected
        assert response.json()["matches"][0]["table"] == "articles"
    # Repeating ?database= includes items from each of those databases
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=articles&type=table&database=content&database=public",
        actor={"id": "editor"},
    )
    assert {match["name"] for match in response.json()["matches"]} == {
        "content: articles",
        "public: articles",
    }


async def test_jump_filter_by_database_respects_permissions(ds_for_jump):
    # "regular" cannot view content: articles
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=articles&database=content", actor={"id": "regular"}
    )
    assert response.json()["matches"] == []
    # Nobody can view the private database or its tables
    for q in ("", "secrets"):
        response = await ds_for_jump.client.get(
            f"/-/jump.json?q={q}&database=private", actor={"id": "editor"}
        )
        assert response.status_code == 200
        assert response.json()["matches"] == []


async def test_jump_filter_by_unknown_database(ds_for_jump):
    response = await ds_for_jump.client.get(
        "/-/jump.json?database=does-not-exist", actor={"id": "editor"}
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "matches": [], "truncated": False}


async def test_jump_filter_by_database_applies_before_the_limit(ds_for_jump):
    # Far more matching tables in another database than the result limit
    crowded = ds_for_jump.add_memory_database("jump_test_crowded", name="crowded")
    for i in range(150):
        await crowded.execute_write(
            f"CREATE TABLE IF NOT EXISTS widget_{i:03d} (id INTEGER PRIMARY KEY)"
        )
    content_db = ds_for_jump.get_database("content")
    await content_db.execute_write(
        "CREATE TABLE IF NOT EXISTS widget_zzz_long_name (id INTEGER PRIMARY KEY)"
    )
    await ds_for_jump._refresh_schemas()
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=widget&type=table", actor={"id": "editor"}
    )
    data = response.json()
    assert data["truncated"] is True
    assert "content: widget_zzz_long_name" not in {m["name"] for m in data["matches"]}
    response = await ds_for_jump.client.get(
        "/-/jump.json?q=widget&type=table&database=content", actor={"id": "editor"}
    )
    assert response.json() == {
        "ok": True,
        "matches": [
            {
                "name": "content: widget_zzz_long_name",
                "url": "/content/widget_zzz_long_name",
                "type": "table",
                "description": None,
                "database": "content",
                "table": "widget_zzz_long_name",
            }
        ],
        "truncated": False,
    }


async def test_jump_filter_by_database_plugin_items(ds_for_jump):
    class JumpPlugin:
        @hookimpl
        def jump_items_sql(self, datasette, actor, request):
            return [
                # URL descriptor with a database argument: belongs to content
                JumpSQL(sql="""
                    SELECT
                        'plugin' AS type,
                        'gadget descriptor' AS label,
                        NULL AS description,
                        json_object(
                            'method', 'table',
                            'database', 'content',
                            'table', 'comments'
                        ) AS url,
                        'gadget descriptor' AS search_text,
                        NULL AS display_name
                    """),
                # Plain URL: belongs to no database, even when its SQL runs
                # against the content database
                JumpSQL(
                    database="content",
                    sql="""
                    SELECT
                        'plugin' AS type,
                        'gadget plain' AS label,
                        NULL AS description,
                        '/content/-/gadget' AS url,
                        'gadget plain' AS search_text,
                        NULL AS display_name
                    """,
                ),
            ]

    pm.register(JumpPlugin(), name="test-jump-database-filter-plugin")
    try:
        unfiltered = await ds_for_jump.client.get(
            "/-/jump.json?q=gadget", actor={"id": "alice"}
        )
        filtered = await ds_for_jump.client.get(
            "/-/jump.json?q=gadget&database=content", actor={"id": "alice"}
        )
        other = await ds_for_jump.client.get(
            "/-/jump.json?q=gadget&database=public", actor={"id": "alice"}
        )
    finally:
        pm.unregister(name="test-jump-database-filter-plugin")

    assert {m["name"] for m in unfiltered.json()["matches"]} == {
        "gadget descriptor",
        "gadget plain",
    }
    assert [m["name"] for m in filtered.json()["matches"]] == ["gadget descriptor"]
    assert other.json()["matches"] == []


async def test_jump_filter_by_database_searches_and_ranks_without_database_name(
    ds_for_jump,
):
    db = ds_for_jump.add_memory_database("jump_test_ranking", name="tagsdb")
    for table in ("my_tags", "tags", "tags_extra", "tagsx"):
        await db.execute_write(
            f"CREATE TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY)"
        )
    await ds_for_jump._refresh_schemas()

    async def names(path):
        response = await ds_for_jump.client.get(path, actor={"id": "editor"})
        return [match["name"] for match in response.json()["matches"]]

    # Without ?database= every label starts with the database name, so the
    # tables are ranked by length
    assert await names("/-/jump.json?q=tags&type=table") == [
        "tagsdb: tags",
        "tagsdb: tagsx",
        "tagsdb: my_tags",
        "tagsdb: tags_extra",
    ]
    # With it, the exact match comes first, then names that start with q
    assert await names("/-/jump.json?q=tags&type=table&database=tagsdb") == [
        "tagsdb: tags",
        "tagsdb: tagsx",
        "tagsdb: tags_extra",
        "tagsdb: my_tags",
    ]
    # The database's own name is not searched for its tables
    assert await names("/-/jump.json?q=publ&database=public") == ["public"]
    assert await names("/-/jump.json?q=publ&type=table&database=public") == []
    assert await names("/-/jump.json?q=publ&type=table") == ["public: articles"]
