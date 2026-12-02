import pathlib
import re

APP_CSS = pathlib.Path(__file__).parent.parent / "datasette" / "static" / "app.css"


def test_app_css_braces_are_balanced():
    # An unclosed rule silently swallows every rule after it, which no test
    # of the page notices, such as after resolving a merge conflict
    css = re.sub(r"/\*.*?\*/", "", APP_CSS.read_text(), flags=re.DOTALL)
    depth = 0
    for number, line in enumerate(css.splitlines(), start=1):
        depth += line.count("{") - line.count("}")
        assert depth >= 0, f"app.css: unexpected }} on line {number}"
    assert depth == 0, "app.css: a rule is not closed"
