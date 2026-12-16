#!/usr/bin/env python3
"""host.py: per-machine budgets and screen reservations for workers that share a machine.

Usage: host.py [--state DIR] <command> [args]
  status [host]                      JSON per host: budget, holds, observed use, screens
  reserve <host> <wt> <resource>     grant a budget slot (exit 0) or refuse with the reason (exit 3)
  release <host> <wt> [resource]     drop the worktree's holds on that host (all, or one resource)
  screen-reserve <host> <wt>         take one of the host's screens (exit 3 when all are held)
  screen-release <host> <wt>
  [--task ID] on reserve and screen-reserve records the task with the hold.

A host's budget (config "hosts".<label>.budget) has a capacity and resources with a cost each.
Use on a host is the sum over resources of cost x max(held, observed), where observed is the
process count from the host's latest probe (remote.sh; for "local", probe.ps1 run here when
PowerShell 7 is available). A machine with no capacity set has no budget limit.
Holds live in <state>/hosts.json. Each machine has its own screens ("screens", default 1).
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import config
import portable

HERE = Path(__file__).resolve().parent


class Refused(Exception):
    pass


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class Ledger:
    """hosts.json under a directory lock, rewritten atomically."""

    def __init__(self, state_dir):
        self.path = Path(state_dir) / "hosts.json"
        self.lock = Path(state_dir) / ".hosts.lock"

    def __enter__(self):
        deadline = time.time() + 30
        while True:
            try:
                self.lock.mkdir(parents=True)
                break
            except FileExistsError:
                if time.time() > deadline:
                    raise Refused(f"ledger busy: remove {self.lock} if no host.py is running")
                time.sleep(0.2)
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.is_file() else {}
        except ValueError:
            self.data = {}
        return self

    def __exit__(self, *exc):
        try:
            if exc[0] is None:
                fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".hosts.")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, indent=2)
                os.replace(tmp, self.path)
        finally:
            self.lock.rmdir()

    def host(self, label):
        return self.data.setdefault(label, {"holds": [], "screens": []})


def observed(state_dir, label, spec, workers):
    """{resource: {"count", "worktrees", "at"}} from the host's probe, or {} when unknown."""
    resources = spec["budget"]["resources"]
    if not resources:
        return {}
    if label == config.LOCAL:
        pwsh = shutil.which("pwsh")
        if not pwsh:
            return {}
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "spec.json"
            spec_path.write_text(json.dumps({
                "worktrees": [{"name": n, "path": p} for n, h, p in workers if h == label],
                "git_status": False,
                "resources": {k: v.get("processes", []) for k, v in resources.items()},
            }), encoding="utf-8")
            out = Path(tmp) / "out"
            r = subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-File", str(HERE / "probe.ps1"),
                                "-Spec", str(spec_path), "-Out", str(out)], capture_output=True, timeout=120)
            if r.returncode != 0:
                return {}
            meta = json.loads((out / "meta.json").read_text(encoding="utf-8-sig"))
    else:
        meta_path = Path(state_dir) / "remote" / label / "meta.json"
        if not meta_path.is_file():
            return {}
        meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
    return {k: {**v, "at": meta.get("at")} for k, v in meta.get("resources", {}).items()}


def usage(spec, holds, seen):
    """Budget units in use: per resource, cost x max(held, observed). An editor someone opened by
    hand counts even without a hold, and a hold counts before its process starts."""
    total = 0
    for name, res in spec["budget"]["resources"].items():
        held = sum(1 for h in holds if h["resource"] == name)
        total += res.get("cost", 1) * max(held, seen.get(name, {}).get("count", 0))
    return total


def host_status(settings, state_dir, label, entry, workers):
    spec = settings.hosts[label]
    seen = observed(state_dir, label, spec, workers)
    return {
        "host": label,
        "capacity": spec["budget"]["capacity"],
        "used": usage(spec, entry["holds"], seen),
        "costs": {k: v.get("cost", 1) for k, v in spec["budget"]["resources"].items()},
        "holds": entry["holds"],
        "observed": seen,
        "screens": {"count": spec["screens"], "held": entry["screens"]},
    }


