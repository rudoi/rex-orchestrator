#!/bin/bash
# One-command task start: reset the worker's tab, start the workflow, send the context,
# then record it (assign.txt line, ledger dispatch, STATE.md assignment block).
# Usage: dispatch.sh <worktree> <task-id> <provider> <model> <effort> <context-file>
#                    [--side NAME] [--plain] [--trial NAME] [--desc TEXT] [--dry-run]
#   worktree   configured worktree basename
#   provider   alias mapped to an installed CLI driver in the config
#   context    file with the brief. Claude gets "/workflow <id>" and the path of a copy in <state>/briefs,
#              because a long message would arrive as text and not start the command. Codex and agy get
#              "$workflow <id>" and the text itself.
#   --side     run the task in a tab of its own, called NAME, beside the worktree's own tab. Opens the tab when
#              there is none. <worktree> can then also be the path of any folder. Two tabs in one worktree
#              share its branch and files.
#   --plain    send the brief without the workflow command ("require_workflow": true in the config forbids it)
# Usage: dispatch.sh --free NAME [--note TEXT] [--force] [--dry-run]
#   The task in that worktree or side tab is over: marks it free in STATE.md, removes its assign.txt line and
#   resets the tab's title to "NAME 💤". Safe to repeat. Refused (exit 3) while the worker works, unless --force.
# Env: ORCH_STATE (state dir), S (Rex worker session; default: configured worker_session, or the
#      worker's host session for a worktree on another machine).
# --dry-run prints every action and sends/writes nothing. Claim the task first (tasks.py claim).
# A bare shell in the pane gets the provider launched first (launch.sh). Another provider or program
# stops the dispatch: swap it first (providers.md).
# Exit: 4 = sent and recorded, but Claude did not start /workflow: look at the pane.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
usage() { sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; }
case "${1:-}" in -h|--help) usage; exit 0 ;; esac
. "$HERE/portable.sh"
STATE_DIR="$("$ORCH_PYTHON" "$HERE/config.py" state_dir)" || exit
export ORCH_STATE="$STATE_DIR"
export ORCH_REPO="$("$ORCH_PYTHON" "$HERE/config.py" repo)"

ASSIGN="$STATE_DIR/assign.txt"
# The name of an assignment is its folder's, or the one in "name=path".
NAME_OF='function name_of(x,  p) { gsub(/\\/,"/",x); sub(/\/$/,"",x)
  if (match(x, /^[A-Za-z0-9][A-Za-z0-9_-]*=/)) return substr(x, 1, RLENGTH-1)
  return p[split(x,p,"/")] }'
line_of() { awk -v w="$1" "$NAME_OF"' { sub(/\r$/, "") } ($1=="wf"||$1=="task") && name_of($2)==w { print; exit }' "$ASSIGN" 2>/dev/null; }

