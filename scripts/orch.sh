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
       orch.sh panes
       orch.sh cmd [provider] [repo-dir]
Run from the project checkout, or set ORCH_REPO or pass repo-dir.
`up` makes sure this project has one coordinator tab with its Board, Usage and Watch panes, and goes to it.
Run it as often as you like: it opens, starts or stops only what is missing or left over. It keeps a running
coordinator's conversation. The tab is in the Rex session "orchestrator" (ORCH_SESSION names another).
`panes` opens whichever of the Board, Usage and Watch panes is missing beside the coordinator. Run it in
the coordinator's pane. `board` replaces the Board pane in this window. ORCH_RESUME=<session-id> makes `cmd claude`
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

# add_pane SESSION BLOCK LABEL SCRIPT DIRECTION RATIO: open one of the kit's panes beside BLOCK and print its ID.
add_pane() {
  local conf=() new
  if [ -n "$ORCH_WINDOWS" ]; then
    # Rex starts the command natively on Windows, where neither env nor a .sh file runs.
    [ -z "${ORCH_CONFIG:-}" ] || conf=(--env "ORCH_CONFIG=$ORCH_CONFIG")
    new=$(rex split -s "$1" -b "$2" --split="$5" --ratio "$6" --label "$3" --focus=false --json \
      --env "ORCH_REPO=$repo" --env "ORCH_STATE=$STATE_DIR" ${conf[@]+"${conf[@]}"} \
      -- "$(cygpath -w "$ORCH_PYTHON")" "$HERE/$4.py" "$STATE_DIR" | jq -r '.block_ids[0]')
  else
    [ -z "${ORCH_CONFIG:-}" ] || conf=("ORCH_CONFIG=$ORCH_CONFIG")
    new=$(rex split -s "$1" -b "$2" --split="$5" --ratio "$6" --label "$3" --focus=false --json \
      -- env ORCH_REPO="$repo" ORCH_STATE="$STATE_DIR" ${conf[@]+"${conf[@]}"} "$HERE/$4.sh" "$STATE_DIR" | jq -r '.block_ids[0]')
  fi
  size_pane "$1" "$2" "$new" "$5" "$6"
  echo "$new"
}

# size_pane SESSION BLOCK NEW DIRECTION RATIO: in the tab on screen, Rex gives a new pane an even share whatever
# --ratio says. A size set afterwards stays.
size_pane() {
  rex api call session.resize_pane "$(jq -n --arg s "$1" --arg b "$2" --arg n "$3" --arg d "$4" --argjson r "$5" '
    ($d == "above" or $d == "left") as $first
    | {session_id: $s, direction: (if $d == "above" or $d == "below" then "vertical" else "horizontal" end),
       before_block_id: (if $first then $n else $b end), after_block_id: (if $first then $b else $n end),
       ratio: ((if $first then $r else 100 - $r end) / 100)}')" >/dev/null 2>&1 || true
}

# labelled SESSION WINDOW LABEL: the panes with that label in the window.
labelled() {
  rex session inspect "$1" --json | jq -r --arg w "$2" --arg l "$3" '.windows[] | select(.window_id==$w)
    | .layers[]?.blocks[]? | select(.label==$l) | .block_id'
}

# add_board SESSION WINDOW BLOCK: open the board above the Watch pane, or right of BLOCK without one.
add_board() {
  local watch
  watch=$(labelled "$1" "$2" Watch | head -1)
  if [ -n "$watch" ]; then add_pane "$1" "$watch" Board board above 75
  else add_pane "$1" "$3" Board board right 25; fi
}

# add_usage SESSION BOARD: open the usage pane under the board. The other two get their place from each other, so
# close it with close_usage before opening one of them.
add_usage() { add_pane "$1" "$2" Usage usage below 17; }
close_usage() {
  local block
  for block in $(labelled "$1" "$2" Usage); do rex block close "$block" >/dev/null 2>&1 || true; done
}

