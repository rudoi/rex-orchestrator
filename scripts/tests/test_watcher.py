"""The watcher pane: when it may type, the inbox and the build lock. test_panes.py covers real panes."""
from pathlib import Path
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
    ("zsh", IDLE, EMPTY, "coordinator is not running Claude Code"),
])
def test_blocker(front, records, shown, why):
    assert W.blocker(front, records, shown) == why


def test_nudge_looks_twice_and_says_it_approves_nothing():
    sent = []
    send = lambda text: sent.append(text) or True  # noqa: E731
    looks = iter([(None, ""), ("you are typing", "")])
    assert W.nudge("p", 1, "/s", look=lambda _: next(looks), send=send, sleep=lambda _: None) == "you are typing"
    assert sent == []
    assert W.nudge("p", 2, "/s", look=lambda _: (None, ""), send=send, sleep=lambda _: None) is None
    assert sent[0].startswith("[watcher] 2 worker events") and "approves nothing" in sent[0] and "\n" not in sent[0]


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
