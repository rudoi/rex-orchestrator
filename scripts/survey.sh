#!/bin/bash
# Compare configured worktrees with worker panes and task-adapter state, on every configured host.
# A worktree on another machine is read from that machine's probe (remote.sh); its panes come from
# the host's worker session over rex -S. An unreachable host reports reachable:false, never fails.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
usage() { echo 'Usage: survey.sh [rex-session] [repo-dir]'; }
case "${1:-}" in -h|--help) usage; exit ;; esac
cd "${2:-${ORCH_REPO:-.}}"
git rev-parse --git-dir >/dev/null
S="${1:-$("$ORCH_PYTHON" "$HERE/config.py" worker_session)}"
: "${S:?configure worker_session or pass a Rex session}"
workers=$("$ORCH_PYTHON" "$HERE/config.py" workers)
if ! tasks=$("$ORCH_PYTHON" "$HERE/tasks.py" list); then
  echo 'Task list unavailable. Fix the adapter before surveying free workers.' >&2
  exit 1
fi
status=$("$ORCH_PYTHON" "$HERE/tasks.py" status 2>/dev/null) || status='{"worktrees":[]}'
# Keep only what the loop needs: the full list can exceed Windows' 32K command-line limit.
tasks=$(jq -c '[.[] | select(.status=="active") | {id, assigned_to}]' <<<"$tasks")

# Panes per host: {host, block, window, label, cwd, proc}. Paths are compared lower-cased with
# forward slashes when either side is Windows-style (C:\x or C:/x).
blockinfo=""
reach="{}"
for host in $(cut -f2 <<<"$workers" | sort -u); do
  server=$("$ORCH_PYTHON" "$HERE/config.py" server "$host")
  if [ -z "$server" ]; then sess=$S; RX() { rex "$@"; }
  else
    sess=$("$ORCH_PYTHON" "$HERE/config.py" session "$host")
    RX() { timeout "${ORCH_REMOTE_TIMEOUT:-60}" rex -S "$server" "$@"; }
  fi
  if [ -n "$server" ]; then
    # Branch, change count and stops come from the host itself; a stale mirror beats none.
    rc=0; mirror=$("$HERE/remote.sh" snapshot "$host" --git-status --max-age "${SURVEY_MAX_AGE:-120}" --tag survey) || rc=$?
    reach=$(jq -c --arg h "$host" --arg m "$mirror" --argjson ok "$([ $rc = 0 ] && echo true || echo false)" \
      '. + {($h): {ok:$ok, mirror:$m}}' <<<"$reach")
  fi
  [ -n "$sess" ] || continue
  blocks=$(RX block ls -s "$sess" --json 2>/dev/null | jq -c '.blocks[]') || continue
  windows=$(RX window ls -s "$sess" --json 2>/dev/null) || windows='{"windows":[]}'
  while IFS= read -r b; do
    [ -n "$b" ] || continue
    id=$(jq -r .block_id <<<"$b"); win=$(jq -r .window_id <<<"$b")
    p=$(RX block call -s "$sess" -b "$id" process 2>/dev/null) || continue
    blockinfo+=$(jq -nc --arg host "$host" --arg id "$id" --arg win "$win" --argjson p "${p:-null}" --argjson w "$windows" '
      def norm: if test("^[A-Za-z]:[\\\\/]") then gsub("\\\\"; "/") | ascii_downcase else . end;
      {host:$host, block:$id, window:$win,
       label:([$w.windows[]? | select(.window_id==$win) | .label // ""] | first // ""),
       cwd:(($p.child.cwd // $p.foreground.cwd // "") | norm),
       proc:(($p.foreground.argv0 // $p.child.argv0 // $p.foreground.name // "")
             | split("\\")[-1] | split("/")[-1] | sub("(?i)\\.exe$"; ""))}')$'\n'
  done <<<"$blocks"
done

while IFS=$'\t' read -r name host path; do
  [ -n "$name" ] || continue
  reachable=true
  if [ "$host" = local ]; then
    [ -d "$path" ] || { echo "survey: skipping $path: folder not found" >&2; continue; }
    branch=$(git -C "$path" branch --show-current)
    changes=$(git -C "$path" --no-optional-locks status --porcelain)
    dirty=$(printf '%s' "$changes" | awk 'END{ print NR+0 }')
  else
    mirror=$(jq -r --arg h "$host" '.[$h].mirror // ""' <<<"$reach")
    reachable=$(jq -r --arg h "$host" '.[$h].ok // false' <<<"$reach")
    meta="{}"; [ -n "$mirror" ] && [ -f "$mirror/meta.json" ] && meta=$(cat "$mirror/meta.json")
    branch=$(jq -r --arg n "$name" '.worktrees[$n].branch // ""' <<<"$meta")
    dirty=$(jq -c --arg n "$name" '.worktrees[$n].dirty // null' <<<"$meta")
  fi
  kw=$(jq -c --arg n "$name" '[.worktrees[]? | select(.name==$n)] | first // {}' <<<"$status")
  # A nested worktree belongs to its own pane, not the containing checkout.
  tab=$(jq -sc --arg p "$path" --arg h "$host" --arg ws "$workers" '
    def norm: if test("^[A-Za-z]:[\\\\/]") then gsub("\\\\"; "/") | ascii_downcase else . end;
    ($p | norm) as $p
    | [$ws | split("\n")[] | split("\t") | select(length==3 and .[1]==$h) | .[2] | norm] as $roots
    | [.[] | select(.host==$h) | . as $block
      | select(($roots | map(. as $r | select($block.cwd==$r or ($block.cwd|startswith($r+"/"))))
                | sort_by(length) | last) == $p)] | first // null | if . then del(.cwd) else . end' <<<"$blockinfo")
  jq -nc --arg name "$name" --arg host "$host" --arg path "$path" --arg branch "$branch" --argjson dirty "$dirty" \
     --argjson reachable "$reachable" --argjson kw "$kw" --argjson tasks "$tasks" --argjson tab "$tab" '
    [$tasks[] | select(.assigned_to==$name) | .id] as $active |
    {name:$name, host:$host, path:$path, reachable:$reachable, branch:$branch, dirty:$dirty,
     worker_state:$kw.state, foreign_agent:($kw.agent=="present"),
     active_tasks:$active, tab:$tab,
     free:($reachable and ($tab!=null) and ($kw.agent!="present") and ($kw.state!="busy")
           and ($kw.state!="waiting") and ($dirty==0) and (($active|length)==0))}'
done <<<"$workers"
