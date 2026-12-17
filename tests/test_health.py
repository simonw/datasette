from datasette.app import Datasette


async def test_health_endpoint(ds_client):
    response = await ds_client.get("/-/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


async def test_health_endpoint_json_format(ds_client):
    response = await ds_client.get("/-/health.json")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


async def test_health_endpoint_default_deny():
    # Health checks must work without authentication, even in default-deny mode
    ds = Datasette(memory=True, default_deny=True)
    try:
        response = await ds.client.get("/-/health")
        assert response.status_code == 200
        assert response.json() == {"ok": True}
    finally:
        ds.close()
