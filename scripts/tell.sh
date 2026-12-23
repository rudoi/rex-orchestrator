#!/bin/bash
# Send a message to another agent without disturbing what the operator is typing (see tell.py).
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
exec "$ORCH_PYTHON" "$HERE/tell.py" "$@"
