#!/bin/bash
# Run one heavy cargo job at a time across a repository's worktrees.
# Usage: heavy_cargo.sh [--repo NAME] -- <command...>
#   Waits for the repository's build slot (a flock on /tmp/<repo>-heavy-cargo.lock), runs the command
#   and frees the slot when it exits. The lock is in /tmp so sandboxed workers can take it too.
#   NAME defaults to the main checkout's folder name. While waiting it prints who holds the slot.
#   Heavy means workspace-wide builds, tests and lints, release builds and benches. A single-crate
#   build (-p) does not need the slot. Needs flock (macOS: brew install flock).
set -u
case "${1:-}" in -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; esac
repo=""
if [ "${1:-}" = "--repo" ]; then repo=${2:?--repo needs a name}; shift 2; fi
[ "${1:-}" != "--" ] || shift
[ $# -gt 0 ] || { echo "Usage: heavy_cargo.sh [--repo NAME] -- <command...>" >&2; exit 2; }
command -v flock >/dev/null || { echo "heavy_cargo: flock is not installed" >&2; exit 2; }
if [ -z "$repo" ]; then
  common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) ||
    { echo "heavy_cargo: not in a git checkout; pass --repo NAME" >&2; exit 2; }
  repo=$(basename "$(dirname "$common")")
fi
lock=/tmp/$repo-heavy-cargo.lock
holder=$lock.holder
exec 9>>"$lock"
if ! flock -n 9; then
  echo "heavy_cargo: waiting for the $repo build slot; held by: $(cat "$holder" 2>/dev/null || echo unknown)" >&2
  flock 9
fi
printf '%s pid=%s wt=%s cmd=%s\n' "$(date '+%F %T')" "$$" "$(basename "$PWD")" "$*" > "$holder"
"$@"
rc=$?
: > "$holder"
exit $rc
