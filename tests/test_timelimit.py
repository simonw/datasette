import pytest

INVALID_TIMELIMITS = ["abc", "1.5", "%C2%B2", "-5", "10ms"]

PATHS = [
    "/fixtures/simple_primary_key.json",
    "/fixtures/simple_primary_key",
    "/fixtures/paginated_view.json",
    "/fixtures/-/query.json?sql=select+1",
    "/fixtures/neighborhood_search.json?text=town",
]


def _url(path, value):
    separator = "&" if "?" in path else "?"
    return f"{path}{separator}_timelimit={value}"


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("value", INVALID_TIMELIMITS)
async def test_invalid_timelimit_returns_400(ds_client, path, value):
    response = await ds_client.get(_url(path, value))
    assert response.status_code == 400


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("value", ["10", "0", "100000", ""])
async def test_valid_timelimit_still_works(ds_client, path, value):
    response = await ds_client.get(_url(path, value))
    assert response.status_code == 200