# --free NAME: the tab's task is over. The poller also resets the title of a tab whose line went away; doing
# it here as well shows the result at once and works while no poller runs.
if [ "${1:-}" = --free ]; then
  WT=${2:-}; NOTE="" DRY=0 FORCE=0
  [[ "$WT" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { echo "dispatch.sh: --free needs the name of a tab" >&2; exit 2; }
  shift 2
  while [ $# -gt 0 ]; do
    case "$1" in
      --note) NOTE=${2:?--note needs text}; shift 2 ;;
      --force) FORCE=1; shift ;;
      --dry-run) DRY=1; shift ;;
      *) echo "dispatch.sh: unknown option $1 for --free" >&2; exit 2 ;;
    esac
  done
  S="${S:-$("$ORCH_PYTHON" "$HERE/config.py" worker_session)}"
  [ -n "$S" ] || { echo "dispatch.sh: set worker_session or S" >&2; exit 1; }
  LINE=$(line_of "$WT"); ID=""
  if [ -n "$LINE" ]; then read -r _ _ ID WIN BLK _ <<<"$LINE"
  elif [ -f "$STATE_DIR/${WT}_ids.txt" ]; then read -r WIN BLK _ < <(tr -d '\r' < "$STATE_DIR/${WT}_ids.txt")
  else echo "dispatch.sh: no assign.txt line and no ${WT}_ids.txt for $WT" >&2; exit 1; fi
  if [ "$FORCE" = 0 ] && [ -n "$LINE" ] && rex capture -s "$S" -b "$BLK" --trim 2>/dev/null | grep -v '^[[:space:]]*$' |
      tail -n 15 | grep -qE 'esc to (interrupt|cancel)|Waiting for [0-9]+ background agent'; then
    echo "dispatch.sh: the worker in $WT is still working on #$ID; nothing changed. --force frees the tab anyway." >&2; exit 3
  fi
  if [ "$DRY" = 1 ]; then echo "DRY: free $WT${ID:+ (#$ID)}: STATE.md block, assign.txt line, title \"$WT 💤\""; exit 0; fi
  if [ -n "$LINE" ]; then
    "$ORCH_PYTHON" "$HERE/state.py" --state "$STATE_DIR" assign-free "$WT" "${NOTE:-#$ID ended, freed $(date +%F\ %H:%M)}" >/dev/null || exit
    echo "$WIN $BLK" > "$STATE_DIR/${WT}_ids.txt" || exit   # the next dispatch finds the tab here
    tmp=$(mktemp "$STATE_DIR/.assign.XXXXXX") || exit
    awk -v w="$WT" "$NAME_OF"' ($1=="wf"||$1=="task") && name_of($2)==w { next } { print }' "$ASSIGN" > "$tmp" && mv "$tmp" "$ASSIGN" || exit
  fi
  rm -f "$STATE_DIR/.tabs_last/$WT"   # so that the poller titles the tab anew if the same task comes back
  # Leave a title that somebody gave the tab by hand.
  label=$(rex window list -s "$S" --json 2>/dev/null | jq -r --arg w "$WIN" '.windows[]? | select(.window_id==$w) | .label // ""')
  if [[ "$label" =~ ^"$WT "[0-9]+" " ]]; then rex window rename -s "$S" "$WIN" "$WT 💤" >/dev/null || exit; fi
  if [ -n "$LINE" ]; then echo "freed $WT (was: $LINE)"; else echo "$WT was already free"; fi
  exit 0
fi

[ $# -ge 6 ] || { usage >&2; exit 2; }
WT=$1 ID=$2 PROV=$3 MODEL=$4 EFFORT=$5 CTX=$6; shift 6
TRIAL="" DESC="" DRY=0 MODE=wf NOT_STARTED="" SIDE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --trial) TRIAL=${2:?--trial needs a name}; shift 2 ;;
    --desc) DESC=${2:?--desc needs text}; shift 2 ;;
    --side) SIDE=${2:?--side needs a name}; shift 2 ;;
    --plain) MODE=task; shift ;;
    --dry-run) DRY=1; shift ;;
    *) echo "dispatch.sh: unknown option $1" >&2; usage >&2; exit 2 ;;
  esac
done
DRIVER=$("$ORCH_PYTHON" "$HERE/config.py" driver "$PROV") || exit 2
[ "$DRIVER" != manual ] || { echo "dispatch.sh: manual providers have no Rex driver" >&2; exit 2; }
if [ "$MODE" = task ]; then
  required=$("$ORCH_PYTHON" "$HERE/config.py" require_workflow) || exit 2
  [ -z "$required" ] || { echo "dispatch.sh: this project sets require_workflow, so every task starts with the workflow command. Drop --plain: the workflow decides which steps a small task skips." >&2; exit 2; }
