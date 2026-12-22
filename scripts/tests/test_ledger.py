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


def test_latest_quota_takes_each_pool_from_its_newest_real_read(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    mine, other = tmp_path / "mine.jsonl", tmp_path / "other.jsonl"
    mine.write_text(json.dumps({"ev": "quota", "ts": "2000-01-12T12:00:00Z", "a": 10, "a_read": "2000-01-12T08:00:00Z",
                                "b": 50, "b_read": "2000-01-12T12:00:00Z", "b_reset": "2000-01-14T00:00:00Z"}) + "\n", encoding="utf-8")
    other.write_text(json.dumps({"ev": "quota", "ts": "2000-01-12T11:00:00Z", "a": 30, "a_read": "2000-01-12T11:00:00Z",
                                 "b": 40, "b_read": "2000-01-12T09:00:00Z"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(L, "LEDGER", str(mine))
    monkeypatch.setattr(L.config, "load", lambda *a: SimpleNamespace(quota_ledgers=[other, tmp_path / "missing.jsonl"]))
    q = L.latest_quota()
    assert (q["a"], q["b"], q["b_reset"]) == (30, 50, "2000-01-14T00:00:00Z")


def test_latest_quota_without_snapshots(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "LEDGER", str(tmp_path / "none.jsonl"))
    assert L.latest_quota() is None
