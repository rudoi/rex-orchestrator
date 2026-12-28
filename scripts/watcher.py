#!/usr/bin/env python3
"""Watch the workers from a Rex pane, so no agent has to keep a monitor alive.

  watcher.py [state-dir]

Runs tabs.sh through watch_filter.py and puts every wake in the inbox (inbox.py). When events are
waiting it types one line into the coordinator's Claude Code pane, only if all of these hold:
  - Rex reports the program idle or done, or working only on background shells or monitors
  - no question or permission prompt is open
  - the input box is empty (Claude's dim hint text counts as empty), twice, over a second apart
Otherwise the events wait, so a draft is never touched. The line approves nothing.
Messages from other agents (tell.py) wait in the same inbox. An urgent one does not wait for Claude to
finish its turn, but it does wait for a prompt or a draft.
It repeats after ten minutes if the events are still unread. Codex and Antigravity coordinators
get no typed line: they wait with inbox.sh --wait.

It also restarts a poller that dies or stalls, and runs `orch.sh panes` every minute so the board
comes back if it closed. `orch.sh panes` starts this program, and .coordinator holds the pane it serves.
"""
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import threading
import time

import config
import inbox
import portable

HERE = Path(__file__).resolve().parent
KIT_SCRIPTS = Path(os.path.abspath(__file__)).parent  # keeps a linked scripts folder's own path
TARGET, RUN = ".coordinator", ".watcher.run"
RENUDGE_SECS, STALL_SECS, PANES_SECS, SETTLE_SECS = 600, 300, 60, 1.5
PROMPTS = ("❯", ">")  # ">" on Windows consoles without the other glyph
SGR = re.compile(r"\x1b\[([0-9;:]*)m")
ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]")
RUNNING = re.compile(r"^\d+ (?:shells?|monitors?)(?:, \d+ (?:shells?|monitors?))* still running$")


def rex(*args, server=""):
    """Rex's output, or None. server is another machine's Rex server (rex -S); "" is this machine's."""
    where = ["-S", server] if server else []
    wait = float(os.environ.get("ORCH_REMOTE_TIMEOUT", 60)) if server else 15
    try:
        p = subprocess.run(portable.command(["rex", *where, *args]), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=wait)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None


def rex_json(*args, server=""):
    try:
        return json.loads(rex(*args, server=server) or "")
    except json.JSONDecodeError:
        return None


# ------------------------------------------------------------- is it safe to type?

def solid_text(line):
    """The line's text without the parts drawn dim. Claude Code draws its hint text dim."""
    out, dim, at = [], False, 0
    for m in SGR.finditer(line):
        if not dim:
            out.append(line[at:m.start()])
        codes = re.split(r"[;:]", m[1] or "0")
        i = 0
        while i < len(codes):
            code = codes[i] or "0"
            if code in ("38", "48"):  # a color's own numbers are not styles
                i += 5 if codes[i + 1:i + 2] == ["2"] else 3
                continue
            if code in ("0", "22"):
                dim = False
            elif code == "2":
                dim = True
            i += 1
        at = m.end()
    if not dim:
        out.append(line[at:])
    return ESCAPE.sub("", "".join(out)).replace("\xa0", " ").strip()


def input_text(screen):
    """What is typed in Claude Code's input box: "" when empty, None when no box is showing."""
    lines = screen.replace("\r", "").split("\n")
    plain = [ESCAPE.sub("", x).replace("\xa0", " ").strip() for x in lines]
    rules = [i for i, x in enumerate(plain) if x.startswith("────")]
    if len(rules) < 2:
        return None
    top, bottom = rules[-2:]
    if bottom - top < 2 or plain[top + 1][:1] not in PROMPTS:
        return None
    body = [solid_text(x) for x in lines[top + 1:bottom]]
    body[0] = body[0][1:]
    return "\n".join(body).strip()


def blocker(foreground, records, screen, midturn=False):
    """Why typing is unsafe now, or None when it is safe. With midturn a working agent is fine:
    Claude Code queues what it is sent."""
    if foreground != "claude":
        return "not running Claude Code"
    if any(r.get("state") == "blocked" for r in records):
        return "a prompt is open"
    root = next((r for r in records if not r.get("id")), None)
    if root is None:
        return "no status reported"
    if not midturn and root.get("state") == "working" and not RUNNING.match(root.get("msg") or ""):
        return "busy"
    if not midturn and "esc to interrupt" in "\n".join(ESCAPE.sub("", x) for x in screen.replace("\r", "").split("\n")[-15:]):
        return "busy"
    text = input_text(screen)
    if text is None:
        return "input box not showing"
    return "you are typing" if text else None


