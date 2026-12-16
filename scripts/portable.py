#!/usr/bin/env python3
"""Platform helpers shared by the kit's Python entry points.

    utf8_stdio()        UTF-8 stdin/stdout/stderr with LF line endings, whatever the locale.
    command(argv)       argv that subprocess can start here. On Windows it resolves .exe/.cmd
                        through PATHEXT and runs extensionless scripts through their shebang
                        (python -> this interpreter, bash/sh -> Git Bash).
    bash()              path of a bash that runs the kit's scripts (Git Bash on Windows, never WSL).
    processes(pattern)  ["<pid> <command line>", ...] for processes whose command line matches.
    replace(src, dst)   os.replace that retries briefly while another process has dst open
                        (Windows refuses to replace an open file; POSIX never does).
    read_text(path)     a UTF-8 read that retries briefly on a Windows sharing violation.
    read_json(path)     parsed JSON, retried briefly while the file is locked, gone or half-written.

CLI: portable.py procs PATTERN   prints matching processes (like pgrep -fl); exit 1 if none.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

WINDOWS = os.name == "nt"


def utf8_stdio():
    for name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None or not hasattr(stream, "reconfigure"):
            continue
        if name == "stdin":
            stream.reconfigure(encoding="utf-8", errors="replace")
        else:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")


RETRIES = 10     # x RETRY_SECS: how long to wait out another process holding a file
RETRY_SECS = 0.05


def _retry(fn, tries, delay, errors=(PermissionError,)):
    for i in range(tries):
        try:
            return fn()
        except errors:
            if i == tries - 1:
                raise
            time.sleep(delay)


def replace(src, dst, tries=RETRIES, delay=RETRY_SECS):
    """os.replace(src, dst), retried while dst is open elsewhere. Raises PermissionError
    if it never frees; src is left in place for the caller to clean up."""
    return _retry(lambda: os.replace(src, dst), tries, delay)


def read_text(path, tries=RETRIES, delay=RETRY_SECS):
    """The file's text as UTF-8, retried while it is locked or being replaced."""
    def read():
        with open(path, encoding="utf-8") as f:
            return f.read()
    return _retry(read, tries, delay)


def read_json(path, tries=RETRIES, delay=RETRY_SECS):
    """The file's JSON, retried while it is locked, briefly missing or half-written (a writer
    that truncates and rewrites in place, or deletes and recreates). The last error is raised."""
    def load():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return _retry(load, tries, delay, (PermissionError, FileNotFoundError, ValueError))


def _which(name):
    """shutil.which, plus extensionless scripts on PATH (Windows only finds PATHEXT names)."""
    found = shutil.which(name)
    if found or not WINDOWS or os.path.dirname(name):
        return found
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(folder.strip('"'), name)
        if folder and os.path.isfile(candidate):
            return candidate
    return None


def bash():
    """A bash for the kit's scripts. On Windows prefer the Git for Windows bash: the
    System32 bash.exe is WSL, which cannot see Windows paths."""
    if not WINDOWS:
        return shutil.which("bash") or "/bin/bash"
    override = os.environ.get("ORCH_BASH")
    if override:
        return override
    git = shutil.which("git")
    if git:
        root = Path(git).resolve().parent.parent  # <Git>/cmd/git.exe or <Git>/mingw64/bin/git.exe
        for parent in (root, root.parent):
            for rel in ("bin/bash.exe", "usr/bin/bash.exe"):
                if (parent / rel).is_file():
                    return str(parent / rel)
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(folder) / "bash.exe"
        if folder and candidate.is_file() and "system32" not in str(candidate).lower():
            return str(candidate)
    return "bash"


def _shebang(path):
    try:
        with open(path, "rb") as f:
            first = f.readline(256)
    except OSError:
        return None
    if not first.startswith(b"#!"):
        return None
    words = first[2:].decode("utf-8", "replace").split()
    if words and os.path.basename(words[0]) == "env":
        words = [w for w in words[1:] if w != "-S"]
    return words or None


def command(argv):
    """Make argv startable by subprocess on this platform (a no-op off Windows)."""
    argv = [str(a) for a in argv]
    if not WINDOWS or not argv:
        return argv
    exe, rest = argv[0], argv[1:]
    path = _which(exe) or (exe if os.path.isfile(exe) else None)
    if path is None:
        return argv
    ext = os.path.splitext(path)[1].lower()
    if ext in (".exe", ".com", ".cmd", ".bat"):
        return [path, *rest]
    if ext == ".py":
        return [sys.executable, path, *rest]
    if ext == ".ps1":
        return [shutil.which("pwsh") or "powershell", "-NoProfile", "-File", path, *rest]
    words = _shebang(path)
    if not words:
        return [path, *rest]
    interp, args = os.path.basename(words[0]), words[1:]
    if re.fullmatch(r"python(3(\.\d+)?)?", interp):
        return [sys.executable, *args, path, *rest]
    if interp in ("bash", "sh"):
        return [bash(), *args, path, *rest]
    return [_which(interp) or interp, *args, path, *rest]


_PROCS = {"at": 0.0, "rows": []}


def _windows_processes():
    """[(pid, command line)] for every process, through PowerShell (about a second, so the
    result is cached for a few seconds)."""
    if time.time() - _PROCS["at"] < 5:
        return _PROCS["rows"]
    shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "Get-CimInstance Win32_Process | Where-Object CommandLine "
              "| Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    try:
        out = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, timeout=30, check=False).stdout
        data = json.loads(out.decode("utf-8", "replace") or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    if isinstance(data, dict):
        data = [data]
    rows = [(int(p["ProcessId"]), " ".join(str(p["CommandLine"]).split())) for p in data]
    _PROCS.update(at=time.time(), rows=rows)
    return rows


def processes(pattern):
    """Processes other than this one whose command line matches the extended regex, as
    "<pid> <command line>" (pgrep -fl). On Windows backslashes in paths match "/"."""
    if not WINDOWS:
        out = subprocess.run(["pgrep", "-fl", pattern], capture_output=True, text=True, check=False)
        return [line for line in out.stdout.splitlines() if line]
    rx = re.compile(pattern)
    me = os.getpid()
    return [f"{pid} {args}" for pid, args in _windows_processes()
            if pid != me and rx.search(args.replace("\\", "/"))]


def main(argv):
    if len(argv) == 2 and argv[0] == "procs":
        rows = processes(argv[1])
        for row in rows:
            print(row)
        return 0 if rows else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    utf8_stdio()
    sys.exit(main(sys.argv[1:]))
