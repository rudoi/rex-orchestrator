"""Verify provider-agnostic quota display and configurable token accounting."""
import json
import pytest
from pathlib import Path
import subprocess
import sys

SCRIPTS = Path(__file__).resolve().parents[1]


def test_board_and_usage_read_an_explicit_state_directory(tmp_path):
    (tmp_path / "STATE.md").write_text("## Queue\n\n- Check parser\n", encoding="utf-8")
    (tmp_path / "ledger.jsonl").write_text(json.dumps({
        "ev": "quota", "ts": "2000-02-01T10:00:00Z", "builder": 35,
    }) + "\n", encoding="utf-8")
    for width in (32, 80):
        show = lambda script: subprocess.run([sys.executable, str(SCRIPTS / script), str(tmp_path), "--once", "--width", str(width)],  # noqa: E731
                                             check=True, capture_output=True, text=True, encoding="utf-8").stdout
        assert "builder" in show("usage.py") and "35%" in show("usage.py")
        assert "Check parser" in show("board.py") and "35%" not in show("board.py")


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


@pytest.mark.parametrize("notes,reset,expected", [("", "Dec 26 at 7am", "-12-26T07:00"), (" · day 2 of 7", "Jan 2, 2027 at 7:30am", "-01-02T07:30")])
def test_claude_usage(notes, reset, expected):
    import quota_snapshot
    shown = (f"You are using your subscription\n\nCurrent week (all models): 94% used{notes} · resets {reset} (America/Los_Angeles)\n"
             "Current week (Other): 0% used · resets Dec 27 at 8am (America/Los_Angeles)\n")
    got = quota_snapshot.parse_claude(shown)
    assert got["claude"] == 94 and expected in got["claude_reset"]
    with pytest.raises(RuntimeError):
        quota_snapshot.parse_claude(shown.replace("all models", "other"))


def test_codex_usage_takes_each_window_by_its_length():
    import quota_snapshot
    week, short = {"usedPercent": 11.4, "windowDurationMins": 10080, "resetsAt": 1799021519}, {"usedPercent": 60, "windowDurationMins": 300}
    got = quota_snapshot.parse_codex({"primary": short, "secondary": week})
    assert got["codex"] == 11 and got["codex_5h"] == 60 and got["codex_reset"].startswith("2027-01-0")
    assert "codex_5h" not in quota_snapshot.parse_codex({"primary": week, "secondary": None})
    with pytest.raises(RuntimeError):
        quota_snapshot.parse_codex({"primary": short, "secondary": None})


def test_usage_is_read_when_no_orchestrator_has_a_fresh_reading(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace
    import usage
    now = time.time()
    at = lambda age: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - age))  # noqa: E731
    mine, other = tmp_path / "ledger.jsonl", tmp_path / "other.jsonl"
    mine.write_text(json.dumps({"ev": "quota", "ts": at(9000), "a": 1, "a_read": at(9000), "b": 1, "b_read": at(9000)}) + "\n", encoding="utf-8")
    other.write_text(json.dumps({"ev": "quota", "ts": at(60), "a": 2, "a_read": at(60)}) + "\n", encoding="utf-8")
    monkeypatch.setattr(usage.ledger, "LEDGER", str(mine))
    monkeypatch.setattr(usage.config, "load", lambda *a: SimpleNamespace(quota_ledgers=[other]))
    assert usage.due(["a", "b", "c"], {}, now) == ["b", "c"]
    assert usage.due(["a", "b", "c"], {"b": now - 60, "c": now - 1000}, now) == ["c"]


def test_usage_shows_a_failed_reading_and_an_ended_week(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import usage
    mine = tmp_path / "ledger.jsonl"
    mine.write_text(json.dumps({"ev": "quota", "ts": "2000-02-01T10:00:00Z", "a": 89, "a_reset": "2000-02-02T10:00:00Z"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(usage.ledger, "LEDGER", str(mine))
    monkeypatch.setattr(usage.config, "load", lambda *a: SimpleNamespace(quota_ledgers=[]))
    text = "\n".join(usage.draw(80, failed={"a": "could not parse", "b": "not installed"}))
    assert "89%" in text and "↻reset" in text and "h ago: could not parse" in text and "b: not installed" in text
    assert "▲" not in text and "▼" not in text


@pytest.mark.parametrize("queue,room,shown,last", [(3, 40, 3, "item 2"), (30, 22, 12, "+18 more in the queue"), (30, 10, 3, "+27 more in the queue"),
                                                   (2, 5, 0, "more lines: make the pane taller")])
def test_a_short_board_cuts_only_the_queue(queue, room, shown, last):
    import board

    def redraw(level):
        gap = [""] if level < 3 else []
        return ["ORCHESTRATOR", *gap, "WORK", " a", *gap, "NEEDS YOU", " b", *gap, "QUEUE", *(f" item {i}" for i in range(queue))]
    lines = board.fit(redraw(0), room, redraw, queue)
    assert len(lines) <= room and last in lines[-1]
    assert sum("item" in line for line in lines) == shown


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
    shown = run("usage.py", str(state), "--once", "--width", "80")
    assert shown.count("last read") == 1 and "last read 28h ago" in shown
    routed = run("route.py", "1", "implementing", "--tags", "bug", "--desc", "x", "--no-tasks")
    assert "claude quota read 28h ago" in routed and "codex quota read" not in routed


def test_board_reads_operator_headings_and_usage_the_shared_quota(tmp_path):
    import os
    state, other = tmp_path / "state", tmp_path / "other.jsonl"
    state.mkdir()
    (state / "STATE.md").write_text("## Needs Sam\n\n- Pick a name\n\n## Queue (next up)\n\n- Check parser\n", encoding="utf-8")
    (state / "config.json").write_text(json.dumps({"operator_names": ["sam"], "quota_ledgers": ["../other.jsonl"]}), encoding="utf-8")
    other.write_text(json.dumps({"ev": "quota", "ts": "2000-02-01T10:00:00Z", "builder": 35}) + "\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "ORCH_CONFIG"}
    show = lambda script: subprocess.run([sys.executable, str(SCRIPTS / script), str(state), "--once", "--width", "80"], check=True,  # noqa: E731
                                         capture_output=True, text=True, encoding="utf-8", env={**env, "ORCH_STATE": str(state)}).stdout
    assert "Pick a name" in show("board.py") and "Check parser" in show("board.py") and "35%" in show("usage.py")


def test_claude_default_changes_only_the_model_line(tmp_path):
    import os
    path = tmp_path / "settings.json"
    path.write_text('{\n  "env": {\n    "model": "keep"\n  },\n  "model": "sonnet"\n}\n', encoding="utf-8")
    subprocess.run([sys.executable, str(SCRIPTS / "claude_default.py"), "opus"], check=True,
                   env={**os.environ, "CLAUDE_CONFIG_DIR": str(tmp_path)})
    assert path.read_text(encoding="utf-8") == '{\n  "env": {\n    "model": "keep"\n  },\n  "model": "opus"\n}\n'
