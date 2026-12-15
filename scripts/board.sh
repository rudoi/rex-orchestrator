#!/bin/bash
# Orchestrator board: thin wrapper so orch.sh and old pane commands keep working.
# The board itself is board.py (width-responsive; see its docstring).
exec "$(cd "$(dirname "$0")" && pwd)/board.py" "$@"
