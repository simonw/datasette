import asyncio
import json

import pytest
from bs4 import BeautifulSoup

from datasette import Response, TokenHandler, hookimpl
from datasette.resources import TableResource


@pytest.fixture
def activity_ds(bare_ds):
    ds = bare_ds
    ds.root_enabled = True
    barrier = asyncio.Barrier(2)

    async def activity(request):
        resource = TableResource("demo", request.args.get("table", "items"))
        kwargs = {"actor": request.actor, "resource": resource}
        decision = await ds.allowed_check(action="view-table", **kwargs)
        if request.args.get("interleave"):
            await barrier.wait()
        for _ in range(int(request.args.get("repeat", "2"))):
            await ds.allowed_check(action="view-table", **kwargs)
        decision.used()
        await ds.allowed(action="delete-row", **kwargs)
        return Response.text("done", status=int(request.args.get("status", "200")))

    class Plugin:
        @hookimpl
        def register_routes(self):
            return [(r"^/activity/\d+$", activity)]

    plugin = Plugin()
    ds.pm.register(plugin)
    try:
        yield ds
    finally:
        ds.pm.unregister(plugin)
        ds.close()


async def activity_page(ds, query=""):
    response = await ds.client.get("/-/permissions" + query, actor={"id": "root"})
    assert response.status_code == 200
    return BeautifulSoup(response.text, "html.parser")


@pytest.mark.parametrize("view", ("", "&group=flat"))
@pytest.mark.parametrize(
    "actor, label",
    (
        ({"id": "<reader>", "profile": {"name": "<b>Alex</b>"}}, "<reader>"),
        ({"id": 0}, "0"),
        ({"role": "guest"}, "No ID"),
        (None, "anonymous"),
    ),
)
async def test_activity_actor_details(activity_ds, view, actor, label):
    await activity_ds.client.get("/activity/1", actor=actor)
    soup = await activity_page(activity_ds, "?filter=exclude-yours" + view)
    cell = soup.select_one('td[data-label="Actor"]')
    if actor is None:
        assert cell.get_text(strip=True) == label
        assert cell.details is None
    else:
        assert not cell.details.has_attr("open")
        assert cell.details.summary.get_text(strip=True) == label
        text = cell.details.pre.get_text()
        assert '\n  "' in text
        assert json.loads(text) == actor


@pytest.mark.parametrize(
    "actor, badges",
    (
        ({"id": "iris"}, []),
        ({"id": "iris", "token": "dstok"}, ["Token"]),
        ({"id": "iris", "token": "dsatok", "token_id": 17}, ["Token #17"]),
    ),
)
async def test_activity_token_badges(activity_ds, actor, badges):
    await activity_ds.client.get("/activity/1", actor=actor)
    for view in ("", "&group=flat"):
        soup = await activity_page(activity_ds, "?filter=exclude-yours" + view)
        cell = soup.select_one('td[data-label="Actor"]')
        assert json.loads(cell.pre.text) == actor
        summaries = [cell.summary]
        if not view:
            summaries.append(soup.select_one(".permission-request > summary"))
        for summary in summaries:
            assert "iris" in summary.text
            assert [
                badge.get_text(strip=True)
                for badge in summary.select("span.actor-token")
            ] == badges
            assert not summary.select("a.actor-token")


@pytest.fixture
def token_url_calls(activity_ds):
    calls = []

    class Handler(TokenHandler):
        def __init__(self, name):
            self.name = name

        async def token_url(self, datasette, request, actor):
            calls.append((self.name, request.actor, actor))
            # The token marker need not match the handler's name.
            if self.name != "other" and actor.get("token") == "demo":
                return datasette.urls.path(f"/{self.name}/{actor['token_id']}")

    class Plugin:
        @hookimpl
        def register_token_handler(self):
            return [Handler("other"), Handler("first"), Handler("second")]

    plugin = Plugin()
    activity_ds.pm.register(plugin)
    try:
        yield calls
    finally:
        activity_ds.pm.unregister(plugin)


