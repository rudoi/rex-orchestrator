"""End-to-end: one tabs.sh pass with fake rex/keitora. Run: uv run --with pytest pytest scripts/tests -q

The Monitor runs:  tabs.sh ... | grep -E '✋|❓|🔐|⛔|ERROR|error|Error' | awk '{k=$2" "$3; ...}'
so these tests pin: the "CHANGE <wt> <id> <glyphs> <desc> | stage=<s> state=<k>" prefix, the flag glyphs,
fields 2-3 = worktree and task, and that stop info only rides on flagged lines.
"""
import json
import os
import re
import stat
import subprocess
import sys

import pytest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABS = os.environ.get("TABS_SH", os.path.join(SCRIPTS, "tabs.sh"))
sys.path.insert(0, SCRIPTS)
import portable  # noqa: E402

BASH = portable.bash()  # Git Bash on Windows (System32\bash.exe is WSL)
MONITOR_GREP = re.compile("✋|❓|🔐|⛔|ERROR|error|Error")
OLD_FORMAT = re.compile(r"^CHANGE (\S+) (\d+) (\S+) (.+?) \| stage=(\S+) state=(\S*)( stop=.*)?$")

FAKE_REX = r"""#!/bin/bash
case "$1 $2" in
  "block call") echo '{"foreground":{"argv0":"codex"}}' ;;
  "window rename") echo "$@" >> "$FAKE_DIR/renames" ;;
  *) [ "$1" = capture ] && cat "$FAKE_DIR/pane" 2>/dev/null ;;
esac
exit 0
"""
FAKE_KEITORA = r"""#!/bin/bash
if [ "$1" = status ]; then
  printf '{"worktrees":[{"name":"wt1","state":"%s","last_change_age_s":5}]}\n' "$(cat "$FAKE_DIR/kstate")"
elif [ "$1 $2" = "task show" ]; then
  echo '{"id":21,"title":"config parser","tags":["project","bug"]}'
fi
"""


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


