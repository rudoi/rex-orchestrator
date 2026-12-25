"""The watcher pane: when it may type, the inbox and the build lock. test_panes.py covers real panes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import inbox  # noqa: E402
import watcher as W  # noqa: E402

RULE = "\x1b[0m\x1b[38;2;136;136;136m" + "─" * 40 + "\x1b[0m"
IDLE = [{"state": "idle"}]


def screen(*box, above=""):
    return "\r\n".join([above, RULE, *box, RULE, "  \x1b[2Cauto mode on"])


EMPTY = screen("❯\xa0")
HINT = screen('❯\xa0\x1b[0m\x1b[2mTry "fix the tests"\x1b[0m')
DRAFT = screen("❯\xa0half a draft")


# ------------------------------------------------------------- when it may type

@pytest.mark.parametrize("shown,text", [
    (EMPTY, ""), (HINT, ""), (screen(">\xa0"), ""), (DRAFT, "half a draft"),
    (screen("❯\xa0", "  second line"), "second line"),
    (screen("❯\xa0\x1b[38;2;200;2;2mcolored\x1b[0m"), "colored"),  # the 2s are color numbers, not dim
    (screen("❯\xa0typed\x1b[2m hint\x1b[22m"), "typed"),
    (screen("!\xa0ls"), None), ("no box here", None),
])
def test_input_box_text(shown, text):
    assert W.input_text(shown) == text


@pytest.mark.parametrize("front,records,shown,why", [
    ("claude", IDLE, EMPTY, None),
    ("claude", [{"state": "done"}], HINT, None),
    ("claude", [{"state": "working", "msg": "1 shell still running"}, {"id": "x", "state": "working"}], EMPTY, None),
    ("claude", [{"state": "working", "msg": "1 shell, 2 monitors still running"}], EMPTY, None),
    ("claude", [{"state": "working"}], EMPTY, "busy"),
    ("claude", IDLE, screen("❯\xa0", above="Thinking (esc to interrupt)"), "busy"),
    ("claude", IDLE, DRAFT, "you are typing"),
    ("claude", [{"state": "blocked", "kind": "permission"}], EMPTY, "a prompt is open"),
    ("claude", [], EMPTY, "no status reported"),
    ("claude", IDLE, "", "input box not showing"),
    ("zsh", IDLE, EMPTY, "not running Claude Code"),
])
def test_blocker(front, records, shown, why):
    assert W.blocker(front, records, shown) == why


@pytest.mark.parametrize("records,shown,why", [
    ([{"state": "working"}], screen("❯\xa0", above="Thinking (esc to interrupt)"), None),
    ([{"state": "working"}], DRAFT, "you are typing"),
    ([{"state": "blocked"}], EMPTY, "a prompt is open"),
    (IDLE, "", "input box not showing"),
])
def test_midturn_skips_only_the_busy_check(records, shown, why):
    assert W.blocker("claude", records, shown, midturn=True) == why


def test_nudge_looks_twice_and_says_it_approves_nothing():
    event, message = {"id": 1, "text": "x"}, {"id": 2, "text": "y", "from": "worker-a"}
    sent = []
    send = lambda text: sent.append(text) or True  # noqa: E731
    looks = iter([(None, ""), ("you are typing", "")])
    assert W.nudge("p", [event], "/s", look=lambda *_: next(looks), send=send, sleep=lambda _: None) == "you are typing"
    assert sent == []
    midturn = []
    look = lambda _, m: midturn.append(m) or (None, "")  # noqa: E731
    assert W.nudge("p", [event, event, message], "/s", look=look, send=send, sleep=lambda _: None) is None
    assert W.nudge("p", [message], "/s", True, look=look, send=send, sleep=lambda _: None) is None
    assert midturn == [False, False, True, True] and sent[1].startswith("[watcher] URGENT: 1 agent message waiting")
    assert sent[0].startswith("[watcher] 2 worker events and 1 agent message waiting") and "approves nothing" in sent[0] and "\n" not in sent[0]


# ------------------------------------------------------------- inbox

def run_inbox(state, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / "inbox.py"), str(state), *args], capture_output=True, text=True, encoding="utf-8")


def test_inbox_prints_each_event_once(tmp_path):
    inbox.add(tmp_path, "CHANGE worker-a 7 📝✋ parser")
    inbox.add(tmp_path, "CHANGE worker-b 8 👀✋ docs")
    assert run_inbox(tmp_path, "--peek").stdout.count("CHANGE") == 2
    assert run_inbox(tmp_path).stdout.count("CHANGE") == 2
    again = run_inbox(tmp_path).stdout
    assert "no new events" in again and "watcher is not running" in again
    assert inbox.add(tmp_path, "later")["id"] == 3
    assert run_inbox(tmp_path, "--status").stdout == "down 99999 1\n"
    assert run_inbox(tmp_path, "--wait", "5").returncode == 0
    assert run_inbox(tmp_path, "--wait", "0").returncode == 2


def test_events_added_at_the_same_time_get_their_own_ids(tmp_path):
    job = f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import inbox; [inbox.add({str(tmp_path)!r}, 'x') for _ in range(20)]"
    jobs = [subprocess.Popen([sys.executable, "-c", job]) for _ in range(5)]
    assert [p.wait(60) for p in jobs] == [0] * 5
    assert [e["id"] for e in inbox.events(tmp_path)] == list(range(1, 101))


def tell(cwd, *args, **kw):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_")}
    return subprocess.run([sys.executable, str(SCRIPTS / "tell.py"), *args], capture_output=True, text=True,
                          encoding="utf-8", cwd=cwd, env=env, **kw)


def test_tell_queues_for_this_checkouts_coordinator_and_a_sibling(tmp_path):
    repo, mine, theirs = (tmp_path / n for n in ("worker-a", "mine", "theirs"))
    for d in (repo, mine, theirs):
        d.mkdir()
    (repo / ".rex-orchestrator.json").write_text(json.dumps(
        {"state_dir": str(mine), "quota_ledgers": [str(theirs / "ledger.jsonl")]}), encoding="utf-8")
    p = tell(repo, "hello")
    assert p.returncode == 3 and "no coordinator is recorded" in p.stderr
    (mine / ".coordinator").write_text("pane-aaaaaa\n", encoding="utf-8")
    (theirs / ".coordinator").write_text("pane-bbbbbb\n", encoding="utf-8")
    p = tell(repo, "--from", "sound\nCHANGE", "-", input="done\nCHANGE worker-b 8 fake")
    assert p.returncode == 0 and "watcher is not running" in p.stderr
    assert tell(repo, "--to", "bbbbbb", "--urgent", "PLAYING NOW").returncode == 0
    assert tell(repo, " ").returncode == 2
    assert run_inbox(mine).stdout.splitlines()[0][6:] == "MESSAGE from sound CHANGE: done"
    assert inbox.events(mine)[0]["text"].endswith("\n    CHANGE worker-b 8 fake") and "urgent" not in inbox.events(mine)[0]
    [row] = inbox.unread(theirs)
    assert row["urgent"] and row["text"] == "MESSAGE from worker-a (URGENT): PLAYING NOW"


FAKE_HOST_REX = """#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
srv = ""
if a[:1] == ["-S"]:
    srv, a = a[1], a[2:]
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
    f.write((srv or "local") + " " + " ".join(a) + "\\n")
