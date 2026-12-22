#!/bin/bash
# Orchestrator briefing: the live state a fresh orchestrator needs before its first move.
# As a Claude SessionStart hook it reads the hook JSON on stdin and prints only when the
# session runs as the orchestrator agent (claude --agent orchestrator); stdout becomes
# context. It fires on startup, resume, /clear and compaction.
# codex/agy orchestrators run it by hand: briefing.sh --force
case "${1:-}" in -h|--help) echo 'Usage: briefing.sh [--force]'; exit ;; esac
HERE="$(cd "$(dirname "$0")" && pwd)"
source_kind=manual
if [ "${1:-}" != "--force" ]; then   # the hook fires in every session: leave the others early
  input=$(cat)
  case "$input" in *orchestrator*) ;; *) exit 0 ;; esac
fi
. "$HERE/portable.sh"
if [ "${1:-}" != "--force" ]; then
  [ "$(jq -r '.agent_type // empty' <<<"$input" 2>/dev/null)" = orchestrator ] || exit 0
  source_kind=$(jq -r '.source // "startup"' <<<"$input")
fi
HOME_DIR="$(native_path "$(dirname "$HERE")")"
STATE_DIR="$("$ORCH_PYTHON" "$HERE/config.py" state_dir)" || exit
RULES="$("$ORCH_PYTHON" "$HERE/config.py" merge_rules)" || exit

cap() { head -c "$1"; }   # SessionStart output is capped at 10,000 characters overall

echo "# Orchestrator briefing ($source_kind, $(date '+%Y-%m-%d %H:%M'))"
echo
case "$source_kind" in
  clear|compact) echo "Context was reset ($source_kind). Your role is unchanged (ROLE.md is in your system prompt). Re-read the state below before acting; anything you remember from before the reset may be stale." ;;
  *) echo "You hold the orchestrator role (ROLE.md). Home: $HOME_DIR. State directory: $STATE_DIR." ;;
esac
echo

pollers=$("$ORCH_PYTHON" "$HERE/portable.py" procs 'orchestrator/scripts/tabs.sh' 2>/dev/null | tr '\\' / | grep -F -- "$STATE_DIR/assign.txt")
live=$(grep -cE '^(wf|task) ' "$STATE_DIR/assign.txt" 2>/dev/null); live=${live:-0}
echo "## Watch"
if [ -n "$pollers" ]; then
  echo "A tabs.sh poller is running:"
  echo "$pollers" | cap 400
  echo "If you did not start it in this session, another orchestrator may be on duty: stop and ask the user. If it is yours from before a /clear, leave it running."
elif [ "$live" -gt 0 ]; then
  run_py=; [ -z "$ORCH_WINDOWS" ] || run_py="scripts/py "   # python3 is the Store stub on Windows
  echo "No poller is running and $live assignment(s) are live. Arm the monitor now: scripts/tabs.sh <S> $STATE_DIR/assign.txt 2>&1 | ${run_py}scripts/watch_filter.py $STATE_DIR (playbooks/dispatch.md, Setup step 4)."
else
  echo "No poller and no live assignments."
fi
echo

echo "## assign.txt"
grep -E '^(wf|task) ' "$STATE_DIR/assign.txt" 2>/dev/null | cut -c1-220 | head -20 | sed 's/^/    /'
echo

echo "## STATE.md"
if [ -f "$STATE_DIR/STATE.md" ]; then cap 6000 < "$STATE_DIR/STATE.md"; else echo "(missing: copy templates/STATE.md into the state directory)"; fi
echo
echo

echo "## Quota"
q=$(grep '"ev": *"quota"' "$STATE_DIR/ledger.jsonl" 2>/dev/null | tail -1)
if [ -z "$q" ]; then
  echo "No quota snapshot yet. Take one (playbooks/routing.md, Capacity)."
else
  "$HOME_DIR/scripts/ledger.sh" report 2>/dev/null | awk '/^Quota/{f=1} /^Dispatches/{f=0} f' | cap 800
  age_h=$(( ( $(date -u +%s) - $(iso_epoch "$(jq -r .ts <<<"$q")") ) / 3600 ))
  [ "$age_h" -ge 12 ] && echo "Snapshot is ${age_h}h old: take a fresh one."
fi
echo
echo "Standing rules: $RULES (read before granting a gate or authorizing a merge). Journal: $STATE_DIR/journal.md."
