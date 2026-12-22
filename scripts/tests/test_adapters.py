"""Integration coverage for config discovery and the task adapter boundary."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
RUNNER = SCRIPTS / "tasks.py"
sys.path.insert(0, str(SCRIPTS))

import config


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, encoding="utf-8")


@pytest.fixture
def project(tmp_path, monkeypatch):
    for key in ("ORCH_CONFIG", "ORCH_REPO", "ORCH_STATE"):
        monkeypatch.delenv(key, raising=False)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    return repo


def test_custom_adapter_arguments_and_cwd(project, tmp_path):
    worker = tmp_path / "worker"
    worker.mkdir()
    adapter = project / "adapter"
    adapter.write_text("""#!/usr/bin/env python3
import json
import os
import sys

print(json.dumps({"args": sys.argv[1:], "cwd": os.getcwd()}))
""", encoding="utf-8")
    adapter.chmod(0o755)
    (project / config.CONFIG_NAME).write_text(json.dumps({
        "task_backend": ["./adapter", "--custom"],
        "state_dir": "runtime",
        "worker_session": "example-workers",
        "worktrees": [".", "../worker"],
        "merge_rules": "project-rules.md",
    }), encoding="utf-8")
    settings = config.load(project)
    assert settings.state_dir == project / "runtime"
    assert settings.worktrees == [project, worker]
    assert settings.merge_rules == project / "project-rules.md"
    assert settings.worker_session == "example-workers"
    operations = [
        ("list", "--all"), ("show", "7"), ("claim", "7"), ("update", "7", "--title", "new title"),
        ("done", "7"), ("block", "7", "8"), ("new", "Test change"), ("status",),
    ]
    for args in operations:
        result = subprocess.run([sys.executable, str(RUNNER), "--repo", str(worker), *args],
                                cwd=project, env={**os.environ, "ORCH_REPO": str(project)},
                                capture_output=True, text=True, encoding="utf-8", check=True)
        assert json.loads(result.stdout) == {"args": ["--custom", *args], "cwd": str(worker)}


def test_default_adapter_translates_arguments(project, monkeypatch):
    binary = project / "keitora"
    binary.write_text("""#!/bin/bash
if [ "$*" = 'status --json' ]; then
  echo '{"worktrees":[{"name":"fresh","state":"idle","agent":"present","last_change_age_s":30,"hook":{"state":"busy","last_write_age_s":2}},{"name":"old","state":"waiting","last_change_age_s":5,"hook":{"state":"busy","last_write_age_s":30}},{"name":"unobserved","state":"offline","hook":null}]}'
else
  printf '%s\\n' "$@"
fi
""", encoding="utf-8")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", f"{project}{os.pathsep}{os.environ['PATH']}")
    result = subprocess.run([sys.executable, str(RUNNER), "show", "7"], cwd=project,
                            capture_output=True, text=True, encoding="utf-8", check=True)
    assert result.stdout.splitlines() == ["task", "show", "7", "--json"]
    result = subprocess.run([sys.executable, str(RUNNER), "status"], cwd=project,
                            capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(result.stdout)["worktrees"] == [
        {"name": "fresh", "state": "busy", "agent": "present"},
        {"name": "old", "state": "waiting"},
        {"name": "unobserved", "state": "offline"},
    ]


def test_defaults_use_common_git_directory(project):
    subdir = project / "nested"
    subdir.mkdir()
    settings = config.load(subdir)
    assert settings.path == project / config.CONFIG_NAME
    assert settings.state_dir == project / ".git" / "rex-orchestrator"
    assert settings.worktrees == [project]


def test_routing_accepts_renamed_provider_from_config(project):
    (project / config.CONFIG_NAME).write_text(json.dumps({
        "providers": {"reviewer": "claude", "builder": "codex"},
    }), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "route.py"), "7", "review_gate",
         "--tags", "bug", "--desc", "Review the parser", "--no-tasks"],
        cwd=project, capture_output=True, text=True, encoding="utf-8", check=True,
    )
    pick = json.loads(result.stdout.splitlines()[0])
    assert pick["provider"] == "reviewer"
    assert [c["provider"] for c in pick["candidates"] if c["eligible"]] == ["reviewer"]


def test_config_beside_state_serves_commands_outside_a_checkout(project, tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    (state / config.STATE_CONFIG).write_text(json.dumps({
        "repo": str(project), "operator_names": ["Sam"], "quota_ledgers": ["../other/ledger.jsonl"],
    }), encoding="utf-8")
    monkeypatch.setenv("ORCH_STATE", str(state))
    outside = tmp_path / "outside"
    outside.mkdir()
    settings = config.load(outside)
    assert settings.worktrees == [project] and settings.state_dir == state
    assert settings.is_operator("sam") and settings.is_operator("user") and not settings.is_operator("orchestrator")
    assert settings.heading_matches("Needs Sam (now)", "Needs you") and not settings.heading_matches("Needs review", "Needs you")
    assert settings.quota_ledgers == [tmp_path / "other" / "ledger.jsonl"]


def test_explicit_config_wins_over_the_one_beside_state(project, tmp_path, monkeypatch):
    (tmp_path / config.STATE_CONFIG).write_text('{"worker_session":"beside"}', encoding="utf-8")
    explicit = tmp_path / "explicit.json"
    explicit.write_text('{"worker_session":"explicit"}', encoding="utf-8")
    monkeypatch.setenv("ORCH_STATE", str(tmp_path))
    assert config.load(project).worker_session == "beside"
    monkeypatch.setenv("ORCH_CONFIG", str(explicit))
    assert config.load(project).worker_session == "explicit"


@pytest.mark.parametrize("data", [{"operator_names": "sam"}, {"quota_ledgers": [1]}])
def test_malformed_lists_are_rejected(project, data):
    (project / config.CONFIG_NAME).write_text(json.dumps(data), encoding="utf-8")
    settings = config.load(project)
    with pytest.raises(ValueError):
        settings.operator_names, settings.quota_ledgers
