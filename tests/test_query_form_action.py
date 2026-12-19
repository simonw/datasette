import pytest
from bs4 import BeautifulSoup as Soup

from .fixtures import make_ds


@pytest.mark.parametrize("base_url", ["/", "/prefix/"])
@pytest.mark.parametrize("stored", [False, True])
async def test_query_form_action(base_url, stored):
    ds = await make_ds(settings={"base_url": base_url})
    if stored:
        name = "query with spaces"
        await ds.add_query("fixtures", name, sql="select 1")
        expected = ds.urls.query("fixtures", name)
        response = await ds.client.get(expected)
    else:
        expected = f"{base_url}fixtures/-/query"
        response = await ds.client.get("/fixtures/-/query?sql=select+1")

    assert response.status_code == 200
    form = Soup(response.text, "html.parser").select_one("form.sql.core")
    assert form is not None
    assert form["action"] == expected