async def test_activity_token_urls_cached_per_page(activity_ds, token_url_calls):
    linked = {"id": "iris", "token": "demo", "token_id": 17}
    unlinked = {"id": "iris", "token": "unknown", "token_id": 17}
    for actor in (linked, linked, unlinked, {"id": "iris"}):
        await activity_ds.client.get("/activity/1", actor=actor)
    assert not token_url_calls

    # Each request has four checks, plus its summary in the grouped view.
    for query, badges in (("", 5), ("?group=flat", 4)):
        token_url_calls.clear()
        soup = await activity_page(activity_ds, query)
        links = soup.select("a.actor-token")
        assert len(links) == 2 * badges
        assert all(link["href"] == "/first/17" for link in links)
        assert len(soup.select("span.actor-token")) == badges
        assert all(viewer == {"id": "root"} for _, viewer, _ in token_url_calls)
        assert [name for name, _, a in token_url_calls if a == linked] == [
            "other",
            "first",
        ]
        assert [name for name, _, a in token_url_calls if a == unlinked] == [
            "other",
            "first",
            "second",
        ]
        assert len(token_url_calls) == 5


async def test_activity_request_and_simulated_token_links(activity_ds, token_url_calls):
    response = await activity_ds.client.post(
        "/-/permissions",
        actor={"id": "root", "token": "demo", "token_id": 5},
        data={
            "actor": json.dumps({"id": "iris", "token": "demo", "token_id": 17}),
            "permission": "view-instance",
        },
    )
    assert response.status_code == 200
    # The request actor's own checks are filtered out, but its header remains.
    soup = await activity_page(activity_ds, "?filter=exclude-yours")
    group = soup.select_one("details.permission-request")
    assert group.summary.select_one("a.actor-token")["href"] == "/first/5"
    assert group.tbody.select_one("a.actor-token")["href"] == "/first/17"


async def test_activity_groups_concurrent_requests(activity_ds):
    # Same path and actor. Each request has checks on both sides of the barrier.
    ds = activity_ds
    async with asyncio.timeout(5):
        await asyncio.gather(
            *(
                ds.client.get(
                    f"/activity/1?interleave=1&table={table}&status={status}&private=hidden",
                    actor={"id": "reader"},
                )
                for table, status in (("articles", 200), ("books", 403))
            )
        )
    soup = await activity_page(ds)
    assert [r.path for r in ds._permission_requests] == ["/activity/1", "/activity/1"]
    assert "private=hidden" not in str(soup)
    groups = soup.select("details.permission-request")
    assert len(groups) == 2
    by_table = {}
    for group in groups:
        summary = group.summary.get_text(" ", strip=True)
        assert "GET" in summary and "/activity/1" in summary and "reader" in summary
        children = [
            cell.text.strip() for cell in group.select('td[data-label="Child"]')
        ]
        assert len(children) == 4 and len(set(children)) == 1
        by_table[children[0]] = summary
    assert "200" in by_table["articles"]
    assert "403" in by_table["books"]


async def test_activity_retains_fifty_requests(activity_ds):
    ds = activity_ds
    for i in range(51):
        await ds.client.get(f"/activity/{i}")
    # Refreshing the debugger should not displace the oldest request.
    await activity_page(ds)
    soup = await activity_page(ds)
    groups = soup.select("details.permission-request")
    assert len(groups) == 50
    for i, group in enumerate(groups):
        assert group.summary.code.text == f"GET /activity/{50 - i}"
        assert len(group.select("tbody tr")) == 4


async def test_activity_limit_does_not_truncate_plugin_checks(activity_ds):
    ds = activity_ds
    observed = []

    class Observer:
        @hookimpl
        def request_permission_checks(self, checks):
            observed.append(len(checks))

    plugin = Observer()
    ds.pm.register(plugin)
    try:
        await ds.client.get("/activity/1?repeat=210", actor={"id": "reader"})
    finally:
        ds.pm.unregister(plugin)
    assert observed == [212]
    request = ds._permission_requests[-1]
    assert request.truncated == 12
    assert len(request.checks) == 200
    soup = await activity_page(ds, "?collapse=1")
    assert "12 omitted" in soup.select_one("details.permission-request summary").text


