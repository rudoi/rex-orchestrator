"""Tests for ledger.py. Run: uv run --with pytest pytest scripts/tests -q"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ledger as L  # noqa: E402


def st(task, frm, to, prov, ts):
    return {"ev": "stage", "task": task, "wt": "a", "from": frm, "to": to, "provider": prov, "ts": ts}


def test_parking_twice_is_not_a_reopen():
    evs = [st(1, "", "none", "codex", "2000-01-12T10:00:00Z"),
           st(1, "none", "plan", "codex", "2000-01-12T10:05:00Z"),
           st(1, "plan", "implementing", "codex", "2000-01-12T10:30:00Z"),
           st(1, "implementing", "none", "codex", "2000-01-12T11:00:00Z")]
    assert not [r for r in L.runs(evs) if r["reopened_by"]]


def test_going_back_a_stage_reopens_it():
    evs = [st(1, "", "implementing", "agy", "2000-01-12T10:00:00Z"),
           st(1, "implementing", "review_gate", "agy", "2000-01-12T10:30:00Z"),
           st(1, "review_gate", "implementing", "agy", "2000-01-12T11:00:00Z"),
           st(1, "implementing", "complete", "agy", "2000-01-12T11:30:00Z")]
    reopened = [(r["stage"], r["reopened_by"]) for r in L.runs(evs) if r["reopened_by"]]
    assert reopened == [("implementing", "review_gate")]


def test_report_reopened_column(tmp_path, monkeypatch, capsys):
    import json
    led = tmp_path / "ledger.jsonl"
    led.write_text("".join(json.dumps(e) + "\n" for e in [
        st(1, "", "none", "codex", "2000-01-12T10:00:00Z"),
        st(1, "none", "implementing", "codex", "2000-01-12T10:05:00Z"),
        st(1, "implementing", "review_gate", "codex", "2000-01-12T10:30:00Z"),
        st(1, "review_gate", "implementing", "codex", "2000-01-12T10:40:00Z"),
        st(1, "implementing", "none", "codex", "2000-01-12T11:00:00Z"),
        st(1, "none", "plan", "codex", "2000-01-12T12:00:00Z"),
        st(1, "plan", "none", "codex", "2000-01-12T12:30:00Z")]), encoding="utf-8")
    monkeypatch.setattr(L, "LEDGER", str(led))
    L.report([])
    out = capsys.readouterr().out.splitlines()
    reopened = {l.split()[2]: int(l.split()[-1]) for l in out if l.startswith("codex ")}
    assert reopened == {"plan": 0, "implementing": 1, "review_gate": 0}
