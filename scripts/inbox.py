#!/usr/bin/env python3
"""Worker events and agent messages waiting for the coordinator.

  inbox.py [state-dir]              print unread events and mark them read
  inbox.py [state-dir] --peek       print them without marking them read
  inbox.py [state-dir] --status     print "up" or "down" for the watcher, its age in seconds and the unread count
  inbox.py [state-dir] --wait 540   first wait up to that many seconds for one (exit 2: none came)

watcher.py (worker events) and tell.py (messages from other agents) append to inbox.jsonl in the state
directory. inbox.read holds the last id read.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import time

from run_locked import try_lock

INBOX, CURSOR, HEALTH, LOCK = "inbox.jsonl", "inbox.read", ".watcher.json", ".inbox.lock"
STALE_SECS = 60


def write(path, text):
    """Replace a file in one step, so a reader never sees half of it."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    for attempt in range(20):  # Windows refuses while another process has the file open
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def events(state):
    path = Path(state) / INBOX
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
            if isinstance(row.get("id"), int):
                out.append(row)
        except (json.JSONDecodeError, AttributeError):
            continue
    return out


def cursor(state):
    try:
        return int((Path(state) / CURSOR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0


def unread(state):
    seen = cursor(state)
    return [e for e in events(state) if e["id"] > seen]


@contextmanager
def locked(state, seconds=10):
    """Only one program at a time changes the inbox: the watcher and any agent can add to it."""
    with open(Path(state) / LOCK, "a+b") as f:
        end = time.time() + seconds
        while not try_lock(f):
            if time.time() > end:
                raise OSError(f"{INBOX} stayed locked for {seconds} s")
            time.sleep(0.05)
        yield


def add(state, text, **extra):
    with locked(state):
        rows = events(state)
        row = {"id": max([cursor(state), *(e["id"] for e in rows)]) + 1,
               "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "text": text, **extra}
        with open(Path(state) / INBOX, "a", encoding="utf-8", newline="") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def trim(state, keep=500):
    """Drop old read events."""
    with locked(state):
        rows, seen = events(state), cursor(state)
        if len(rows) > 2 * keep:
            kept = [e for i, e in enumerate(rows) if e["id"] > seen or i >= len(rows) - keep]
            write(Path(state) / INBOX, "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in kept))


def ended(pid):
    """Whether that process is surely gone. Windows has no harmless way to ask, so there it is never sure."""
    if os.name == "nt" or not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def health(state):
    """The watcher's last report plus its age in seconds, or None if none runs here."""
    try:
        data = json.loads((Path(state) / HEALTH).read_text(encoding="utf-8"))
        if ended(data.get("pid")):
            return None
        return {**data, "age": max(0, time.time() - float(data["beat"]))}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def main(argv):
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return 0
    wait = None
    if "--wait" in argv:
        at = argv.index("--wait")
        try:
            wait = float(argv[at + 1])
        except (IndexError, ValueError):
            print("inbox.py: --wait needs a number of seconds", file=sys.stderr)
            return 1
        argv = argv[:at] + argv[at + 2:]
    where = [a for a in argv if not a.startswith("--")]
    if where:
        state = where[0]
    else:
        import config
        state = str(config.load().state_dir)
    if "--status" in argv:
        h = health(state)
        age = int(h["age"]) if h else 99999
        print("up" if age < STALE_SECS else "down", age, len(unread(state)))
        return 0
    end = time.time() + (wait or 0)
    rows = unread(state)
    while not rows and time.time() < end:
        time.sleep(2)
        rows = unread(state)
    for e in rows:
        print(f"{e['ts'][11:16]} {e['text']}")
    if rows and "--peek" not in argv:
        write(Path(state) / CURSOR, str(rows[-1]["id"]))
    if not rows:
        print("no new events")
    alive = health(state)
    if not alive or alive["age"] > STALE_SECS:
        print("WARNING: the watcher is not running. Run orch.sh panes in the coordinator's pane.")
    return 2 if wait is not None and not rows else 0


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    sys.exit(main(sys.argv[1:]))
