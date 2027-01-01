# Notes for coding agents

## JavaScript

- Never use the browser's native `alert()`, `confirm()` or `prompt()` dialogs. Browsers embedded in other applications can dismiss them without showing anything, so a button that depends on one silently does nothing. Ask with `DatasetteModal.confirm()` from `datasette/static/modal.js`, or with a step inside the dialog that is already open. Show errors in the page, next to what failed, or with `DatasetteModal.alert()` when there is no better place for them.

## Testing

- Datasette supports SQLite back to 3.25, and CI runs the tests against that version in the "Test SQLite versions" workflow. Your own Python almost certainly has a much newer SQLite, so a change that touches SQL, pragmas, schema introspection or anything that reads or alters table definitions can pass locally and fail there. Before pushing a change like that, run `scripts/test-old-sqlite.sh` (it needs Docker), or `scripts/test-old-sqlite.sh 3.25 tests/test_file.py -k name` for just the tests you changed. Set `SQLITE_CFLAGS` to replace the compile flags: leaving `-DSQLITE_ENABLE_JSON1` out of the default list in the script gives a build without SQLite's JSON functions, which `datasette/utils/sqlite.py`'s `supports_json()` detects. Datasette's own permission checks need those functions, so most of the suite fails on that build; use it to check that code which is meant to work without them does.
- Features that old versions lack need a guard in the code, not just in the tests: `PRAGMA table_xinfo`, `PRAGMA legacy_alter_table` and `PRAGMA table_list` are missing before 3.26, 3.26 and 3.37, generated columns need 3.31, and an unknown pragma returns no rows instead of raising an error. `datasette/utils/sqlite.py` has `sqlite_version()` and `supports_*()` helpers. A test for behavior that an old version cannot provide should be skipped with `pytest.mark.skipif(sqlite_version() < (3, 26, 0), reason=...)`.
