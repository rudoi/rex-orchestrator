#!/usr/bin/env python3
"""Read the configured CLI providers and append a quota snapshot to the ledger.

  quota_snapshot.py [--only NAME,NAME] [--dry-run]

agy:    `agy usage` (plain text: weekly + five-hour remaining, UTC resets).
claude: `claude -p /usage`, which prints the usage screen as text and calls no model.
codex:  `codex app-server`, which answers with the rate limits as JSON.

--only takes provider names from the config. usage.py runs this once an hour. The readers expect
weekly limits; codex and agy can also report a five-hour window. Quota fields use configured provider
aliases.

A provider that can't be read keeps its values from the previous snapshot, so
the usage pane never loses a row.
"""
import json
import config
import portable
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone


LOCAL = datetime.now().astimezone().tzinfo


def sh(*args, timeout=30, cwd=None, env=None):
    r = subprocess.run(portable.command(args), stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, cwd=cwd, env=env)
    return r.stdout


def next_local(month_day, hour, minute):
    """Turn 'Dec 19' + time into an aware datetime in the coming year window."""
    now = datetime.now(LOCAL)
    for year in (now.year, now.year + 1):
        d = datetime.strptime(f"{month_day} {year}", "%b %d %Y").replace(hour=hour, minute=minute, tzinfo=LOCAL)
        if d > now - timedelta(days=1):
            return d
    return d


def clock(s):
    m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*([ap])m", s.strip(), re.I)
    h, mi = int(m.group(1)) % 12, int(m.group(2) or 0)
    return h + (12 if m.group(3).lower() == "p" else 0), mi


def parse_claude(c):
    # "Current week (all models): 38% used · day 2 of 7 · resets Jan 2, 2027 at 7am (Zone)". The year is there
    # only when it is not the current one, and other notes can stand between the parts.
    m = re.search(r"Current week \(all models\)[^\n]*?(\d+)% used[^\n]*?resets (\w{3} \d{1,2})(?:, \d{4})? at ([\d:]+\s*[ap]m)", c, re.I)
    if not m:
        raise RuntimeError("could not parse claude /usage")
    h, mi = clock(m.group(3))
    return {"claude": int(m.group(1)), "claude_reset": next_local(m.group(2), h, mi).isoformat(timespec="minutes")}


def read_claude():
    settings = config.load()
    # Without hooks and the pane's ID: Rex must not take this for a conversation to resume in the pane.
    env = {k: v for k, v in os.environ.items() if k not in ("REX_BLOCK", "REX_SESSION")}
    return parse_claude(sh("claude", "-p", "/usage", "--no-session-persistence", "--strict-mcp-config",
                           "--settings", '{"disableAllHooks":true}', timeout=180, env=env,
                           cwd=settings.resolve(settings.data.get("quota_scratch_dir", config.KIT))))


def parse_codex(limits):
    """The weekly window and, on plans that have one, the five-hour window."""
    q = {}
    for window in (limits.get("primary"), limits.get("secondary")):
        key = {10080: "codex", 300: "codex_5h"}.get((window or {}).get("windowDurationMins"))
        if key:
            q[key] = round(window["usedPercent"])
            if window.get("resetsAt"):
                q[f"{key}_reset"] = datetime.fromtimestamp(window["resetsAt"], LOCAL).isoformat(timespec="minutes")
    if "codex" not in q:
        raise RuntimeError("codex reported no weekly limit")
    return q


def read_codex():
    p = subprocess.Popen(portable.command(["codex", "app-server"]), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    timer = threading.Timer(30, p.kill)
    timer.start()

    def send(**message):
        p.stdin.write(json.dumps(message) + "\n")
        p.stdin.flush()
    try:
        send(id=1, method="initialize", params={"clientInfo": {"name": "rex-orchestrator", "title": "Usage", "version": "1"}})
        for line in p.stdout:
            answer = json.loads(line)
            if answer.get("id") == 1:
                send(method="initialized")
                send(id=2, method="account/rateLimits/read")
            elif answer.get("id") == 2:
                if "error" in answer:
                    raise RuntimeError(f"codex: {answer['error'].get('message')}")
                return parse_codex(answer["result"]["rateLimits"])
        raise RuntimeError("codex app-server gave no answer")
    finally:
        timer.cancel()
        p.kill()
        p.wait()


def read_agy():
    out = sh("agy", "usage")
    q = {}
    for line in out.splitlines():
        f = line.split("\t")
        # two independent pools: "Gemini Models" -> agy, "Claude and GPT models" -> agyc
        if len(f) < 3 or not (f[0].startswith("Gemini") or f[0].startswith("Claude")):
            continue
        key = "agy" if f[0].startswith("Gemini") else "agyc"
        used = 100 - int(f[2].rstrip("%"))
        reset = f[3].strip() if len(f) > 3 else ""
        k = key if f[1].startswith("Weekly") else f"{key}_5h" if f[1].startswith("Five Hour") else None
        if k:
            q[k] = used
            if reset:  # an unused pool reports no reset time
                q[f"{k}_reset"] = reset
    if "agy" not in q:
        raise RuntimeError("could not parse agy usage")
    return q


def last_quota():
    last = {}
    try:
        with open(config.load().state_dir / "ledger.jsonl", encoding="utf-8") as f:
            for line in f:
                e = json.loads(line)
                if e.get("ev") == "quota":
                    last = e
    except FileNotFoundError:
        pass
    return {k: v for k, v in last.items() if k not in ("ev", "ts")}


def main():
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return 0
    only = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else None
    providers = config.load().providers
    available = {"agy": lambda: read_agy(), "claude": lambda: read_claude(), "codex": lambda: read_codex()}
    readers = [(name, driver) for name, driver in providers.items() if driver in available and (not only or name in only)]
    if not readers:
        return 0
    q, failed = last_quota(), []
    for name, driver in readers:
        try:
            values = available[driver]()
            pools = {driver: name}
            if driver == "agy":
                pools["agyc"] = "agyc" if name == "agy" else f"{name}_secondary"
            for key, value in values.items():
                pool, suffix = key.split("_", 1) if "_" in key else (key, "")
                q[pools[pool] + ("_" + suffix if suffix else "")] = value
            # when this provider was actually read: a failed read keeps the old values AND the old _read,
            # so route.py can tell a carried-forward number from a fresh one
            q[f"{name}_read"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except subprocess.TimeoutExpired as e:
            failed.append(f"{name}: no answer in {e.timeout:.0f} s")
        except Exception as e:  # keep the previous values for this provider
            failed.append(f"{name}: {e}")
    stale = [n for n, _ in readers if n not in q]
    args = [f"{k}={v}" for k, v in q.items()]
    if "--dry-run" in sys.argv:
        print(" ".join(args))
    elif args:
        subprocess.run([sys.executable, str(config.KIT / "scripts/ledger.py"), "quota", *args], check=True)
    for f in failed:
        print(f"quota_snapshot: {f} (kept previous values)", file=sys.stderr)
    if stale:
        print(f"quota_snapshot: no data at all for {', '.join(stale)}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    if hasattr(os, "nice"):  # claude goes through all local sessions first: leave the computer to the workers
        os.nice(10)
    sys.exit(main())
