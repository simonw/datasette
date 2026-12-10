"""
Tests for resource ownership, the privacy gate and share rules.

A resource class says who owns each resource with ownership_sql(). A resource
that is private to its owner can only be reached by that owner, or through
an allow row from a PermissionSQL(share=True).
"""

import pytest
import pytest_asyncio

from datasette import hookimpl
from datasette.app import Datasette
from datasette.permissions import (
    Action,
    PermissionSQL,
    Resource,
    ResourceOwnership,
)
from datasette.resources import DatabaseResource, QueryResource, TableResource
from datasette.utils.asgi import Forbidden


class FolderResource(Resource):
    name = "folder"
    parent_class = None
    share_action = "share-folder"

    def __init__(self, folder):
        super().__init__(parent=folder, child=None)

    @classmethod
    async def resources_sql(cls, datasette, actor=None):
        return "SELECT name AS parent, NULL AS child FROM test_folders"

    @classmethod
    async def ownership_sql(cls, datasette):
        return """
            SELECT name AS parent, NULL AS child, owner_id, is_private
            FROM test_folders
        """


class DocResource(Resource):
    name = "doc"
    parent_class = FolderResource
    share_action = "share-doc"

    def __init__(self, folder, doc):
        super().__init__(parent=folder, child=doc)

    @classmethod
    async def resources_sql(cls, datasette, actor=None):
        return "SELECT folder AS parent, name AS child FROM test_docs"

    @classmethod
    async def ownership_sql(cls, datasette):
        return """
            SELECT folder AS parent, name AS child, owner_id, is_private
            FROM test_docs
        """


class DocsPlugin:
    __name__ = "DocsPlugin"

    @hookimpl
    def register_actions(self, datasette):
        return [
            Action(
                name="view-folder",
                description="View a folder",
                resource_class=FolderResource,
                owner_allowed=True,
            ),
            Action(
                name="share-folder",
                description="Share a folder",
                resource_class=FolderResource,
                owner_allowed=True,
            ),
            Action(
                name="view-doc",
                description="View a document",
                resource_class=DocResource,
                owner_allowed=True,
            ),
            Action(
                name="edit-doc",
                description="Edit a document",
                resource_class=DocResource,
                owner_allowed=True,
            ),
            Action(
                name="share-doc",
                description="Share a document",
                resource_class=DocResource,
                owner_allowed=True,
            ),
            # Owners get nothing from this one
            Action(
                name="audit-doc",
                description="Audit a document",
                resource_class=DocResource,
            ),
        ]

    @hookimpl
    def permission_resources_sql(self, datasette, actor, action):
        rules = []
        # Everyone who is signed in can view every folder and document
        if actor and action in ("view-folder", "view-doc", "audit-doc"):
            rules.append(PermissionSQL.allow(reason="staff can view"))
        # Rules that a sharing plugin would write
        rules.append(
            PermissionSQL(
                share=True,
                sql="""
                    SELECT parent, child, allow, reason FROM test_shares
                    WHERE (actor_id = :actor_id OR (actor_id IS NULL AND :actor_id IS NULL))
                      AND action = :action
                """,
            )
        )
        # And some that are not shares
        rules.append(PermissionSQL(sql="""
                    SELECT parent, child, allow, reason FROM test_grants
                    WHERE actor_id = :actor_id AND action = :action
                """))
        return rules


@pytest_asyncio.fixture
async def ds():
    plugin = DocsPlugin()
    datasette = Datasette()
    datasette.pm.register(plugin, name="docs_plugin")
    try:
        await datasette.invoke_startup()
        internal = datasette.get_internal_database()
        await internal.execute_write_script("""
            CREATE TABLE test_folders (name TEXT PRIMARY KEY, owner_id TEXT, is_private INTEGER);
            CREATE TABLE test_docs (
                folder TEXT, name TEXT, owner_id TEXT, is_private INTEGER
            );
            CREATE TABLE test_shares (
                actor_id TEXT, action TEXT, parent TEXT, child TEXT,
                allow INTEGER DEFAULT 1, reason TEXT
            );
            CREATE TABLE test_grants (
                actor_id TEXT, action TEXT, parent TEXT, child TEXT,
                allow INTEGER DEFAULT 1, reason TEXT
            );
            INSERT INTO test_folders VALUES
                ('news', 'alice', 0),
                ('secret', 'alice', 1);
            INSERT INTO test_docs VALUES
                ('news', 'public', 'alice', 0),
                ('news', 'draft', 'alice', 1),
                ('news', 'orphan', NULL, 1),
                ('news', 'other', 'bob', 1),
                ('secret', 'plan', 'alice', 1);
            """)
        yield datasette
    finally:
        datasette.pm.unregister(name="docs_plugin")


