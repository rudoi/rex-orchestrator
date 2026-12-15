#!/bin/bash
# Blocking event wait for orchestrators without a background-monitor tool (codex).
# Runs tabs.sh (which also keeps tab titles current) until it prints a line that needs
# the orchestrator, or until the timeout. Prints every CHANGE line seen, then exits.
# Usage: wait_event.sh <rex-session-id> <assignments-file> [timeout-seconds=540]
# Exit 0: at least one actionable event printed. Exit 2: timed out, nothing actionable
# (re-run it). Progress-only changes are printed but don't end the wait.
case "${1:-}" in -h|--help) echo 'Usage: wait_event.sh <rex-session> <assignments-file> [timeout-seconds]'; exit ;; esac
S="${1:?usage: wait_event.sh <rex-session-id> <assignments-file> [timeout-s]}"
ASSIGN="${2:?usage: wait_event.sh <rex-session-id> <assignments-file> [timeout-s]}"
TIMEOUT="${3:-540}"
DIR="$(cd "$(dirname "$0")" && pwd)"
ACT='✋|❓|🔐|⛔|stop=done|ERROR|[Ee]rror'

end=$((SECONDS + TIMEOUT)); rc=2
# tabs.sh output comes through a fifo so the read loop can time out.
tmp=$(mktemp -d) || exit
fifo="$tmp/events"
mkfifo "$fifo" || { rmdir "$tmp"; exit 1; }
"$DIR/tabs.sh" "$S" "$ASSIGN" > "$fifo" &
pid=$!
trap 'kill "$pid" 2>/dev/null; rm -f "$fifo"; rmdir "$tmp"' EXIT
exec 3<"$fifo"; rm -f "$fifo"
while [ $SECONDS -lt $end ]; do
  if IFS= read -r -t 5 line <&3; then
    echo "$line"
    if grep -qE "$ACT" <<<"$line"; then
      rc=0
      # Drain whatever else lands in the next cycle, so one wake covers simultaneous events.
      while IFS= read -r -t 12 more <&3; do echo "$more"; done
      break
    fi
  fi
done
[ $rc = 2 ] && echo "TIMEOUT no actionable event in ${TIMEOUT}s"
exit $rc
