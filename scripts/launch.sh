#!/bin/bash
# Make sure a worker pane runs the wanted provider, launching it from a bare shell when needed.
# Usage: launch.sh <session> <block> <provider> <model> <effort> [--worktree PATH] [--server SERVER] [--dry-run]
#   --server: the Rex server of a worker on another machine (rex -S).
#   Reads the pane's foreground program from Rex (`rex block call process`), not the screen.
#   - the provider is in the foreground: exit 0, nothing sent.
#   - a shell is in the foreground: type the launch command, get past the startup notices and wait
#     until the input box shows. worker_args in the config adds arguments per driver.
#   - another program is in the foreground: exit 3 and name it. Swapping is a separate decision.
#   copy_guard_gb in the config puts scripts/guard first in the PATH of the worker's commands (copy_guard.py).
#   block_login_reads runs a Claude worker's commands without read access to login folders (macOS).
#   Trust prompts (folder, repository hooks) are the operator's: exit 5 and leave the prompt open,
#   unless the config sets "trust_workers": true.
# Exit: 0 ready, 2 usage, 3 another program is running, 4 pane unreadable or timed out, 5 needs the operator.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
usage() { sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; }
case "${1:-}" in -h|--help) usage; exit 0 ;; esac
[ $# -ge 5 ] || { usage >&2; exit 2; }
. "$HERE/portable.sh"
S=$1 BLK=$2 PROV=$3 MODEL=$4 EFFORT=$5; shift 5
WTP="" DRY=0 SRV=""
while [ $# -gt 0 ]; do
  case "$1" in
    --worktree) WTP=${2:?--worktree needs a path}; shift 2 ;;
    --server) SRV=${2:?--server needs a server}; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    *) echo "launch.sh: unknown option $1" >&2; exit 2 ;;
  esac
done
if [ -n "$SRV" ]; then RX() { timeout "${ORCH_REMOTE_TIMEOUT:-60}" rex -S "$SRV" "$@"; }; else RX() { rex "$@"; }; fi
DRIVER=$("$ORCH_PYTHON" "$HERE/config.py" driver "$PROV") || exit 2
case "$DRIVER" in claude|codex|agy) ;; *) echo "launch.sh: $PROV has no CLI driver" >&2; exit 2 ;; esac
MAIN_GIT=$(git -C "${WTP:-.}" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || MAIN_GIT=""

fg_name() {  # LAUNCH_FG overrides the Rex query (tests)
  local name=${LAUNCH_FG:-}
  [ -n "$name" ] || name=$(RX block call -s "$S" -b "$BLK" process '{}' 2>/dev/null |
    jq -r '(.foreground // .child // {}) | (.argv0 // .name // "")')
  # A login shell is "-zsh"; Windows reports a full path with an extension.
  name=${name##*[/\\]}; name=${name%.[Ee][Xx][Ee]}; name=${name#-}
  case "$name" in codex-*) name=codex ;; antigravity*) name=agy ;; esac
  # Codex installed through npm on Windows shows up as node.
  if [ -n "$ORCH_WINDOWS" ] && [ "$name" = node ] && [ "$DRIVER" = codex ]; then name=codex; fi
  printf '%s\n' "$name"
}
key() { RX send-key -s "$S" -b "$BLK" "$1"; }
bottom() { RX capture -s "$S" -b "$BLK" --trim 2>/dev/null | grep -v '^[[:space:]]*$' | tail -n 14; }

style=sh
case "$(fg_name)" in
  "$DRIVER") exit 0 ;;
  fish|zsh|bash|sh|dash|ksh|nu) ;;
  pwsh|powershell) style=ps ;;
  "")
    if [ "$DRY" = 1 ]; then echo "DRY: pane unreadable; would launch $PROV from a shell"; exit 0; fi
    echo "launch.sh: cannot read the pane's foreground program" >&2; exit 4 ;;
  *) echo "launch.sh: pane runs '$(fg_name)', not $PROV; swap it first (playbooks/providers.md)" >&2; exit 3 ;;
esac

case "$DRIVER" in
  claude) cmd=(claude --model "$MODEL" --effort "$EFFORT") ;;
  codex) cmd=(codex -m "$MODEL" -c "model_reasoning_effort=$EFFORT" -s workspace-write -a on-request) ;;
  agy) cmd=(agy --model "$MODEL"); [ -z "$WTP" ] || cmd+=(--add-dir "$WTP") ;;
