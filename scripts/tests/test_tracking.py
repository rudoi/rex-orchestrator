"""Verify provider-agnostic quota display and configurable token accounting."""
import json
from pathlib import Path
import subprocess
import sys

SCRIPTS = Path(__file__).resolve().parents[1]


def test_board_can_read_quota_from_explicit_state_directory(tmp_path):
    (tmp_path / "STATE.md").write_text("## Queue\n\n- Check parser\n", encoding="utf-8")
    (tmp_path / "ledger.jsonl").write_text(json.dumps({
        "ev": "quota", "ts": "2000-02-01T10:00:00Z", "builder": 35,
    }) + "\n", encoding="utf-8")
    for width in (32, 80):
        result = subprocess.run([sys.executable, str(SCRIPTS / "board.py"), str(tmp_path),
                                 "--once", "--width", str(width)], check=True, capture_output=True, text=True, encoding="utf-8")
        assert "builder" in result.stdout and "35%" in result.stdout
        assert "Check parser" in result.stdout


def test_token_report_uses_rates_for_selected_model(tmp_path):
    log = tmp_path / "sample.jsonl"
    log.write_text('\n'.join(json.dumps(event) for event in [
        {"payload": {"cwd": "/tmp/worker", "message": "$workflow 7"}},
        {"type": "token_usage_record", "payload": {
            "model": "example-model", "thread_id": "example-thread",
            "usage": {"input_tokens": 1000, "cached_input_tokens": 900, "output_tokens": 100},
        }},
    ]), encoding="utf-8")
    rates = tmp_path / "rates.json"
    rates.write_text(json.dumps({"example-model": {"input": 2, "cached_input": 1, "output": 4}}), encoding="utf-8")
    result = subprocess.run([sys.executable, str(SCRIPTS / "codex_tokens.py"), str(log), "--rates", str(rates)],
                            check=True, capture_output=True, text=True, encoding="utf-8")
    row, = json.loads(result.stdout)
    assert row["task"] == 7 and row["worktree"] == "worker"
    assert row["estimated_usd"] == 0.0015


def test_quota_collector_writes_alias_and_secondary_pool(monkeypatch, capsys):
    from types import SimpleNamespace
    sys.path.insert(0, str(SCRIPTS))
    import quota_snapshot

    monkeypatch.setattr(quota_snapshot.config, "load", lambda: SimpleNamespace(providers={"helper": "agy"}))
    monkeypatch.setattr(quota_snapshot, "last_quota", lambda: {})
    monkeypatch.setattr(quota_snapshot, "read_agy", lambda: {"agy": 15, "agy_5h": 20, "agyc": 35})
    monkeypatch.setattr(sys, "argv", ["quota_snapshot.py", "--dry-run"])
    assert quota_snapshot.main() == 0
    output = capsys.readouterr().out
    assert "helper=15" in output and "helper_5h=20" in output
    assert "helper_secondary=35" in output and "helper_read=" in output
