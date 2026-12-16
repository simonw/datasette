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
from datasette.utils.asgi import NotFound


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


async def test_request_hook_isolates_checks_and_status_by_request():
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
        async def request_permission_checks(
            self, datasette, request, checks, status_code
        ):
            assert datasette is ds
            assert all(c.actor == request.actor for c in checks)
            observed.setdefault(request.actor["id"], []).append(
                (status_code, [(c.action, c.child, c.result, c.used) for c in checks])
            )

    plugin = Observer()
    ds.pm.register(plugin, name="permission-observer")
    try:
        await ds.invoke_startup()
        statuses = {"one": 200, "two": 302, "three": 400, "four": 503}
        responses = await asyncio.gather(
            *(
                ds.client.get(f"/observe?status={status}", actor={"id": actor})
                for actor, status in statuses.items()
            )
        )
        assert [r.status_code for r in responses] == list(statuses.values())
        assert observed == {
            actor: [
                (
                    status,
                    [
                        ("view-database", None, True, False),
                        ("delete-row", actor, False, False),
                        ("view-table", actor, True, True),
                    ],
                )
            ]
            for actor, status in statuses.items()
        }
        observed.clear()
        assert (
            await ds.client.get(
                "/observe", actor={"id": "skip"}, skip_permission_checks=True
            )
        ).status_code == 200
        assert not observed
    finally:
        ds.pm.unregister(plugin)


@pytest.mark.parametrize(
    "case, expected_status, expected_checks",
    (
        ("denied", 403, [("permissions-debug", False, False)]),
        ("missing", 404, [("view-instance", True, True)]),
        ("unmatched", 410, [("view-instance", True, False)]),
        ("error", 500, [("view-instance", True, True)]),
        ("no-checks", 400, []),
    ),
)
async def test_request_hook_error_responses(
    bare_ds, case, expected_status, expected_checks
):
    observed = []

    async def view(request):
        if case == "no-checks":
            return Response.text("bad input", status=400)
        if case == "denied":
            await bare_ds.ensure_permission(
                action="permissions-debug", actor=request.actor
            )
        await bare_ds.ensure_permission(action="view-instance", actor=request.actor)
        if case == "missing":
            raise NotFound("missing")
        raise RuntimeError("unexpected error")

    class Observer:
        @hookimpl
        def register_routes(self):
            return [(r"^/observe-error\.json$", view)]

        @hookimpl
        async def handle_exception(self, request, exception):
            if case == "unmatched" and isinstance(exception, NotFound):
                # Only the error handler makes a check. Report its actual status.
                await bare_ds.allowed_check(action="view-instance", actor=request.actor)
                return Response.text("gone", status=410)

        @hookimpl
        def request_permission_checks(self, checks, status_code):
            observed.append(
                (status_code, [(c.action, c.result, c.used) for c in checks])
            )

    plugin = Observer()
    bare_ds.pm.register(plugin)
    try:
        url = "/gone.json" if case == "unmatched" else "/observe-error.json"
        response = await bare_ds.client.get(url)
        assert response.status_code == expected_status
        assert observed == (
            [(expected_status, expected_checks)] if expected_checks else []
        )
        assert [r.status_code for r in bare_ds._permission_requests] == (
            [expected_status] if expected_checks else []
        )
    finally:
        bare_ds.pm.unregister(plugin)


async def test_request_hook_waits_for_complete_stream(bare_ds):
    observed = []

    async def view(request):
        async def body():
            yield "first"
            await bare_ds.allowed(action="view-instance", actor=request.actor)
            if request.args.get("fail"):
                raise ValueError("stream failed")
            yield "last"

        return Response.stream(body(), status=206)

    class Observer:
        @hookimpl
        def register_routes(self):
            return [(r"^/observe-stream$", view)]

        @hookimpl
        def request_permission_checks(self, checks, status_code):
            observed.append((status_code, [c.action for c in checks]))

    plugin = Observer()
    bare_ds.pm.register(plugin)
    try:
        with pytest.raises(ValueError, match="stream failed"):
            await bare_ds.client.get("/observe-stream?fail=1")
        assert not observed
        failed = bare_ds._permission_requests[-1]
        assert failed.status_code == 206 and failed.complete is False
        response = await bare_ds.client.get("/observe-stream")
        assert response.text == "firstlast"
        assert observed == [(206, ["view-instance"])]
        assert [r.complete for r in bare_ds._permission_requests] == [False, True]
    finally:
        bare_ds.pm.unregister(plugin)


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


async def test_related_insert_permission_checks(bare_ds):
    bare_ds.root_enabled = True
    db = bare_ds.add_memory_database("related_insert_permission_checks", name="data")
    await db.execute_write_script("""
        create table parent (id integer primary key);
        create table notes (id integer primary key, parent_id references parent(id));
        insert into parent values (1);
        insert into notes values (1, 1);
    """)
    observed = {}

    class Observer:
        @hookimpl
        def request_permission_checks(self, request, checks, status_code):
            observed[request.path] = (
                status_code,
                {(c.child, c.action, c.result, c.used) for c in checks},
            )

    observer = Observer()
    bare_ds.pm.register(observer)
    actor = {"id": "root"}
    row_url = "/data/parent/1"
    form_url = "/data/notes/-/insert.json"
    try:
        row = await bare_ds.client.get(row_url, actor=actor)
        assert row.status_code == 200
        status, checks = observed[row_url]
        assert status == 200
        assert ("notes", "view-table", True, True) in checks
        assert ("notes", "insert-row", True, False) in checks
        assert ("notes", "insert-row", True, True) not in checks

        form = await bare_ds.client.get(form_url, actor=actor)
        assert form.status_code == 200
        assert form.json()["upsertPath"] == "/data/notes/-/upsert"
        status, checks = observed[form_url]
        assert status == 200
        assert ("notes", "view-table", True, True) in checks
        assert ("notes", "insert-row", True, True) in checks
        assert ("notes", "update-row", True, False) in checks
        assert ("notes", "update-row", True, True) not in checks
        assert ("parent", "view-table", True, False) in checks
        assert ("parent", "view-table", True, True) not in checks

        denied = await bare_ds.client.get(form_url)
        assert denied.status_code == 403
        status, checks = observed[form_url]
        assert status == 403
        assert ("notes", "insert-row", False, False) in checks
    finally:
        bare_ds.pm.unregister(observer)
        bare_ds.close()
