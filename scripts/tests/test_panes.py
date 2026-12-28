"""Pane handling on the running Rex server. Each test opens its own temporary session, uses only that
session's IDs, and closes it. A small program stands in for the agents, so no model runs."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import board  # noqa: E402
import inbox  # noqa: E402
import portable  # noqa: E402
import watch_filter  # noqa: E402

BASH = portable.bash()


def rex(*args, check=True):
    p = subprocess.run(["rex", *args], capture_output=True, text=True, encoding="utf-8", timeout=20,
                       env={k: v for k, v in os.environ.items() if k not in ("REX_BLOCK", "REX_SESSION")})
    assert not check or p.returncode == 0, p.stderr
    return p.stdout


pytestmark = pytest.mark.skipif(
    os.name == "nt" or not shutil.which("rex") or subprocess.run(["rex", "--autostart=false", "whoami"], capture_output=True).returncode != 0,
    reason="needs a running Rex server on macOS or Linux")


class Env:
    def __init__(self, tmp):
        self.tmp, self.repo, self.state = tmp, tmp / "repo", tmp / "state"
        bin_ = tmp / "bin"
        for d in (self.repo, self.state, bin_):
            d.mkdir()
        for name, prompt in (("claude", "❯"), ("codex", "›")):
            (bin_ / name).write_text(f'#!/bin/bash\nexec -a {name} "{sys.executable}" "{SCRIPTS}/tests/stand_in_agent.py" "{prompt}"\n', encoding="utf-8")
            (bin_ / name).chmod(0o755)
        adapter = self.repo / "adapter"
        adapter.write_text("#!/bin/bash\n[ \"$1\" != list ] || { echo '[]'; exit; }\necho '{\"worktrees\":[{\"name\":\"repo\",\"state\":\"idle\"}]}'\n", encoding="utf-8")
        adapter.chmod(0o755)
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        self.session, self.adapter, self.bin = None, adapter, bin_

    def open(self):
        tmp, bin_ = self.tmp, self.bin
        self.session = json.loads(rex("new", f"orch-test-{uuid.uuid4().hex[:8]}", "-c", str(self.repo), "--shell", "none", "--json",
                                      "--env", f"SENT={tmp / 'sent'}", "--", "bash", "--norc", "--noprofile"))["session_id"]
        first = self.windows()[0]
        self.pane = first["layers"][0]["blocks"][0]["block_id"]
        # Rex puts its own folders first in a pane's PATH, so set it from inside. Never start a real agent here.
        rex("send", "--submit", "-b", self.pane, f"export PATH='{bin_}':\"$PATH\"; hash -r; command -v claude codex")
        assert self.until(lambda: "/bin/codex" in self.screen().replace("\n", "") and str(bin_) in self.screen().replace("\n", "")), self.screen()
        (self.state / "config.json").write_text(json.dumps({
            "repo": str(self.repo), "worker_session": self.session, "task_backend": [str(self.adapter)]}), encoding="utf-8")
        (self.state / "assign.txt").write_text("", encoding="utf-8")
        # Fresh readings, so that the usage pane does not ask the real providers.
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.quota = {"ev": "quota", "ts": now, **{k: v for p in ("claude", "codex", "agy") for k, v in ((p, 7), (f"{p}_read", now))}}
        (self.state / "ledger.jsonl").write_text(json.dumps(self.quota) + "\n", encoding="utf-8")
        self.env = {**{k: v for k, v in os.environ.items() if k != "ORCH_CONFIG"},
                    "ORCH_REPO": str(self.repo), "ORCH_STATE": str(self.state), "REX_BLOCK": self.pane}

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def windows(self):
        return json.loads(rex("session", "inspect", self.session, "--json"))["windows"]

    def panes(self, label, window=0):
        return [b["block_id"] for layer in self.windows()[window]["layers"] for b in layer["blocks"] if b["label"] == label]

    def rects(self):
        """Label to [x, y, width, height] in percent, for the first window."""
        layer = self.windows()[0]["layers"][0]
        labels, found = {b["block_id"]: b["label"] for b in layer["blocks"]}, {}

        def walk(node):
            if "block_id" in node:
                found[labels[node["block_id"]]] = [round(n * 100) for n in node["rect"]]
            for side in ("before", "after"):
                if side in node.get("split", {}):
                    walk(node["split"][side])
        walk(layer["layout"])
        return found

    def orch(self, *args):
        p = subprocess.run([BASH, str(SCRIPTS / "orch.sh"), *args], capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=60)
        assert p.returncode == 0, p.stderr
        return p.stdout.splitlines()

    def type(self, text):
        rex("send", "-b", self.pane, text)

    def screen(self, pane=None):
        return rex("capture", "-b", pane or self.pane, "--trim")

    def until(self, check, seconds=30):
        end = time.time() + seconds
        while time.time() < end:
            if check():
                return True
            time.sleep(0.5)
        return False


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    try:
        e.open()
        yield e
    finally:
        if e.session:
            rex("kill", e.session, check=False)


def test_panes_open_once_and_the_board_is_replaced_only_in_its_window(env):
    assert env.orch("panes") == ["opened Board", "opened Watch", "opened Usage"]
    assert env.until(lambda: inbox.health(env.state)), env.screen(env.panes("Watch")[0])
    assert env.until(lambda: re.search(r"claude +7%", env.screen(env.panes("Usage")[0]))), env.screen(env.panes("Usage")[0])
    assert env.orch("panes") == []
    other = json.loads(rex("window", "new", "other", "-s", env.session, "--json"))["block_ids"][0]
    rex("split", "-s", env.session, "-b", other, "--label", "Board", "--focus=false", "--shell", "none", "--", "sleep", "60")
    before, theirs = env.panes("Board"), env.panes("Board", 1)
    env.orch("board")
    assert len(env.panes("Board")) == len(env.panes("Usage")) == 1 and env.panes("Board") != before
    assert env.panes("Board", 1) == theirs and len(theirs) == 1


def test_side_panes_keep_their_places_in_one_column(env):
    env.orch("panes")
    assert env.until(lambda: inbox.health(env.state))
    places = lambda: {k: v for k, v in env.rects().items() if k in ("Board", "Usage", "Watch")}  # noqa: E731
    opened = places()
    assert opened == {"Board": [75, 0, 25, 62], "Usage": [75, 62, 25, 13], "Watch": [75, 75, 25, 25]}
    env.orch("board")
    assert places() == opened
    for label in ("Board", "Usage", "Watch"):
        rex("block", "close", env.panes(label)[0])
        if label == "Watch":
            assert env.until(lambda: not inbox.health(env.state))
        said = env.orch("panes")
        assert f"opened {label}" in said and "opened Usage" in said and len(said) == (1 if label == "Usage" else 2), said
        assert places() == opened, label


def test_a_board_restored_as_a_shell_gets_its_command_back(env):
    rex("split", "-s", env.session, "-b", env.pane, "--label", "Board", "--focus=false", "--shell", "none", "--", "zsh", "-f")
    board = env.panes("Board")[0]
    assert env.orch("panes") == ["restarted Board", "opened Watch", "opened Usage"]
    assert env.until(lambda: "NEEDS YOU" in env.screen(board)), env.screen(board)
    assert env.panes("Board") == [board]


def test_a_stop_waits_for_the_draft_then_wakes_the_coordinator_once(env):
    rex("send", "--submit", "-b", env.pane, "claude")
    assert env.until(lambda: "Try something" in env.screen())
    env.type("half a dra")
    worker = json.loads(rex("window", "new", "w", "-s", env.session, "--json"))
    window = env.windows()[1]["window_id"]
    plan = env.repo / "plans" / "7-Demo"
    plan.mkdir(parents=True)
    (plan / "STOP.json").write_text(json.dumps({
        "version": 1, "kind": "gate", "stage": "plan", "summary": "Approve the demo.", "options": [], "needs": "user",
        "evidence": [], "commit": env.git("rev-parse", "HEAD"), "pr_url": None}), encoding="utf-8")
    (env.state / "assign.txt").write_text(f"wf {env.repo} 7 {window} {worker['block_ids'][0]} demo\n", encoding="utf-8")
    env.orch("panes")
    assert env.until(lambda: (inbox.health(env.state) or {}).get("held") == "you are typing"), inbox.health(env.state)
    sent = env.tmp / "sent"
    assert "half a dra" in env.screen() and not sent.exists()
    env.type("\x15")
    assert env.until(sent.exists)
    time.sleep(6)
    lines = sent.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and lines[0].startswith("[watcher] 1 worker event waiting")
    assert "Approve the demo." in inbox.unread(env.state)[0]["text"]


def test_messages_wait_for_the_draft(env):
    def tell(*args):
        return subprocess.run([BASH, str(SCRIPTS / "tell.sh"), "--from", "worker-a", *args], capture_output=True, text=True,
                              encoding="utf-8", env=env.env, cwd=env.repo, timeout=60)
    sent = env.tmp / "sent"
    assert "not running Claude Code" in tell("--to", env.pane, "hello").stderr
    rex("send", "--submit", "-b", env.pane, "claude")
    assert env.until(lambda: "Try something" in env.screen())
    env.type("half a dra")
    # No coordinator is recorded yet, so this is a plain agent pane.
    p = tell("--to", env.pane, "--wait", "3", "hello")
    assert p.returncode == 3 and "you are typing" in p.stderr
    env.orch("panes")
    assert env.until(lambda: inbox.health(env.state))
    p = tell("--to", env.pane, "--urgent", "stop the build")
    assert p.returncode == 0, p.stderr
    assert env.until(lambda: (inbox.health(env.state) or {}).get("held") == "you are typing"), inbox.health(env.state)
    assert "half a dra" in env.screen() and not sent.exists()
    env.type("\x15")
    assert env.until(sent.exists)
    assert sent.read_text(encoding="utf-8").startswith("[watcher] URGENT: 1 agent message waiting")
    (env.state / ".coordinator").unlink()
    assert tell("--to", env.pane, "hello").stdout == "sent\n"
    assert env.until(lambda: "[from worker-a] hello" in sent.read_text(encoding="utf-8"))


def test_survey_skips_a_deleted_worktree(env):
    env.git("worktree", "add", "-q", str(env.tmp / "a-gone"))
    env.git("worktree", "add", "-q", str(env.tmp / "b-kept"))
    shutil.rmtree(env.tmp / "a-gone")
    p = subprocess.run([BASH, str(SCRIPTS / "survey.sh"), env.session, str(env.repo)], capture_output=True, text=True,
                       encoding="utf-8", env=env.env, timeout=60)
    assert p.returncode == 0, p.stderr
    assert [json.loads(line)["name"] for line in p.stdout.splitlines()] == ["repo", "b-kept"]
    assert "a-gone: folder not found" in p.stderr


@pytest.mark.parametrize("first,code", [("", 0), ("Hooks need review\r\n› 1. Trust all", 5), ("Do you trust this folder?\r\n› Yes", 5)])
def test_launch_starts_the_provider_and_leaves_trust_prompts(env, first, code):
    (env.tmp / "first").write_text(first, encoding="utf-8")
    rex("send", "--submit", "-b", env.pane, f'export FIRST_SCREEN="$(cat {env.tmp}/first)"')
    p = subprocess.run([BASH, str(SCRIPTS / "launch.sh"), env.session, env.pane, "codex", "m", "high", "--worktree", str(env.repo)],
                       capture_output=True, text=True, encoding="utf-8", env=env.env, timeout=60)
    assert p.returncode == code, p.stderr + env.screen()
    assert not (env.tmp / "sent").exists()


def test_side_tabs_show_their_own_stage_and_state(env):
    """Two tabs in one worktree: the backend knows one state for both, so each is read from its pane."""
    def tab(label, screen=None):
        w = json.loads(rex("window", "new", label, "-s", env.session, "-c", str(env.repo), "--shell", "none", "--json",
                           "--env", f"SENT={env.tmp / 'sent'}", "--env", f"FIRST_SCREEN={screen or ''}", "--", str(env.bin / "claude"), ))
        assert env.until(lambda: env.screen(w["block_ids"][0]).strip())
        return w["window_id"], w["block_ids"][0]

    def poll():
        p = subprocess.run([BASH, str(SCRIPTS / "tabs.sh"), env.session, str(env.state / "assign.txt")], capture_output=True, text=True,
                           encoding="utf-8", env={**env.env, "TABS_ONCE": "1"}, timeout=60)
        assert p.returncode == 0, p.stderr
        return p.stdout.splitlines()

    branch = env.git("branch", "--show-current")
    for folder, number, stage in (("7-Main", 7, "testing"), ("8-Side", 8, "staging")):
        (env.repo / "plans" / folder).mkdir(parents=True)
        (env.repo / "plans" / folder / "WORKFLOW_STATE.json").write_text(
            json.dumps({"work_number": number, "stage": stage, "branch": branch}), encoding="utf-8")
    working = "✽ Working (3s)\r\n❯ \r\n  esc to interrupt"
    own, side, new = tab("own", working), tab("side"), tab("new", working)
    chat, loose = tab("talk 💬", working), tab("loose", working)
    (env.state / "assign.txt").write_text(
        f"wf {env.repo} 7 {own[0]} {own[1]} main work\nwf sound={env.repo} 8 {side[0]} {side[1]} side work\n"
        f"wf music={env.repo} 9 {new[0]} {new[1]} new work\n", encoding="utf-8")
    lines = poll()
    assert [l.split(" | ")[0] for l in lines] == [
        "CHANGE repo 7 🧪 main work", "CHANGE sound 8 📦✋ side work", "CHANGE music 9 ❔ new work"], lines
    assert {"repo 7 🧪 main work", "sound 8 📦✋ side work"} <= {w["label"] for w in env.windows()}
    assert [(a["wt"], a["id"], a["stage"]) for a in board.assignments(str(env.state))] == [
        ("repo", "7", "testing"), ("sound", "8", "staging"), ("music", "9", "none")]

    marks = list((env.state / ".tabs_last").glob("*.unassigned"))
    assert [m.stem for m in marks] == [loose[1].replace(":", "_")]
    old = time.time() - 360
    os.utime(marks[0], (old, old))
    lines = poll()
    assert len(lines) == 1 and lines[0].startswith('ERROR tab "loose"'), lines
    assert poll() == []
    rex("window", "close", loose[0])
    poll()
    assert not marks[0].exists()


def test_finished_tasks_free_their_tabs(env):
    """The poller reminds of a finished task once, and a tab whose line went away gets its idle title."""
    def tab(label, screen="❯ "):
        w = json.loads(rex("window", "new", label, "-s", env.session, "-c", str(env.repo), "--shell", "none", "--json",
                           "--env", f"SENT={env.tmp / 'sent'}", "--env", f"FIRST_SCREEN={screen}", "--", str(env.bin / "claude")))
        assert env.until(lambda: env.screen(w["block_ids"][0]).strip())
        return w["window_id"], w["block_ids"][0]

    def call(script, *args, code=0, **more):
        p = subprocess.run([BASH, str(SCRIPTS / script), *args], capture_output=True, text=True, encoding="utf-8",
                           env={**env.env, **more}, timeout=60)
        assert p.returncode == code, p.stdout + p.stderr
        return p.stdout

    poll = lambda: call("tabs.sh", env.session, str(env.state / "assign.txt"), TABS_ONCE="1", TABS_GRACE="0").splitlines()   # a missing file counts at once
    label = lambda t: next(w["label"] for w in env.windows() if w["window_id"] == t[0])
    assign, last = env.state / "assign.txt", env.state / ".tabs_last"
    plans = {}
    for number, stage in ((7, "complete"), (8, "review_gate")):
        plans[number] = env.repo / "plans" / f"{number}-Task" / "WORKFLOW_STATE.json"
        plans[number].parent.mkdir(parents=True)
        plans[number].write_text(json.dumps({"work_number": number, "stage": stage}), encoding="utf-8")
    one, two, chat = tab("one"), tab("two"), tab("chat")
    busy = tab("busy", "✽ Working (3s)\r\n❯ \r\n  esc to interrupt")
    line = lambda name, number, t: f"wf {name}={env.repo} {number} {t[0]} {t[1]} some work\n"
    assign.write_text(line("one", 7, one) + line("two", 8, two) + line("chat", 9, chat) + line("busy", 10, busy), encoding="utf-8")
    (env.state / "STATE.md").write_text("## Assignments\n\n### #7 some work: one, claude\n\n### #8 some work: two, claude\n", encoding="utf-8")

    # Finished: stage complete, or a state file that was there and went away. A task that never had one is not.
    poll()
    plans[8].unlink()
    assert not [l for l in poll() if l.startswith("REMINDER")]
    marks = sorted(last.glob("*.finished"))
    assert [m.name for m in marks] == ["one.7.finished", "two.8.finished"]
    for m in marks:
        m.write_text(str(int(m.read_text(encoding="utf-8")) - 660), encoding="utf-8")
    reminders = [l for l in poll() if l.startswith("REMINDER")]
    assert [l.split()[1:3] for l in reminders] == [["one", "#7"], ["two", "#8"]]
    assert watch_filter.Filter().feed(reminders[0]) == [reminders[0]]
    assert poll() == []
    assert "\n".join(board.draw(str(env.state), 80)).count("tab not freed") == 2

    # The command frees a tab, twice without harm, and refuses a working one.
    assert label(one).startswith("one 7 ✅")
    assert "freed one" in call("dispatch.sh", "--free", "one", "--note", "merged")
    assert label(one) == "one 💤" and "one=" not in assign.read_text(encoding="utf-8")
    assert "### one: free (merged)" in (env.state / "STATE.md").read_text(encoding="utf-8")
    assert (env.state / "one_ids.txt").read_text(encoding="utf-8").split() == list(one)
    assert "already free" in call("dispatch.sh", "--free", "one")
    before = assign.read_text(encoding="utf-8")
    call("dispatch.sh", "--free", "busy", code=3)
    assert assign.read_text(encoding="utf-8") == before and label(busy).startswith("busy 10")

    # A line deleted by hand is enough, also when a pass that was under way brought the old title back.
    # A title that somebody chose stays.
    rex("window", "rename", "-s", env.session, chat[0], "names 💬")
    assign.write_text(line("busy", 10, busy), encoding="utf-8")
    (last / "one").write_text("one 7 ✅ some work", encoding="utf-8")
    rex("window", "rename", "-s", env.session, one[0], "one 7 ✅ some work")
    poll()
    assert (label(one), label(two), label(chat)) == ("one 💤", "two 💤", "names 💬")
    assert label(busy).startswith("busy 10") and not list(last.glob("*.finished"))

    # The same task can come back.
    assign.write_text(line("one", 7, one), encoding="utf-8")
    poll()
    assert label(one).startswith("one 7 ✅")


def test_newest_state_file_counts(env):
    """A task with an old copy of its state file shows the newer one, and a lasting difference is reported once."""
    def poll():
        p = subprocess.run([BASH, str(SCRIPTS / "tabs.sh"), env.session, str(env.state / "assign.txt")], capture_output=True, text=True,
                           encoding="utf-8", env={**env.env, "TABS_ONCE": "1"}, timeout=60)
        assert p.returncode == 0, p.stderr
        return p.stdout.splitlines()

    def write(path, age, **state):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.utime(path, (time.time() - age,) * 2)

    title = lambda: env.windows()[0]["label"]
    in_plans, top = env.repo / "plans" / "0007-Two copies" / "WORKFLOW_STATE.json", env.repo / "WORKFLOW_STATE.json"
    steps = {"sequenced_stages": ["a", "b", "c"], "implementation_progress": {"completed_stages": ["a", "b"]}}
    window = env.windows()[0]["window_id"]
    (env.state / "assign.txt").write_text(f"wf {env.repo} 7 {window} {env.pane} two copies\n", encoding="utf-8")
    write(env.repo / "plans" / "0077-Other" / "WORKFLOW_STATE.json", 0, work_number="0077", stage="staging")
    write(in_plans, 900, work_number="0007", stage="plan")
    write(top, 60, work_number="0007", stage="implementing", **steps)
    assert not [l for l in poll() if l.startswith("ERROR")]
    assert title().startswith("repo 7 🔨2/3")
    mark = env.state / ".tabs_last" / "repo.7.copies"
    mark.write_text(str(int(mark.read_text(encoding="utf-8")) - 660), encoding="utf-8")
    errors = [l for l in poll() if l.startswith("ERROR")]
    assert len(errors) == 1 and "WORKFLOW_STATE.json says implementing 2/3 (changed last, used); plans/0007-Two copies/" in errors[0]
    assert watch_filter.Filter().feed(errors[0]) == errors
    assert not [l for l in poll() if l.startswith("ERROR")]

    # The plan folder's copy counts when it is the newer one. Equal copies end the report.
    write(in_plans, 0, work_number=7, stage="testing", **steps)
    poll()
    assert title().startswith("repo 7 🧪") and mark.exists()
    write(top, 30, work_number="0007", stage="testing", **steps)
    poll()
    assert not mark.exists()

    # Without a matching number the branch decides, again by the newest file.
    branch = env.git("branch", "--show-current")
    write(in_plans, 300, work_number=70, stage="plan", branch=branch)
    write(top, 30, work_number=71, stage="staging", branch=branch)
    poll()
    assert title().startswith("repo 7 📦")


def up(env, *args, **more):
    return subprocess.Popen([BASH, str(SCRIPTS / "orch.sh"), "up", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", cwd=env.repo, env={**env.env, "ORCH_SESSION": env.session, "REX_BLOCK": "", **more})


def done(p, code=0):
    out = p.communicate(timeout=90)[0]
    assert p.returncode == code, out
    return out.splitlines()


def test_up_restarts_an_ended_agent_and_then_changes_nothing(env):
    (env.state / ".coordinator").write_text(env.pane + "\n", encoding="utf-8")
    first, second = up(env), up(env)   # at the same time
    out = sorted([done(first), done(second)], key=len)
    assert out[0] == ["Orchestrator window ready."], out
    assert out[1] == ["opened Board", "opened Watch", "opened Usage", "started claude", "Orchestrator window ready."], out
    assert env.until(lambda: inbox.health(env.state)) and "Try something" in env.screen()
    before = env.windows()
    env.type("half a dra")
    assert done(up(env)) == ["Orchestrator window ready."]
    assert "claude" in done(up(env, "codex"), 1)[-1]
    # A lost record is found again by the tab's name and folder.
    rex("window", "rename", before[0]["window_id"], "orchestrator (claude)", "-s", env.session)
    (env.state / ".coordinator").unlink()
    assert done(up(env)) == ["Orchestrator window ready."]
    assert (env.state / ".coordinator").read_text(encoding="utf-8").strip() == env.pane
    assert "half a dra" in env.screen()
    assert [w["layers"] for w in env.windows()] == [w["layers"] for w in before]


def test_up_replaces_the_watcher_of_a_closed_tab(env):
    # "--version" makes the real program in the new tab print one line and end: no model runs.
    config = json.loads((env.state / "config.json").read_text(encoding="utf-8"))
    (env.state / "config.json").write_text(json.dumps({**config, "coordinator_args": {"claude": ["--version"]}}), encoding="utf-8")
    old = json.loads(rex("window", "new", "old", "-s", env.session, "-c", str(env.repo), "--json"))
    env.env["REX_BLOCK"] = old["block_ids"][0]
    env.orch("panes")
    assert env.until(lambda: inbox.health(env.state))
    pid = inbox.health(env.state)["pid"]
    # A tab closed in the app can be brought back for a while: its programs keep running outside any tab.
    for layer in env.windows()[1]["layers"]:
        for block in layer["blocks"]:
            rex("api", "call", "session.detach_block", json.dumps({"session_id": env.session, "block_id": block["block_id"]}))
    assert len(env.windows()) == 1 and not inbox.ended(pid)
    out = done(up(env))
    assert out[:4] == ["opened Board", "stopped the watcher of a closed tab", "opened Watch", "opened Usage"], out
    assert len(env.windows()) == 2 and len(env.panes("Watch", 1)) == len(env.panes("Board", 1)) == 1
    assert env.until(lambda: (inbox.health(env.state) or {}).get("pid") not in (None, pid)) and inbox.ended(pid)