async def test_activity_during_authentication_and_after_response(activity_ds):
    ds = activity_ds
    observed = []

    class Observer:
        @hookimpl
        async def actor_from_request(self):
            # This matches the eventual anonymous actor but precedes authentication.
            await ds.allowed(action="view-instance", actor=None)

        @hookimpl
        async def request_permission_checks(self, request, checks):
            observed.append(checks)
            await ds.allowed(action="view-instance", actor=request.actor)

    observer = Observer()
    ds.pm.register(observer)
    try:
        await ds.client.get("/activity/1")
    finally:
        ds.pm.unregister(observer)
    history = ds._permission_requests[-1].checks
    assert len(history) == 5
    assert history[0].action == "view-instance"
    assert observed == [tuple(history[1:])]
    assert observed[0][0] is history[1]
    assert [c.action for c in ds._permission_checks_outside_requests] == [
        "view-instance"
    ]


async def test_activity_collapse_duplicates(activity_ds):
    ds = activity_ds
    await ds.client.get("/activity/1", actor={"id": "reader"})
    soup = await activity_page(ds, "?collapse=1&filter=exclude-yours")
    group = soup.select_one("details.permission-request")
    # Both speculative view-table checks collapse together, independently of
    # the identical grant marked used. Filter counts still include every check.
    assert len(group.select("tbody tr")) == 3
    assert (
        "×2" in group.select_one("tbody .check-result-checked").find_parent("tr").text
    )
    assert len(group.select("tbody .check-result-used")) == 1
    counts = soup.select('nav[aria-label="Filter by result"] .count')
    assert [count.text for count in counts] == ["4", "1", "2", "1"]
    assert all("collapse=1" in count.parent["href"] for count in counts)


@pytest.mark.parametrize(
    "result, expected",
    (
        ("all", ["Denied", "Used", "Checked only"]),
        ("used", ["Used"]),
        ("checked", ["Checked only"]),
        ("denied", ["Denied"]),
    ),
)
async def test_permission_activity_filters(bare_ds, result, expected):
    ds = bare_ds
    ds.root_enabled = True
    await ds.invoke_startup()
    actor = {"id": "reader"}
    await ds.allowed_check(action="view-instance", actor=actor)
    decision = await ds.allowed_check(action="view-instance", actor=actor)
    decision.used()
    await ds.allowed(action="permissions-debug", actor=actor)

    soup = await activity_page(ds, f"?filter=exclude-yours&result={result}")
    assert "Outside requests" in soup.get_text()
    assert [
        cell.text for cell in soup.select(".permission-checks-table .check-result")
    ] == expected
    filters = soup.select('nav[aria-label="Filter by result"] a')
    assert [link.select_one(".count").text for link in filters] == ["3", "1", "1", "1"]
    assert all("filter=exclude-yours" in link["href"] for link in filters)
    assert all(
        f"result={result}" in link["href"]
        for link in soup.select('nav[aria-label="Filter by actor"] a')
    )


async def test_permission_activity_simulator(bare_ds):
    ds = bare_ds
    ds.root_enabled = True
    root = {"id": "root"}
    simulation = await ds.client.post(
        "/-/permissions",
        actor=root,
        data={"actor": '{"id": "reader"}', "permission": "view-instance"},
    )
    assert simulation.json()["allowed"] is True

    soup = await activity_page(ds, "?filter=exclude-yours")
    group = soup.select_one("details.permission-request")
    assert "POST" in group.summary.text and "/-/permissions" in group.summary.text
    assert "reader" in group.tbody.text
    assert [cell.text for cell in group.select("tbody .check-result")] == [
        "Checked only"
    ]
    soup = await activity_page(ds, "?filter=exclude-yours&result=used")
    assert "No recent permission checks match these filters" in soup.get_text()
