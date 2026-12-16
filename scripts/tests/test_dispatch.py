"""dispatch.sh: dry-run only. Run: uv run --with pytest pytest scripts/tests -q"""
import json
import os
import subprocess
import sys

import pytest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISPATCH = os.path.join(SCRIPTS, "dispatch.sh")
sys.path.insert(0, SCRIPTS)
import portable  # noqa: E402

BASH = portable.bash()  # Git Bash on Windows (System32\bash.exe is WSL)


@pytest.fixture
def env(tmp_path):
    (tmp_path / "STATE.md").write_text("## Session\n\n- Worker session: `S=session-abc` (Rex).\n\n## Assignments\n\n### worker-a: free\n", encoding="utf-8")
    (tmp_path / "assign.txt").write_text("wf /tmp/wts/worker-a 10 window-w1 pane-b1 date rules\nwf /tmp/wts/worker-c 11 window-w2 pane-b2 export\n", encoding="utf-8")
    (tmp_path / "worker-b_ids.txt").write_text("window-ws pane-bs\n", encoding="utf-8")
    (tmp_path / "worker-b").mkdir()
    (tmp_path / "config.json").write_text(json.dumps({
        "worker_session": "session-abc", "worktrees": ["worker-b"],
    }), encoding="utf-8")
    ctx = tmp_path / "ctx.txt"
    ctx.write_text("Orchestrator dispatch. Work number 12.", encoding="utf-8")
    return tmp_path, ctx


def run(env, *a):
    d, ctx = env
    return subprocess.run([BASH, DISPATCH, *a], capture_output=True, text=True, encoding="utf-8", env={"LAUNCH_FG": a[2] if len(a) > 2 else "", **os.environ, "ORCH_STATE": str(d), "ORCH_CONFIG": str(d / "config.json")})


def test_claude_dry_run(env):
    d, ctx = env
    p = run(env, "worker-a", "12", "claude", "opus", "high", str(ctx), "--trial", "SONNET-IMPL", "--desc", "new thing", "--dry-run")
    assert p.returncode == 0, p.stderr
    o = p.stdout
    assert "rex send --submit -s session-abc -b pane-b1 /clear" in o
    # Claude Code takes a long message, or one with several lines, as text: the command stays short.
    sent = [l for l in o.splitlines() if "/workflow 12" in l]
    assert len(sent) == 1 and "briefs/12-worker-a.md" in sent[0] and "Work number 12" not in sent[0]
    assert len(sent[0].split("pane-b1 ", 1)[1]) - len(str(d)) < 200
    assert o.index("/clear") < o.index("Work number 12") < o.index(sent[0])
    assert "wf /tmp/wts/worker-a 12 window-w1 pane-b1 new thing" in o
    assert "ledger.sh dispatch 12 plan claude model=opus effort=high" in o and "TRIAL SONNET-IMPL" in o
    assert "state.py" in o and "assign-set worker-a" in o
    # nothing written
    assert "10" in (d / "assign.txt").read_text(encoding="utf-8") and "### worker-a: free" in (d / "STATE.md").read_text(encoding="utf-8")


def test_codex_dry_run_sends_enter_after_new(env):
    d, ctx = env
    o = run(env, "worker-c", "13", "codex", "gpt-6.3-astra", "high", str(ctx), "--dry-run").stdout
    assert o.index("/new") < o.index("send-key") < o.index("workflow 13")
    assert "export" in o  # desc kept from the existing line


def test_codex_gets_the_brief_in_the_message(env):
    d, ctx = env
    o = run(env, "worker-c", "13", "codex", "gpt-6.3-astra", "high", str(ctx), "--dry-run").stdout
    assert "$workflow 13 Orchestrator dispatch. Work number 12." in o and "briefs/" not in o


def test_require_workflow_refuses_plain(env):
    d, ctx = env
    args = ("worker-a", "12", "claude", "opus", "high", str(ctx), "--plain", "--dry-run")
    p = run(env, *args)
    assert p.returncode == 0 and "/workflow" not in p.stdout
    conf = json.loads((d / "config.json").read_text(encoding="utf-8"))
    (d / "config.json").write_text(json.dumps({**conf, "require_workflow": True}), encoding="utf-8")
    p = run(env, *args)
    assert p.returncode == 2 and "require_workflow" in p.stderr and "DRY" not in p.stdout
    assert run(env, *args[:-2], "--dry-run").returncode == 0


def test_uses_ids_file_for_unassigned_worktree(env):
    d, ctx = env
    p = run(env, "worker-b", "14", "claude", "opus", "high", str(ctx), "--dry-run")
    assert p.returncode == 0, p.stderr
    assert (d / "worker-b").as_posix() in p.stdout  # config.py prints forward slashes and "window-ws" in p.stdout


def test_bad_provider_and_missing_context(env):
    d, ctx = env
    assert run(env, "worker-a", "1", "gpt", "m", "e", str(ctx), "--dry-run").returncode == 2
    assert run(env, "worker-a", "1", "claude", "m", "e", "/nonexistent", "--dry-run").returncode == 2