esac
# A linked worktree keeps its index and refs in the main checkout's .git.
case "$DRIVER" in codex|agy) [ -z "$MAIN_GIT" ] || cmd+=(--add-dir "$MAIN_GIT") ;; esac
extra=$("$ORCH_PYTHON" "$HERE/config.py" worker_args "$DRIVER") || exit 2
while IFS= read -r arg; do [ -z "$arg" ] || cmd+=("${arg%$'\r'}"); done <<<"$extra"
GUARD=$("$ORCH_PYTHON" "$HERE/config.py" copy_guard_gb) || exit 2
BLOCK=$("$ORCH_PYTHON" "$HERE/config.py" block_login_reads) || exit 2
if [ -n "$BLOCK" ] && { [ "$DRIVER" != claude ] || [ ! -x /usr/bin/sandbox-exec ]; }; then
  echo "launch.sh: block_login_reads works for Claude on macOS only; $PROV starts without it" >&2; BLOCK=""
fi
if [ -n "$GUARD$BLOCK" ] && [ "$(fg_name)" = nu ]; then
  echo "launch.sh: the copy guard cannot be set from nu. Start another shell in the pane first" >&2; exit 3
fi
CMD="" q="'" escaped="'\\''"
[ "$style" = sh ] || CMD="& "
# The shell in the pane fills in its own PATH. Codex drops a changed PATH, so it gets one in its settings.
gdir=$(native_path "$HERE/guard"); SET="" CODEX_SET=""
if [ "$style" = ps ]; then
  gdir=${gdir//\//\\}
  if [ -n "$GUARD" ] && [ "$DRIVER" = codex ]; then
    CODEX_SET="-c (\"shell_environment_policy.set={COPY_GUARD_MAX_GB='$GUARD',PATH='${gdir//$q/$q$q};\" + \$env:PATH + \"'}\")"
  elif [ -n "$GUARD" ]; then
    SET="\$env:COPY_GUARD_MAX_GB='$GUARD'; \$env:PATH='${gdir//$q/$q$q};' + \$env:PATH; "
  fi
elif [ -n "$GUARD" ] && [ "$DRIVER" = codex ]; then
  CODEX_SET="-c \"shell_environment_policy.set={COPY_GUARD_MAX_GB='$GUARD',PATH='$gdir:\$PATH'}\""
elif [ -n "$GUARD$BLOCK" ]; then
  SET="env "
  [ -z "$GUARD" ] || SET+="COPY_GUARD_MAX_GB=$GUARD PATH='${gdir//$q/$escaped}':\"\$PATH\" "
  [ -z "$BLOCK" ] || SET+="CLAUDE_CODE_SHELL_PREFIX='${gdir//$q/$escaped}/read_block.sh' "
fi
CMD="$SET$CMD"
for word in "${cmd[@]}"; do
  if [[ "$word" =~ ^[A-Za-z0-9_./:=,@+-]+$ ]]; then CMD+="$word "
  elif [ "$style" = ps ]; then CMD+="'${word//$q/$q$q}' "
  else CMD+="'${word//$q/$escaped}' "; fi
done
CMD="${CMD% }${CODEX_SET:+ $CODEX_SET}"
if [ "$DRY" = 1 ]; then echo "DRY: launch in $BLK: $CMD"; exit 0; fi
TRUST=$("$ORCH_PYTHON" "$HERE/config.py" trust_workers) || exit 2
RX send --submit -s "$S" -b "$BLK" "$CMD" || exit 4

ask() { echo "launch.sh: $PROV asks: $1. Answer it in the pane, then run this again" >&2; exit 5; }
end=$((SECONDS + 90))
while [ $SECONDS -lt $end ]; do
  sleep 2
  screen=$(bottom)
  if grep -q 'Update available' <<<"$screen"; then key escape; continue
  elif grep -q 'Hooks need review' <<<"$screen"; then
    [ -n "$TRUST" ] || ask "review the repository's hooks"
    # Step to the highlighted row that offers Trust (capital T: not "without trusting").
    for _ in 1 2 3 4 5 6; do
      case "$(bottom | grep '›' | tail -n 1)" in *Trust*) key enter; continue 2 ;; esac
      key down; sleep 0.4
    done
    ask "review the repository's hooks"
  elif grep -qiE 'trust (the files in )?this (folder|directory)' <<<"$screen"; then
    [ -n "$TRUST" ] || ask "trust this folder"
    key enter; continue
  elif grep -q 'No, exit' <<<"$screen"; then ask "a permission prompt"
  elif grep -qiE 'Introducing|is now the default|Watch now|Codex Recap' <<<"$screen"; then key escape; continue
  fi
  if [ "$(fg_name)" = "$DRIVER" ]; then
    case "$DRIVER" in
      claude) grep -q '❯' <<<"$screen" && exit 0 ;;
      codex) grep -q '›' <<<"$screen" && exit 0 ;;
      agy) grep -qE '>|│' <<<"$screen" && exit 0 ;;
    esac
  fi
done
echo "launch.sh: $PROV did not become ready in 90 s" >&2; exit 4
