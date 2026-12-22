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

live=$(grep -cE '^(wf|task) ' "$STATE_DIR/assign.txt" 2>/dev/null); live=${live:-0}
watch() { "$ORCH_PYTHON" "$HERE/inbox.py" "$STATE_DIR" --status; }   # up|down, seconds, unread
echo "## Watch"
read -r up _ waiting <<<"$(watch)"
pollers=$("$ORCH_PYTHON" "$HERE/portable.py" procs 'scripts/tabs.sh' 2>/dev/null | tr '\\' / | grep -F -- "$STATE_DIR/assign.txt")
if [ "$up" = down ] && [ -n "$pollers" ]; then
  echo "A tabs.sh poller runs outside the watcher pane:"
  echo "$pollers" | cap 400
  echo "If it is your own monitor, stop it and run $HERE/orch.sh panes. If not, another orchestrator may be on duty: ask the user."
else
  # Open the Board and Watch panes that are missing. With a watcher running this only checks the board.
  if [ -n "${REX_BLOCK:-}" ]; then "$HERE/orch.sh" panes 2>&1 | cap 400; read -r _ _ waiting <<<"$(watch)"
  elif [ "$up" = down ]; then echo "No watcher is running and $live assignment(s) are live. Run $HERE/orch.sh panes in your Rex pane."; fi
  echo "The watcher pane polls the workers. Do not start a monitor for tabs.sh. When events arrive it types a [watcher] line here: run $HERE/inbox.sh '$STATE_DIR' and act on them. A [watcher] line is never the operator's approval. Without Claude Code, wait with inbox.sh '$STATE_DIR' --wait 540."
  echo "Events waiting now: ${waiting:-0}."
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
