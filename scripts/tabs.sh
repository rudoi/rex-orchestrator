#!/bin/bash
# Keep Rex tab titles current for dispatched work; print one line per change.
# Usage: tabs.sh <rex-session-id> <assignments-file>
# Assignments file, one line per busy worktree (re-read every cycle, so edit it live):
#   <mode> <worktree-path> <task-id> <window-id> <block-id> <short desc...>
#   A second tab in a worktree, or one without a worktree, has a name of its own: <name>=<path> in place
#   of the path (dispatch.sh --side writes it). The name replaces the folder name everywhere.
#   mode: wf   = running the repo's /workflow (title follows WORKFLOW_STATE.json)
#         task = a plain dispatched task
# Output: "CHANGE <title> | stage=<s> state=<k>[ stop=...]" -- watch it with the Monitor tool.
#   When the tab is flagged (✋ ❓ 🔐 ⛔) and runs /workflow, the worker's STOP.json is read (stop.py)
#   and appended: stop=<kind> needs=<who>[ was=user] "<summary>", or stop=unknown(<why>) with
#   scrape="<pane line>" as the fallback. A changed stop re-emits the line even if the title is the same.
#   The record also goes to .tabs_last/<wt>.stop (JSON) for the board.
#   With "require_workflow": true in the config, a task that shows no workflow state after 15 minutes
#   prints one "ERROR <wt> #<id> ..." line, which the watch filter passes on. It catches tasks that
#   were sent as a message.
#   A tab without a line whose agent has worked for 5 minutes prints one "ERROR tab ..." line. Put 💤 (free)
#   or 💬 (conversation) in the name of a tab that should have none.
#   When a line goes away, the tab's title becomes "<name> 💤", unless somebody renamed the tab meanwhile.
#   A finished task that keeps its line for 10 minutes prints one "REMINDER <wt> #<id> ..." line. Finished
#   means stage complete, a workflow state file that was there and is gone (archived), or RESULT: done.
#   When a task has several state files (a copy at the worktree's top and one in its plan folder), the one
#   changed last counts. If they disagree on stage or progress for 10 minutes, one "ERROR <wt> #<id> ..."
#   line names them.
# A read that fails mid-write (a state file or STOP.json being rewritten, locked or briefly gone)
#   is not a change: the last good stage and stop are kept for up to TABS_GRACE passes (default 3),
#   then the failure shows (stage=none, or stop=unknown(reader error: ...)).
# TABS_ONCE=1 runs a single pass (tests).
# The loop exits when the process that started it is gone. A Monitor that expires or is stopped
#   kills only its own shell, and the loop rarely writes, so no broken pipe ends it; without this
#   check, every re-armed watcher left one more loop polling Rex. TABS_MAX_SECS also caps its lifetime.
# Ledger: every stage transition, provider switch and model/effort change is appended to ledger.jsonl
# beside the assignments file (one JSON object per line). ledger.sh annotates and reports.
# Workers on other hosts (config "hosts"): their pane calls go over rex -S to the host's worker
#   session, and their state and stop files are read from the host's mirror (remote.sh snapshot,
#   reused for TABS_REMOTE_MAX_AGE seconds, default 30). An unreachable host keeps its last mirror
#   and adds "unreachable" to the CHANGE line. The task backend only knows this machine, so a remote
#   worker's turn state is read from its pane footer.
case "${1:-}" in -h|--help) echo 'Usage: tabs.sh <rex-session> <assignments-file>'; exit ;; esac
S="${1:?usage: tabs.sh <rex-session-id> <assignments-file>}"
ASSIGN="${2:?usage: tabs.sh <rex-session-id> <assignments-file>}"
ASSIGN=${ASSIGN//\\//}   # C:\x\assign.txt -> C:/x/assign.txt
LAST="$(dirname "$ASSIGN")/.tabs_last"; mkdir -p "$LAST"
LEDGER="$(dirname "$ASSIGN")/ledger.jsonl"
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
PROVIDERS=$("$ORCH_PYTHON" "$HERE/config.py" providers) || exit
REQUIRE_WORKFLOW=$("$ORCH_PYTHON" "$HERE/config.py" require_workflow) || exit
GRACE=${TABS_GRACE:-3}
WORKERS=$("$ORCH_PYTHON" "$HERE/config.py" workers 2>/dev/null) || WORKERS=""

# Per row: RS = the worker's Rex session, RSRV = its host's server (empty for this machine).
RS=$S RSRV=""
RX() {
  if [ -n "$RSRV" ]; then timeout "${ORCH_REMOTE_TIMEOUT:-60}" rex -S "$RSRV" "$@"; else rex "$@"; fi
}
MIRRORS=""   # per pass: lines "<host>\t<1 when this pass's probe worked>\t<mirror dir>" (macOS's bash 3.2 has no declare -A)

# Which agent runs in the pane: claude | codex | agy | none (a bare shell).
provider_of() {
  local p
  p=$(RX block call -s "$RS" -b "$1" process 2>/dev/null | jq -r '.foreground.argv0 // .child.argv0 // ""')
  # Windows reports a full path with backslashes and an extension: C:\...\claude.exe
  p=${p##*[/\\]}; p=${p%.[Ee][Xx][Ee]}
  case "$p" in claude) echo claude ;; codex|codex-*) echo codex ;; agy|antigravity*) echo agy ;; *) echo none ;; esac
}

