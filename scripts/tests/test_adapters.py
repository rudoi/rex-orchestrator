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
