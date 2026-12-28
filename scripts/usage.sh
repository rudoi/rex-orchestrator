#!/bin/bash
# Show and refresh provider usage in this pane (see usage.py). orch.sh panes opens it.
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
exec "$ORCH_PYTHON" "$HERE/usage.py" "$@"
