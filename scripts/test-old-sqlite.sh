#!/usr/bin/env bash
# Run the tests against an old version of SQLite, the way the
# "Test SQLite versions" GitHub Actions workflow does, in Docker.
#
# Usage:
#   scripts/test-old-sqlite.sh                # SQLite 3.25, the whole suite
#   scripts/test-old-sqlite.sh 3.25 tests/test_api_write.py -k rename
#   SQLITE_CFLAGS="-DSQLITE_ENABLE_FTS5" scripts/test-old-sqlite.sh
#
# SQLITE_CFLAGS, if set, replaces the default compile flags, which are the
# ones the GitHub Actions workflow uses (see default_cflags below). Leave
# out -DSQLITE_ENABLE_JSON1 to test a build without SQLite's JSON
# functions, which SQLite before 3.38 only has when that flag is given.
#
# Versions are the ones .github/actions/setup-sqlite-version knows about.
# The working tree is copied into the container, so uncommitted changes are
# tested and nothing is written back. Downloads are cached in Docker volumes
# called datasette-old-sqlite-pip and datasette-old-sqlite-build.
set -euo pipefail

version="${1:-3.25}"
if [ "$#" -gt 0 ]; then
  shift
fi
python_version="${PYTHON_VERSION:-3.13}"
# The same options as .github/workflows/test-sqlite-support.yml
default_cflags="-DSQLITE_ENABLE_DESERIALIZE -DSQLITE_ENABLE_FTS5 -DSQLITE_ENABLE_FTS4 -DSQLITE_ENABLE_FTS3_PARENTHESIS -DSQLITE_ENABLE_RTREE -DSQLITE_ENABLE_JSON1"
cflags="${SQLITE_CFLAGS-$default_cflags}"
root="$(cd "$(dirname "$0")/.." && pwd)"

# Passed to pytest; quoted so they survive the trip through bash -c
pytest_args=""
for arg in "$@"; do
  pytest_args+=" $(printf '%q' "$arg")"
done

exec docker run --rm \
  -v "$root":/src:ro \
  -v datasette-old-sqlite-pip:/root/.cache/pip \
  -v datasette-old-sqlite-build:/sqlite-build \
  -e SQLITE_VERSION="$version" \
  -e SQLITE_CFLAGS="$cflags" \
  -e PYTEST_ARGS="$pytest_args" \
  "python:${python_version}" bash -c '
set -euo pipefail
apt-get update -qq >/dev/null && apt-get install -y -qq unzip >/dev/null
mkdir /work && cd /src
tar --exclude=.git --exclude=.venv --exclude=node_modules --exclude=./demos \
    --exclude=.pytest_cache --exclude=__pycache__ --exclude="*.so" -cf - . \
  | tar -xf - -C /work
cd /work
# Downloads are cached in the shared volume; SQLite is compiled inside this
# container, so runs with different flags can run at the same time
mkdir -p /sqlite-build/sqlite-versions/downloads /tmp/sqlite/sqlite-versions
ln -s /sqlite-build/sqlite-versions/downloads /tmp/sqlite/sqlite-versions/downloads
echo "SQLITE_CFLAGS: $SQLITE_CFLAGS"
RUNNER_TEMP=/tmp/sqlite SQLITE_SKIP_ACTIVATE=true \
  bash .github/actions/setup-sqlite-version/setup-sqlite-version.sh >/tmp/sqlite-build.log 2>&1 \
  || { cat /tmp/sqlite-build.log; exit 1; }
export LD_LIBRARY_PATH="$(sed -n "s/^sqlite-location=//p" /tmp/sqlite-build.log)"
python -c "import sqlite3; print(\"SQLite\", sqlite3.sqlite_version)"
python -c "import sqlite3; sqlite3.connect(\":memory:\").execute(\"select json(1)\")" \
  2>/dev/null && echo "JSON functions: yes" || echo "JSON functions: no"
(cd tests && gcc ext.c -fPIC -shared -o ext.so)
pip install --quiet --root-user-action=ignore --disable-pip-version-check . --group dev
if [ -z "$PYTEST_ARGS" ]; then
  status=0
  pytest -n auto -m "not serial" || status=$?
  pytest -m "serial" || status=$?
  exit $status
else
  eval "pytest $PYTEST_ARGS"
fi
'
