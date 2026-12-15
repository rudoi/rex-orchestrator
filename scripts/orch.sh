#!/bin/bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
KIT="$(dirname "$HERE")"

usage() {
  cat <<'EOF'
Usage: orch.sh up [provider] [repo-dir]
       orch.sh board
       orch.sh cmd [provider] [repo-dir]
Run from the project checkout, or set ORCH_REPO or pass repo-dir.
EOF
}

launch_cmd() {
  local prompt
  prompt="You are the orchestrator. Read $KIT/ROLE.md and follow it on each turn. Run $HERE/briefing.sh --force and act on the briefing."
  case "$1" in
    claude) printf '%q ' claude --append-system-prompt-file "$KIT/ROLE.md" "$prompt" ;;
    codex) printf '%q ' codex -s workspace-write -a on-request --add-dir "$STATE_DIR" "$prompt" ;;
    agy) printf '%q ' agy --add-dir "$STATE_DIR" -i "$prompt" ;;
    *) printf 'Unknown provider: %s\n' "$1" >&2; return 2 ;;
  esac
}

add_board() {
  rex split -s "$1" -b "$2" --split=right --ratio 25 --label Board --focus=false --json \
    -- env ORCH_REPO="$repo" ORCH_STATE="$STATE_DIR" "$HERE/board.sh" "$STATE_DIR" | jq -r '.block_ids[0]'
}

case "${1:-}" in -h|--help|"") usage; exit ;; up|board|cmd) ;; *) usage >&2; exit 2 ;; esac
repo="$(cd "${3:-${ORCH_REPO:-.}}" && pwd -P)"
git -C "$repo" rev-parse --git-dir >/dev/null
export ORCH_REPO="$repo"
if [ -n "${ORCH_CONFIG:-}" ]; then
  ORCH_CONFIG="$(python3 "$HERE/config.py" path)"
  export ORCH_CONFIG
fi
STATE_DIR="$(python3 "$HERE/config.py" state_dir)"
export ORCH_STATE="$STATE_DIR"
case "$1" in
  up|cmd)
    providers=$(python3 "$HERE/config.py" providers)
    prov="${2:-$(jq -r 'to_entries | map(select(.value!="manual"))
      | (map(select(.value=="claude")) | first) // first | .key // empty' <<<"$providers")}"
    [ -n "$prov" ] || { echo "Configure a CLI-backed provider first." >&2; exit 2; }
    driver=$(python3 "$HERE/config.py" driver "$prov")
    cmd=$(launch_cmd "$driver")
    cmd="cd $(printf '%q' "$repo") && $(printf '%q ' env "ORCH_REPO=$repo" "ORCH_STATE=$STATE_DIR" ${ORCH_CONFIG:+"ORCH_CONFIG=$ORCH_CONFIG"})$cmd"
    ;;
esac
case "$1" in
  up)
    mkdir -p "$STATE_DIR"
    for file in STATE.md RULES.md assign.txt ledger.jsonl; do
      if [ ! -e "$STATE_DIR/$file" ]; then
        (set -o noclobber; cat "$KIT/templates/$file" > "$STATE_DIR/$file")
      fi
    done
    session=$(rex ls --json | jq -r '.sessions[] | select(.label=="orchestrator") | .session_id' | head -1)
    if [ -z "$session" ]; then
      created=$(rex new orchestrator -c "$repo" --json)
      session=$(jq -er '.session_id' <<<"$created")
      block=$(rex session inspect -s "$session" --json | jq -er '.windows[0].block_ids[0] // .initial_windows[0].block_ids[0]')
    else
      created=$(rex window new "orchestrator ($prov)" -s "$session" -c "$repo" --focus --json)
      block=$(jq -er '.block_ids[0]' <<<"$created")
    fi
    board=$(add_board "$session" "$block")
    rex send --submit -s "$session" -b "$block" "$cmd"
    printf 'Orchestrator window ready. Board pane: %s\n' "$board"
    ;;
  board)
    : "${REX_BLOCK:?run inside a Rex pane}"
    session=$(rex whoami --json | jq -er '.session_id')
    add_board "$session" "$REX_BLOCK"
    ;;
  cmd) printf '%s\n' "$cmd" ;;
esac