def test_bare_shell_gets_provider_launched(env, monkeypatch):
    d, ctx = env
    conf = json.loads((d / "config.json").read_text(encoding="utf-8"))
    conf.update(worker_args={"claude": ["--note", "it's here"]}, claude_default_model="opus", dispatch_note="Keep pages short.")
    (d / "config.json").write_text(json.dumps(conf), encoding="utf-8")
    monkeypatch.setenv("LAUNCH_FG", "-zsh")
    p = run(env, "worker-a", "12", "claude", "sonnet", "high", str(ctx), "--dry-run")
    assert p.returncode == 0, p.stderr
    launch = next(l for l in p.stdout.splitlines() if "launch in pane-b1" in l)
    command = launch.split(": ", 2)[2]
    words = subprocess.run([BASH, "-c", f"printf '%s\\n' {command}"], capture_output=True, text=True, encoding="utf-8").stdout.splitlines()
    assert words == ["claude", "--model", "sonnet", "--effort", "high", "--note", "it's here"]
    assert p.stdout.index("launch in") < p.stdout.index("/clear")
    assert "claude_default.py opus" in p.stdout and "Keep pages short." in p.stdout


def test_other_program_in_pane_stops_dispatch(env, monkeypatch):
    d, ctx = env
    monkeypatch.setenv("LAUNCH_FG", "codex")
    p = run(env, "worker-a", "12", "claude", "opus", "high", str(ctx), "--dry-run")
    assert p.returncode == 1 and "pane runs 'codex'" in p.stderr and "/clear" not in p.stdout


def test_resume_command_uses_the_exact_session(env):
    d, _ = env
    conf = json.loads((d / "config.json").read_text(encoding="utf-8"))
    conf["coordinator_args"] = {"claude": ["--agent", "lead"]}
    (d / "config.json").write_text(json.dumps(conf), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    p = subprocess.run([BASH, os.path.join(SCRIPTS, "orch.sh"), "cmd", "claude"], capture_output=True, text=True, encoding="utf-8", cwd=d,
                       env={**os.environ, "ORCH_REPO": str(d), "ORCH_STATE": str(d), "ORCH_CONFIG": str(d / "config.json"), "ORCH_RESUME": "abc"})
    assert p.returncode == 0, p.stderr
    out = p.stdout.replace("'", "")
    assert "--agent lead" in out and "--resume abc" in out and "You are the orchestrator" not in out


def test_side_tab_dry_run(env):
    d, ctx = env
    args = ("12", "claude", "opus", "high", str(ctx), "--desc", "new thing", "--dry-run", "--side")
    here = (d / "worker-b").resolve().as_posix()
    p = run(env, "worker-b", *args, "sound")
    assert p.returncode == 0, p.stderr
    assert f"rex window new sound -s session-abc -c {here}" in p.stdout and f"wf sound={here} 12 " in p.stdout
    assert "briefs/12-sound.md" in p.stdout and "assign-set sound" in p.stdout
    folder = d / "elsewhere"
    folder.mkdir()
    assert f"wf music={native(folder)} 12 " in run(env, folder.as_posix(), *args, "music").stdout
    for wt, name, why in (("worker-b", "worker-b", "name of a worktree"), ("nowhere", "sound", "neither"), ("worker-b", "a b", "--side takes")):
        p = run(env, wt, *args, name)
        assert p.returncode == 2 and why in p.stderr and "DRY" not in p.stdout


def native(path):
    return subprocess.run([BASH, "-c", f'. "{portable_sh()}"; native_path "$(cd "$1" && pwd)"', "_", path.as_posix()],
                          capture_output=True, text=True, encoding="utf-8").stdout.strip()


def portable_sh():
    return os.path.join(SCRIPTS, "portable.sh").replace("\\", "/")


def test_side_line_is_not_the_worktrees_own(env):
    d, ctx = env
    here = (d / "worker-b").resolve().as_posix()
    with open(d / "assign.txt", "a", encoding="utf-8") as f:
        f.write(f"wf sound={here} 15 window-w3 pane-b3 sounds\n")
    p = run(env, "worker-b", "14", "claude", "opus", "high", str(ctx), "--dry-run")
    assert p.returncode == 0 and "-b pane-bs /clear" in p.stdout, p.stderr
    p = run(env, "worker-b", "14", "claude", "opus", "high", str(ctx), "--dry-run", "--side", "worker-a")
    assert p.returncode == 2 and "belongs to /tmp/wts/worker-a" in p.stderr


def test_remote_worker_goes_through_its_host_and_hears_the_budget(env):
    d, ctx = env
    (d / "config.json").write_text(json.dumps({
        "worker_session": "session-abc",
        "worktrees": ["worker-b", {"path": "D:/far/worker-r", "host": "box"}],
        "hosts": {"box": {"server": "box.example", "worker_session": "far-workers",
                          "budget": {"capacity": 2, "resources": {"build": {"cost": 2, "processes": ["compiler"]}}}}},
    }), encoding="utf-8")
    (d / "worker-r_ids.txt").write_text("window-wr pane-br\n", encoding="utf-8")
    p = run(env, "worker-r", "15", "claude", "opus", "high", str(ctx), "--dry-run")
    assert p.returncode == 0, p.stderr
    o = p.stdout
    assert "rex -S box.example send --submit -s far-workers -b pane-br /clear" in o
    assert "do not run task-tracker commands" in o
    assert "kind host_request" in o and "build costs 2 (compiler)" in o
