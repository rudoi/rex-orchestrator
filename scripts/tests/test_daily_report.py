import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import daily_report as dr


def test_trials_counts_dispatch_and_notes():
    ev = [{"ev": "dispatch", "task": 1, "reason": "dispatch.sh: x TRIAL AGY-CLAUDE"},
          {"ev": "note", "task": 1, "outcome": "merged", "text": "AGY-CLAUDE 1/3 clean"}]
    t = dr.trials(ev)
    assert t["AGY-CLAUDE"]["dispatched"] == 1 and len(t["AGY-CLAUDE"]["notes"]) == 1


def test_md_and_html_render_sections():
    secs = [("Merged", ["a <b>"]), ("Needs you", ["Nothing."])]
    assert "## Merged\n- a <b>" in dr.to_md(secs)
    h = dr.to_html(secs, "T")
    assert "&lt;b&gt;" in h and h.startswith("<!DOCTYPE html>")


def test_needs_reads_state_section(tmp_path):
    (tmp_path / "STATE.md").write_text("## Needs you\n\n- **#1** pick\n\n## Holds\n", encoding="utf-8")
    assert dr.needs(str(tmp_path)) == ["**#1** pick"]


def test_quality_table_per_model():
    import quality
    rows = [{"task": 1, "model": "agy neon/high", "simplify_fixes": 2, "review_findings": 1, "review_serious": 0, "review_fixed": 1, "rework": 0},
            {"task": 2, "model": "agy neon/high", "simplify_fixes": 0, "review_findings": 3, "review_serious": 1, "review_fixed": 3, "rework": 1}]
    (m, x), = quality.table(rows)
    assert m == "agy neon/high" and x["tasks"] == 2 and x["review_findings"] == 4 and x["review_serious"] == 1