async def share(ds, actor_id, action, parent, child, *, allow=1, table="test_shares"):
    await ds.get_internal_database().execute_write(
        f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?)",
        [actor_id, action, parent, child, allow, f"shared with {actor_id}"],
    )


async def listed(ds, action, actor, **kwargs):
    page = await ds.allowed_resources(action, actor, **kwargs)
    return {(r.parent, r.child) for r in page.resources}


async def assert_consistent(ds, action, actor, resource_class, expected):
    """Every way of asking must agree: listing, allowed() and allowed_many()."""
    assert await listed(ds, action, actor) == expected
    sql, params = await ds.allowed_resources_sql(action=action, actor=actor)
    rows = await ds.get_internal_database().execute(sql, params)
    assert {(row["parent"], row["child"]) for row in rows} == expected
    all_resources = await ds.get_internal_database().execute(
        await resource_class.resources_sql(ds)
    )
    for row in all_resources:
        args = [row["parent"]] + ([row["child"]] if row["child"] is not None else [])
        resource = resource_class(*args)
        is_expected = (row["parent"], row["child"]) in expected
        assert (
            await ds.allowed(action=action, resource=resource, actor=actor)
            is is_expected
        ), resource
        many = await ds.allowed_many(actions=[action], resource=resource, actor=actor)
        assert many == {action: is_expected}, resource


ALICE = {"id": "alice"}
BOB = {"id": "bob"}
CAROL = {"id": "carol"}


async def test_private_resources_are_only_for_their_owner(ds):
    await assert_consistent(
        ds,
        "view-doc",
        ALICE,
        DocResource,
        {("news", "public"), ("news", "draft"), ("secret", "plan")},
    )
    await assert_consistent(
        ds, "view-doc", BOB, DocResource, {("news", "public"), ("news", "other")}
    )
    await assert_consistent(ds, "view-doc", CAROL, DocResource, {("news", "public")})
    # Anonymous actors have no rule that allows them at all
    await assert_consistent(ds, "view-doc", None, DocResource, set())


async def test_owner_allowed_beats_broader_denies(ds):
    # Nobody has a rule for edit-doc, so only owners can do it
    await assert_consistent(
        ds,
        "edit-doc",
        ALICE,
        DocResource,
        {("news", "public"), ("news", "draft"), ("secret", "plan")},
    )
    # A parent-level deny does not stop the owner
    await share(ds, "alice", "edit-doc", "news", None, allow=0, table="test_grants")
    assert await ds.allowed(
        action="edit-doc", resource=DocResource("news", "draft"), actor=ALICE
    )
    # A deny for that exact resource does
    await share(ds, "alice", "edit-doc", "news", "draft", allow=0, table="test_grants")
    assert not await ds.allowed(
        action="edit-doc", resource=DocResource("news", "draft"), actor=ALICE
    )


async def test_owner_rule_needs_owner_allowed(ds):
    # audit-doc does not have owner_allowed, and the only rule for it is the
    # broad one, so alice cannot audit a private document owned by bob...
    assert not await ds.allowed(
        action="audit-doc", resource=DocResource("news", "other"), actor=ALICE
    )
    # ...but the gate still lets an owner through if another rule allows them
    assert await ds.allowed(
        action="audit-doc", resource=DocResource("news", "draft"), actor=ALICE
    )
    assert await listed(ds, "audit-doc", BOB) == {
        ("news", "public"),
        ("news", "other"),
    }


