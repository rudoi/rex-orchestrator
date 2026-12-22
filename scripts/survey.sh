#!/bin/bash
# Compare configured worktrees with worker panes and task-adapter state.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
usage() { echo 'Usage: survey.sh [rex-session] [repo-dir]'; }
case "${1:-}" in -h|--help) usage; exit ;; esac
cd "${2:-${ORCH_REPO:-.}}"
git rev-parse --git-dir >/dev/null
S="${1:-$("$ORCH_PYTHON" "$HERE/config.py" worker_session)}"
: "${S:?configure worker_session or pass a Rex session}"
paths=$("$ORCH_PYTHON" "$HERE/config.py" worktrees)
if ! tasks=$("$ORCH_PYTHON" "$HERE/tasks.py" list); then
  echo 'Task list unavailable. Fix the adapter before surveying free workers.' >&2
  exit 1
fi
status=$("$ORCH_PYTHON" "$HERE/tasks.py" status 2>/dev/null) || status='{"worktrees":[]}'
# Keep only what the loop needs: the full list can exceed Windows' 32K command-line limit.
tasks=$(jq -c '[.[] | select(.status=="active") | {id, assigned_to}]' <<<"$tasks")
blocks=$(rex block ls -s "$S" --json | jq -c '.blocks[]')
windows=$(rex window ls -s "$S" --json)
blockinfo=$(while IFS= read -r b; do
  [ -n "$b" ] || continue
  id=$(jq -r .block_id <<<"$b"); win=$(jq -r .window_id <<<"$b")
  p=$(rex block call -s "$S" -b "$id" process 2>/dev/null) || continue
  # Windows: cwd D:\x -> d:/x (matched against the lower-cased roots below), argv0 C:\...\codex.exe -> codex.
  jq -nc --arg id "$id" --arg win "$win" --argjson p "${p:-null}" --arg windows "$ORCH_WINDOWS" '
    def norm: if $windows != "" then gsub("\\\\"; "/") | ascii_downcase else . end;
    {block:$id, window:$win, cwd:(($p.child.cwd // $p.foreground.cwd // "") | norm),
     proc:(($p.foreground.argv0 // $p.child.argv0 // $p.foreground.name // "")
           | if $windows != "" then split("\\")[-1] | sub("(?i)\\.exe$"; "") else . end)}'
done <<<"$blocks")

while IFS= read -r path; do
  [ -n "$path" ] || continue
  [ -d "$path" ] || { echo "survey: skipping $path: folder not found" >&2; continue; }
  name=$(basename "$path")
  branch=$(git -C "$path" branch --show-current)
  kw=$(jq -c --arg n "$name" '[.worktrees[]? | select(.name==$n)] | first // {}' <<<"$status")
  changes=$(git -C "$path" --no-optional-locks status --porcelain)
  dirty=$(printf '%s' "$changes" | awk 'END{ print NR+0 }')
  # A nested worktree belongs to its own pane, not the containing checkout.
  tab=$(jq -sc --arg p "$path" --arg paths "$paths" --arg windows "$ORCH_WINDOWS" '
    def norm: if $windows != "" then ascii_downcase else . end;
    ($p | norm) as $p
    | [$paths | split("\n")[] | select(length>0) | norm] as $roots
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
    [$tasks[] | select(.assigned_to==$name) | .id] as $active |
    {name:$name, path:$path, branch:$branch, dirty:$dirty,
     worker_state:$kw.state, foreign_agent:($kw.agent=="present"),
     active_tasks:$active, tab:$tab,
     free:(($tab!=null) and ($kw.agent!="present") and ($kw.state!="busy")
           and ($kw.state!="waiting") and ($dirty==0) and (($active|length)==0))}'
done <<<"$paths"
