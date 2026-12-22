"""Tests for state.py on a temp copy of a STATE.md. Run: uv run --with pytest pytest scripts/tests -q"""
import os
import subprocess
import sys

import pytest

STATE_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state.py")

SAMPLE = """# project orchestrator: live state

## Needs you


## Assignments

### worker-f: free (#15 merged). Held idle.

### #10 percent stat rules: worker-a, claude opus high. Merge needs user.

### #16-#17 quest pages: PARKED. worker-f tab free.
  worker-d abc
  worker-a def

### #11 vertical ads: worker-c, agy neon high.
- Round 2: no copy.

## Done today

- #15 PR09, #18 aaaaaaa.
- #19 bbbbbbb.

## Queue (next up)

- Content review backlog stays parked.
Design batch answered.
- #20 hub UI.
  continued note

## Holds

"""


@pytest.fixture
def sd(tmp_path):
    (tmp_path / "STATE.md").write_text(SAMPLE, encoding="utf-8")
    return tmp_path


def run(sd, *a):
    p = subprocess.run([sys.executable, STATE_PY, "--state", str(sd), *a], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr
    return p


def text(sd):
    return (sd / "STATE.md").read_text(encoding="utf-8")


def test_needs_add_idempotent(sd):
    run(sd, "needs-add", "Approve #21")
    run(sd, "needs-add", "Approve #21")
    t = text(sd)
    assert t.count("- Approve #21") == 1
    assert t.index("## Needs you") < t.index("- Approve #21") < t.index("## Assignments")
    assert "### worker-f: free" in t and "## Queue" in t


def test_needs_rm(sd):
    run(sd, "needs-add", "Approve #21")
    run(sd, "needs-add", "Look at #10 page")
    assert run(sd, "needs-rm", "21").stdout.strip() == "removed 1"
    t = text(sd)
    assert "21" not in t and "Look at #10" in t
    assert run(sd, "needs-rm", "21").stdout.startswith("removed 0")


def test_assign_set_replaces_block_only(sd):
    run(sd, "assign-set", "worker-a", "#12 new thing: worker-a, codex worker-a high.\nNext: plan.")
    t = text(sd)
    assert "### #12 new thing: worker-a, codex worker-a high.\nNext: plan.\n" in t
    assert "percent stat rules" not in t
    assert "### worker-f: free" in t and "### #11 vertical ads" in t and "Round 2: no copy." in t


def test_assign_set_idempotent(sd):
    run(sd, "assign-set", "worker-a", "#12 new: worker-a, claude.")
    once = text(sd)
    assert run(sd, "assign-set", "worker-a", "#12 new: worker-a, claude.").stdout.strip() == "no change"
    assert text(sd) == once


def test_assign_set_ignores_capitalised_mentions(sd):
    run(sd, "assign-set", "worker-f", "#22 clarity: worker-f, codex.")
    t = text(sd)
    assert "### #22 clarity: worker-f, codex." in t
    assert "### worker-f: free" not in t
    assert "### #16-#17 quest pages" in t and "worker-d abc" in t


def test_assign_set_new_worktree_appends_in_section(sd):
    run(sd, "assign-set", "worker-e", "#23 music: worker-e, claude.")
    t = text(sd)
    assert t.index("#23 music") > t.index("### #11")
    assert t.index("#23 music") < t.index("## Done today")
    assert "\n\n### #23 music: worker-e, claude.\n\n## Done today" in t


def test_assign_free(sd):
    run(sd, "assign-free", "worker-c", "#11 merged")
    t = text(sd)
    assert "### worker-c: free (#11 merged)" in t and "vertical ads" not in t
    run(sd, "assign-free", "worker-c", "#11 merged")
    assert text(sd).count("worker-c: free") == 1


def test_done_add_prepends_and_dedupes(sd):
    run(sd, "done-add", "#10 PR10")
    run(sd, "done-add", "#10 PR10")
    t = text(sd)
    assert "- #10 PR10, #15 PR09, #18" in t
    assert t.count("#10 PR10") == 1
    assert "- #19 bbbbbbb." in t


def test_queue_and_holds(sd):
    run(sd, "queue-add", "#24 something")
    run(sd, "queue-add", "#24 something")
    run(sd, "hold-add", "#25 waits for #26")
    t = text(sd)
    assert t.count("- #24 something") == 1
    assert t.index("## Holds") < t.index("- #25 waits")
    assert "Design batch answered." in t
    run(sd, "queue-rm", "#20")
    t = text(sd)
    assert "#20" not in t and "continued note" not in t and "Design batch answered." in t
    run(sd, "hold-rm", "25")
    assert "#25" not in text(sd)


def test_show(sd):
    out = run(sd, "show", "queue").stdout
    assert out.startswith("## Queue") and "#20" in out and "## Holds" not in out
    assert "worker-f: free" in run(sd, "show", "assign").stdout


def test_warns_over_150_lines(sd):
    (sd / "STATE.md").write_text(SAMPLE + "\n".join(f"line {i}" for i in range(160)) + "\n", encoding="utf-8")
    p = run(sd, "needs-add", "x")
    assert "over 150" in p.stderr


def test_other_content_preserved_byte_for_byte(sd):
    before = text(sd)
    run(sd, "done-add", "#9 abc")
    after = text(sd)
    assert after.replace("- #9 abc, ", "- ") == before


def test_operator_heading_is_the_needs_section(tmp_path, monkeypatch):
    import config
    import state as S
    (tmp_path / "config.json").write_text('{"operator_names":["sam"]}', encoding="utf-8")
    monkeypatch.delenv("ORCH_CONFIG", raising=False)
    monkeypatch.setenv("ORCH_STATE", str(tmp_path))
    lines = ["## Needs Sam", "", "- one", "", "## Queue (next up)", "", "- two"]
    assert S.bullet_add(lines, "needs", "three")
    assert lines.index("- three") < lines.index("## Queue (next up)")
    assert not any(line == "## Needs you" for line in lines)
