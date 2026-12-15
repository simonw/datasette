import pytest
from bs4 import BeautifulSoup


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

    response = await ds.client.get(
        f"/-/permissions?filter=exclude-yours&result={result}", actor={"id": "root"}
    )
    assert response.status_code == 200
    soup = BeautifulSoup(response.text, "html.parser")
    assert [
        cell.text for cell in soup.select("#permission-checks-table .check-result")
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

    response = await ds.client.get("/-/permissions?filter=exclude-yours", actor=root)
    soup = BeautifulSoup(response.text, "html.parser")
    assert [cell.text for cell in soup.select(".check-result")] == ["Checked only"]
    response = await ds.client.get(
        "/-/permissions?filter=exclude-yours&result=used", actor=root
    )
    assert "No recent permission checks match these filters" in response.text