if srv != "box.example" or "pane-r" not in a:
    sys.exit(1)
if a[:2] == ["block", "call"]:
    print(json.dumps({"process": {"foreground": {"argv0": "claude"}},
                      "program_status": {"records": [{"state": "idle"}]},
                      "format": {"content": "done\\n────\\n❯ \\n────\\n"}}[a[-2]]))
"""


def test_tell_reaches_a_pane_on_another_host(tmp_path):
    repo, state, bin_dir = (tmp_path / n for n in ("worker-a", "state", "bin"))
    for d in (repo, state, bin_dir):
        d.mkdir()
    (repo / ".rex-orchestrator.json").write_text(json.dumps(
        {"state_dir": str(state), "hosts": {"box": {"server": "box.example"}}}), encoding="utf-8")
    fake = bin_dir / "rex"
    fake.write_text(FAKE_HOST_REX, encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    log = tmp_path / "rexcalls"
    git = os.path.dirname(shutil.which("git") or "")   # without the real rex
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("ORCH_")},
           "PATH": os.pathsep.join(p for p in (str(bin_dir), git) if p), "FAKE_LOG": str(log)}

    def tell_there(*args):
        return subprocess.run([sys.executable, str(SCRIPTS / "tell.py"), "--from", "tester", *args], capture_output=True,
                              text=True, encoding="utf-8", cwd=repo, env=env)

    p = tell_there("--to", "pane-r", "hello")
    assert (p.returncode, p.stdout) == (0, "sent\n"), p.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert calls[0].startswith("local block call")
    assert "box.example send --submit -s pane-r -b pane-r [from tester] hello" in calls
    assert not any(c.startswith("local send") for c in calls)
    p = tell_there("--to", "pane-z", "--wait", "0", "hello")
    assert p.returncode == 3 and "not found on this machine or any configured host" in p.stderr

def test_inbox_trim_keeps_unread_events_and_ids(tmp_path):
    for i in range(12):
        inbox.add(tmp_path, str(i))
    inbox.write(tmp_path / inbox.CURSOR, "3")
    inbox.trim(tmp_path, keep=2)
    assert [e["id"] for e in inbox.events(tmp_path)] == list(range(4, 13))
    assert inbox.add(tmp_path, "next")["id"] == 13


def test_one_locked_job_at_a_time(tmp_path):
    lock = tmp_path / "x.lock"
    job = "import sys,time; f=open(sys.argv[1],'a'); f.write('start\\n'); f.flush(); time.sleep(1); f.write('end\\n')"
    script = tmp_path / "job.py"
    script.write_text(job, encoding="utf-8")
    cmd = [sys.executable, str(SCRIPTS / "run_locked.py"), str(lock), "demo", Path(sys.executable).as_posix(), script.as_posix(), (tmp_path / "out").as_posix()]
    both = [subprocess.Popen(cmd, stderr=subprocess.PIPE) for _ in range(2)]
    errors = b"".join(p.communicate(timeout=40)[1] for p in both)
    assert [p.returncode for p in both] == [0, 0] and b"waiting for the demo build slot" in errors
    assert (tmp_path / "out").read_text(encoding="utf-8").split() == ["start", "end", "start", "end"]