async def test_broad_grant_does_not_open_private_resource(ds):
    # A rule that is not a share never reaches a private resource
    await share(ds, "carol", "view-doc", "news", "draft", table="test_grants")
    await share(ds, "carol", "view-doc", "news", None, table="test_grants")
    await assert_consistent(ds, "view-doc", CAROL, DocResource, {("news", "public")})


async def test_root_cannot_reach_private_resource(ds):
    ds.root_enabled = True
    root = {"id": "root"}
    await assert_consistent(ds, "view-doc", root, DocResource, {("news", "public")})
    await assert_consistent(ds, "edit-doc", root, DocResource, {("news", "public")})


async def test_share_opens_private_resource(ds):
    await share(ds, "carol", "view-doc", "news", "draft")
    await assert_consistent(
        ds, "view-doc", CAROL, DocResource, {("news", "public"), ("news", "draft")}
    )
    # Shares are per action
    assert not await ds.allowed(
        action="edit-doc", resource=DocResource("news", "draft"), actor=CAROL
    )
    # And per actor
    await assert_consistent(
        ds, "view-doc", BOB, DocResource, {("news", "public"), ("news", "other")}
    )


async def test_share_is_also_an_allow_rule(ds):
    # Nothing else lets carol edit, so the share is the rule that allows it
    await share(ds, "carol", "edit-doc", "news", "draft")
    await assert_consistent(ds, "edit-doc", CAROL, DocResource, {("news", "draft")})


async def test_parent_share_covers_every_child(ds):
    await share(ds, "carol", "view-doc", "news", None)
    await assert_consistent(
        ds,
        "view-doc",
        CAROL,
        DocResource,
        {
            ("news", "public"),
            ("news", "draft"),
            ("news", "orphan"),
            ("news", "other"),
        },
    )


async def test_private_resource_without_owner_needs_a_share(ds):
    for actor in (ALICE, BOB, CAROL):
        assert not await ds.allowed(
            action="view-doc", resource=DocResource("news", "orphan"), actor=actor
        )
    await share(ds, "carol", "view-doc", "news", "orphan")
    assert await ds.allowed(
        action="view-doc", resource=DocResource("news", "orphan"), actor=CAROL
    )


async def test_global_share_does_not_open_the_gate(ds):
    await share(ds, "carol", "view-doc", None, None)
    await share(ds, "carol", "edit-doc", None, None)
    await assert_consistent(ds, "view-doc", CAROL, DocResource, {("news", "public")})
    # It is still an ordinary allow rule for resources that are not private
    await assert_consistent(ds, "edit-doc", CAROL, DocResource, {("news", "public")})


async def test_deny_at_same_level_beats_share(ds):
    await share(ds, "carol", "view-doc", "news", "draft")
    await share(ds, "carol", "view-doc", "news", "draft", allow=0, table="test_grants")
    await assert_consistent(ds, "view-doc", CAROL, DocResource, {("news", "public")})


async def test_deny_row_in_share_rules_is_not_a_share(ds):
    await share(ds, "carol", "view-doc", "news", "draft", allow=0)
    await assert_consistent(ds, "view-doc", CAROL, DocResource, {("news", "public")})


async def test_child_deny_beats_parent_share(ds):
    await share(ds, "carol", "view-doc", "news", None)
    await share(ds, "carol", "view-doc", "news", "draft", allow=0, table="test_grants")
    assert not await ds.allowed(
        action="view-doc", resource=DocResource("news", "draft"), actor=CAROL
    )
    assert await ds.allowed(
        action="view-doc", resource=DocResource("news", "other"), actor=CAROL
    )
    assert ("news", "draft") not in await listed(ds, "view-doc", CAROL)


