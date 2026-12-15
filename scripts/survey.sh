#!/bin/bash
# Compare configured worktrees with worker panes and task-adapter state.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
usage() { echo 'Usage: survey.sh [rex-session] [repo-dir]'; }
case "${1:-}" in -h|--help) usage; exit ;; esac
cd "${2:-${ORCH_REPO:-.}}"
git rev-parse --git-dir >/dev/null
S="${1:-$(python3 "$HERE/config.py" worker_session)}"
: "${S:?configure worker_session or pass a Rex session}"
paths=$(python3 "$HERE/config.py" worktrees)
if ! tasks=$(python3 "$HERE/tasks.py" list); then
  echo 'Task list unavailable. Fix the adapter before surveying free workers.' >&2
  exit 1
fi
status=$(python3 "$HERE/tasks.py" status 2>/dev/null) || status='{"worktrees":[]}'
blocks=$(rex block ls -s "$S" --json | jq -c '.blocks[]')
windows=$(rex window ls -s "$S" --json)
blockinfo=$(while IFS= read -r b; do
  [ -n "$b" ] || continue
  id=$(jq -r .block_id <<<"$b"); win=$(jq -r .window_id <<<"$b")
  p=$(rex block call -s "$S" -b "$id" process 2>/dev/null) || continue
  jq -nc --arg id "$id" --arg win "$win" --argjson p "${p:-null}" \
    '{block:$id, window:$win, cwd:($p.child.cwd // $p.foreground.cwd // ""), proc:($p.foreground.argv0 // $p.child.argv0 // $p.foreground.name // "")}'
done <<<"$blocks")

while IFS= read -r path; do
  [ -n "$path" ] || continue
  name=$(basename "$path")
  branch=$(git -C "$path" branch --show-current)
  kw=$(jq -c --arg n "$name" '[.worktrees[]? | select(.name==$n)] | first // {}' <<<"$status")
  changes=$(git -C "$path" --no-optional-locks status --porcelain)
  dirty=$(printf '%s' "$changes" | awk 'END{ print NR+0 }')
  # A nested worktree belongs to its own pane, not the containing checkout.
  tab=$(jq -sc --arg p "$path" --arg paths "$paths" '
    [$paths | split("\n")[] | select(length>0)] as $roots
    | [.[] | . as $block
      | select(($roots | map(. as $r | select($block.cwd==$r or ($block.cwd|startswith($r+"/"))))
                | sort_by(length) | last) == $p)] | first // null' <<<"$blockinfo")
  if [ "$tab" != "null" ]; then
    win=$(jq -r .window <<<"$tab")
    label=$(jq -r --arg w "$win" '.windows[]? | select(.window_id==$w) | .label // ""' <<<"$windows")
    tab=$(jq -c --arg l "$label" '. + {label:$l} | del(.cwd)' <<<"$tab")
  fi
  jq -nc --arg name "$name" --arg path "$path" --arg branch "$branch" --argjson dirty "$dirty" \
     --argjson kw "$kw" --argjson tasks "$tasks" --argjson tab "$tab" '
    [$tasks[] | select(.status=="active" and .assigned_to==$name) | .id] as $active |
    {name:$name, path:$path, branch:$branch, dirty:$dirty,
     worker_state:$kw.state, foreign_agent:($kw.agent=="present"),
     active_tasks:$active, tab:$tab,
     free:(($tab!=null) and ($kw.agent!="present") and ($kw.state!="busy")
           and ($kw.state!="waiting") and ($dirty==0) and (($active|length)==0))}'
done <<<"$paths"
