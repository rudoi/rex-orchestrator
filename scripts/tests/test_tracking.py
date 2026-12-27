"""Verify provider-agnostic quota display and configurable token accounting."""
import json
import pytest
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


@pytest.mark.parametrize("heading,after", [("", ""), (" · Up to 2x", " · day 4 of 7")])
def test_claude_usage_with_and_without_a_promotion(heading, after):
    import quota_snapshot
    shown = (f"  Current week (all models){heading}\n  ████┃███    94% used\n  Resets Dec 26 at 7am (America/Los_Angeles){after}\n\n"
             "  Current week (Other)\n   ┃    0% used\n  Resets Dec 27 at 8am (America/Los_Angeles)\n")
    got = quota_snapshot.parse_claude(shown)
    assert got["claude"] == 94 and "-12-26T07:00" in got["claude_reset"]
    with pytest.raises(RuntimeError):
        quota_snapshot.parse_claude("Current week (all models)\nloading")


def test_claude_usage_with_a_reset_in_the_next_year():
    import quota_snapshot
    shown = ("  Current week (all models) · 2x\n  ███┃██    28% used\n"
             "  Resets Jan 2, 2027 at 7am (America/Los_Angeles) · day 2 of 7\n")
    got = quota_snapshot.parse_claude(shown)
    assert got["claude"] == 28 and "-01-02T07:00" in got["claude_reset"]


def test_stale_quota_is_marked_and_routing_uses_the_shared_reading(tmp_path):
    import os
    from datetime import datetime, timedelta, timezone
    stamp = lambda hours: (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    state, other = tmp_path / "state", tmp_path / "other.jsonl"
    state.mkdir()
    reset = {f"{p}_reset": stamp(-72) for p in ("claude", "codex", "agy")}
    old = {"ev": "quota", "ts": stamp(40), "claude": 5, "codex": 4, "agy": 6, **reset}
    new = {"ev": "quota", "ts": stamp(1), "claude": 82, "claude_read": stamp(28), "codex": 44, "codex_read": stamp(1), "agy": 7, "agy_read": stamp(1), **reset}
    (state / "ledger.jsonl").write_text(json.dumps(old) + "\n", encoding="utf-8")
    other.write_text(json.dumps(new) + "\n", encoding="utf-8")
    (state / "config.json").write_text(json.dumps({"quota_ledgers": ["../other.jsonl"]}), encoding="utf-8")
    env = {**{k: v for k, v in os.environ.items() if k != "ORCH_CONFIG"}, "ORCH_STATE": str(state)}
    run = lambda script, *a: subprocess.run([sys.executable, str(SCRIPTS / script), *a], check=True, capture_output=True,  # noqa: E731
                                            text=True, encoding="utf-8", env=env).stdout
    pace = {line.split()[0]: line for line in run("ledger.py", "pace").splitlines()}
    assert "82%" in pace["claude"] and "STALE: read 28h ago" in pace["claude"] and "STALE" not in pace["codex"]
    board = run("board.py", str(state), "--once", "--width", "80")
    assert board.count("last read") == 1 and "last read 28h ago" in board
    routed = run("route.py", "1", "implementing", "--tags", "bug", "--desc", "x", "--no-tasks")
    assert "claude quota read 28h ago" in routed and "codex quota read" not in routed


def test_board_reads_operator_headings_and_shared_quota(tmp_path):
    import os
    state, other = tmp_path / "state", tmp_path / "other.jsonl"
    state.mkdir()
    (state / "STATE.md").write_text("## Needs Sam\n\n- Pick a name\n\n## Queue (next up)\n\n- Check parser\n", encoding="utf-8")
    (state / "config.json").write_text(json.dumps({"operator_names": ["sam"], "quota_ledgers": ["../other.jsonl"]}), encoding="utf-8")
    other.write_text(json.dumps({"ev": "quota", "ts": "2000-02-01T10:00:00Z", "builder": 35}) + "\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "ORCH_CONFIG"}
    out = subprocess.run([sys.executable, str(SCRIPTS / "board.py"), str(state), "--once", "--width", "80"], check=True,
                         capture_output=True, text=True, encoding="utf-8", env={**env, "ORCH_STATE": str(state)}).stdout
    assert "Pick a name" in out and "Check parser" in out and "35%" in out


def test_claude_default_changes_only_the_model_line(tmp_path):
    import os
    path = tmp_path / "settings.json"
    path.write_text('{\n  "env": {\n    "model": "keep"\n  },\n  "model": "sonnet"\n}\n', encoding="utf-8")
    subprocess.run([sys.executable, str(SCRIPTS / "claude_default.py"), "opus"], check=True,
                   env={**os.environ, "CLAUDE_CONFIG_DIR": str(tmp_path)})
    assert path.read_text(encoding="utf-8") == '{\n  "env": {\n    "model": "keep"\n  },\n  "model": "opus"\n}\n'