async def test_restriction_still_narrows_a_share(ds):
    class RestrictToSecret:
        __name__ = "RestrictToSecret"

        @hookimpl
        def permission_resources_sql(self, datasette, actor, action):
            if actor and actor.get("restricted"):
                return PermissionSQL(
                    restriction_sql="SELECT 'secret' AS parent, NULL AS child"
                )

    await share(ds, "carol", "view-doc", "news", "draft")
    await share(ds, "carol", "view-doc", "secret", "plan")
    ds.pm.register(RestrictToSecret(), name="restrict_to_secret")
    try:
        await assert_consistent(
            ds,
            "view-doc",
            {"id": "carol", "restricted": True},
            DocResource,
            {("secret", "plan")},
        )
    finally:
        ds.pm.unregister(name="restrict_to_secret")


async def test_parent_level_resource(ds):
    await assert_consistent(
        ds, "view-folder", ALICE, FolderResource, {("news", None), ("secret", None)}
    )
    await assert_consistent(ds, "view-folder", BOB, FolderResource, {("news", None)})
    await share(ds, "bob", "view-folder", "secret", None)
    await assert_consistent(
        ds, "view-folder", BOB, FolderResource, {("news", None), ("secret", None)}
    )
    # Core does not cascade privacy: a document's own row decides
    assert not await ds.allowed(
        action="view-doc", resource=DocResource("secret", "plan"), actor=BOB
    )


async def test_resource_with_no_ownership_row_is_not_gated(ds):
    await ds.get_internal_database().execute_write(
        "INSERT INTO test_folders VALUES ('loose', NULL, 0)"
    )

    class LooseDocs(DocResource):
        name = "loose-doc"

        @classmethod
        async def resources_sql(cls, datasette, actor=None):
            return "SELECT 'loose' AS parent, 'untracked' AS child"

    ds.actions["view-loose-doc"] = Action(
        name="view-loose-doc",
        description="View a document with no ownership row",
        resource_class=LooseDocs,
        owner_allowed=True,
    )

    class AllowLoose:
        __name__ = "AllowLoose"

        @hookimpl
        def permission_resources_sql(self, datasette, actor, action):
            if action == "view-loose-doc":
                return PermissionSQL.allow(reason="anyone")

    ds.pm.register(AllowLoose(), name="allow_loose")
    try:
        await assert_consistent(
            ds, "view-loose-doc", CAROL, LooseDocs, {("loose", "untracked")}
        )
        assert await ds.resource_ownership(LooseDocs("loose", "untracked")) is None
    finally:
        ds.pm.unregister(name="allow_loose")
        del ds.actions["view-loose-doc"]


async def test_case_insensitive_child(ds):
    class CaseDocs(DocResource):
        name = "case-doc"
        case_insensitive_child = True

    ds.actions["view-case-doc"] = Action(
        name="view-case-doc",
        description="View a document, ignoring the case of its name",
        resource_class=CaseDocs,
        owner_allowed=True,
    )

    class AllowCase:
        __name__ = "AllowCase"

        @hookimpl
        def permission_resources_sql(self, datasette, actor, action):
            if action == "view-case-doc":
                return [
                    PermissionSQL.allow(reason="anyone"),
                    PermissionSQL(
                        share=True,
                        sql="""
                            SELECT 'news' AS parent, 'OTHER' AS child,
                              1 AS allow, 'shared' AS reason
                            WHERE :actor_id = 'carol'
                        """,
                    ),
                ]

    ds.pm.register(AllowCase(), name="allow_case")
    try:
        # The ownership row is found whatever case the name is given in
        for name in ("draft", "DRAFT"):
            resource = CaseDocs("news", name)
            assert await ds.allowed(
                action="view-case-doc", resource=resource, actor=ALICE
            )
            assert not await ds.allowed(
                action="view-case-doc", resource=resource, actor=CAROL
            )
            assert await ds.resource_ownership(resource) == ResourceOwnership(
                owner_id="alice", is_private=True
            )
        # And so is a share
        assert await ds.allowed(
            action="view-case-doc", resource=CaseDocs("news", "Other"), actor=CAROL
        )
        assert await listed(ds, "view-case-doc", CAROL) == {
            ("news", "public"),
            ("news", "other"),
        }
        assert await listed(ds, "view-case-doc", BOB) == {
            ("news", "public"),
            ("news", "other"),
        }
    finally:
        ds.pm.unregister(name="allow_case")
        del ds.actions["view-case-doc"]