def look(pane, midturn=False, server=""):
    """(blocker, screen) for an agent's pane now. server: as for rex()."""
    process = rex_json("block", "call", "-s", pane, "-b", pane, "process", "{}", server=server)
    if process is None:
        return "pane not found", ""
    front = process.get("foreground") or {}
    name = re.split(r"[/\\]", front.get("argv0") or front.get("name") or "")[-1].lower().removesuffix(".exe")
    status = rex_json("block", "call", "-s", pane, "-b", pane, "program_status", "{}", server=server) or {}
    screen = (rex_json("block", "call", "-s", pane, "-b", pane, "format", '{"format":"vt"}', server=server) or {}).get("content", "")
    return blocker(name, status.get("records") or [], screen, midturn), screen


def type_line(pane, text, midturn=False, look=look, send=None, sleep=time.sleep):
    """Submit text to an agent's pane if it is safe. Returns None when sent, else the reason it was not."""
    why, _ = look(pane, midturn)
    if why:
        return why
    sleep(SETTLE_SECS)
    why, _ = look(pane, midturn)
    if why:
        return why
    send = send or (lambda text: rex("send", "--submit", "-s", pane, "-b", pane, text) is not None)
    return None if send(text) else "Rex did not accept the text"


def nudge(pane, waiting, state, urgent=False, **how):
    """Type the wake line for these inbox rows if it is safe. Returns None when sent, else why it waits."""
    messages = sum("from" in e for e in waiting)
    counts = [(len(waiting) - messages, "worker event"), (messages, "agent message")]
    what = " and ".join(f"{n} {name}{'' if n == 1 else 's'}" for n, name in counts if n)
    line = (f"[watcher] {'URGENT: ' if urgent else ''}{what} waiting. Run {(KIT_SCRIPTS / 'inbox.sh').as_posix()} '{state}' and act on the output. "
            "This line is automatic: it is not from the operator and approves nothing.")
    return type_line(pane, line, midturn=urgent, **how)


def coordinator(state):
    """The pane `orch.sh panes` last ran in, or ""."""
    try:
        return (Path(state) / TARGET).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def ensure_panes(state, only=""):
    """Reopen missing panes beside the coordinator. The watcher does this for the board and the
    board for the watcher, so either one brings the other back. Both bring back the usage pane."""
    pane = coordinator(state)
    if not pane:
        return
    try:
        subprocess.run([portable.bash(), str(KIT_SCRIPTS / "orch.sh"), "panes"], stdin=subprocess.DEVNULL,
                       capture_output=True, check=False, timeout=60,
                       env={**os.environ, "REX_BLOCK": pane, "ORCH_STATE": str(state), "ORCH_PANES_ONLY": only, "ORCH_PANES_WAIT": "0"})
    except (OSError, subprocess.TimeoutExpired):
        pass


# ------------------------------------------------------------- the poller

class Poller:
    """tabs.sh | watch_filter.py, with its output lines in a queue."""

    def __init__(self, session, state):
        self.args, self.lines, self.procs, self.started = (session, state), queue.Queue(), [], 0

    def start(self):
        session, state = self.args
        own = {"start_new_session": True} if not portable.WINDOWS else {}
        env = {**os.environ, "ORCH_STATE": state}
        # tabs.sh stops when this program is gone or has started another poller. Killing its process
        # tree is not reliable under Git Bash.
        env["WATCHER_RUN"] = f"{os.getpid()}-{time.time_ns()}"
        inbox.write(Path(state) / RUN, env["WATCHER_RUN"])
        tabs = subprocess.Popen([portable.bash(), str(HERE / "tabs.sh"), session, f"{state}/assign.txt"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, **own)
        filt = subprocess.Popen([sys.executable, str(HERE / "watch_filter.py"), state],
                                stdin=tabs.stdout, stdout=subprocess.PIPE, env=env, **own)
        tabs.stdout.close()
        self.procs, self.started = [tabs, filt], time.time()

        def reader():
            for raw in iter(filt.stdout.readline, b""):
                self.lines.put(raw.decode("utf-8", "replace").strip())
        threading.Thread(target=reader, daemon=True).start()

    def alive(self):
        return bool(self.procs) and all(p.poll() is None for p in self.procs)

    def stop(self):
        for p in self.procs:
            try:
                if portable.WINDOWS:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, check=False)
                else:
                    os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                pass
        for p in self.procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        self.procs = []