fi
[[ "$ID" =~ ^[1-9][0-9]*$ ]] || { echo "dispatch.sh: task id must be a number" >&2; exit 2; }
SIDE_PATH=""
if [ -n "$SIDE" ]; then
  [[ "$SIDE" =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ ]] || { echo "dispatch.sh: --side takes letters, digits, - and _" >&2; exit 2; }
  paths=$("$ORCH_PYTHON" "$HERE/config.py" worktrees) || exit
  while IFS= read -r candidate; do
    [ "${candidate##*/}" != "$SIDE" ] || { echo "dispatch.sh: --side $SIDE is the name of a worktree" >&2; exit 2; }
    [ "${candidate##*/}" != "$WT" ] || SIDE_PATH=$candidate
  done <<<"$paths"
  if [ -z "$SIDE_PATH" ] && [[ "$WT" == *[/\\]* ]] && [ -d "$WT" ]; then SIDE_PATH=$(native_path "$(cd "$WT" && pwd)"); fi
  [ -n "$SIDE_PATH" ] || { echo "dispatch.sh: $WT is neither a configured worktree nor a folder path" >&2; exit 2; }
  [[ "$SIDE_PATH" != *[[:space:]]* ]] || { echo "dispatch.sh: the folder path must contain no whitespace" >&2; exit 2; }
  WT=$SIDE   # the tab's name stands in for the worktree's from here on