async def test_include_ownership(ds):
    await share(ds, "carol", "view-doc", "news", "draft")
    page = await ds.allowed_resources("view-doc", CAROL, include_ownership=True)
    assert {(r.child, r.owner_id, r.owner_private) for r in page.resources} == {
        ("public", "alice", False),
        ("draft", "alice", True),
    }
    sql, params = await ds.allowed_resources_sql(
        action="view-doc", actor=ALICE, include_ownership=True, parent="secret"
    )
    rows = [dict(r) for r in await ds.get_internal_database().execute(sql, params)]
    assert [
        (r["parent"], r["child"], r["owner_id"], r["owner_private"]) for r in rows
    ] == [("secret", "plan", "alice", 1)]


async def test_include_ownership_pagination(ds):
    page = await ds.allowed_resources(
        "view-doc", ALICE, include_ownership=True, limit=1
    )
    seen = [(r.child, r.owner_private) async for r in page.all()]
    assert seen == [("draft", True), ("public", False), ("plan", True)]


async def test_include_ownership_for_type_without_owners(ds):
    db = ds.add_memory_database("ownership_plain")
    await db.execute_write("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    await ds._refresh_schemas()
    page = await ds.allowed_resources(
        "view-table", None, parent="ownership_plain", include_ownership=True
    )
    assert [(r.child, r.owner_id, r.owner_private) for r in page.resources] == [
        ("t", None, False)
    ]
    assert await ds.resource_ownership(TableResource("ownership_plain", "t")) is None


async def test_include_is_private_counts_owner_private(ds):
    """A resource anonymous actors cannot reach gets the padlock."""

    class PublicDocs:
        __name__ = "PublicDocs"

        @hookimpl
        def permission_resources_sql(self, datasette, actor, action):
            if action == "view-doc":
                return PermissionSQL.allow(reason="anyone can view")

    ds.pm.register(PublicDocs(), name="public_docs")
    try:
        page = await ds.allowed_resources("view-doc", ALICE, include_is_private=True)
        assert {(r.child, r.private) for r in page.resources} == {
            ("public", False),
            ("draft", True),
            ("plan", True),
        }
        # Sharing one with anonymous actors takes the padlock off again
        await share(ds, None, "view-doc", "news", "draft")
        assert await listed(ds, "view-doc", None) == {
            ("news", "public"),
            ("news", "draft"),
        }
        page = await ds.allowed_resources("view-doc", ALICE, include_is_private=True)
        assert {(r.child, r.private) for r in page.resources} == {
            ("public", False),
            ("draft", False),
            ("plan", True),
        }
    finally:
        ds.pm.unregister(name="public_docs")


async def test_resource_ownership(ds):
    assert await ds.resource_ownership(
        DocResource("news", "draft")
    ) == ResourceOwnership(owner_id="alice", is_private=True)
    assert await ds.resource_ownership(
        DocResource("news", "public")
    ) == ResourceOwnership(owner_id="alice", is_private=False)
    assert await ds.resource_ownership(
        DocResource("news", "orphan")
    ) == ResourceOwnership(owner_id=None, is_private=True)
    assert await ds.resource_ownership(FolderResource("secret")) == ResourceOwnership(
        owner_id="alice", is_private=True
    )
    assert await ds.resource_ownership(DocResource("news", "missing")) is None
    assert await ds.resource_ownership(DatabaseResource("nope")) is None


async def test_can_share(ds):
    draft = DocResource("news", "draft")
    assert await ds.can_share(ALICE, draft)
    assert not await ds.can_share(CAROL, draft)
    assert not await ds.can_share(None, draft)
    await ds.ensure_can_share(ALICE, draft)
    with pytest.raises(Forbidden):
        await ds.ensure_can_share(CAROL, draft)
    # The share action can be delegated, here by sharing it
    await share(ds, "carol", "share-doc", "news", "draft")
    assert await ds.can_share(CAROL, draft)
    # Resource types with no share_action cannot be shared
    assert not await ds.can_share(ALICE, DatabaseResource("data"))
    with pytest.raises(Forbidden):
        await ds.ensure_can_share(ALICE, DatabaseResource("data"))


async def test_skip_permission_checks_ignores_the_gate(ds):
    from datasette.permissions import SkipPermissions

    with SkipPermissions():
        assert await ds.allowed(
            action="view-doc", resource=DocResource("news", "draft"), actor=None
        )
        page = await ds.allowed_resources("view-doc", None, include_ownership=True)
        assert {(r.child, r.owner_private) for r in page.resources} == {
            ("public", False),
            ("draft", True),
            ("orphan", True),
            ("other", True),
            ("plan", True),
        }


async def test_explain_privacy_gate(ds):
    from datasette.utils.actions_sql import explain_permission_for_resource

    async def explain(actor, child="draft", action="view-doc"):
        return await explain_permission_for_resource(
            datasette=ds, actor=actor, action=action, parent="news", child=child
        )

    denied = await explain(CAROL)
    assert denied["allowed"] is False
    assert denied["rule_allowed"] is True
    assert denied["privacy_allowed"] is False
    assert denied["privacy"] == {
        "owner_id": "alice",
        "owner_private": True,
        "is_owner": False,
        "shares": [],
        "allowed": False,
        "reason": "Private, not owner, no share",
    }
    assert denied["summary"].startswith("Denied by the privacy gate")

    owner = await explain(ALICE)
    assert owner["allowed"] is True
    assert owner["privacy"]["is_owner"] is True
    assert [
        (rule["scope"], rule["effect"], rule["reason"], rule["share"], rule["decisive"])
        for rule in owner["matched_rules"]
    ] == [
        ("resource", "allow", "owner", False, True),
        ("global", "allow", "staff can view", False, False),
    ]

    await share(ds, "carol", "view-doc", "news", "draft")
    shared = await explain(CAROL)
    assert shared["allowed"] is True
    assert shared["privacy"]["shares"] == [
        {"source": "docs_plugin", "reason": "shared with carol"}
    ]
    assert (
        shared["privacy"]["reason"]
        == "Private, shared with the actor: shared with carol"
    )
    assert "shared with carol" in shared["summary"]
    assert [rule["share"] for rule in shared["matched_rules"]] == [True, False]

    public = await explain(CAROL, child="public")
    assert public["allowed"] is True
    assert public["privacy"]["owner_private"] is False
    assert public["summary"] == "Allowed by the matching global-level rule."

    # A type with no ownership has no gate to report
    db = await explain_permission_for_resource(
        datasette=ds, actor=CAROL, action="view-database", parent="x", child=None
    )
    assert db["privacy"] is None
    assert db["privacy_allowed"] is True


async def test_debug_endpoints_report_shares(ds):
    ds.root_enabled = True
    cookies = {"ds_actor": ds.client.actor_cookie({"id": "root"})}
    await share(ds, "carol", "view-doc", "news", "draft")

    response = await ds.client.get(
        "/-/check.json",
        params={
            "action": "view-doc",
            "parent": "news",
            "child": "draft",
            "actor": '{"id": "carol"}',
        },
        cookies=cookies,
    )
    assert response.status_code == 200
    data = response.json()
    assert data["allowed"] is True
    assert data["explanation"]["privacy"]["shares"][0]["reason"] == "shared with carol"

    response = await ds.client.get(
        "/-/check.json",
        params={
            "action": "view-doc",
            "parent": "news",
            "child": "draft",
            "actor": '{"id": "bob"}',
        },
        cookies=cookies,
    )
    data = response.json()
    assert data["allowed"] is False
    assert data["explanation"]["privacy"]["reason"] == "Private, not owner, no share"

    # /-/rules shows the rules for the signed in actor, marking shares
    await share(ds, "root", "view-doc", "news", "draft")
    response = await ds.client.get(
        "/-/rules.json", params={"action": "view-doc"}, cookies=cookies
    )
    items = response.json()["items"]
    assert {(item["resource"], item["reason"], item["share"]) for item in items} == {
        ("/", "root user", False),
        ("/", "staff can view", False),
        ("/news/draft", "shared with root", True),
    }

    # /-/allowed flags the private resources that got through the gate
    response = await ds.client.get(
        "/-/allowed.json", params={"action": "view-doc"}, cookies=cookies
    )
    items = {item["child"]: item for item in response.json()["items"]}
    assert set(items) == {"public", "draft"}
    assert items["draft"]["owner_private"] is True
    assert items["draft"]["owner_id"] == "alice"
    assert "owner_private" not in items["public"]


# Stored queries use the same mechanism


@pytest_asyncio.fixture
async def query_ds():
    datasette = Datasette()
    await datasette.invoke_startup()
    datasette.add_memory_database("ownership_queries")
    await datasette._refresh_schemas()
    for name, owner_id, is_private in (
        ("public_query", "alice", False),
        ("private_query", "alice", True),
    ):
        await datasette.add_query(
            "ownership_queries",
            name,
            "select 1",
            owner_id=owner_id,
            is_private=is_private,
            source="user",
        )
    return datasette


async def test_query_resource_ownership(query_ds):
    assert QueryResource.share_action == "update-query"
    assert await query_ds.resource_ownership(
        QueryResource("ownership_queries", "private_query")
    ) == ResourceOwnership(owner_id="alice", is_private=True)
    assert await query_ds.resource_ownership(
        QueryResource("ownership_queries", "public_query")
    ) == ResourceOwnership(owner_id="alice", is_private=False)
    private = QueryResource("ownership_queries", "private_query")
    assert await query_ds.can_share(ALICE, private)
    assert not await query_ds.can_share(BOB, private)


async def test_private_query_is_for_its_owner_only(query_ds):
    query_ds.root_enabled = True
    private = QueryResource("ownership_queries", "private_query")
    public = QueryResource("ownership_queries", "public_query")
    for action in ("view-query", "update-query", "delete-query"):
        assert await query_ds.allowed(action=action, resource=private, actor=ALICE)
        assert await query_ds.allowed(action=action, resource=public, actor=ALICE)
        for actor in (BOB, None, {"id": "root"}):
            assert not await query_ds.allowed(
                action=action, resource=private, actor=actor
            ), (action, actor)
    assert await query_ds.allowed(action="view-query", resource=public, actor=None)
    assert await query_ds.allowed(
        action="update-query", resource=public, actor={"id": "root"}
    )
    assert await listed(
        query_ds, "view-query", {"id": "root"}, parent="ownership_queries"
    ) == {("ownership_queries", "public_query")}


async def test_plugin_can_share_a_private_query(query_ds):
    class ShareQueries:
        __name__ = "ShareQueries"

        @hookimpl
        def permission_resources_sql(self, datasette, actor, action):
            if actor and actor.get("id") == "bob" and action == "view-query":
                return PermissionSQL(
                    share=True,
                    sql="""
                        SELECT 'ownership_queries' AS parent, 'private_query' AS child,
                          1 AS allow, 'shared with bob' AS reason
                    """,
                )

    private = QueryResource("ownership_queries", "private_query")
    query_ds.pm.register(ShareQueries(), name="share_queries")
    try:
        assert await query_ds.allowed(action="view-query", resource=private, actor=BOB)
        assert not await query_ds.allowed(
            action="update-query", resource=private, actor=BOB
        )
        assert not await query_ds.allowed(
            action="view-query", resource=private, actor=CAROL
        )
        assert await listed(
            query_ds, "view-query", BOB, parent="ownership_queries"
        ) == {
            ("ownership_queries", "public_query"),
            ("ownership_queries", "private_query"),
        }
        # A token that is restricted to another database gets nothing
        restricted = {"id": "bob", "_r": {"d": {"other": ["vq"]}}}
        assert not await query_ds.allowed(
            action="view-query", resource=private, actor=restricted
        )
    finally:
        query_ds.pm.unregister(name="share_queries")


async def test_private_query_padlock(query_ds):
    page = await query_ds.list_queries(
        "ownership_queries", actor=ALICE, include_private=True
    )
    assert {query.name: query.private for query in page.queries} == {
        "public_query": False,
        "private_query": True,
    }