# front SESSION BLOCK: the pane's foreground program, without folder, extension or login dash.
front() {
  local name
  name=$(rex block call -s "$1" -b "$2" process '{}' 2>/dev/null | jq -r '(.foreground // .child // {}) | (.argv0 // .name // "")')
  name=${name##*[/\\]}; name=${name%.[Ee][Xx][Ee]}
  printf '%s\n' "$name"
}

# closed BLOCK: true when Rex answers that the pane is in no tab. After a close in the app, Rex keeps the
# programs running outside any tab for undo, so a live process does not prove an open pane.
closed() {
  REX_BLOCK=$1 rex whoami --json 2>/dev/null | jq -e '.instance_id and .window_id==null' >/dev/null
}

# take_lock NAME SECONDS: wait that long for $STATE_DIR/NAME. It is given back on exit.
LOCKS=""
give_back() { local l; for l in $LOCKS; do rmdir "$STATE_DIR/$l" 2>/dev/null || true; done; }
trap give_back EXIT
take_lock() {
  local end=$((SECONDS + $2))
  until mkdir "$STATE_DIR/$1" 2>/dev/null; do
    # One left by a killed run does not count.
    if [ -n "$(find "$STATE_DIR/$1" -maxdepth 0 -mmin +2 2>/dev/null)" ]; then rmdir "$STATE_DIR/$1" 2>/dev/null || true; continue; fi
    [ $SECONDS -lt $end ] || return 1
    sleep 1
  done
  LOCKS="$LOCKS $1"
}

# stop_leftover_watcher: end the watcher whose pane was closed, so that a new one can start.
stop_leftover_watcher() {
  local pid
  pid=$(jq -r '.pid // empty' "$STATE_DIR/.watcher.json" 2>/dev/null)
  [[ "$pid" =~ ^[0-9]+$ ]] || return 0
  if [ -n "$ORCH_WINDOWS" ]; then taskkill //F //PID "$pid" >/dev/null 2>&1 || true
  else
    kill "$pid" 2>/dev/null || true
    for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    kill -9 "$pid" 2>/dev/null || true
  fi
  rm -f "$STATE_DIR/.watcher.json"
  echo "stopped the watcher of a closed tab"
}

# find_coordinator SESSION: this project's coordinator pane if its tab is open. That is the recorded pane, or
# else an agent in the project's folder in one of the "orchestrator" tabs.
find_coordinator() {
  local block cwd
  block=$(cat "$STATE_DIR/.coordinator" 2>/dev/null || true)
  if [ -n "$block" ] && ! closed "$block"; then echo "$block"; return; fi
  [ -n "$1" ] || return 0
  for block in $(rex session inspect "$1" --json | jq -r '.windows[] | select((.label // "") | startswith("orchestrator"))
      | .layers[]?.blocks[]?.block_id'); do
    case "$(front "$1" "$block")" in claude|codex|codex-*|agy|antigravity*) ;; *) continue ;; esac
    cwd=$(rex block call -s "$1" -b "$block" process '{}' 2>/dev/null | jq -r '(.foreground // .child // {}).cwd // ""')
    if [ "${cwd//\\//}" = "$repo" ]; then echo "$block"; return; fi
  done
}

# revive SESSION BLOCK SCRIPT: Rex restored one of our panes as a bare shell, so type its command in.
revive() {
  local cmd
  if [ "$(pane_style "$1" "$2")" = ps ]; then
    cmd="\$env:ORCH_REPO=$(quote_words ps "$repo"); \$env:ORCH_STATE=$(quote_words ps "$STATE_DIR"); "
    [ -z "${ORCH_CONFIG:-}" ] || cmd+="\$env:ORCH_CONFIG=$(quote_words ps "$ORCH_CONFIG"); "
    cmd+="& $(quote_words ps "$(native_path "$ORCH_PYTHON")" "$HERE/$3.py" "$STATE_DIR")"
  else
    cmd=$(quote_words sh env "ORCH_REPO=$repo" "ORCH_STATE=$STATE_DIR" ${ORCH_CONFIG:+"ORCH_CONFIG=$ORCH_CONFIG"} "$HERE/$3.sh" "$STATE_DIR")
  fi
  rex send --submit -s "$1" -b "$2" "$cmd"
}

# running_pane SESSION WINDOW LABEL SCRIPT: set $pane to our open pane with that label, or to nothing. One that
# Rex restored as a shell gets its command back.
running_pane() {
  local block
  pane=
  for block in $(labelled "$1" "$2" "$3"); do
    case "$(front "$1" "$block")" in
      "") continue ;;
      -*|fish|zsh|pwsh|powershell) revive "$1" "$block" "$4"; echo "restarted $3" ;;
    esac
    pane=$block; return
  done
}

# ensure_panes SESSION WINDOW BLOCK: open the Board, Usage and Watch panes that are missing.
ensure_panes() {
  local board pane
  # Two callers at once (the watcher and a briefing) must not both open a pane. The Board and the Watch
  # pane try again in a minute; anyone else waits.
  take_lock .panes.lock "${ORCH_PANES_WAIT:-20}" || return 0
  running_pane "$1" "$2" Board board; board=$pane
  if [ -z "$board" ]; then close_usage "$1" "$2"; board=$(add_board "$1" "$2" "$3"); echo "opened Board"; fi
  [ "${ORCH_PANES_ONLY:-}" = Board ] || ensure_watch "$1" "$2" "$board"
  running_pane "$1" "$2" Usage usage
  if [ -z "$pane" ]; then add_usage "$1" "$board" >/dev/null; echo "opened Usage"; fi
}