fi
[[ "$WT" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { echo "dispatch.sh: invalid worktree name" >&2; exit 2; }
[ -f "$CTX" ] || { echo "dispatch.sh: context file not found: $CTX" >&2; exit 2; }
if [ "$DRY" = 0 ] && { [ ! -f "$ASSIGN" ] || [ ! -f "$STATE_DIR/STATE.md" ]; }; then
  echo "dispatch.sh: initialize state with orch.sh up before dispatching" >&2
  exit 1
fi

# Rex worker session, on the worktree's own host
HOST=$("$ORCH_PYTHON" "$HERE/config.py" host "$WT" 2>/dev/null) || HOST=local
SRV=$("$ORCH_PYTHON" "$HERE/config.py" server "$HOST") || exit 2
if [ -n "$SRV" ]; then
  S="${S:-$("$ORCH_PYTHON" "$HERE/config.py" session "$HOST")}"
  RX() { timeout "${ORCH_REMOTE_TIMEOUT:-60}" rex -S "$SRV" "$@"; }
else
  S="${S:-$("$ORCH_PYTHON" "$HERE/config.py" worker_session)}"
  RX() { rex "$@"; }
fi
[ -n "$S" ] || { echo "dispatch.sh: set worker_session (or hosts.$HOST.worker_session) or S" >&2; exit 1; }

# Window and block: current assign.txt line first, else <wt>_ids.txt
LINE=$(line_of "$WT")
WTPATH=""; WIN=""; BLK=""
if [ -n "$LINE" ]; then read -r _ WTPATH _ WIN BLK OLDDESC <<<"$LINE"; WTPATH=${WTPATH//\\//}; fi
if [ -n "$SIDE" ]; then
  if [ -n "$WTPATH" ] && [ "${WTPATH#"$SIDE="}" != "$SIDE_PATH" ]; then
    echo "dispatch.sh: the tab $SIDE belongs to ${WTPATH#"$SIDE="}. Close it and remove its assign.txt line, or use another name." >&2; exit 2
  fi
  WTPATH=$SIDE_PATH
fi
if [ -f "$STATE_DIR/${WT}_ids.txt" ]; then
  W2=$(awk 'NR==1 { sub(/\r$/, ""); print $1 }' "$STATE_DIR/${WT}_ids.txt"); B2=$(awk 'NR==1 { sub(/\r$/, ""); print $2 }' "$STATE_DIR/${WT}_ids.txt")
  WIN=${WIN:-$W2}; BLK=${BLK:-$B2}
fi
if [ -z "$WTPATH" ]; then
  paths=$("$ORCH_PYTHON" "$HERE/config.py" worktrees) || exit
  while IFS= read -r candidate; do
    if [ "${candidate##*/}" = "$WT" ]; then WTPATH=$candidate; break; fi
  done <<<"$paths"
fi
if [ -n "$SIDE" ]; then
  [ -z "$BLK" ] || rex block call -s "$S" -b "$BLK" process '{}' >/dev/null 2>&1 || { WIN="" BLK=""; }   # it was closed
  if [ -z "$WIN" ] || [ -z "$BLK" ]; then
    if [ "$DRY" = 1 ]; then
      echo "DRY: rex window new $SIDE -s $S -c $WTPATH"; WIN=new-window BLK=new-pane
    else
      tab=$(rex window new "$SIDE" -s "$S" -c "$WTPATH" --focus=false --json) || { echo "dispatch.sh: could not open a tab for $SIDE" >&2; exit 1; }
      WIN=$(jq -r '.window_id // empty' <<<"$tab"); BLK=$(jq -r '.block_ids[0] // empty' <<<"$tab")
      # A later run finds the tab here if this one stops early, for example at a trust prompt.
      [ -z "$BLK" ] || echo "$WIN $BLK" > "$STATE_DIR/${SIDE}_ids.txt"
      for _ in 1 2 3 4 5 6 7 8 9 10; do   # wait for its shell
        sleep 1; [ -z "$(rex capture -s "$S" -b "$BLK" --trim 2>/dev/null | tr -d '[:space:]')" ] || break
      done
    fi
  fi
fi
[ -n "$WTPATH" ] && [ -n "$WIN" ] && [ -n "$BLK" ] || { echo "dispatch.sh: cannot resolve path/window/block for $WT (assign.txt, ${WT}_ids.txt)" >&2; exit 1; }
if [ -z "$DESC" ]; then
  DESC=${OLDDESC:-}
  [ -n "$DESC" ] || DESC=$("$ORCH_PYTHON" "$HERE/tasks.py" show "$ID" 2>/dev/null | jq -r '.title // empty' | sed -E 's/^[A-Za-z0-9_-]+: *//' | awk '
    BEGIN { split("the a an to of on in for and with by from into at is are", w, " "); for (i in w) skip[w[i]]=1 }
    { n=0; out=""; for (i=1; i<=NF && n<3; i++) if (!(tolower($i) in skip)) { out=out (n ? " " : "") $i; n++ } print out }')
  DESC=${DESC:-task}
fi

run() {  # print in dry-run, else execute
  if [ "$DRY" = 1 ]; then
    if [ "$1" = RX ]; then shift; set -- rex ${SRV:+-S "$SRV"} "$@"; fi  # show the real command
    printf 'DRY: %s\n' "$*"
  else "$@"; fi
}
nap() { if [ "$DRY" = 1 ]; then echo "DRY: sleep $1"; else sleep "$1"; fi; }
send() { run RX send --submit -s "$S" -b "$BLK" "$1" || exit; }
key() { run RX send-key -s "$S" -b "$BLK" "$1" || exit; }


# codex /new drops any session-only model, so pick it in the /model menu. The menu wraps and
# opens on the current model, so step down until the highlighted row shows the wanted label.
codex_label() { printf '%s' "$MODEL" | tr '[:upper:]' '[:lower:]'; }
menu_pick() {  # step down until the highlighted numbered row contains $1 (max 12 steps)
  local i=0 row
  while [ $i -lt 12 ]; do
    row=$(RX capture -s "$S" -b "$BLK" --trim | grep '›' | grep -E '[0-9]\. ' | tail -1)
    row=$(printf '%s' "$row" | tr '[:upper:]' '[:lower:]')
    case "$row" in *"$1"*) return 0 ;; esac
    key down; sleep 0.5; i=$((i+1))
  done
  echo "WARNING menu row '$1' not found" >&2; return 1
}
codex_model() {
  local label elabel
  label=$(codex_label); [ -n "$label" ] || return 0
  case "$EFFORT" in low) elabel="low" ;; medium) elabel="medium" ;; xhigh) elabel="extra high" ;; *) elabel="high " ;; esac
  send "/model"; nap 3
  menu_pick "$label" || { key escape; key escape; return 0; }
  key enter; nap 2
  menu_pick "$elabel" || { key escape; key escape; return 0; }
  key s; nap 2                              # s = this session only (config default untouched)
}

