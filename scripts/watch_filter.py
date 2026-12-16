#!/usr/bin/env python3
"""Quieter watcher: filter tabs.sh output down to the lines worth waking the orchestrator.

Usage: tabs.sh <S> <assign> 2>&1 | watch_filter.py <state-dir>

Every input line is appended to <state-dir>/.tabs_last/ticks.log (timestamp, then the line;
"WAKE" marks the ones printed). Only wake lines go to stdout, flushed per line.

Wake (printed):
  - stop=<gate|question|done|blocked|error>, or needs=user / needs=orchestrator
  - a codex question prompt (glyph ❓, state=busy)
  - any line with ERROR/Error/error; a jq "parse error" only on its 3rd consecutive time for a tab
  - a line that starts with REMINDER (a finished task that still has its tab)
  - a tab offline (⛔ / state=offline) for 3 consecutive lines (printed once, on the 3rd)
  - a tab idle (✋) with stop=unknown(...) and no further change for IDLE_SECS (600): printed once,
    prefixed "IDLE <n>s", scrape included when the line carries one
  - a tab waiting for input (🔐 / state=waiting) with no STOP.json kind, unchanged for WAIT_SECS (600):
    printed once, prefixed "WAITING <n>s"
  - busy blips shorter than BLIP_SECS (150) keep the idle clock running (recap/background shells)
  - on startup, tabs already idle/waiting/stopped per .tabs_last are re-armed (dated by mtime), so a
    Monitor restart never drops a tab that stopped during the gap. A tab whose title and stop are
    unchanged since its last printed wake (.tabs_last/<tab>.reported) is not reported again
Silent: stage ticks with stop=unknown(missing), brief 🔐 waiting states, single offline blips.
Identical consecutive wake lines for the same tab are printed once.
"""
import os
import config
import queue
import re
import sys
import threading
import time

IDLE_SECS = 600
WAIT_SECS = 600  # backstop; codex shows 🔐 during long tool runs, so 90 s misfired
BLIP_SECS = 150  # brief busy signals preserve the idle timer
OFFLINE_N = 3
PARSE_ERR_N = 3
WAKE_KINDS = {"gate", "question", "done", "blocked", "screen_request", "host_request", "error"}
LINE_RE = re.compile(r"^CHANGE (\S+) (\d+) (\S+) (.*?) \| (.*)$")
KIND_RE = re.compile(r"\bstop=([A-Za-z_]+)")
NEEDS_RE = re.compile(r"\bneeds=(user|orchestrator)\b")
ERR_RE = re.compile(r"error", re.I)
PARSE_ERR_RE = re.compile(r"parse error", re.I)


WAKE_TAB_RE = re.compile(r"^(?:(?:IDLE|WAITING) \d+s )?CHANGE (\S+) ")


def tab_key(last_dir, name):
    """The tab's current title and stop fragment, as tabs.sh last wrote them."""
    def read(filename):
        path = os.path.join(last_dir, filename)
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    return read(name) + "\t" + read(name + ".stopfrag")


def mark_reported(last_dir, line):
    """Remember that a wake was printed for this tab in its current state (survives restarts)."""
    m = WAKE_TAB_RE.match(line)
    if not m or not os.path.exists(os.path.join(last_dir, m.group(1))):
        return
    with open(os.path.join(last_dir, m.group(1) + ".reported"), "w", encoding="utf-8", newline="") as f:
        f.write(tab_key(last_dir, m.group(1)))


def already_reported(last_dir, name):
    path = os.path.join(last_dir, name + ".reported")
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as f:
        return f.read() == tab_key(last_dir, name)


def _core(line):
    """A tab line minus its scrape, so a changing scrape alone doesn't restart the idle clock."""
    return re.sub(r' scrape=".*$', "", line)


