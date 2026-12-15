#!/usr/bin/env python3
"""Run the configured task adapter. See docs/task-adapters.md for the protocol."""
import json
import os
from pathlib import Path
import subprocess
import sys

import config
import portable

OPERATIONS = ("list", "show", "claim", "update", "done", "block", "new", "status")
USAGE = """Usage: tasks.py [--repo CHECKOUT] OPERATION [ARG ...]
Operations: list, show, claim, update, done, block, new, status
For operation arguments and JSON fields, see docs/task-adapters.md."""


def keitora_status(stdout):
    data = json.loads(stdout)
    for worker in data.get("worktrees", []):
        hook = worker.pop("hook", None) or {}
        hook_age = hook.get("last_write_age_s")
        worker_age = worker.pop("last_change_age_s", None)
        if hook.get("state") and isinstance(hook_age, (int, float)):
            if not isinstance(worker_age, (int, float)) or hook_age < worker_age:
                worker["state"] = hook["state"]
    return json.dumps(data) + "\n"


def run(operation, *args, cwd=None, capture=False):
    if operation not in OPERATIONS:
        raise ValueError(f"unknown task operation: {operation}")
    settings = config.load(os.environ.get("ORCH_REPO") or cwd)
    adapter = settings.data.get("task_backend", ["keitora"])
    if not isinstance(adapter, list) or not adapter or not all(isinstance(a, str) and a for a in adapter):
        raise ValueError("task_backend must be a nonempty array of command arguments")
    executable, *prefix = adapter
    if "/" in executable or os.sep in executable:
        executable = str(settings.resolve(executable))
    # The default backend, also when configured as a path to the binary (keitora.exe on Windows).
    keitora = not prefix and Path(executable).stem.lower() == "keitora"
    if keitora:
        command = [executable, *([] if operation == "status" else ["task"]), operation, *args, "--json"]
    else:
        command = [executable, *prefix, operation, *args]
    normalize_status = keitora and operation == "status"
    result = subprocess.run(
        portable.command(command), cwd=cwd or os.environ.get("ORCH_REPO") or settings.repo,
        stdout=subprocess.PIPE if capture or normalize_status else None,
        stderr=subprocess.PIPE if capture else None, text=True, encoding="utf-8", errors="replace",
        timeout=15, check=True,
    )
    if normalize_status:
        result.stdout = keitora_status(result.stdout)
        if not capture:
            sys.stdout.write(result.stdout)
    return result


def read(operation, *args, cwd=None):
    return json.loads(run(operation, *args, cwd=cwd, capture=True).stdout)


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    # Preserve the configured main checkout while task claims use the selected worktree.
    cwd = None
    if argv[0] == "--repo":
        if len(argv) < 3:
            print(USAGE, file=sys.stderr)
            return 2
        cwd = str(Path(argv[1]).expanduser().resolve())
        if "ORCH_REPO" not in os.environ and "ORCH_CONFIG" not in os.environ:
            os.environ["ORCH_REPO"] = cwd
        argv = argv[2:]
    operation, *args = argv
    try:
        run(operation, *args, cwd=cwd)
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"task adapter: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    sys.exit(main(sys.argv[1:]))