# Make sure the provider runs in the pane (a Rex process query, not a screen scrape).
lflags=(--worktree "$WTPATH"); [ "$DRY" = 0 ] || lflags+=(--dry-run); [ -z "$SRV" ] || lflags+=(--server "$SRV")
"$HERE/launch.sh" "$S" "$BLK" "$PROV" "$MODEL" "$EFFORT" "${lflags[@]}" || {
  echo "dispatch.sh: launch.sh failed; nothing sent" >&2; exit 1; }

CTXTEXT=$(cat "$CTX")
NOTE=$("$ORCH_PYTHON" "$HERE/config.py" dispatch_note) || exit
if [ "$MODE" = wf ]; then
  # Put context on the same submitted turn so planning sees it.
  CTXTEXT="$CTXTEXT

Before yielding for a gate, question, screen request, block, or completion, publish a valid STOP.json in the assigned plan directory. Keep review evidence local.${NOTE:+ $NOTE}"
else
  CTXTEXT="Task #$ID. Leave task state to the orchestrator. Before yielding for a gate, question, or block, publish a valid STOP.json in the assigned plan directory. Finish with RESULT #$ID: done or RESULT #$ID: blocked - <reason>.${NOTE:+ $NOTE}

$CTXTEXT"
fi
# Machine rules: where task state lives, and the machine's shared budget, if it has one.
HOSTNOTE=""
if [ -n "$SRV" ]; then
  HOSTNOTE="This worktree is on $HOST. The task tracker runs on the orchestrator's machine, not here: do not run task-tracker commands; report status in your stops and replies."
