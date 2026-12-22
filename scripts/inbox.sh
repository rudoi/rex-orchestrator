#!/bin/bash
# Print unread worker events and mark them read (see inbox.py).
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
exec "$ORCH_PYTHON" "$HERE/inbox.py" "$@"
