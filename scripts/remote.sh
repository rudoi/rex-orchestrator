#!/bin/bash
# Read worker state on another machine. The host checks its own files and processes; nothing is
# read across the network by path.
# Usage: remote.sh snapshot <host> [--git-status] [--max-age SECONDS] [--tag NAME]
#   Runs probe.ps1 on <host> in a short-lived window of the host's probe session and mirrors the
#   result to $STATE/remote/<host>/ (meta.json + tree/<worktree>/...). Prints the mirror path.
#   --git-status  also count changed files per worktree (slow on large checkouts; survey uses it)
#   --max-age     reuse a mirror younger than SECONDS instead of probing (default 0)
#   --tag         separate remote work dirs for concurrent callers (default: snapshot)
#   Exit 0: fresh or reused mirror. Exit 3: host unreachable or probe failed; the last good mirror
#   (if any) is left in place and printed, and $STATE/remote/<host>.error says why.
# Env: ORCH_REMOTE_TIMEOUT seconds per Rex call (default 60), ORCH_PROBE_TIMEOUT seconds for the
#   probe itself (default 90, or 600 with --git-status), ORCH_PROBE_SESSION (orchestrator-probe).
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/portable.sh"
usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; }
case "${1:-}" in -h|--help|"") usage; exit 0 ;; esac
[ "$1" = snapshot ] || { usage >&2; exit 2; }
HOST=${2:?host label}; shift 2
GIT_STATUS=false MAX_AGE=0 TAG=snapshot
while [ $# -gt 0 ]; do
  case "$1" in
    --git-status) GIT_STATUS=true; shift ;;
    --max-age) MAX_AGE=${2:?}; shift 2 ;;
    --tag) TAG=${2:?}; shift 2 ;;
    *) echo "remote.sh: unknown option $1" >&2; exit 2 ;;
  esac
done
[[ "$TAG" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "remote.sh: bad tag" >&2; exit 2; }
STATE_DIR=${ORCH_STATE:-$("$ORCH_PYTHON" "$HERE/config.py" state_dir)} || exit 2
SERVER=$("$ORCH_PYTHON" "$HERE/config.py" server "$HOST") || exit 2
[ -n "$SERVER" ] || { echo "remote.sh: $HOST is this machine" >&2; exit 2; }
TO=${ORCH_REMOTE_TIMEOUT:-60}
PTO=${ORCH_PROBE_TIMEOUT:-$([ "$GIT_STATUS" = true ] && echo 600 || echo 90)}
PSESS=${ORCH_PROBE_SESSION:-orchestrator-probe}
MIRROR="$STATE_DIR/remote/$HOST"
ERR="$STATE_DIR/remote/$HOST.error"
mkdir -p "$STATE_DIR/remote"

age_of() {  # seconds since meta.json was written by the probe, or a large number
  local at; at=$(jq -r '.at // empty' "$1/meta.json" 2>/dev/null) || at=
  [ -n "$at" ] || { echo 999999; return; }
  echo $(( $(date -u +%s) - $(iso_epoch "$at") ))
}
fail() {
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" > "$ERR"
  [ -f "$MIRROR/meta.json" ] && echo "$MIRROR"
  exit 3
}
R() { timeout "$TO" rex -S "$SERVER" "$@"; }

if [ "$MAX_AGE" -gt 0 ] && [ -f "$MIRROR/meta.json" ] && [ "$(age_of "$MIRROR")" -lt "$MAX_AGE" ]; then
  echo "$MIRROR"; exit 0
fi

# The spec names this host's worktrees and the processes that count against its budget.
spec=$("$ORCH_PYTHON" "$HERE/config.py" workers | awk -F'\t' -v h="$HOST" '$2==h { printf "%s\t%s\n", $1, $3 }' |
  jq -Rn --argjson gs "$GIT_STATUS" --argjson hosts "$("$ORCH_PYTHON" "$HERE/config.py" hosts)" --arg h "$HOST" \
    --arg ref "$("$ORCH_PYTHON" "$HERE/config.py" integration_ref)" '
    {worktrees: [inputs | split("\t") | {name: .[0], path: .[1]}], git_status: $gs, integration_ref: $ref,
     resources: ($hosts[$h].budget.resources | with_entries(.value = (.value.processes // [])))}') ||
  fail "cannot build probe spec"
[ "$(jq '.worktrees | length' <<<"$spec")" -gt 0 ] || fail "no worktrees configured on $HOST"

work=$(mktemp -d "${TMPDIR:-/tmp}/rex-probe.XXXXXX") || fail "no temp dir"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/stage/.rex-orchestrator" "$work/back"
cp "$HERE/probe.ps1" "$work/stage/.rex-orchestrator/probe.ps1"
printf '%s\n' "$spec" > "$work/stage/.rex-orchestrator/spec-$TAG.json"

# A copy and a run each need a session on the host; keep one for probes, addressed by id
# (labels are not unique). The listing doubles as the reachability check.
listing=$(R ls --json 2>/dev/null) || fail "cannot reach $SERVER"
sid=$(jq -r --arg l "$PSESS" '[.sessions[]? | select(.label==$l) | .session_id] | first // empty' <<<"$listing")
if [ -z "$sid" ]; then
  sid=$(R new "$PSESS" --json 2>/dev/null | jq -r '.session_id // empty')
  [ -n "$sid" ] || fail "cannot create session $PSESS on $SERVER"
fi
R cp -r "$(native_path "$work/stage/.rex-orchestrator")" ':' >/dev/null 2>&1 || fail "copy to $SERVER failed"
timeout "$PTO" rex -S "$SERVER" run --wait --json -s "$sid" --focus=false --label "probe-$TAG" -- \
  pwsh -NoProfile -NonInteractive -File ".rex-orchestrator/probe.ps1" \
  -Spec ".rex-orchestrator/spec-$TAG.json" -Out ".rex-orchestrator/out-$TAG" >/dev/null 2>&1 ||
  fail "probe on $SERVER failed or timed out (${PTO}s)"
R cp -r ":.rex-orchestrator/out-$TAG" "$(native_path "$work/back")" >/dev/null 2>&1 || fail "copy from $SERVER failed"
jq -e '.version == 1' "$work/back/out-$TAG/meta.json" >/dev/null 2>&1 || fail "probe wrote no valid meta.json"

# Swap the new mirror in whole, so readers never see half of one.
rm -rf "$MIRROR.new" "$MIRROR.old"
mv "$work/back/out-$TAG" "$MIRROR.new" || fail "cannot stage mirror"
[ -d "$MIRROR" ] && mv "$MIRROR" "$MIRROR.old"
mv "$MIRROR.new" "$MIRROR" || { [ -d "$MIRROR.old" ] && mv "$MIRROR.old" "$MIRROR"; fail "cannot place mirror"; }
rm -rf "$MIRROR.old" "$ERR"
echo "$MIRROR"