fi
BUDGET=$("$ORCH_PYTHON" "$HERE/config.py" hosts | jq -r --arg h "$HOST" '
  .[$h].budget as $b | select($b.capacity != null and ($b.resources | length) > 0)
  | "\($h) shares a budget of \($b.capacity) among its worktrees: " +
    ([$b.resources | to_entries[] | "\(.key) costs \(.value.cost // 1)" +
      (if (.value.processes // []) | length > 0 then " (\(.value.processes | join(", ")))" else "" end)] | join("; ")) + "."')
if [ -n "$BUDGET" ]; then
  HOSTNOTE="${HOSTNOTE:+$HOSTNOTE
}$BUDGET Before starting any of these, publish STOP.json with kind host_request, needs orchestrator, and resource set to its name, then wait for the go-ahead. Stop it as soon as you are done and say RELEASE <resource> #$ID. A screen on this machine is requested the same way with kind screen_request."
fi
[ -n "$HOSTNOTE" ] && CTXTEXT="$CTXTEXT

$HOSTNOTE"
case "$DRIVER" in
  claude)
    send "/clear"; nap 3
    # Set the session model/effort (a bare /clear keeps whatever the tab ran last).
    send "/model $MODEL"; nap 4
    send "/effort $EFFORT"; nap 3
    # /model also rewrites the default model in Claude Code's settings: put the configured one back.
    default_model=$("$ORCH_PYTHON" "$HERE/config.py" claude_default_model) || exit
    [ -z "$default_model" ] || run "$ORCH_PYTHON" "$HERE/claude_default.py" "$default_model"
    ;;
  codex)
    send "/new"; nap 3
    key enter; nap 12                      # "current worktree" option; wait out the splash
    codex_model; nap 2
    ;;
  agy)
    # agy has no documented fresh-conversation command in providers.md; /new is assumed (first use: capture to confirm)
    send "/new"; nap 3
    ;;
esac
if [ "$MODE" = wf ]; then
  if [ "$DRIVER" = claude ]; then
    # Claude Code takes a message that is long or has several lines as pasted text, and a command
    # in it never runs. Keep this to one short line and leave the brief in a file.
    BRIEF="$STATE_DIR/briefs/$ID-$WT.md"
    if [ "$DRY" = 1 ]; then printf 'DRY: write %s:\n%s\n' "$BRIEF" "$CTXTEXT"
    else mkdir -p "$STATE_DIR/briefs" && printf '%s\n' "$CTXTEXT" > "$BRIEF" || exit; fi
    SENT_AT=$(date +%s)
    send "/workflow $ID Orchestrator dispatch. Read $BRIEF first: it is your brief."
    if [ "$DRY" != 1 ] && ! "$ORCH_PYTHON" "$HERE/claude_command.py" workflow "$BRIEF" --since "$SENT_AT" --wait 20; then
      NOT_STARTED=1
    fi
  else
    send "\$workflow $ID $CTXTEXT"
  fi
else
  send "$CTXTEXT"
fi

# Verify the tab's status line shows the requested model (codex /model is an interactive
# picker, so dispatch cannot set it; a mismatch means the trial label would be wrong).
if [ "$DRY" != 1 ]; then
  sleep 4
  shown=$(RX capture -s "$S" -b "$BLK" --trim 2>/dev/null | tail -n 6 | grep -i -o -E 'gpt-[0-9.]+-?[a-z ]+[a-z]+ (low|medium|high|xhigh)|opus|sonnet|haiku|gemini [0-9] [a-z]+' | tail -1)
  want=$(printf '%s' "$MODEL" | tr '[:upper:]' '[:lower:]' | sed 's/^gpt-//')
  # Claude's footer often names no model, and /model above has set it: only a different name is news.
  if { [ -n "$shown" ] || [ "$DRIVER" != claude ]; } && ! printf '%s' "$shown" | tr '[:upper:]' '[:lower:]' | grep -q -- "$want"; then
    echo "dispatch.sh: WARNING tab shows '$shown', not $MODEL. Set the model by hand (codex: /model, pick, s = session only) and fix the ledger line." >&2
  fi
fi

# Record: assign.txt, ledger, STATE.md
NEWLINE="$MODE ${SIDE:+$SIDE=}$WTPATH $ID $WIN $BLK $DESC"
if [ "$DRY" = 1 ]; then
  echo "DRY: assign.txt: replace/add -> $NEWLINE"
else
  mkdir -p "$STATE_DIR" || exit
  touch "$ASSIGN" || exit
  tmp=$(mktemp "$STATE_DIR/.assign.XXXXXX") || exit
  awk -v w="$WT" -v nl="$NEWLINE" "$NAME_OF"'
    ($1=="wf"||$1=="task") && name_of($2)==w { if (!done) print nl; done=1; next }
    { print } END { if (!done) print nl }' "$ASSIGN" > "$tmp" && mv "$tmp" "$ASSIGN" || exit
fi
REASON="dispatch.sh: $DESC"; [ -n "$TRIAL" ] && REASON="$REASON TRIAL $TRIAL"
run "$HERE/ledger.sh" dispatch "$ID" "$([ "$MODE" = wf ] && echo plan || echo task)" "$PROV" "model=$MODEL" "effort=$EFFORT" "$REASON" || exit
BLOCKTEXT="#$ID $DESC: $WT, $PROV $MODEL $EFFORT.${TRIAL:+ Trial $TRIAL.} Dispatched $(date +%F\ %H:%M).${SIDE:+ Side tab, works in $WTPATH.}"
run "$ORCH_PYTHON" "$HERE/state.py" --state "$STATE_DIR" assign-set "$WT" "$BLOCKTEXT" || exit
if [ -n "$NOT_STARTED" ]; then
  echo "dispatch.sh: ERROR no sign that Claude started /workflow $ID in $WT. The message was sent and the task is recorded. Capture the pane: the text may sit in the input box, or a menu took it." >&2
  exit 4
fi
echo "dispatched #$ID to $WT ($PROV $MODEL $EFFORT)$([ "$DRY" = 1 ] && echo ' [dry run]')"
