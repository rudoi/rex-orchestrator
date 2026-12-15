#!/bin/bash
# Optional macOS helper for a user-approved screen reservation.
set -euo pipefail
if [ "${1:-}" = -h ] || [ "${1:-}" = --help ] || [ $# -eq 0 ]; then
  echo 'Usage: focuser.sh EXACT_PROCESS_NAME [seconds]'
  exit
fi
process=$1
duration=${2:-60}
[[ "$duration" =~ ^[1-9][0-9]*$ ]] || exit 2
end=$((SECONDS + duration))
while [ "$SECONDS" -lt "$end" ]; do
  while IFS= read -r pid; do
    [ -n "$pid" ] || continue
    if ! ps -o args= -p "$pid" | grep -q -- '--headless'; then
      osascript -e "tell application \"System Events\" to set frontmost of (first process whose unix id is $pid) to true" >/dev/null
    fi
  done < <(pgrep -x -- "$process")
  sleep 1
done
