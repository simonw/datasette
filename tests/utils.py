import re

from datasette.utils.sqlite import sqlite3


def last_event(datasette):
    events = getattr(datasette, "_tracked_events", [])
    return events[-1] if events else None


def assert_footer_links(soup):
    footer_links = soup.find("footer").find_all("a")
    assert len(footer_links) == 4
    datasette_link, license_link, source_link, about_link = footer_links
    assert datasette_link.text.strip() == "Datasette"
    assert source_link.text.strip() == "tests/fixtures.py"
    assert license_link.text.strip() == "Apache License 2.0"
    assert about_link.text.strip() == "About Datasette"
    assert datasette_link["href"] == "https://datasette.io/"
    assert (
        source_link["href"]
        == "https://github.com/simonw/datasette/blob/main/tests/fixtures.py"
    )
    assert (
        license_link["href"] == "https://github.com/simonw/datasette/blob/main/LICENSE"
    )
    assert about_link["href"] == "https://github.com/simonw/datasette"


def inner_html(soup):
    html = str(soup)
    # This includes the parent tag - so remove that
    inner_html = html.split(">", 1)[1].rsplit("<", 1)[0]
    return inner_html.strip()


def has_load_extension():
    conn = sqlite3.connect(":memory:")
    result = hasattr(conn, "enable_load_extension")
    conn.close()
    return result


def cookie_was_deleted(response, cookie):
    return any(
        h
        for h in response.headers.get_list("set-cookie")
        if h.startswith(f'{cookie}="";')
    )


def without_import_map(html):
    """
    The page without its import map, which names every static file - for
    checking which scripts a page uses
    """
    return re.sub(r'<script type="importmap">.*?</script>', "", html, flags=re.DOTALL)
