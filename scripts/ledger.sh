#!/bin/bash
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
exec "$ORCH_PYTHON" "$HERE/ledger.py" "$@"
