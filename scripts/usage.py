#!/usr/bin/env python3
"""Usage pane: how much of each provider's quota is used, read once an hour.

Usage: usage.py [state-dir] [--once] [--width N]     --once prints the last reading and reads nothing

Quota belongs to the account, so orchestrators that list each other in quota_ledgers show the same
numbers, and only one of them reads. A lock keeps two from reading at the same time.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import board
from board import B, C, D, N, R, clip
import config
import ledger
import portable
from run_locked import try_lock

EVERY = 3600   # seconds between two readings of a provider
RETRY = 900    # after one that failed
READABLE = ("claude", "codex", "agy")


def rows():
    """(time of the newest snapshot, one dict per quota pool)."""
    q = ledger.latest_quota()
    if not q:
        return None, []
    out, now = [], ledger.now()
    for p in ledger.quota_pools(q):
        r = dict(p=p, used=q[p], mark="", pace=None, left="", h5=None, h5left="", age=ledger.quota_age(q, p))
        if q.get(f"{p}_reset"):
            left = ledger.ts(q[f"{p}_reset"]) - now
            if left.total_seconds() > 0:
                r["pace"] = round(q[p] - max(0.0, min(1.0, 1 - left / ledger.WEEK)) * 100) + 0
                r["mark"] = "▲" if r["pace"] > 5 else "▼" if r["pace"] < -5 else "="
                r["left"] = f"{left.days}d{left.seconds // 3600}h" if left.days else f"{left.seconds // 3600}h{left.seconds // 60 % 60:02d}"
            else:  # the week is over, so neither its pace nor its reset time says anything
                r["left"] = "reset"
        if f"{p}_5h" in q:
            r["h5"] = q[f"{p}_5h"]
            if q.get(f"{p}_5h_reset"):
                l5 = ledger.ts(q[f"{p}_5h_reset"]) - now
                r["h5left"] = f"{l5.seconds // 3600}h{l5.seconds // 60 % 60:02d}" if l5.total_seconds() > 0 else "reset"
        out.append(r)
    return ledger.ts(q["ts"]).astimezone(), out


def draw(w, reading=(), failed=None):
    narrow, failed = w < 48, dict(failed or {})
    asof, pools = rows()
    note = f"  reading {', '.join(reading)}…" if reading else f"  read {asof:%H:%M}" if asof else ""
    out = [f"{B}USAGE{N}{D}{clip(note, w - 5)}{N}"]
    if not pools:
        out.append(f" {D}no reading yet{N}")
    called = lambda r: board.PROV.get(r["p"], r["p"]) if narrow else r["p"]  # noqa: E731
    wide = max((len(called(r)) for r in pools), default=0)
    for r in pools:
        mc = R if r["mark"] == "▲" else C if r["mark"] == "▼" else ""
        pace = f"{r['mark']}{r['pace']:+d}" if r["pace"] is not None else ""
        line = f" {called(r):<{wide}} {r['used']:>3}% {mc}{pace:<4}{N}"
        if r["left"]:
            line += f" {D}↻{r['left']}{N}"
        if r["h5"] is not None:
            line += f" {D}5h{N} {r['h5']}%"
            if not narrow and r["h5left"]:
                line += f" {D}↻{r['h5left']}{N}"
        out.append(line)
        why = failed.pop(r["p"], None)
        if why or r["age"] is not None:
            old = f"last read {r['age']}h ago" if r["age"] is not None else ""
            out.append(f"   {R}{clip('↳ ' + ': '.join(x for x in (old, why) if x), w - 3)}{N}")
    out += [f" {R}{clip(f'{name}: {why}', w - 1)}{N}" for name, why in failed.items()]
    return out


def due(names, tried, now):
    """The providers whose newest reading, by any orchestrator, is too old. tried: name to time of our last attempt."""
    q = ledger.latest_quota() or {}
    age = lambda n: now - ledger.ts(q[f"{n}_read"]).timestamp() if q.get(f"{n}_read") else EVERY  # noqa: E731
    return [n for n in names if age(n) >= EVERY and now - tried.get(n, 0) >= RETRY]


class Reader:
    """Runs quota_snapshot.py in the background, one at a time on this computer."""

    def __init__(self, state):
        self.state, self.names, self.failed, self.tried = state, [], {}, {}
        self.proc = self.lock = None

    def start(self, names):
        """names: called with the lock held, because another orchestrator may just have read."""
        lock = open(os.path.join(tempfile.gettempdir(), "rex-orchestrator-usage.lock"), "a+b")
        wanted = names() if try_lock(lock) else []
        if not wanted:
            lock.close()
            return
        self.names, self.lock = wanted, lock
        self.tried.update(dict.fromkeys(wanted, time.time()))
        self.proc = subprocess.Popen(
            [sys.executable, str(config.KIT / "scripts" / "quota_snapshot.py"), "--only", ",".join(wanted)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", env={**os.environ, "ORCH_STATE": str(self.state)})

    def finish(self):
        """Collect a reading that has ended."""
        if not self.proc or self.proc.poll() is None:
            return
        errors = self.proc.stderr.read()
        found = dict(re.findall(r"^quota_snapshot: (\S+): (.*)$", errors, re.M))
        if self.proc.returncode and not found:
            found = dict.fromkeys(self.names, (errors.strip().splitlines() or ["the reader stopped"])[-1])
        for name in self.names:
            self.failed.pop(name, None)
        self.failed.update(found)
        self.lock.close()
        self.proc, self.names = None, []


def main(argv):
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return 0
    fixed = int(argv[argv.index("--width") + 1]) if "--width" in argv else None
    where = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--width")]
    settings = config.load()
    state = where[0] if where else str(settings.state_dir)
    ledger.LEDGER = os.path.join(state, "ledger.jsonl")
    if "--once" in argv:
        print("\n".join(draw(fixed or 80)))
        return 0
    names = [name for name, driver in settings.providers.items() if driver in READABLE]
    reader = Reader(state)
    while True:
        size = shutil.get_terminal_size((80, 8))
        try:
            reader.finish()
            if not reader.proc and due(names, reader.tried, time.time()):
                reader.start(lambda: due(names, reader.tried, time.time()))
            lines = draw(fixed or max(20, size.columns - 1), reader.names, reader.failed)
        except Exception as e:  # never let a bad input kill the pane
            lines = [f"{R}{clip(f'usage error: {e}', size.columns - 1)}{N}"]
        sys.stdout.write("\033[H\033[2J\033[3J" + "\n".join(lines[:max(1, size.lines - 1)]))
        sys.stdout.flush()
        time.sleep(5)


if __name__ == "__main__":
    portable.utf8_stdio()
    sys.exit(main(sys.argv[1:]))
