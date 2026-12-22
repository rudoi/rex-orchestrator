#!/bin/bash
# Run the worker watcher in this pane (see watcher.py). orch.sh panes opens it.
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
exec "$ORCH_PYTHON" "$HERE/watcher.py" "$@"
