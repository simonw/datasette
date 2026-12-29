import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "module",
    (
        "datasette.utils.permissions",
        "datasette.utils.actions_sql",
        "datasette.views.table_create_alter",
        "datasette.views.table_extract",
    ),
)
def test_module_can_be_imported_first(module):
    result = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
