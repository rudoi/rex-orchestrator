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
    assert o.index("/clear") < o.index("/workflow 12") < o.index("Orchestrator dispatch")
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


FAKE_REX = r"""#!/bin/bash
echo "$@" >> "$FAKE_DIR/log"
case "$1" in
  block) if [ -e "$FAKE_DIR/started" ]; then echo '{"foreground":{"argv0":"codex"}}'; else echo '{"foreground":{"argv0":"-zsh"}}'; fi ;;
  send) touch "$FAKE_DIR/started" ;;
  capture) cat "$FAKE_DIR/pane" ;;
esac
"""


@pytest.mark.parametrize("pane,code", [
    ("› Ask anything", 0), ("Hooks need review\n› 1. Trust all", 5), ("Do you trust this folder?\n› Yes", 5),
])
def test_launch_waits_for_input_and_leaves_trust_prompts(env, pane, code):
    d, _ = env
    (d / "bin").mkdir()
    rex = d / "bin" / "rex"
    rex.write_text(FAKE_REX, encoding="utf-8", newline="\n")
    rex.chmod(0o755)
    (d / "pane").write_text(pane + "\n", encoding="utf-8")
    p = subprocess.run([BASH, os.path.join(SCRIPTS, "launch.sh"), "s", "b", "codex", "m", "high", "--worktree", str(d)],
                       capture_output=True, text=True, encoding="utf-8", timeout=30,
                       env={**os.environ, "PATH": f"{d / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_DIR": str(d),
                            "ORCH_STATE": str(d), "ORCH_CONFIG": str(d / "config.json")})
    assert p.returncode == code, p.stderr
    assert "send-key" not in (d / "log").read_text(encoding="utf-8")


def test_board_replaces_only_the_board_in_its_window(env):
    d, _ = env
    (d / "bin").mkdir()
    rex = d / "bin" / "rex"
    rex.write_text(r"""#!/bin/bash
echo "$@" >> "$FAKE_DIR/log"
case "$1 $2" in
  "whoami --json") echo '{"session_id":"s","window_id":"w1"}' ;;
  "session inspect") echo '{"windows":[{"window_id":"w1","layers":[{"blocks":[{"block_id":"me","label":"x"},{"block_id":"mine","label":"Board"}]}]},{"window_id":"w2","layers":[{"blocks":[{"block_id":"theirs","label":"Board"}]}]}]}' ;;
  split*) echo '{"block_ids":["new"]}' ;;
esac
""", encoding="utf-8", newline="\n")
    rex.chmod(0o755)
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    p = subprocess.run([BASH, os.path.join(SCRIPTS, "orch.sh"), "board"], capture_output=True, text=True, encoding="utf-8", cwd=d,
                       env={**os.environ, "PATH": f"{d / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_DIR": str(d), "REX_BLOCK": "me",
                            "ORCH_REPO": str(d), "ORCH_STATE": str(d), "ORCH_CONFIG": str(d / "config.json")})
    assert p.returncode == 0, p.stderr
    log = (d / "log").read_text(encoding="utf-8")
    assert "block close mine" in log and "theirs" not in log and "split -s s -b me" in log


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
