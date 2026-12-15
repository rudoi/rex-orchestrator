# Sourced by the kit's bash scripts: platform setup shared by all of them.
#   ORCH_PYTHON  a Python 3.10+ interpreter (python3, else python; set it to override).
#                Run Python helpers as: "$ORCH_PYTHON" "$HERE/x.py" (never through the shebang,
#                which finds the Microsoft Store stub on Windows).
#   ORCH_WINDOWS 1 under Git Bash/MSYS/Cygwin on Windows, else empty.
#   jq           on Windows, a wrapper that keeps native jq.exe from writing CRLF.
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) ORCH_WINDOWS=1 ;; *) ORCH_WINDOWS= ;; esac
if [ -z "${ORCH_PYTHON:-}" ]; then
  # On Windows try python first: python3 is usually the Microsoft Store stub.
  for _orch_py in $([ -n "$ORCH_WINDOWS" ] && echo python python3 || echo python3 python); do
    _orch_py=$(command -v "$_orch_py" 2>/dev/null) || continue
    # The Windows Store alias exists but exits nonzero, so test that it really runs.
    if "$_orch_py" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
      ORCH_PYTHON=$_orch_py; break
    fi
  done
  unset _orch_py
  [ -n "${ORCH_PYTHON:-}" ] || { echo "rex-orchestrator: no Python 3.10+ found; set ORCH_PYTHON" >&2; exit 1; }
fi
export ORCH_PYTHON ORCH_WINDOWS
if [ -n "$ORCH_WINDOWS" ]; then
  jq() { command jq -b "$@"; }
fi
# native_path PATH: the path as native programs and other shells need it (C:/x on Windows).
native_path() {
  if [ -n "$ORCH_WINDOWS" ]; then cygpath -m -- "$1"; else printf '%s\n' "$1"; fi
}
# iso_epoch 2025-01-31T10:00:00Z: seconds since the epoch (GNU date, else BSD date).
iso_epoch() {
  date -u -d "$1" +%s 2>/dev/null || date -ju -f '%Y-%m-%dT%H:%M:%SZ' "$1" +%s
}
