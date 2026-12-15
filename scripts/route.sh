#!/bin/bash
# Local stage scheduler. route.sh <task> <stage> [--tags a,b] [--desc ..]; route.sh shadow ...
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
exec "$ORCH_PYTHON" "$HERE/route.py" "$@"
