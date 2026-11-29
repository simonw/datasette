#!/bin/sh
# Serve the many-to-many demo from this worktree, with the chart plugins.
# Usage: demos/m2m/serve.sh [host] [port]
cd "$(dirname "$0")"
# scratch.db is an empty database for trying things from nothing
[ -f scratch.db ] || sqlite3 scratch.db "vacuum"
exec uv run --project ../.. --with-editable ../.. \
  --with datasette-charts --with datasette-charts-pie \
  datasette m2m.db simonwillisonblog.db scratch.db -c datasette.yaml \
  -h "${1:-127.0.0.1}" -p "${2:-8771}" --reload --root --secret 1
