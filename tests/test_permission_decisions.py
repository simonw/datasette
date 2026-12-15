import asyncio

import pytest

from datasette import Forbidden, Response, hookimpl
from datasette.app import Datasette
from datasette.permissions import (
    PermissionDecision,
    SkipPermissions,
    _permission_check_cache,
)
from datasette.resources import DatabaseResource, TableResource


async def test_decision_and_boolean_compatibility():
    ds = Datasette()
    await ds.invoke_startup()
    actor = {"id": "reader"}
    table = TableResource("demo", "items")
    kwargs = {"resource": table, "actor": actor}
    decision = await ds.allowed_check(action="view-table", **kwargs)
    assert isinstance(decision, PermissionDecision)
    assert decision and decision.allowed is True
    assert (decision.action, decision.resource, decision.actor) == (
        "view-table",
        table,
        actor,
    )
    logged = ds._permission_checks[-1]
    assert not logged.used
    assert decision.used() is None
    decision.used()
    assert logged.used
    denied = await ds.allowed_check(action="delete-row", **kwargs)
    assert not denied and denied.allowed is False
    denied.used()
    assert not ds._permission_checks[-1].used
    assert await ds.allowed(action="view-table", **kwargs) is True
    assert ds._permission_checks[-1].used
    assert await ds.allowed(action="delete-row", **kwargs) is False
    assert not ds._permission_checks[-1].used
    assert await ds.ensure_permission(action="view-table", **kwargs) is None
    assert ds._permission_checks[-1].used
    with pytest.raises(Forbidden):
        await ds.ensure_permission(action="delete-row", **kwargs)
    assert not ds._permission_checks[-1].used
    with pytest.raises(ValueError, match="Unknown action"):
        await ds.allowed_check(action="unknown")


async def test_allowed_check_many_returns_grants_and_denials(bare_ds):
    await bare_ds.invoke_startup()
    decisions = await bare_ds.allowed_check_many(
        actions=["view-table", "delete-row"],
        resource=TableResource("demo", "items"),
        actor={"id": "reader"},
    )
    assert {name: decision.allowed for name, decision in decisions.items()} == {
        "view-table": True,
        "delete-row": False,
    }
    assert not any(check.used for check in bare_ds._permission_checks)
    decisions["delete-row"].used()
    decisions["view-table"].used()
    assert [c.action for c in bare_ds._permission_checks if c.used] == ["view-table"]


async def test_cached_decisions_have_independent_usage_and_transitive_prerequisites():
    ds = Datasette()
    ds.root_enabled = True
    await ds.invoke_startup()
    kwargs = {"actor": {"id": "root"}, "resource": DatabaseResource("demo")}
    token = _permission_check_cache.set({})
    try:
        batch = await ds.allowed_check_many(
            actions=["trust-query", "create-view"], **kwargs
        )
        assert set(batch) == {"trust-query", "create-view"}
        first = list(ds._permission_checks)
        assert not any(check.used for check in first)
        later = await ds.allowed_check(action="trust-query", **kwargs)
        later.used()
        assert not any(check.used for check in first)
        assert {c.action for c in ds._permission_checks if c.used} == {
            "trust-query",
            "store-query",
            "execute-sql",
            "view-database",
        }
        batch["create-view"].used()
        assert [c.action for c in first if c.used] == ["create-view"]
        many = await ds.allowed_many(actions=["create-view", "view-database"], **kwargs)
        assert all(allowed is True for allowed in many.values())
        assert all(c.used for c in list(ds._permission_checks)[-2:])
        with SkipPermissions():
            assert await ds.allowed(action="create-view", **kwargs)
            assert not ds._permission_checks[-1].used
    finally:
        _permission_check_cache.reset(token)


async def test_request_hook_isolation_and_success():
    ds = Datasette()
    observed = {}

    async def view(request):
        actor = request.actor
        await ds.allowed(action="view-instance", actor=None)
        await ds.allowed(action="view-instance", actor={"id": "another"})
        await ds.allowed_check(
            action="view-database", actor=actor, resource=DatabaseResource("demo")
        )
        decisions = await ds.allowed_check_many(
            actions=["view-table", "delete-row"],
            actor=actor,
            resource=TableResource("demo", actor["id"]),
        )
        await asyncio.sleep(0)
        decisions["view-table"].used()
        return Response.text("done", status=int(request.args.get("status", "200")))

    class Observer:
        @hookimpl
        def register_routes(self):
            return [("^/observe$", view)]

        @hookimpl
        async def request_permission_checks(self, datasette, request, checks):
            assert datasette is ds
            assert all(c.actor == request.actor and c.result for c in checks)
            observed.setdefault(request.actor["id"], []).append(
                [(c.action, c.child, c.used) for c in checks]
            )

    plugin = Observer()
    ds.pm.register(plugin, name="permission-observer")
    try:
        await ds.invoke_startup()
        actors = ["one", "two"]
        responses = await asyncio.gather(
            *(ds.client.get("/observe", actor={"id": a}) for a in actors)
        )
        assert all(r.status_code == 200 for r in responses)
        assert observed == {
            a: [[("view-database", None, False), ("view-table", a, True)]]
            for a in actors
        }
        observed.clear()
        assert (
            await ds.client.get("/observe?status=400", actor={"id": "bad"})
        ).status_code == 400
        assert (
            await ds.client.get(
                "/observe", actor={"id": "skip"}, skip_permission_checks=True
            )
        ).status_code == 200
        assert not observed
    finally:
        ds.pm.unregister(plugin)


async def test_failing_async_observer_does_not_skip_other_observers(bare_ds, caplog):
    calls = []

    class FailingObserver:
        @hookimpl(tryfirst=True)
        async def request_permission_checks(self, checks):
            calls.append("first")
            raise RuntimeError("observer failed")

    class OtherObserver:
        @hookimpl
        async def request_permission_checks(self, checks):
            calls.append("second")

    first, second = FailingObserver(), OtherObserver()
    bare_ds.pm.register(first)
    bare_ds.pm.register(second)
    try:
        await bare_ds.invoke_startup()
        response = await bare_ds.client.get("/")
        assert response.status_code == 200
        assert "observer failed" in caplog.text
        assert calls == ["first", "second"]
    finally:
        bare_ds.pm.unregister(first)
        bare_ds.pm.unregister(second)


async def test_cached_derived_table_marks_source_used():
    ds = Datasette(memory=True)
    db = ds.add_memory_database("decision_source", name="demo")
    await db.execute_write("create table docs(body text)")
    await db.execute_write(
        "create virtual table search using fts5(body, content='docs')"
    )
    await ds.invoke_startup()
    token = _permission_check_cache.set({})
    try:
        table = TableResource("demo", "search")
        assert await ds.allowed_check(action="view-table", resource=table)
        assert not any(c.used for c in ds._permission_checks)
        assert await ds.allowed(action="view-table", resource=table)
        assert {c.child for c in ds._permission_checks if c.used} == {"search", "docs"}
    finally:
        _permission_check_cache.reset(token)