# Model and effort as the pane footer shows them, "model effort" (either may be "-").
# codex: "GPT-6.3-Astra high · <cwd>". agy: "Gemini 4 Neon (High)". claude: effort only, and
# only while its "◐ medium · /effort" hint shows; its model comes from the dispatch instead.
model_of() {  # $1 block, $2 provider
  local foot m e
  foot=$(RX capture -s "$RS" -b "$1" --trim 2>/dev/null | tail -n 6)
  case "$2" in
    codex)
      m=$(sed -nE 's/^[[:space:]]*([A-Za-z0-9.-]+) (minimal|low|medium|high|xhigh) · .*/\1 \2/p' <<<"$foot" | tail -1)
      [ -n "$m" ] && { tr '[:upper:]' '[:lower:]' <<<"$m"; return; } ;;
    agy)
      # Footer: "auto · Gemini 4 Neon · high". Older builds: "Gemini 4 Neon (High)".
      m=$(grep -oE '(Gemini|Claude|GPT)[^·()]* · (low|medium|high|xhigh)' <<<"$foot" | tail -1)
      if [ -n "$m" ]; then
        e=${m##* · }; m=${m% · *}
        echo "$(sed -E 's/ +$//; s/ /-/g' <<<"$m" | tr '[:upper:]' '[:lower:]') $e"; return
      fi
      m=$(grep -oE '(Gemini|Claude|GPT)[^()·]*\((Low|Medium|High|XHigh)\)' <<<"$foot" | tail -1)
      if [ -n "$m" ]; then
        e=$(sed -E 's/.*\((.*)\)/\1/' <<<"$m" | tr '[:upper:]' '[:lower:]')
        m=$(sed -E 's/ *\(.*//; s/ /-/g' <<<"$m" | tr '[:upper:]' '[:lower:]')
        echo "$m $e"; return
      fi ;;
    claude)
      e=$(grep -oE '[◐◑◒◓○●] (low|medium|high|xhigh|max) · /effort' <<<"$foot" | awk '{print $2}' | tail -1)
      echo "- ${e:--}"; return ;;
  esac
  echo "- -"
}

ledger() { jq -nc --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$@" '$ARGS.named + {ts:$ts}' >> "$LEDGER"; }

glyph() {
  case "$1" in
    plan) echo "📝" ;; refine) echo "🔍" ;;
    fracture|singletonize) echo "🧩" ;; loss_check|sequencing) echo "🔢" ;;
    implementing) echo "🔨" ;; testing) echo "🧪" ;; staging) echo "📦" ;;
    review_gate|pr_open) echo "👀" ;; finalization) echo "🏁" ;; complete) echo "✅" ;;
    task) echo "🔧" ;; *) echo "❔" ;;
  esac
}

