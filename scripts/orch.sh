#!/bin/bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
HERE="$(native_path "$HERE")"   # these paths go into commands for other shells and programs
KIT="$(dirname "$HERE")"         # the folder with ROLE.md: the clone, or a private folder whose scripts link here
TEMPLATES="$(cd "$(dirname "$0")" && pwd -P)/../templates"

usage() {
  cat <<'EOF'
Usage: orch.sh up [provider] [repo-dir]
       orch.sh board
       orch.sh cmd [provider] [repo-dir]
Run from the project checkout, or set ORCH_REPO or pass repo-dir.
`board` replaces the Board pane in this window. ORCH_RESUME=<session-id> makes `cmd claude`
resume that conversation (restart_self.sh uses it).
EOF
}

# quote_words STYLE WORD...: one command line for a bash pane (STYLE=sh) or a PowerShell pane (ps).
quote_words() {
  local style=$1 w; shift
  for w in "$@"; do
    if [ "$style" = ps ]; then printf "'%s' " "${w//\'/\'\'}"; else printf '%q ' "$w"; fi
  done
}

launch_cmd() {  # $1 driver, $2 quoting style
  local prompt line extra=()
  while IFS= read -r line; do
    line=${line%$'\r'}; [ -z "$line" ] || extra+=("$line")
  done <<<"$("$ORCH_PYTHON" "$HERE/config.py" coordinator_args "$1")"
  prompt="You are the orchestrator. Read $KIT/ROLE.md and follow it on each turn. Run $HERE/briefing.sh --force and act on the briefing."
  case "$1" in
    claude)
      if [ -n "${ORCH_RESUME:-}" ]; then
        set -- "$2" claude ${extra[@]+"${extra[@]}"} --append-system-prompt-file "$KIT/ROLE.md" --resume "$ORCH_RESUME"
      else
        set -- "$2" claude ${extra[@]+"${extra[@]}"} --append-system-prompt-file "$KIT/ROLE.md" "$prompt"
      fi ;;
    codex) set -- "$2" codex -s workspace-write -a on-request --add-dir "$STATE_DIR" ${extra[@]+"${extra[@]}"} "$prompt" ;;
    agy) set -- "$2" agy --add-dir "$STATE_DIR" ${extra[@]+"${extra[@]}"} -i "$prompt" ;;
    *) printf 'Unknown provider: %s\n' "$1" >&2; return 2 ;;
  esac
  if [ "$1" = ps ]; then printf '& '; fi
  quote_words "$@"
}

# full_cmd STYLE: change to the repo, set the orchestrator environment, start the agent.
full_cmd() {
  local cmd
  cmd=$(launch_cmd "$driver" "$1") || return
  if [ "$1" = ps ]; then
    printf "Set-Location -LiteralPath %s; " "$(quote_words ps "$repo")"
    printf "\$env:ORCH_REPO=%s; \$env:ORCH_STATE=%s; " "$(quote_words ps "$repo")" "$(quote_words ps "$STATE_DIR")"
    [ -z "${ORCH_CONFIG:-}" ] || printf "\$env:ORCH_CONFIG=%s; " "$(quote_words ps "$ORCH_CONFIG")"
    printf '%s' "$cmd"
  else
    printf 'cd %q && %s%s' "$repo" "$(quote_words sh env "ORCH_REPO=$repo" "ORCH_STATE=$STATE_DIR" ${ORCH_CONFIG:+"ORCH_CONFIG=$ORCH_CONFIG"})" "$cmd"
  fi
}

# Shell of a Rex block: ps for PowerShell (the default pane shell on Windows), else sh.
pane_style() {
  local shell
  shell=$(rex block call -s "$1" -b "$2" process 2>/dev/null | jq -r '.child.name // ""')
  case "$shell" in pwsh*|powershell*) echo ps ;; *) echo sh ;; esac
}

add_board() {
  if [ -n "$ORCH_WINDOWS" ]; then
    # Rex starts the command natively on Windows, where neither env nor a .sh file runs.
    rex split -s "$1" -b "$2" --split=right --ratio 25 --label Board --focus=false --json \
      --env "ORCH_REPO=$repo" --env "ORCH_STATE=$STATE_DIR" \
      -- "$(cygpath -w "$ORCH_PYTHON")" "$HERE/board.py" "$STATE_DIR" | jq -r '.block_ids[0]'
  else
    rex split -s "$1" -b "$2" --split=right --ratio 25 --label Board --focus=false --json \
      -- env ORCH_REPO="$repo" ORCH_STATE="$STATE_DIR" "$HERE/board.sh" "$STATE_DIR" | jq -r '.block_ids[0]'
  fi
}

case "${1:-}" in -h|--help|"") usage; exit ;; up|board|cmd) ;; *) usage >&2; exit 2 ;; esac
repo="$(native_path "$(cd "${3:-${ORCH_REPO:-.}}" && pwd -P)")"
git -C "$repo" rev-parse --git-dir >/dev/null
export ORCH_REPO="$repo"
if [ -n "${ORCH_CONFIG:-}" ]; then
  ORCH_CONFIG="$("$ORCH_PYTHON" "$HERE/config.py" path)"
  export ORCH_CONFIG
fi
STATE_DIR="$("$ORCH_PYTHON" "$HERE/config.py" state_dir)"
export ORCH_STATE="$STATE_DIR"
case "$1" in
  up|cmd)
    providers=$("$ORCH_PYTHON" "$HERE/config.py" providers)
    prov="${2:-$(jq -r 'to_entries | map(select(.value!="manual"))
      | (map(select(.value=="claude")) | first) // first | .key // empty' <<<"$providers")}"
    [ -n "$prov" ] || { echo "Configure a CLI-backed provider first." >&2; exit 2; }
    driver=$("$ORCH_PYTHON" "$HERE/config.py" driver "$prov")
    ;;
esac
case "$1" in
  up)
    mkdir -p "$STATE_DIR"
    for file in STATE.md RULES.md assign.txt ledger.jsonl; do
      if [ ! -e "$STATE_DIR/$file" ]; then
        (set -o noclobber; cat "$TEMPLATES/$file" > "$STATE_DIR/$file")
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
    rex send --submit -s "$session" -b "$block" "$(full_cmd "$(pane_style "$session" "$block")")"
    printf 'Orchestrator window ready. Board pane: %s\n' "$board"
    ;;
  board)
    : "${REX_BLOCK:?run inside a Rex pane}"
    where=$(rex whoami --json)
    session=$(jq -er '.session_id' <<<"$where")
    window=$(jq -er '.window_id' <<<"$where")
    # Replace the board in this window only: another orchestrator's window has its own.
    old=$(rex session inspect "$session" --json | jq -r --arg w "$window" '.windows[] | select(.window_id==$w)
      | .layers[]?.blocks[]? | select(.label=="Board") | .block_id')
    for block in $old; do
      [ "$block" = "$REX_BLOCK" ] || rex block close "$block" >/dev/null
    done
    add_board "$session" "$REX_BLOCK"
    ;;
  cmd)  # for pasting into a pane: PowerShell syntax on Windows, where Rex panes run pwsh
    full_cmd "$([ -n "$ORCH_WINDOWS" ] && echo ps || echo sh)"; echo ;;
esac