# ensure_watch SESSION WINDOW BOARD: open the Watch pane when no watcher runs.
ensure_watch() {
  local block pane
  # The watcher's heartbeat counts, wherever its pane is: a second watcher would report twice.
  case "$("$ORCH_PYTHON" "$HERE/inbox.py" "$STATE_DIR" --status)" in up*)
    pane=$(jq -r '.pane // empty' "$STATE_DIR/.watcher.json" 2>/dev/null || true)
    if [ -z "$pane" ] || ! closed "$pane"; then return 0; fi
    stop_leftover_watcher ;;
  esac
  for block in $(labelled "$1" "$2" Watch); do
    case "$(front "$1" "$block")" in
      -*|fish|zsh|pwsh|powershell) revive "$1" "$block" watcher; echo "restarted Watch"; return 0 ;;
      *) rex block close "$block" >/dev/null 2>&1 || true ;;   # our own pane, with no heartbeat for a minute
    esac
  done
  close_usage "$1" "$2"
  add_pane "$1" "$3" Watch watcher below 25 >/dev/null
  echo "opened Watch"
}

case "${1:-}" in -h|--help|"") usage; exit ;; up|board|panes|cmd) ;; *) usage >&2; exit 2 ;; esac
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
    take_lock .up.lock 60 || { echo "Another orch.sh up is still running for this project." >&2; exit 1; }
    for file in STATE.md RULES.md assign.txt ledger.jsonl; do
      if [ ! -e "$STATE_DIR/$file" ]; then
        (set -o noclobber; cat "$TEMPLATES/$file" > "$STATE_DIR/$file")
      fi
    done
    name=${ORCH_SESSION:-orchestrator}
    session=$(rex ls --json | jq -r --arg n "$name" '.sessions[] | select(.label==$n or .session_id==$n) | .session_id' | head -1)
    block=$(find_coordinator "$session")
    running=""
    if [ -n "$block" ]; then
      session=$(REX_BLOCK=$block rex whoami --json | jq -er '.session_id')
      running=$(front "$session" "$block"); running=${running#-}
      case "$running" in
        codex-*) running=codex ;; antigravity*) running=agy ;;
        fish|zsh|bash|sh|dash|ksh|nu|pwsh|powershell) running="" ;;   # the agent has ended: start it here again
        claude|codex|agy) ;;
        *) echo "The coordinator's tab runs '${running:-something Rex cannot name}'. End that, then run this again." >&2; exit 1 ;;
      esac
    elif [ -z "$session" ]; then
      created=$(rex new "$name" -c "$repo" --window "orchestrator ($prov)" --json)
      session=$(jq -er '.session_id' <<<"$created")
      block=$(rex session inspect -s "$session" --json | jq -er '.windows[0].block_ids[0] // .initial_windows[0].block_ids[0]')
    else
      created=$(rex window new "orchestrator ($prov)" -s "$session" -c "$repo" --focus --json)
      block=$(jq -er '.block_ids[0]' <<<"$created")
    fi
    printf '%s\n' "$block" > "$STATE_DIR/.coordinator"
    window=$(REX_BLOCK=$block rex whoami --json | jq -r '.window_id')
    ensure_panes "$session" "$window" "$block"
    if [ -z "$running" ]; then
      rex send --submit -s "$session" -b "$block" "$(full_cmd "$(pane_style "$session" "$block")")"
      # Hold the lock until it runs, so that a second call does not type the command again.
      for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
        sleep 1; running=$(front "$session" "$block")
        case "$running" in "$driver"|"$driver"-*) break ;; esac
        running=""
      done
      [ -n "$running" ] || echo "$prov has not started yet. Look at the tab: it may have ended or be asking something." >&2
      echo "started $prov"
    fi
    rex window focus "$window" -s "$session" >/dev/null 2>&1 || true
    if [ -n "${2:-}" ] && [ -n "$running" ] && [ "${running%%-*}" != "$driver" ]; then
      echo "The coordinator runs $running. To change to $prov, end it in its tab and run this again." >&2; exit 1
    fi
    echo 'Orchestrator window ready.'
    ;;
  board)
    : "${REX_BLOCK:?run inside a Rex pane}"
    where=$(rex whoami --json)
    session=$(jq -er '.session_id' <<<"$where")
    window=$(jq -er '.window_id' <<<"$where")
    # Replace the board in this window only: another orchestrator's window has its own.
    for block in $(labelled "$session" "$window" Board); do
      [ "$block" = "$REX_BLOCK" ] || rex block close "$block" >/dev/null
    done
    close_usage "$session" "$window"
    board=$(add_board "$session" "$window" "$REX_BLOCK")
    add_usage "$session" "$board" >/dev/null
    printf '%s\n' "$board"
    ;;
  panes)
    : "${REX_BLOCK:?run inside the coordinator Rex pane}"
    where=$(rex whoami --json)
    if [ -z "${ORCH_PANES_ONLY:-}" ]; then printf '%s\n' "$REX_BLOCK" > "$STATE_DIR/.coordinator"; fi
    ensure_panes "$(jq -er '.session_id' <<<"$where")" "$(jq -er '.window_id' <<<"$where")" "$REX_BLOCK"
    ;;
  cmd)  # for pasting into a pane: PowerShell syntax on Windows, where Rex panes run pwsh
    full_cmd "$([ -n "$ORCH_WINDOWS" ] && echo ps || echo sh)"; echo ;;
esac