# Find this task's WORKFLOW_STATE.json: work_number == task id, else branch == the
# worktree's current branch (agents sometimes pick their own work number). A side tab matches by
# number only: the branch belongs to the worktree's own task. Of several matches the file changed last
# wins. $LAST/.states lists all that match by number, newest first.
find_state() {
  local dir=$1 id=$2 br f n
  : > "$LAST/.states"
  if [ -n "$RSRV" ]; then br=$RBRANCH   # a mirror has no git: the probe read the branch
  else br=$(git -C "$dir" --no-optional-locks branch --show-current 2>/dev/null); fi
  { find "$dir/plans" -name WORKFLOW_STATE.json -not -path '*/archive/*' 2>/dev/null
    [ -f "$dir/WORKFLOW_STATE.json" ] && echo "$dir/WORKFLOW_STATE.json"; } > "$LAST/.found"
  [ -s "$LAST/.found" ] || return
  tr '\n' '\0' < "$LAST/.found" | xargs -0 ls -t > "$LAST/.cands" 2>/dev/null
  # grep narrows the many old plans down in one go; jq decides.
  while IFS= read -r f; do
    n=$(jq -r '.work_number // empty' "$f" 2>/dev/null)
    [[ "$n" =~ ^[0-9]+$ ]] && [ "$((10#$n))" = "$id" ] && echo "$f" >> "$LAST/.states"
  done < <(tr '\n' '\0' < "$LAST/.cands" | xargs -0 grep -lE "\"work_number\"[[:space:]]*:[[:space:]]*\"?0*$id([^0-9]|\$)" 2>/dev/null)
  [ ! -s "$LAST/.states" ] || { head -n 1 "$LAST/.states"; return; }
  [ -z "$side" ] || return
  while IFS= read -r f; do
    [ -n "$br" ] && [ "$(jq -r '.branch // empty' "$f" 2>/dev/null)" = "$br" ] && { echo "$f"; return; }
  done < "$LAST/.cands"
}

