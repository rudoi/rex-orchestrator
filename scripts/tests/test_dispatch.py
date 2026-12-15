"""dispatch.sh: dry-run only. Run: uv run --with pytest pytest scripts/tests -q"""
import json
import os
import subprocess

import pytest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISPATCH = os.path.join(SCRIPTS, "dispatch.sh")


@pytest.fixture
def env(tmp_path):
    (tmp_path / "STATE.md").write_text("## Session\n\n- Worker session: `S=session-abc` (Rex).\n\n## Assignments\n\n### worker-a: free\n")
    (tmp_path / "assign.txt").write_text("wf /tmp/wts/worker-a 10 window-w1 pane-b1 percent rules\nwf /tmp/wts/worker-c 11 window-w2 pane-b2 ads\n")
    (tmp_path / "worker-b_ids.txt").write_text("window-ws pane-bs\n")
    (tmp_path / "worker-b").mkdir()
    (tmp_path / "config.json").write_text(json.dumps({
        "worker_session": "session-abc", "worktrees": ["worker-b"],
    }))
    ctx = tmp_path / "ctx.txt"
    ctx.write_text("Orchestrator dispatch. Work number 12.")
    return tmp_path, ctx


def run(env, *a):
    d, ctx = env
    return subprocess.run(["bash", DISPATCH, *a], capture_output=True, text=True, env={**os.environ, "ORCH_STATE": str(d), "ORCH_CONFIG": str(d / "config.json")})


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
    assert "10" in (d / "assign.txt").read_text() and "### worker-a: free" in (d / "STATE.md").read_text()


def test_codex_dry_run_sends_enter_after_new(env):
    d, ctx = env
    o = run(env, "worker-c", "13", "codex", "gpt-6.3-astra", "high", str(ctx), "--dry-run").stdout
    assert o.index("/new") < o.index("send-key") < o.index("workflow 13")
    assert "ads" in o  # desc kept from the existing line


def test_uses_ids_file_for_unassigned_worktree(env):
    d, ctx = env
    p = run(env, "worker-b", "14", "claude", "opus", "high", str(ctx), "--dry-run")
    assert p.returncode == 0, p.stderr
    assert str(d / "worker-b") in p.stdout and "window-ws" in p.stdout


def test_bad_provider_and_missing_context(env):
    d, ctx = env
    assert run(env, "worker-a", "1", "gpt", "m", "e", str(ctx), "--dry-run").returncode == 2
    assert run(env, "worker-a", "1", "claude", "m", "e", "/nonexistent", "--dry-run").returncode == 2