def main():
    portable.utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state")
    ap.add_argument("command", choices=("status", "reserve", "release", "screen-reserve", "screen-release"))
    ap.add_argument("args", nargs="*")
    ap.add_argument("--task")
    a = ap.parse_args()
    settings = config.load()
    state_dir = Path(a.state) if a.state else settings.state_dir
    state_dir.mkdir(parents=True, exist_ok=True)
    workers = settings.workers
    by_name = {n: h for n, h, _ in workers}

    def need(n):
        if len(a.args) < n:
            ap.error(f"{a.command} needs {n} arguments")
        label = a.args[0]
        if label not in settings.hosts:
            raise Refused(f"unknown host {label}")
        if n > 1 and by_name.get(a.args[1]) not in (label, None):
            raise Refused(f"{a.args[1]} runs on {by_name[a.args[1]]}, not {label}")
        return label

    try:
        if a.command == "status":
            labels = a.args[:1] or list(settings.hosts)
            with Ledger(state_dir) as led:
                out = [host_status(settings, state_dir, h, led.host(h), workers) for h in labels]
            print(json.dumps(out, indent=2))
            return 0
        if a.command == "reserve":
            label = need(3)
            wt, resource = a.args[1], a.args[2]
            spec = settings.hosts[label]
            if resource not in spec["budget"]["resources"]:
                raise Refused(f"{label} has no resource {resource!r} in its budget")
            seen = observed(state_dir, label, spec, workers)
            with Ledger(state_dir) as led:
                entry = led.host(label)
                mine = [h for h in entry["holds"] if h["wt"] == wt and h["resource"] == resource]
                if mine:
                    print(json.dumps({"granted": True, "already": True, **mine[0]}))
                    return 0
                cap = spec["budget"]["capacity"]
                cost = spec["budget"]["resources"][resource].get("cost", 1)
                # What the worktree itself already runs is what it is asking to hold: do not count it twice.
                own = 1 if wt in seen.get(resource, {}).get("worktrees", []) else 0
                adj = {k: {**v, "count": v.get("count", 0) - (own if k == resource else 0)} for k, v in seen.items()}
                used = usage(spec, entry["holds"], adj)
                if cap is not None and used + cost > cap:
                    holders = ", ".join(f"{h['wt']} {h['resource']}" for h in entry["holds"]) or "none"
                    running = ", ".join(f"{k} x{v['count']}" for k, v in seen.items() if v.get("count")) or "none"
                    raise Refused(f"{label} budget {used}+{cost} > {cap} (holds: {holders}; running: {running})")
                hold = {"wt": wt, "resource": resource, "task": a.task, "at": now()}
                entry["holds"].append(hold)
            print(json.dumps({"granted": True, **hold, "used": used + cost, "capacity": cap}))
            return 0
        if a.command == "release":
            label = need(2)
            wt, resource = a.args[1], (a.args[2] if len(a.args) > 2 else None)
            with Ledger(state_dir) as led:
                entry = led.host(label)
                before = len(entry["holds"])
                entry["holds"] = [h for h in entry["holds"] if not (h["wt"] == wt and resource in (None, h["resource"]))]
            print(json.dumps({"released": before - len(entry["holds"])}))
            return 0
        if a.command == "screen-reserve":
            label = need(2)
            wt = a.args[1]
            count = settings.hosts[label]["screens"]
            with Ledger(state_dir) as led:
                entry = led.host(label)
                if any(s["wt"] == wt for s in entry["screens"]):
                    print(json.dumps({"granted": True, "already": True}))
                    return 0
                if len(entry["screens"]) >= count:
                    held = ", ".join(s["wt"] for s in entry["screens"]) or "none"
                    raise Refused(f"{label} screens all held ({held})" if count else f"{label} has no screen")
                entry["screens"].append({"wt": wt, "task": a.task, "at": now()})
            print(json.dumps({"granted": True, "host": label, "wt": wt}))
            return 0
        if a.command == "screen-release":
            label = need(2)
            with Ledger(state_dir) as led:
                entry = led.host(label)
                before = len(entry["screens"])
                entry["screens"] = [s for s in entry["screens"] if s["wt"] != a.args[1]]
            print(json.dumps({"released": before - len(entry["screens"])}))
            return 0
    except Refused as exc:
        print(json.dumps({"granted": False, "reason": str(exc)}))
        return 3
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"host.py: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
