#!/bin/bash
# Quota snapshots on a timer: agy every hour (CLI only), full claude+codex+agy
# every 4th hour (temporary Rex tabs). Run under the orchestrator session.
D="$(cd "$(dirname "$0")" && pwd)"
case "${1:-}" in -h|--help) echo 'Usage: quota_loop.sh [0|1] (1 skips the initial full snapshot)'; exit ;; esac
. "$D/portable.sh"
i=${1:-0}  # pass 1 to skip the immediate full snapshot
while true; do
  if [ $((i % 4)) = 0 ]; then "$ORCH_PYTHON" "$D/quota_snapshot.py"; else "$ORCH_PYTHON" "$D/quota_snapshot.py" --agy-only; fi
  i=$((i + 1))
  sleep 3600
done
