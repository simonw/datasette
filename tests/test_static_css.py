import pathlib
import re

import pytest

STATIC = pathlib.Path(__file__).parent.parent / "datasette" / "static"


@pytest.mark.parametrize(
    "path", sorted(STATIC.glob("*.css")), ids=lambda path: path.name
)
def test_css_braces_are_balanced(path):
    # An unclosed rule silently swallows every rule after it, which no test
    # of the page notices, such as after resolving a merge conflict
    css = re.sub(r"/\*.*?\*/", "", path.read_text(), flags=re.DOTALL)
    depth = 0
    for number, line in enumerate(css.splitlines(), start=1):
        depth += line.count("{") - line.count("}")
        assert depth >= 0, f"{path.name}: unexpected }} on line {number}"
    assert depth == 0, f"{path.name}: a rule is not closed"
