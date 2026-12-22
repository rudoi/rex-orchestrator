#!/bin/bash
# Restart a Claude orchestrator on the installed Claude Code, resuming its conversation.
# A session cannot restart itself, so run this in a helper pane beside it:
#
#   rex split -b "$REX_BLOCK" --split=below --ratio 20 --label Restart --focus=false -- \
#     env ORCH_REPO="$ORCH_REPO" ORCH_STATE="$ORCH_STATE" "$KIT/scripts/restart_self.sh" "$REX_BLOCK" <session-id> [prompt]
#
# It waits for the target to exit, relaunches it with orch.sh's command and --resume <session-id>
# (the exact session, so another Claude in the same folder is never picked up), then sends the
# prompt. The helper pane closes itself. On failure it stays open with the reason.
# If the target is already a bare shell (after a Rex server restart), it only relaunches.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
usage() { sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; }
case "${1:-}" in -h|--help) usage; exit 0 ;; esac
[ $# -ge 2 ] || { usage >&2; exit 2; }
. "$HERE/portable.sh"
B=$1 SID=$2
PROMPT="${3:-You were restarted. Re-arm the worker watcher, read STATE.md and act on what is waiting.}"
[[ "$SID" =~ ^[0-9a-fA-F-]{36}$ ]] || { echo "restart_self.sh: session id must be a UUID" >&2; exit 2; }

fg() {
  local name
  name=$(rex block call -s "$B" -b "$B" process '{}' 2>/dev/null | jq -r '(.foreground // .child // {}) | (.argv0 // .name // "")')
  name=${name##*[/\\]}; name=${name%.[Ee][Xx][Ee]}; printf '%s\n' "${name#-}"
}
say() { echo "[restart $(date +%H:%M:%S)] $*"; }
fail() { say "FAILED: $*"; say "Close this pane when you have read it."; exec "${SHELL:-/bin/bash}"; }
wait_for() {  # wait_for is|not NAME SECONDS
  local i
  for ((i = 0; i < $3; i++)); do
    if [ "$1" = is ]; then [ "$(fg)" != "$2" ] || return 0; else [ "$(fg)" = "$2" ] || return 0; fi
    sleep 1
  done
  return 1
}

say "target $B, session $SID"
case "$(fg)" in
  claude)
    sleep 8   # let the turn that asked for the restart finish
    rex send --submit -s "$B" -b "$B" "/exit" || fail "could not reach the target pane"
    wait_for not claude 60 || fail "claude did not exit within 60 s (a confirm prompt?)"
    sleep 1 ;;
  fish|zsh|bash|sh|dash|ksh|nu|pwsh|powershell) ;;
  *) fail "the target runs '$(fg)', not claude or a shell" ;;
esac
cmd=$(ORCH_RESUME="$SID" "$HERE/orch.sh" cmd claude) || fail "orch.sh could not build the launch command"
rex send --submit -s "$B" -b "$B" "$cmd" || fail "could not reach the target pane"
wait_for is claude 60 || fail "claude did not start within 60 s"
say "claude is running; waiting for the conversation to load"
sleep 20
rex send --submit -s "$B" -b "$B" "$PROMPT" || fail "could not send the prompt"
say "done"
sleep 2
[ -z "${REX_BLOCK:-}" ] || rex block close "$REX_BLOCK" >/dev/null 2>&1