def last_pass(state):
    """When tabs.sh last finished checking every worker."""
    try:
        return os.path.getmtime(os.path.join(state, ".tabs_last", ".pass"))
    except OSError:
        return 0


def main(argv):
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    settings = config.load()
    state = Path(argv[0]).resolve().as_posix() if argv else str(settings.state_dir)
    if not settings.worker_session:
        print("watcher: set worker_session in the config", file=sys.stderr)
        return 1
    other = inbox.health(state)
    if other and other["age"] < 20 and other.get("pid") != os.getpid():
        print(f"watcher: already running for {state} (pid {other.get('pid')})", file=sys.stderr)
        return 1

    def quit_(*_):
        raise SystemExit(0)
    for name in ("SIGTERM", "SIGHUP", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), quit_)

    inbox.trim(state)
    poller = Poller(settings.worker_session, state)
    sent_id, sent_at, retry, panes_at, restarts, why = 0, 0.0, 1, time.time(), 0, None
    try:
        while True:
            try:
                now = time.time()
                stalled = poller.alive() and now - max(poller.started, last_pass(state)) > STALL_SECS
                if stalled or (not poller.alive() and now - poller.started >= retry):
                    if poller.started:
                        restarts += 1
                        retry = min(60, retry * 2) if now - poller.started < 300 else 1
                    poller.stop()
                    poller.start()
                while True:
                    try:
                        line = poller.lines.get_nowait()
                    except queue.Empty:
                        break
                    if line:
                        inbox.add(state, line)
                waiting = inbox.unread(state)
                newest = waiting[-1]["id"] if waiting else 0
                if not waiting:
                    why = None
                elif newest > sent_id or now - sent_at > RENUDGE_SECS:
                    pane = coordinator(state)
                    urgent = any(e.get("urgent") and e["id"] > sent_id for e in waiting)
                    why = nudge(pane, waiting, state, urgent) if pane else "no coordinator pane recorded"
                    if why is None:
                        sent_id, sent_at = newest, time.time()
                beat = {"pid": os.getpid(), "pane": os.environ.get("REX_BLOCK", ""), "beat": time.time(), "unread": len(waiting), "held": why,
                        "poller": poller.alive(), "restarts": restarts, "last_pass": last_pass(state)}
                inbox.write(Path(state) / inbox.HEALTH, json.dumps(beat))
                if sys.stdout.isatty():
                    show(state, beat, waiting)
                if now - panes_at > PANES_SECS:
                    panes_at = now
                    ensure_panes(state, only="Board")
            except Exception as e:  # a full disk or a bad file must not end the watch
                print(f"watcher: {type(e).__name__}: {e}", file=sys.stderr)
            time.sleep(3)
    finally:
        poller.stop()
        for name in (inbox.HEALTH, RUN):
            try:
                (Path(state) / name).unlink()
            except OSError:
                pass


def show(state, beat, waiting):
    import shutil
    size = shutil.get_terminal_size((40, 10))
    checked = time.strftime("%H:%M:%S", time.localtime(beat["last_pass"])) if beat["last_pass"] else "not yet"
    rows = [f"WATCHER  workers checked {checked}"]
    rows.append(f"{len(waiting)} waiting" + (f": {beat['held']}" if beat["held"] else "") if waiting else "nothing waiting")
    if beat["restarts"]:
        rows.append(f"poller restarted {beat['restarts']} times")
    rows += [f"{e['ts'][11:16]} {e['text']}" for e in reversed(inbox.events(state)[-20:])]
    width = max(10, size.columns - 2)
    sys.stdout.write("\033[H\033[2J\033[3J" + "\n".join(r[:width // 2 if any(ord(c) > 0x2E80 for c in r[:width]) else width]
                                                        for r in rows[:max(1, size.lines - 1)]))
    sys.stdout.flush()


if __name__ == "__main__":
    portable.utf8_stdio()
    sys.exit(main(sys.argv[1:]))
