#!/usr/bin/env python3
"""Read the configured CLI providers and append a quota snapshot to the ledger.

  quota_snapshot.py [--agy-only] [--dry-run]

agy:    `agy usage` (plain text: weekly + five-hour remaining, UTC resets).
claude: a temporary Rex tab in the orchestrator session runs `claude` in the configured
        quota scratch directory (defaults to the kit directory), sends /usage,
        reads "Current week (all models)", then exits. The tab closes itself.
codex:  same with `codex -s read-only -a never` and /status. An update prompt
        is skipped (down, enter), per RULES.md.

The readers expect weekly limits. The agy reader also supports a
five-hour window. Quota fields use configured provider aliases.

A provider that can't be read keeps its values from the previous snapshot, so
the board never loses a row.
"""
import json
import config
import portable
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone


LOCAL = datetime.now().astimezone().tzinfo


def sh(*args, timeout=30, cwd=None):
    r = subprocess.run(portable.command(args), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=cwd)
    return r.stdout


def orch_session():
    d = json.loads(sh("rex", "ls", "--json"))
    for s in d["sessions"]:
        if s.get("label") == "orchestrator":
            return s["session_id"]
    raise RuntimeError("no Rex session labelled orchestrator")


def capture(sess, blk):
    return sh("rex", "capture", "-s", sess, "-b", blk, "--trim", "--unwrap")


def wait_for(sess, blk, pattern, secs):
    end = time.time() + secs
    while time.time() < end:
        c = capture(sess, blk)
        if re.search(pattern, c):
            return c
        time.sleep(1)
    return capture(sess, blk)


def block_alive(sess, blk):
    d = json.loads(sh("rex", "block", "ls", "-s", sess, "--json"))
    return any(b["block_id"] == blk for b in d["blocks"])


def temp_tab(sess, cmd, ready, query, done, keys_before_ready=None, quit_keys=("/exit",)):
    blk = sh("rex", "run", "-s", sess, "--focus=false", "--interactive", "--", *cmd, cwd=config.load().resolve(config.load().data.get("quota_scratch_dir", config.KIT))).strip()
    try:
        c = wait_for(sess, blk, ready + "|Update available|trust this folder", 40)
        if "trust this folder" in c:
            raise RuntimeError("trust prompt: not ours to answer")
        if "Update available" in c:
            sh("rex", "send-key", "-s", sess, "-b", blk, "Down")
            time.sleep(0.5)
            sh("rex", "send-key", "-s", sess, "-b", blk, "Enter")
            wait_for(sess, blk, ready, 30)
        time.sleep(1)
        sh("rex", "send", "--submit", "-s", sess, "-b", blk, query)
        return wait_for(sess, blk, done, 20)
    finally:
        sh("rex", "send-key", "-s", sess, "-b", blk, "Escape")
        time.sleep(1)
        for k in quit_keys:
            sh("rex", "send", "--submit", "-s", sess, "-b", blk, k)
        time.sleep(4)
        if block_alive(sess, blk):
            print(f"warning: temp tab {blk} still open", file=sys.stderr)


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
    # Text can follow both the heading ("· Up to 2x") and the reset time ("· day 4 of 7").
    # A reset in the next calendar year is shown with it: "Resets Jan 2, 2027 at 7am".
    m = re.search(r"Current week \(all models\)[^\n]*\n.*?(\d+)% used\s*\n\s*Resets (\w{3} \d{1,2})(?:, \d{4})? at ([\d:]+\s*[ap]m)", c, re.I)
    if not m:
        raise RuntimeError("could not parse claude /usage")
    h, mi = clock(m.group(3))
    return {"claude": int(m.group(1)), "claude_reset": next_local(m.group(2), h, mi).isoformat(timespec="minutes")}


def read_claude(sess):
    c = temp_tab(sess, ["claude"], r"for shortcuts|❯\s+Try|❯\s*$", "/usage", r"Current week \(all models\)[\s\S]*Resets")
    return parse_claude(c)


def read_codex(sess):
    c = temp_tab(sess, ["codex", "-s", "read-only", "-a", "never"], r"for shortcuts", "/status",
                 r"Weekly limit:.*\n?.*resets", quit_keys=("/quit",))
    m = re.search(r"Weekly limit:.*?(\d+)% left[\s\S]*?resets ([\d:]+\s*[AP]M) on (\d{1,2}) (\w{3})", c, re.I)
    if not m:
        raise RuntimeError("could not parse codex /status")
    h, mi = clock(m.group(2))
    reset = next_local(f"{m.group(4)} {m.group(3)}", h, mi)
    return {"codex": 100 - int(m.group(1)), "codex_reset": reset.isoformat(timespec="minutes")}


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
    agy_only = "--agy-only" in sys.argv
    providers = config.load().providers
    available = {"agy": lambda: read_agy(),
                 "claude": lambda: read_claude(orch_session()),
                 "codex": lambda: read_codex(orch_session())}
    readers = [(name, driver) for name, driver in providers.items()
               if driver in available and (not agy_only or driver == "agy")]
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
    sys.exit(main())