class Filter:
    def __init__(self, idle_secs=IDLE_SECS, wait_secs=WAIT_SECS):
        self.idle_secs = idle_secs
        self.wait_secs = wait_secs
        self.waiting = {}      # tab -> [since, line, fired]
        self.offline = {}      # tab -> consecutive offline lines
        self.parse_errs = {}   # tab -> consecutive parse errors
        self.last_wake = {}    # tab -> last printed line
        self.idle = {}         # tab -> [since, line, fired]
        self.busy_since = {}   # tab -> when the current busy stretch began
        self.idle_parked = {}  # tab -> [since, line, fired] kept through a short busy blip

    def feed(self, line, now=None):
        """Return the list of lines to print for one input line."""
        now = time.time() if now is None else now
        line = line.rstrip("\n")
        m = LINE_RE.match(line)
        if not m:
            return self._plain(line)
        wt, glyphs, rest = m.group(1), m.group(3), m.group(5)
        stop = KIND_RE.search(rest)
        kind = stop.group(1) if stop else None
        state = re.search(r"\bstate=(\S*)", rest)
        state = state.group(1) if state else ""
        offline = "⛔" in glyphs or state == "offline"
        wake = False
        if offline:
            self.offline[wt] = self.offline.get(wt, 0) + 1
            if self.offline[wt] == OFFLINE_N:
                wake = True
        else:
            self.offline[wt] = 0
        if kind in WAKE_KINDS or NEEDS_RE.search(rest) or "result=RESULT #" in rest:
            wake = True
        if "❓" in glyphs:  # codex side question or Claude menu (any state)
            wake = True
        if ERR_RE.search(line):
            wake = True
        # idle with an unknown stop: arm the timer; any other line for the tab disarms it
        if "✋" in glyphs and kind == "unknown":
            cur = self.idle.get(wt)
            parked = self.idle_parked.pop(wt, None)
            started = self.busy_since.pop(wt, None)
            if cur is None and parked is not None and started is not None and now - started < BLIP_SECS:
                cur = self.idle[wt] = parked  # a short blip: keep the original idle clock
            if cur is None or _core(cur[1]) != _core(line):
                self.idle[wt] = [now, line, False]
            else:
                cur[1] = line
        else:
            prev = self.idle.pop(wt, None)
            if state == "busy" and kind in (None, "unknown"):
                if prev is not None:
                    self.idle_parked[wt] = prev
                    self.busy_since[wt] = now
                elif wt not in self.busy_since:
                    pass
            else:
                self.idle_parked.pop(wt, None)
                self.busy_since.pop(wt, None)
        if ("🔐" in glyphs or state == "waiting") and kind in (None, "unknown"):
            cur = self.waiting.get(wt)
            if cur is None or cur[1] != line:
                self.waiting[wt] = [now, line, False]
        else:
            self.waiting.pop(wt, None)
        return self._emit(wt, line, wake)

    def _plain(self, line):
        if not line.startswith("REMINDER ") and not ERR_RE.search(line):
            return []
        return self._emit("_plain", line, True)

    def _emit(self, wt, line, wake):
        if not wake:
            return []
        # a jq parse error is noise until it repeats
        if PARSE_ERR_RE.search(line):
            n = self.parse_errs.get(wt, 0) + 1
            self.parse_errs[wt] = n
            if n < PARSE_ERR_N:
                return []
        else:
            self.parse_errs[wt] = 0
        if self.last_wake.get(wt) == line:
            return []
        self.last_wake[wt] = line
        return [line]

    def seed_from(self, last_dir, assign=None, now=None):
        """Arm idle/waiting clocks from .tabs_last titles at startup, dated by file mtime.

        tabs.sh only prints a tab when its title changes, so after a Monitor restart a tab
        that was already sitting idle would otherwise never be reported.
        """
        now = time.time() if now is None else now
        wts = None
        if assign and os.path.exists(assign):
            wts = set()
            for ln in open(assign, encoding="utf-8"):
                parts = ln.split()
                if len(parts) >= 3 and parts[0] == "wf":
                    wts.add(config.assignment(parts[1])[0])
        for name in sorted(os.listdir(last_dir)):
            path = os.path.join(last_dir, name)
            if "." in name or not os.path.isfile(path) or (wts is not None and name not in wts):
                continue
            title = open(path, encoding="utf-8", errors="replace").read().strip()
            frag_p = path + ".stopfrag"
            frag = open(frag_p, encoding="utf-8").read().strip() if os.path.exists(frag_p) else ""
            since = os.path.getmtime(path)
            line = f"CHANGE {title} | seeded {frag}".rstrip()
            kind = KIND_RE.search(frag)
            kind = kind.group(1) if kind else "unknown"
            if already_reported(last_dir, name):
                continue
            if kind in WAKE_KINDS or NEEDS_RE.search(frag):
                self.idle[name] = [since - self.idle_secs, line + " (stopped before restart)", False]
            elif "✋" in title:
                self.idle[name] = [since, line, False]
            elif "🔐" in title or "❓" in title:
                self.waiting[name] = [since, line, False]

    def tick(self, now=None):
        """Return idle-timeout wake lines that came due."""
        now = time.time() if now is None else now
        out = []
        for wt, cur in self.idle.items():
            if not cur[2] and now - cur[0] >= self.idle_secs:
                cur[2] = True
                out.append(f"IDLE {int(now - cur[0])}s {cur[1]}")
        for wt, cur in self.waiting.items():
            if not cur[2] and now - cur[0] >= self.wait_secs:
                cur[2] = True
                out.append(f"WAITING {int(now - cur[0])}s {cur[1]}")
        return out


def main():
    if sys.argv[1:] in (["-h"], ["--help"]):
        print(__doc__)
        return
    state = sys.argv[1] if len(sys.argv) > 1 else str(config.load().state_dir)
    last = os.path.join(state, ".tabs_last")
    os.makedirs(last, exist_ok=True)
    log = open(os.path.join(last, "ticks.log"), "a", buffering=1, encoding="utf-8", newline="")
    f = Filter()
    f.seed_from(last, assign=os.path.join(state, "assign.txt"))

    def stamp():
        return time.strftime("%Y-%m-%dT%H:%M:%S")

    def out(lines):
        for ln in lines:
            sys.stdout.write(ln + "\n")
            sys.stdout.flush()
            log.write(f"{stamp()} WAKE {ln}\n")
            mark_reported(last, ln)

    # A reader thread instead of select() on stdin, which Windows only supports for sockets.
    lines = queue.Queue()

    def reader():
        for raw in iter(sys.stdin.buffer.readline, b""):
            lines.put(raw)
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    eof = False
    while not eof:
        try:
            raw = lines.get(timeout=5)
        except queue.Empty:
            raw = b""
        while raw is not None and raw:
            line = raw.rstrip(b"\n").rstrip(b"\r").decode("utf-8", "replace")
            log.write(f"{stamp()} {line}\n")
            out(f.feed(line))
            try:
                raw = lines.get_nowait()
            except queue.Empty:
                raw = b""
        if raw is None:
            eof = True
        out(f.tick())


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    main()