@pytest.fixture
def env(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    for name, body in (("rex", FAKE_REX), ("keitora", FAKE_KEITORA)):
        p = fake / name
        p.write_text(body, encoding="utf-8")
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    wt = tmp_path / "wt1"
    wt.mkdir()
    git(wt, "init", "-q", "-b", "llm/x")
    git(wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
    plan = wt / "plans" / "21-ConfigParser"
    plan.mkdir(parents=True)
    (plan / "WORKFLOW_STATE.json").write_text(json.dumps({"work_number": "21", "stage": "plan", "branch": "llm/x"}), encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    (state / "assign.txt").write_text(f"wf {wt} 21 window-test pane-test parser\n", encoding="utf-8")
    (tmp_path / "kstate").write_text("idle", encoding="utf-8")
    e = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "FAKE_DIR": str(tmp_path), "TABS_ONCE": "1",
         "ORCH_STATE": str(state), "ORCH_REPO": str(wt)}
    return {"tmp": tmp_path, "wt": wt, "plan": plan, "state": state, "env": e}


def stop(env, **kw):
    r = {"version": 1, "kind": "gate", "stage": "plan", "summary": "Approve the plan for the parser fix.",
         "options": [{"label": "Approve", "recommended": True}], "needs": "user", "evidence": [],
         "commit": git(env["wt"], "rev-parse", "HEAD"), "pr_url": None}
    r.update(kw)
    (env["plan"] / "STOP.json").write_text(json.dumps(r), encoding="utf-8")


def run(env):
    p = subprocess.run([BASH, TABS, "sess", str(env["state"] / "assign.txt")], capture_output=True, text=True, encoding="utf-8",
                       env=env["env"], timeout=60)
    assert p.returncode == 0, p.stderr
    return [l for l in p.stdout.splitlines() if l]


def board_record(env):
    p = env["state"] / ".tabs_last" / "wt1.stop"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def test_idle_plan_gate_line(env):
    stop(env)
    lines = run(env)
    assert len(lines) == 1
    line = lines[0]
    m = OLD_FORMAT.match(line)
    assert m, line
    assert m.group(1, 2, 3, 5, 6) == ("wt1", "21", "📝✋", "plan", "idle")
    assert line.endswith(' stop=gate needs=orchestrator was=user "Approve the plan for the parser fix."')
    assert MONITOR_GREP.search(line)
    assert line.split()[1:3] == ["wt1", "21"]  # the Monitor's awk dedupe key
    rec = board_record(env)
    assert rec["needs"] == "orchestrator" and rec["needs_file"] == "user"


def test_no_repeat_then_changed_stop_reemits_same_title(env):
    stop(env)
    run(env)
    assert run(env) == []
    stop(env, kind="question", summary="Keep the previous option, or reset?",
         options=[{"label": "Keep", "recommended": True}, {"label": "Reset", "recommended": False}])
    lines = run(env)
    assert len(lines) == 1 and "📝❓" in lines[0]
    assert lines[0].endswith('stop=question needs=user "Keep the previous option, or reset?"')


def test_busy_tab_has_no_stop_field_and_clears_board_record(env):
    stop(env)
    run(env)
    (env["tmp"] / "kstate").write_text("busy", encoding="utf-8")
    (env["plan"] / "STOP.json").unlink()
    lines = run(env)
    assert len(lines) == 1 and "stop=" not in lines[0] and not MONITOR_GREP.search(lines[0])
    assert OLD_FORMAT.match(lines[0]).group(6) == "busy"
    assert board_record(env) is None


def test_missing_stop_falls_back_to_pane(env):
    (env["tmp"] / "pane").write_text("…\nAwaiting user: pick A or B\n› \n", encoding="utf-8")
    lines = run(env)
    assert lines[0].endswith('stop=unknown(missing) scrape="Awaiting user: pick A or B"')


def test_waiting_and_side_question_flags_still_work(env):
    (env["tmp"] / "kstate").write_text("waiting", encoding="utf-8")
    assert "📝🔐" in run(env)[0]
    (env["tmp"] / "pane").write_text("? 1 question · ⇧← to answer\n", encoding="utf-8")
    line = run(env)[0]
    assert "📝❓" in line and "stop=unknown(missing)" in line


def test_stale_stop_is_unknown(env):
    stop(env, commit="f" * 40)
    assert run(env)[0].endswith("stop=unknown(stale: commit is not HEAD)")


def test_ledger_still_written(env):
    run(env)
    evs = [json.loads(l) for l in (env["state"] / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    assert evs[0]["ev"] == "stage" and evs[0]["task"] == 21 and evs[0]["to"] == "plan"


def test_typed_stop_works_without_turn_status(env):
    (env["tmp"] / "kstate").write_text("", encoding="utf-8")
    stop(env, kind="question", summary="Choose the parser behavior.")
    assert run(env)[0].endswith('stop=question needs=user "Choose the parser behavior."')


def test_plain_result_surfaces_without_turn_status(env):
    (env["tmp"] / "kstate").write_text("", encoding="utf-8")
    (env["tmp"] / "pane").write_text("Checks passed.\nRESULT #21: done\n", encoding="utf-8")
    assign = env["state"] / "assign.txt"
    assign.write_text(assign.read_text(encoding="utf-8").replace("wf ", "task ", 1), encoding="utf-8")
    assert run(env)[0].endswith("result=RESULT #21: done")


def age(path, minutes):
    t = path.stat().st_mtime - minutes * 60
    os.utime(path, (t, t))


def test_task_without_workflow_is_reported_once(env):
    (env["wt"] / ".rex-orchestrator.json").write_text(json.dumps({"require_workflow": True}), encoding="utf-8")
    assign = env["state"] / "assign.txt"
    original = assign.read_text(encoding="utf-8")
    mark = env["state"] / ".tabs_last" / "wt1.22.started"
    errors = lambda: [l for l in run(env) if l.startswith("ERROR")]
    # The previous task's state file is on the same branch, so it must not count for this one.
    assign.write_text(original.replace(" 21 ", " 22 "), encoding="utf-8")
    age(env["plan"] / "WORKFLOW_STATE.json", 60)
    assert errors() == []
    age(mark, 16)
    assert len(found := errors()) == 1 and "wt1 #22" in found[0]
    assert errors() == []
    # Plain assignments are checked too, and a finished assignment is forgotten.
    assign.write_text(original.replace("wf ", "task ").replace(" 21 ", " 23 "), encoding="utf-8")
    assert errors() == [] and not mark.exists()
    age(env["state"] / ".tabs_last" / "wt1.23.started", 16)
    assert len(errors()) == 1


def test_task_with_workflow_is_never_reported(env):
    (env["wt"] / ".rex-orchestrator.json").write_text(json.dumps({"require_workflow": True}), encoding="utf-8")
    run(env)
    mark = env["state"] / ".tabs_last" / "wt1.21.started"
    assert mark.read_text(encoding="utf-8").strip() == "ok"
    (env["plan"] / "WORKFLOW_STATE.json").unlink()  # archived after the merge
    age(mark, 60)
    assert not [l for l in run(env) if l.startswith("ERROR")]


def test_workflow_check_is_off_by_default(env):
    (env["plan"] / "WORKFLOW_STATE.json").unlink()
    run(env)
    assert not list((env["state"] / ".tabs_last").glob("*.started"))


def test_tracking_uses_configured_provider_alias(env):
    (env["wt"] / ".rex-orchestrator.json").write_text(json.dumps({"providers": {"builder": "codex"}}), encoding="utf-8")
    run(env)
    ledger_file = env["state"] / "ledger.jsonl"
    assert json.loads(ledger_file.read_text(encoding="utf-8").splitlines()[0])["provider"] == "builder"


def test_custom_adapter_supplies_effective_state_without_hook_fields(env):
    adapter = env["wt"] / "adapter"
    adapter.write_text("""#!/bin/bash
echo '{"worktrees":[{"name":"wt1","state":"waiting"}]}'
""", encoding="utf-8")
    adapter.chmod(0o755)
    (env["wt"] / ".rex-orchestrator.json").write_text(json.dumps({"task_backend": ["./adapter"]}), encoding="utf-8")
    assert "📝🔐" in run(env)[0]


def test_windows_pane_process_and_crlf_assignments(env):
    """Rex on Windows reports argv0 as a full path with .exe; assign.txt edited there may be CRLF."""
    rex = env["tmp"] / "bin" / "rex"
    rex.write_text(FAKE_REX.replace('"argv0":"codex"', '"argv0":"C:\\\\Tools\\\\codex.exe"'),
                   encoding="utf-8", newline="\n")
    assign = env["state"] / "assign.txt"
    assign.write_bytes(assign.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    line = run(env)[0]
    assert OLD_FORMAT.match(line) and line.split(" | ")[0].endswith(" parser")
    ledger_file = env["state"] / "ledger.jsonl"
    assert json.loads(ledger_file.read_text(encoding="utf-8").splitlines()[0])["provider"] == "codex"


def as_claude(env):
    (env["tmp"] / "bin" / "rex").write_text(FAKE_REX.replace('"argv0":"codex"', '"argv0":"claude"'), encoding="utf-8", newline="\n")


@pytest.mark.parametrize("pane,state", [
    ("Working (esc to interrupt)\n", "busy"), ("Do you want to run this?\n", "waiting"),
    ("❯ \n  ? for shortcuts\n\n\n", "idle"), ("~/project $\n", "offline"),
])
def test_offline_backend_reads_the_pane_of_a_live_provider(env, pane, state):
    as_claude(env)
    (env["tmp"] / "kstate").write_text("offline", encoding="utf-8")
    (env["tmp"] / "pane").write_text(pane, encoding="utf-8")
    assert OLD_FORMAT.match(run(env)[0]).group(6) == state


def test_claude_waiting_on_background_agents_is_busy(env):
    as_claude(env)
    (env["tmp"] / "pane").write_text("Waiting for 2 background agents\n❯ \n", encoding="utf-8")
    line = run(env)[0]
    assert OLD_FORMAT.match(line).group(6) == "busy" and not MONITOR_GREP.search(line)
    (env["tmp"] / "pane").write_text("2 shells still running\n1 question · to answer\n❯ \n", encoding="utf-8")
    assert "❓" in run(env)[0]


def test_operator_name_in_a_stop_reads_as_user(env):
    (env["state"] / "config.json").write_text(json.dumps({"repo": str(env["wt"]), "operator_names": ["sam"]}), encoding="utf-8")
    stop(env, kind="question", summary="Keep it?", needs="sam")
    assert run(env)[0].endswith('stop=question needs=user "Keep it?"')


def test_state_file_mid_rewrite_keeps_the_last_stage(env):
    env["env"]["TABS_GRACE"] = "1"
    sf = env["plan"] / "WORKFLOW_STATE.json"
    assert run(env)  # first pass titles the tab at stage plan
    sf.write_text('{"work_number": "21", "sta', encoding="utf-8")  # caught mid-write
    assert run(env) == []  # held: no stage=none flap
    assert (env["state"] / ".tabs_last" / "wt1").read_text(encoding="utf-8").startswith("wt1 21 📝")
    sf.write_text(json.dumps({"work_number": "21", "stage": "plan", "branch": "llm/x"}), encoding="utf-8")
    assert run(env) == []  # back to good: still no change
    sf.unlink()
    assert run(env) == []  # one miss is within the grace
    lines = run(env)  # a second miss is real: the workflow's state is gone
    assert len(lines) == 1 and "stage=none" in lines[0], lines
    stages = [json.loads(l) for l in (env["state"] / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(e["from"], e["to"]) for e in stages if e["ev"] == "stage"] == [("", "plan"), ("plan", "none")]


def test_stop_reader_error_keeps_the_last_stop(env):
    env["env"]["TABS_GRACE"] = "1"
    stop(env)
    first = run(env)
    assert first[0].endswith('"Approve the plan for the parser fix."')
    env["env"]["ROUTE_POLICY"] = str(env["tmp"] / "missing-policy.json")  # stop.py now fails to read
    assert run(env) == []  # held within the grace
    assert board_record(env)["status"] == "ok"
    lines = run(env)
    assert len(lines) == 1 and "stop=unknown(reader error: FileNotFoundError)" in lines[0], lines


def _alive(pid):
    return subprocess.run([BASH, "-c", f"kill -0 {pid}"], capture_output=True).returncode == 0


def _wait_gone(pid, secs):
    import time
    end = time.time() + secs
    while time.time() < end:
        if not _alive(pid):
            return True
        time.sleep(1)
    return False


def test_loop_exits_when_its_parent_dies(env):
    # A Monitor that expires kills only its shell; the loop must notice and stop polling Rex.
    e = {k: v for k, v in env["env"].items() if k != "TABS_ONCE"}
    pidfile = env["tmp"] / "tabs.pid"
    script = f'"{TABS}" sess "{env["state"] / "assign.txt"}" >/dev/null 2>&1 & echo $! > "{pidfile.as_posix()}"; sleep 2'
    subprocess.run([BASH, "-c", script], env=e, timeout=30)
    pid = pidfile.read_text().strip()
    assert _wait_gone(pid, 240), "tabs.sh kept running after its parent exited"


def test_loop_honours_max_secs(env):
    e = {k: v for k, v in env["env"].items() if k != "TABS_ONCE"}
    e["TABS_MAX_SECS"] = "1"
    p = subprocess.run([BASH, TABS, "sess", str(env["state"] / "assign.txt")], capture_output=True, text=True,
                       encoding="utf-8", env=e, timeout=300)
    assert p.returncode == 0, p.stderr


# ------------------------------------------------------------- a worker on another machine

FAKE_REMOTE_REX = r"""#!/bin/bash
srv=""
if [ "$1" = -S ]; then srv=$2; shift 2; fi
echo "${srv:-local} $*" >> "$FAKE_DIR/rexcalls"
if [ -n "$srv" ] && [ -f "$FAKE_DIR/down" ]; then exit 1; fi
case "$1 $2" in
  "block call") echo '{"foreground":{"argv0":"claude"}}' ;;
  "window rename") ;;
  *) [ "$1" = capture ] && printf '…\n? for shortcuts\n' ;;
esac
exit 0
"""


@pytest.fixture
def remote(env):
    (env["tmp"] / "bin" / "rex").write_text(FAKE_REMOTE_REX, encoding="utf-8")
    cfg = env["tmp"] / "config.json"
    cfg.write_text(json.dumps({
        "worker_session": "sess",
        "worktrees": [str(env["wt"]), {"path": "D:/far/wt2", "host": "box"}],
        "hosts": {"box": {"server": "box.example", "worker_session": "far"}},
    }), encoding="utf-8")
    env["env"]["ORCH_CONFIG"] = str(cfg)
    sha = "c" * 40
    mirror = env["state"] / "remote" / "box"
    plan = mirror / "tree" / "wt2" / "plans" / "22-Remote"
    plan.mkdir(parents=True)
    (plan / "WORKFLOW_STATE.json").write_text(json.dumps({"work_number": "22", "stage": "plan", "branch": "llm/r"}), encoding="utf-8")
    (plan / "STOP.json").write_text(json.dumps({
        "version": 1, "kind": "host_request", "stage": "implementing", "summary": "Need a build slot.",
        "options": [], "needs": "orchestrator", "evidence": [], "commit": sha, "pr_url": None, "resource": "build"}), encoding="utf-8")
    import time as _t
    (mirror / "meta.json").write_text(json.dumps({
        "version": 1, "at": _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime()),
        "worktrees": {"wt2": {"exists": True, "branch": "llm/r", "head": sha, "on_ref": []}}, "resources": {}}), encoding="utf-8")
    (env["state"] / "assign.txt").write_text("wf D:/far/wt2 22 window-r pane-r remote work\n", encoding="utf-8")
    return env


def test_remote_row_reads_the_mirror_and_its_host_session(remote):
    lines = run(remote)
    assert len(lines) == 1, lines
    line = lines[0]
    assert line.split()[1:3] == ["wt2", "22"]
    assert "✋" in line and "stop=host_request" in line and "unreachable" not in line
    calls = (remote["tmp"] / "rexcalls").read_text(encoding="utf-8")
    assert "box.example capture -s far -b pane-r" in calls
    assert not any(c.startswith("local capture") for c in calls.splitlines())


def test_unreachable_host_keeps_the_last_mirror(remote):
    (remote["tmp"] / "down").write_text("", encoding="utf-8")
    remote["env"]["TABS_REMOTE_MAX_AGE"] = "0"
    lines = run(remote)
    assert len(lines) == 1 and "unreachable" in lines[0], lines
    assert "stop=host_request" in lines[0]


def test_each_row_reads_its_own_machine(remote):
    """macOS's bash 3.2 has no arrays with names as keys."""
    rows = [("wt2", 22, "box", "plan"), ("wt3", 23, "lab", "review"), ("wt4", 24, "pc-1", "complete"), ("wt5", 25, "box", "implementing")]
    cfg = remote["tmp"] / "config.json"
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["worktrees"] = [{"path": f"D:/far/{wt}", "host": host} for wt, _, host, _ in rows]
    data["hosts"] = {h: {"server": f"{h}.example", "worker_session": "far"} for h in ("box", "lab", "pc-1")}
    cfg.write_text(json.dumps(data), encoding="utf-8")
    meta = json.loads((remote["state"] / "remote" / "box" / "meta.json").read_text(encoding="utf-8"))
    for wt, task, host, stage in rows:
        mirror = remote["state"] / "remote" / host
        plan = mirror / "tree" / wt / "plans" / f"{task}-Remote"
        plan.mkdir(parents=True, exist_ok=True)
        (plan / "WORKFLOW_STATE.json").write_text(json.dumps({"work_number": str(task), "stage": stage}), encoding="utf-8")
        (mirror / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (remote["state"] / "assign.txt").write_text(
        "".join(f"wf D:/far/{wt} {task} window-{wt} pane-{wt} work\n" for wt, task, _, _ in rows), encoding="utf-8")
    remote["env"]["TABS_REMOTE_MAX_AGE"] = "600"
    lines = run(remote)
    assert [re.search(r"^CHANGE (\S+) .* stage=(\S+)", x).groups() for x in lines] == [(wt, stage) for wt, _, _, stage in rows], lines
