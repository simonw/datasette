import asyncio

import pytest
from bs4 import BeautifulSoup

from datasette import Response, hookimpl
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


async def test_activity_closes_before_observers_run(activity_ds):
    ds = activity_ds

    class Observer:
        @hookimpl
        async def request_permission_checks(self, request):
            await ds.allowed(action="view-instance", actor=request.actor)

    observer = Observer()
    ds.pm.register(observer)
    try:
        await ds.client.get("/activity/1")
    finally:
        ds.pm.unregister(observer)
    assert len(ds._permission_requests[-1].checks) == 4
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
