"""The watcher pane: when it may type, the inbox, reopening panes, and one run with a fake Rex."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import inbox  # noqa: E402
import portable  # noqa: E402
import watcher as W  # noqa: E402

BASH = portable.bash()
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


# ------------------------------------------------------------- with a fake Rex

FAKE_REX = r"""#!/bin/bash
echo "$*" >> "$FAKE_DIR/log"
case "$*" in
  *program_status*) echo '{"records":[{"state":"idle"}]}' ;;
  *" process"*) cat "$FAKE_DIR/process" ;;
  *" format "*) cat "$FAKE_DIR/screen" ;;
  whoami*) echo '{"session_id":"s","window_id":"w1"}' ;;
  "session inspect"*) cat "$FAKE_DIR/layout" ;;
  split*) echo '{"block_ids":["new"]}' ;;
esac
exit 0
"""


@pytest.fixture
def fake(tmp_path):
    bin_ = tmp_path / "bin"
    repo, state = tmp_path / "repo", tmp_path / "state"
    for d in (bin_, repo, state):
        d.mkdir()
    (bin_ / "rex").write_text(FAKE_REX, encoding="utf-8", newline="\n")
    (bin_ / "rex").chmod(0o755)
    adapter = repo / "adapter"
    adapter.write_text("#!/bin/bash\necho '{\"worktrees\":[{\"name\":\"repo\",\"state\":\"idle\"}]}'\n", encoding="utf-8", newline="\n")
    adapter.chmod(0o755)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    (state / "config.json").write_text(json.dumps({"repo": str(repo), "worker_session": "workers", "task_backend": [adapter.as_posix()]}), encoding="utf-8")
    (state / "assign.txt").write_text(f"wf {repo.as_posix()} 7 win pane demo\n", encoding="utf-8")
    (tmp_path / "process").write_text('{"foreground":{"argv0":"claude"}}', encoding="utf-8")
    (tmp_path / "screen").write_text(json.dumps({"content": EMPTY}), encoding="utf-8")
    layout(tmp_path)
    env = {k: v for k, v in os.environ.items() if k not in ("ORCH_CONFIG", "REX_SERVER")}
    env.update(PATH=f"{bin_}{os.pathsep}{env['PATH']}", FAKE_DIR=str(tmp_path), ORCH_REPO=str(repo), ORCH_STATE=str(state), REX_BLOCK="me")
    return tmp_path, repo, state, env


def layout(tmp_path, *panes):
    blocks = [{"block_id": "me", "label": "x"}, *({"block_id": b, "label": label} for b, label in panes)]
    other = [{"block_id": "theirs", "label": "Board"}]
    (tmp_path / "layout").write_text(json.dumps({"windows": [
        {"window_id": "w1", "layers": [{"blocks": blocks}]}, {"window_id": "w2", "layers": [{"blocks": other}]}]}), encoding="utf-8")


def panes(env):
    p = subprocess.run([BASH, str(SCRIPTS / "orch.sh"), "panes"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
    assert p.returncode == 0, p.stderr
    return p.stdout.split("\n")[:-1]


def log(tmp_path):
    return (tmp_path / "log").read_text(encoding="utf-8") if (tmp_path / "log").exists() else ""


def test_panes_opens_only_what_is_missing(fake):
    tmp, _, state, env = fake
    assert panes(env) == ["opened Board", "opened Watch"]
    assert (state / ".coordinator").read_text(encoding="utf-8").strip() == "me" and "theirs" not in log(tmp)
    (tmp / "log").unlink()
    (tmp / "process").write_text('{"foreground":{"argv0":"python3"}}', encoding="utf-8")
    layout(tmp, ("b1", "Board"), ("w1", "Watch"))
    inbox.write(state / inbox.HEALTH, json.dumps({"beat": time.time()}))
    assert panes(env) == [] and "split" not in log(tmp)
    assert not (state / ".panes.lock").exists()


def test_panes_revives_restored_shells(fake):
    tmp, _, _, env = fake
    (tmp / "process").write_text('{"foreground":{"argv0":"-fish"},"child":{"name":"fish"}}', encoding="utf-8")
    layout(tmp, ("b1", "Board"), ("w1", "Watch"))
    assert panes(env) == ["restarted Board", "restarted Watch"]
    assert "-b b1 env " in log(tmp) and "board.sh" in log(tmp) and "watcher.sh" in log(tmp) and "split" not in log(tmp)


def test_panes_uses_powershell_syntax_in_a_powershell_pane(fake):
    tmp, _, _, env = fake
    (tmp / "process").write_text('{"foreground":{"argv0":"C:\\\\ps\\\\pwsh.exe"},"child":{"name":"pwsh.exe"}}', encoding="utf-8")
    layout(tmp, ("b1", "Board"), ("w1", "Watch"))
    assert panes(env) == ["restarted Board", "restarted Watch"]
    assert "$env:ORCH_STATE='" in log(tmp) and "board.py'" in log(tmp) and "watcher.py'" in log(tmp)


def test_watcher_queues_a_stop_types_one_line_and_stops_its_poller(fake):
    tmp, repo, state, env = fake
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    plan = repo / "plans" / "7-Demo"
    plan.mkdir(parents=True)
    (plan / "STOP.json").write_text(json.dumps({
        "version": 1, "kind": "gate", "stage": "plan", "summary": "Approve the demo.", "options": [],
        "needs": "user", "evidence": [], "commit": head, "pr_url": None}), encoding="utf-8")
    (state / ".coordinator").write_text("me\n", encoding="utf-8")
    p = subprocess.Popen([sys.executable, str(SCRIPTS / "watcher.py"), str(state)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        end = time.time() + 60
        while time.time() < end and "send --submit" not in log(tmp):
            time.sleep(0.5)
        assert "send --submit -b me [watcher] 1 worker event waiting" in log(tmp)
        assert "Approve the demo." in inbox.unread(state)[0]["text"]
        again = subprocess.run([sys.executable, str(SCRIPTS / "watcher.py"), str(state)], env=env, capture_output=True, text=True, timeout=30)
        assert again.returncode == 1 and "already running" in again.stderr
    finally:
        p.terminate()
        p.wait(20)
    # A poller from an earlier watcher ends after its pass.
    old = subprocess.run([BASH, str(SCRIPTS / "tabs.sh"), "workers", (state / "assign.txt").as_posix()],
                         env={**env, "WATCHER_RUN": "old"}, capture_output=True, timeout=60)
    assert old.returncode == 0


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