# "<stage>\x1f<progress>" from a state file; fails when it is unreadable, partial or has no stage.
read_stage() {
  jq -er '(.stage // empty | strings) as $s
          | [$s, (if $s=="implementing" and ((.sequenced_stages//[])|length)>0
                  then "\((.implementation_progress.completed_stages//[])|length)/\(.sequenced_stages|length)"
                  else "" end)] | join("\u001f")' "$1" 2>/dev/null
}

# Workflow stage for a wf tab, as "stage\x1fprogress\x1fstate-file" (\x1f, not a tab, so read keeps
# an empty progress). $LAST/<wt>.wf holds the last good read ("<task> <misses> <stage> <progress|->
# <state-file>"); a failed read keeps it for GRACE passes, so a worker rewriting its state file
# does not flap the stage to none.
wf_stage() {
  local dir=$1 id=$2 wt=$3 sf got hid hmiss hstage hprog hsf
  hid= hmiss= hstage= hprog= hsf=; read -r hid hmiss hstage hprog hsf 2>/dev/null < "$LAST/$wt.wf"
  sf=$(find_state "$dir" "$id")
  [ -n "$sf" ] && got=$(read_stage "$sf")
  if [ -z "$got" ] && [ "$hid" = "$id" ]; then   # had a good read: give a mid-write a moment
    sleep 0.3
    sf=$(find_state "$dir" "$id")
    [ -n "$sf" ] && got=$(read_stage "$sf")
  fi
  if [ -n "$got" ]; then
    IFS=$'\x1f' read -r hstage hprog <<<"$got"
    echo "$id 0 $hstage ${hprog:--} $sf" > "$LAST/$wt.wf"
    printf '%s\x1f%s\x1f%s\n' "$hstage" "$hprog" "$sf"
  elif [ "$hid" = "$id" ] && [ "${hmiss:-0}" -lt "$GRACE" ]; then
    echo "$id $((hmiss + 1)) $hstage $hprog $hsf" > "$LAST/$wt.wf"
    hprog=${hprog#-}
    printf '%s\x1f%s\x1f%s\n' "$hstage" "$hprog" "$hsf"
  else
    rm -f "$LAST/$wt.wf"   # workflow not started yet, or its state file is somewhere unexpected
    printf 'none\x1f\x1f\n'
  fi
}

# Report state files of one task that disagree for 10 minutes, once. A worker may write its copies one after
# the other. $LAST/<wt>.<id>.copies holds "<since> [reported]". Uses the list that find_state left.
check_copies() {  # $1 worktree path, $2 task id
  local mark="$LAST/$wt.$2.copies" f says text="" first="" differ="" since told
  while IFS= read -r f; do
    says=$(jq -r '"\(.stage) \((.implementation_progress.completed_stages//[])|length)/\((.sequenced_stages//[])|length)"' "$f" 2>/dev/null) || continue
    if [ -z "$first" ]; then first=$says; text="${f#"$1"/} says $says (changed last, used)"
    else text="$text; ${f#"$1"/} says $says"; [ "$says" = "$first" ] || differ=1; fi
  done < "$LAST/.states"
  if [ -z "$differ" ]; then rm -f "$mark"; return; fi
  [ -s "$mark" ] || date +%s > "$mark"
  read -r since told < "$mark"
  [ -z "$told" ] && [ $(($(date +%s) - since)) -ge 600 ] || return 0
  echo "$since reported" > "$mark"
  echo "ERROR $wt #$2 has workflow state files that disagree: $text. Have the worker bring the old copy up to date or remove it."
}

# Report a task that runs without the workflow, once. $LAST/<wt>.<id>.started dates the task's first
# poll and says "ok" once its state was seen (finished plans move away) or "reported".
check_workflow() {  # $1 worktree path, $2 task id
  local mark sf n
  [[ "$2" =~ ^[1-9][0-9]*$ ]] || return 0
  mark="$LAST/$wt.$2.started"
  [ -e "$mark" ] || : > "$mark"
  [ ! -s "$mark" ] || return 0
  sf=$(find_state "$1" "$2")
  if [ -n "$sf" ]; then
    n=$(jq -r '.work_number // empty' "$sf" 2>/dev/null)
    # Another number is fine if this task wrote the file. An older one is the previous task's.
    if { [[ "$n" =~ ^[0-9]+$ ]] && [ "$((10#$n))" = "$2" ]; } || [ "$sf" -nt "$mark" ]; then
      echo ok > "$mark"; return 0
    fi
  fi
  [ -n "$(find "$mark" -mmin +15 2>/dev/null)" ] || return 0
  echo reported > "$mark"
  echo "ERROR $wt #$2 has run for 15 minutes without a workflow state file. Start it with dispatch.sh, unless its state is kept somewhere else."
}

# Report an agent that works in a tab without an assignment, once per tab. Other panes in an assigned
# tab (a reviewer) are fine. $LAST/<block>.unassigned dates the first time it was seen working.
check_unassigned() {
  local assigned tabs win blk label mark
  tabs=$(rex window list -s "$S" --json 2>/dev/null |
    jq -r '.windows[]? | . as $w | .layers[]?.blocks[]? | "\($w.window_id)\t\(.block_id)\t\($w.label // "" | gsub("[\t\n]"; " "))"') || return 0
  [ -n "$tabs" ] || return 0
  assigned=$(tr -d '\r' < "$ASSIGN" | awk '$1=="wf"||$1=="task"{print $4}')
  : > "$LAST/.agent_tabs"
  while IFS=$'\t' read -r win blk label; do
    grep -qxF -- "$win" <<<"$assigned" && continue
    mark="${blk//[^A-Za-z0-9-]/_}.unassigned"
    echo "$mark" >> "$LAST/.agent_tabs"
    mark="$LAST/$mark"
    [ ! -s "$mark" ] || continue
    case "$label" in *💤*|*💬*) rm -f "$mark"; continue ;; esac
    [ "$(provider_of "$blk")" != none ] || continue
    rex capture -s "$S" -b "$blk" --trim 2>/dev/null | grep -v '^[[:space:]]*$' | tail -n 8 |
      grep -qE 'esc to (interrupt|cancel)' || continue
    [ -e "$mark" ] || : > "$mark"
    [ -n "$(find "$mark" -mmin +5 2>/dev/null)" ] || continue
    echo reported > "$mark"
    echo "ERROR tab \"$label\" ($win) runs an agent but has no assign.txt line, so its title shows no task or stage. Start tasks with dispatch.sh (--side NAME for a second tab in a worktree), or put 💬 in the tab's name if it is a conversation."
  done <<<"$tabs"
  for mark in "$LAST"/*.unassigned; do   # forget tabs that closed or got a task
    [ ! -e "$mark" ] || grep -qxF -- "${mark##*/}" "$LAST/.agent_tabs" || rm -f "$mark"
  done
}

# Reset the title of each tab whose line went away. $LAST/<wt>.tab holds the window of a tab that this poller
# titled, and $LAST/<wt> its title. This runs after the titles are set, so a line removed during the pass counts.
reset_freed() {
  local mark name win label rows tabs
  for mark in "$LAST"/*.tab; do
    [ -e "$mark" ] && [ -f "$ASSIGN" ] || continue
    name=${mark##*/}; name=${name%.tab}; win=$(cat "$mark")
    # Names and windows that have a line now. Another name may have taken over the tab.
    rows=$(tr -d '\r' < "$ASSIGN" | awk '$1=="wf"||$1=="task"{ x=$2; gsub(/\\/,"/",x); sub(/\/$/,"",x)
      if (match(x, /^[A-Za-z0-9][A-Za-z0-9_-]*=/)) x=substr(x,1,RLENGTH-1); else sub(/.*\//,"",x); print x; print $4 }') || continue
    grep -qxF -- "$name" <<<"$rows" && continue
    if ! grep -qxF -- "$win" <<<"$rows"; then
      tabs=$(rex window list -s "$S" --json 2>/dev/null) || continue   # no answer: try again next time
      label=$(jq -r --arg w "$win" '.windows[]? | select(.window_id==$w) | .label // ""' <<<"$tabs")
      if [ -n "$label" ] && [ "$label" = "$(cat "$LAST/$name" 2>/dev/null)" ]; then
        rex window rename -s "$S" "$win" "$name 💤" >/dev/null 2>&1 || continue
      fi
    fi
    rm -f "$mark" "$LAST/$name" "$LAST/$name.stop" "$LAST/$name.stopfrag" "$LAST/$name.reported"
  done
}

# Remind once of a finished task that still has its line. $LAST/<wt>.<id>.finished holds "<since> [reported]";
# the board reads it too.
check_finished() {  # $1 task id, $2 yes when finished now
  local mark="$LAST/$wt.$1.finished" since told
  if [ "$2" != yes ]; then rm -f "$mark"; return; fi
  [ -s "$mark" ] || date +%s > "$mark"
  read -r since told < "$mark"
  [ -z "$told" ] && [ "$turn_state" != busy ] && [ $(($(date +%s) - since)) -ge 600 ] || return 0
  echo "$since reported" > "$mark"
  echo "REMINDER $wt #$1 finished $((($(date +%s) - since) / 60)) minutes ago and still has its tab. If it is merged or closed, run dispatch.sh --free $wt. If it is on hold, ignore this; it comes once."
}

pass=0
WATCH_PARENT=$PPID   # 1 when started detached: nothing to watch
DEADLINE=${TABS_MAX_SECS:+$((SECONDS + TABS_MAX_SECS))}
while true; do
  # Query the task backend from an assigned worktree for repository-scoped status
  # (tasks.py maps a remote worker's path to its local stand-in).
  # A side tab's folder may lie outside the repository, so prefer a line without a name.
  paths=$(tr -d '\r' < "$ASSIGN" | awk '$1=="wf"||$1=="task"{ x=$2; gsub(/\\/,"/",x); sub(/\/$/,"",x)
    named=sub(/^[A-Za-z0-9][A-Za-z0-9_-]*=/,"",x); print (named ? "side" : "own"), x }')
  wt0=$(sort -s -k1,1 <<<"$paths" | awk '{print $2; exit}')
  status=$("$ORCH_PYTHON" "$HERE/tasks.py" --repo "${wt0:-.}" status 2>/dev/null) || status='{"worktrees":[]}'
  MIRRORS=""
  while read -r mode dir id win blk desc; do
    case "$mode" in wf|task) ;; *) continue ;; esac
    dir=${dir//\\//}; dir=${dir%/}; side=""
    if [[ "$dir" =~ ^([A-Za-z0-9][A-Za-z0-9_-]*)=(.+)$ ]]; then side=${BASH_REMATCH[1]}; dir=${BASH_REMATCH[2]}; fi
    wt=${side:-${dir##*/}}
    prog=""
    sf=""
    result=""
    host=$(awk -F'\t' -v n="$wt" '$1==n { print $2; exit }' <<<"$WORKERS")
    RS=$S RSRV="" RBRANCH="" facts="" reach=""
    rdir=$dir   # where this row's state and stop files are read
    if [ -n "$host" ] && [ "$host" != local ]; then
      RSRV=$("$ORCH_PYTHON" "$HERE/config.py" server "$host")
      RS=$("$ORCH_PYTHON" "$HERE/config.py" session "$host")
      known=$(awk -F'\t' -v h="$host" '$1==h { print; exit }' <<<"$MIRRORS")
      if [ -z "$known" ]; then
        rc=0; m=$("$HERE/remote.sh" snapshot "$host" --max-age "${TABS_REMOTE_MAX_AGE:-30}" --tag tabs) || rc=$?
        known="$host"$'\t'"$([ $rc = 0 ] && echo 1 || echo 0)"$'\t'"$m"
        MIRRORS+="$known"$'\n'
      fi
      IFS=$'\t' read -r _ ok m <<<"$known"
      [ "$ok" = 1 ] || reach=" unreachable"
      rdir="${m:-$LAST/none}/tree/$wt"
      meta="${m:-$LAST/none}/meta.json"
      RBRANCH=$(jq -r --arg n "$wt" '.worktrees[$n].branch // ""' "$meta" 2>/dev/null)
      facts="$LAST/$wt.facts.json"
      jq -c --arg n "$wt" '.worktrees[$n] // {} | {head: (.head // ""), on_ref: (.on_ref // [])}' "$meta" > "$facts" 2>/dev/null ||
        echo '{"head":"","on_ref":[]}' > "$facts"
    fi
    [ -z "$REQUIRE_WORKFLOW" ] || check_workflow "$rdir" "$id"
    if [ "$mode" = wf ]; then
      got=$(wf_stage "$rdir" "$id" "$wt")   # on its own line: bash 3.2 would run it with the IFS below
      IFS=$'\x1f' read -r stage prog sf <<<"$got"
      check_copies "$rdir" "$id"
    else
      stage=task
    fi
    # The task backend supplies the effective turn state.
    turn_state=$(jq -r --arg w "$wt" '[.worktrees[]? | select(.name==$w)] | first | .state // empty' <<<"$status")
    # The backend knows one state per worktree. Tabs that share a worktree, or have none, are read
    # from their own pane below.
    if [ -n "$side" ] || [ "$(awk -v d="$dir" '$2==d{n++} END{print n+0}' <<<"$paths")" -gt 1 ]; then turn_state=offline; fi
    prov=$(provider_of "$blk")
    # agy fires no task-backend hooks, so its pane footer is the better signal. So is the footer of any
    # agent on another host whose backend state is missing (the backend's hooks only see this machine).
    # An unrecognized footer keeps the backend's state when it has one.
    if [ "$prov" = agy ] || { [ -n "$RSRV" ] && { [ -z "$turn_state" ] || [ "$turn_state" = offline ]; }; }; then
      foot=$(RX capture -s "$RS" -b "$blk" --trim 2>/dev/null | tail -n 12)
      # A permission prompt also shows "esc to cancel", so look for the prompt first.
      if grep -qE '↑/↓ Navigate|Allow [a-z ]+\?|Do you want to' <<<"$foot"; then turn_state=waiting
      elif grep -qE 'esc to (cancel|interrupt)' <<<"$(tail -n 3 <<<"$foot")"; then turn_state=busy
      # A background command still running: "● [hh:mm:ss] <cmd> running" and "N task(s)".
      elif grep -qE '^ *● \[[0-9:]+\] .* running$' <<<"$foot" && grep -qE '[0-9]+ task\(s\)' <<<"$foot"; then turn_state=busy
      elif grep -q 'for shortcuts' <<<"$(tail -n 3 <<<"$foot")"; then turn_state=idle
      elif [ -z "$turn_state" ] || [ "$turn_state" = offline ]; then turn_state=waiting; fi   # a prompt or dialog: needs a look
    fi
    # The backend reads offline when a provider's hooks are off. Rex knows what the pane runs, so
    # read a live provider's footer. Only a pane back at a shell (or unreadable) is offline.
    if [ "$turn_state" = offline ] && { [ "$prov" = claude ] || [ "$prov" = codex ]; }; then
      foot=$(RX capture -s "$RS" -b "$blk" --trim 2>/dev/null | grep -v '^[[:space:]]*$' | tail -n 8)
      if grep -q 'esc to interrupt' <<<"$foot"; then turn_state=busy
      elif grep -qE 'to answer|enter submit|Allow [a-z ]+\?|Do you want to' <<<"$foot"; then turn_state=waiting
      elif grep -qE 'for shortcuts|^❯|^›' <<<"$foot"; then turn_state=idle
      fi
    fi
    flag=""
    if [ "$stage" != complete ]; then
      case "$turn_state" in idle) flag="✋" ;; waiting) flag="🔐" ;; offline) flag="⛔" ;; esac
    fi
    # Codex asks side questions mid-turn without firing a hook; read them off the pane.
    pane=$(RX capture -s "$RS" -b "$blk" --trim 2>/dev/null | grep -v '^[[:space:]]*$' | tail -n 40)
    # A live spinner is fresher than the backend's last waiting or idle signal.
    if { [ "$prov" = codex ] || [ "$prov" = claude ]; } && { [ "$turn_state" = waiting ] || [ "$turn_state" = idle ]; } \
        && tail -n 8 <<<"$pane" | grep -q 'esc to interrupt' \
        && ! tail -n 15 <<<"$pane" | grep -qE 'to answer|enter submit'; then
      turn_state=busy; flag=""
    fi
    # Claude waiting on its own background agents or shells shows no spinner; the turn still runs.
    if [ "$prov" = claude ] && { [ "$turn_state" = waiting ] || [ "$turn_state" = idle ]; } \
        && tail -n 15 <<<"$pane" | grep -qE 'Waiting for [0-9]+ background agent|[0-9]+ shells? still running|^ *◯ [a-z-]+ .* [0-9]+m? ?[0-9]+s' \
        && ! tail -n 15 <<<"$pane" | grep -qE 'to answer|enter submit|Enter to select'; then
      turn_state=busy; flag=""
    fi
    # Claude AskUserQuestion menus write no STOP.json either ("Enter to select · ↑/↓ to navigate").
    if tail -n 15 <<<"$pane" | grep -qE 'to answer|enter submit|Enter to select|↑/↓ to navigate|↑/↓ Navigate'; then
      flag="❓"
    fi
    # Check a newly written STOP even when the task backend provides no turn state. A busy worker's
    # STOP is left over from before it continued.
    stopfrag=""
    if [ -n "$flag" ] || { [ "$turn_state" != busy ] && { [ -f "${sf%/*}/STOP.json" ] ||
        compgen -G "$rdir/plans/*-*/STOP.json" >/dev/null; }; }; then
      stopfrag=$("$ORCH_PYTHON" "$HERE/stop.py" read "$rdir" "$id" --state "$sf" --out "$LAST/$wt.stop" \
        ${facts:+--facts "$facts"} <<<"$pane")
    fi
    # A reader error is usually a file caught mid-write: keep the last fragment for GRACE passes.
    if [[ "$stopfrag" == "stop=unknown(reader error"* ]]; then
      smiss=$(( $(cat "$LAST/$wt.stopmiss" 2>/dev/null || echo 0) + 1 ))
      echo "$smiss" > "$LAST/$wt.stopmiss"
      [ "$smiss" -le "$GRACE" ] && stopfrag=$(cat "$LAST/$wt.stopfrag" 2>/dev/null)
    else
      rm -f "$LAST/$wt.stopmiss"
    fi
    if [ "$mode" = task ] && [[ "$id" =~ ^[1-9][0-9]*$ ]]; then
      result=$(grep -m 1 -E "^RESULT #$id: (done[[:space:]]*$|blocked([[:space:]]|$))" <<<"$pane")
      if [ -n "$result" ] && [[ "$stopfrag" != stop=gate* && "$stopfrag" != stop=question* ]]; then
        flag="✋"
        stopfrag="result=$result"
      fi
    fi
    case "$stopfrag" in
      stop=gate*|stop=screen_request*|stop=host_request*) flag="✋" ;;
      stop=question*) flag="❓" ;;
      stop=blocked*) flag="⛔" ;;
      stop=done*) flag="✋" ;;
      *) [ -n "$flag" ] || stopfrag="" ;;
    esac
    [ -n "$stopfrag" ] || rm -f "$LAST/$wt.stop"
    # Ledger: log stage transitions and provider switches. $LAST/<wt>.ledger holds
    # "<task> <stage> <provider>" as last logged. A bare shell (agent exited or mid-swap)
    # keeps the previous provider so a swap logs once, when the new agent appears.
    # The file also carries "<model> <effort>" as last seen ("-" = unknown). A model event is
    # logged when either changes to a known value; unknown values keep the last known ones.
    lid= lstage= lprov= lmodel= leffort=; read -r lid lstage lprov lmodel leffort 2>/dev/null < "$LAST/$wt.ledger"
    read -r model effort <<<"$(model_of "$blk" "$prov")"
    if [ "$prov" = none ]; then
      prov=${lprov:-none}
    else
      prov=$(jq -r --arg driver "$prov" 'to_entries | map(select(.value==$driver)) | first | .key // $driver' <<<"$PROVIDERS")
    fi
    [ "$prov" != "$lprov" ] && { lmodel=-; leffort=-; }   # a swap forgets the old agent's model
    [ "${model:--}" = - ] && model=${lmodel:--}
    [ "${effort:--}" = - ] && effort=${leffort:--}
    if [ "$lid" != "$id" ] || [ "$lstage" != "$stage" ]; then
      [ "$lid" = "$id" ] && from=$lstage || from=""
      ledger --arg ev stage --argjson task "$id" --arg wt "$wt" --arg from "$from" --arg to "$stage" --arg provider "$prov" --arg model "$model" --arg effort "$effort"
    elif [ "$lprov" != "$prov" ]; then
      ledger --arg ev provider --argjson task "$id" --arg wt "$wt" --arg stage "$stage" --arg from "$lprov" --arg to "$prov" --arg model "$model" --arg effort "$effort"
    elif [ "$model" != "${lmodel:--}" ] || [ "$effort" != "${leffort:--}" ]; then
      ledger --arg ev model --argjson task "$id" --arg wt "$wt" --arg stage "$stage" --arg provider "$prov" --arg model "$model" --arg effort "$effort"
    fi
    echo "$id $stage $prov $model $effort" > "$LAST/$wt.ledger"
    finished=no
    if [ "$stage" = complete ] || [[ "$result" == "RESULT #$id: done"* ]]; then finished=yes
    elif [ "$stage" = none ] && { [ -e "$LAST/$wt.$id.finished" ] || { [ "$lid" = "$id" ] && [ "$lstage" != none ]; }; }; then finished=yes; fi
    check_finished "$id" "$finished"
    title="$wt $id $(glyph "$stage")$prog$flag $desc"
    newtitle=0
    if [ "$(cat "$LAST/$wt" 2>/dev/null)" != "$title" ]; then
      RX window rename -s "$RS" "$win" "$title" >/dev/null 2>&1
      printf '%s' "$title" > "$LAST/$wt"
      newtitle=1
    fi
    if [ "$newtitle" = 1 ] || [ "$(cat "$LAST/$wt.stopfrag" 2>/dev/null)" != "$stopfrag" ] ||
        [ "$(cat "$LAST/$wt.reach" 2>/dev/null)" != "$reach" ]; then
      echo "CHANGE $title | stage=$stage state=$turn_state$reach${stopfrag:+ $stopfrag}"
    fi
    printf '%s' "$stopfrag" > "$LAST/$wt.stopfrag"
    echo "$win" > "$LAST/$wt.tab"
    printf '%s' "$reach" > "$LAST/$wt.reach"
  done < <(tr -d '\r' < "$ASSIGN")   # tolerate CRLF from Windows editors
  reset_freed
  for mark in "$LAST"/*.started "$LAST"/*.finished "$LAST"/*.copies; do   # forget tasks that are no longer assigned
    [ -e "$mark" ] || continue
    mark_id=${mark%.*}; mark_id=${mark_id##*.}
    tr -d '\r' < "$ASSIGN" | awk -v id="$mark_id" '($1=="wf"||$1=="task") && $3==id { found=1 } END { exit !found }' || rm -f "$mark"
  done
  [ $((pass++ % 6)) != 0 ] || check_unassigned   # about once a minute
  : > "$LAST/.pass"   # watcher.py checks this file's time to spot a stall
  [ -n "${TABS_ONCE:-}" ] && break
  if [ -n "${WATCHER_RUN:-}" ]; then   # started by watcher.py: stop once it is gone or replaced
    [ "$(cat "${LAST%/*}/.watcher.run" 2>/dev/null)" = "$WATCHER_RUN" ] || exit 0
    [ -z "$(find "${LAST%/*}/.watcher.json" -mmin +5 2>/dev/null)" ] || exit 0
  fi
  sleep 10
  [ "$WATCH_PARENT" != 1 ] && ! kill -0 "$WATCH_PARENT" 2>/dev/null && exit 0
  [ -n "$DEADLINE" ] && [ "$SECONDS" -ge "$DEADLINE" ] && exit 0
done
