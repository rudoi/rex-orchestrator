"""Machines: config hosts/workers, host.py budgets and screens, stand-ins, the board's HOSTS section.
Run: uv run --with pytest pytest scripts/tests -q"""
import json
import os
import subprocess
import sys
from pathlib import PurePosixPath

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
import config  # noqa: E402

BOX = {
    "server": "box.example",
    "worker_session": "workers",
    "budget": {"capacity": 2, "resources": {
        "editor": {"cost": 1, "processes": ["editor-app"]},
        "build": {"cost": 2, "processes": ["compiler"]},
    }},
}


@pytest.fixture
def project(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    local = tmp_path / "here"
    local.mkdir()
    state = tmp_path / "state"
    cfg = {
        "state_dir": str(state),
        "worker_session": "local-workers",
        "worktrees": [str(local), {"path": "D:/work/one", "host": "box"}, {"path": "D:/work/two", "host": "box"}],
        "hosts": {"box": BOX},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    for key in ("ORCH_REPO", "ORCH_STATE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ORCH_CONFIG", str(path))
    monkeypatch.chdir(repo)
    return {"repo": repo, "state": state, "config": path, "cfg": cfg}


def host_py(project, *args):
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "host.py"), "--state", str(project["state"]), *args],
                       capture_output=True, text=True, encoding="utf-8", env=os.environ.copy())
    return r.returncode, (json.loads(r.stdout) if r.stdout.strip() else None)


def mirror(project, **counts):
    d = project["state"] / "remote" / "box"
    d.mkdir(parents=True, exist_ok=True)
    (d / "meta.json").write_text(json.dumps({"version": 1, "resources": {
        k: {"count": n, "worktrees": wts} for k, (n, wts) in counts.items()}}), encoding="utf-8")


# ------------------------------------------------------------- config

def test_hosts_always_include_local_and_default_fields(project):
    s = config.load()
    assert set(s.hosts) == {"local", "box"}
    assert s.hosts["box"]["server"] == "box.example"
    assert s.hosts["box"]["screens"] == 1
    assert s.hosts["local"]["budget"]["capacity"] is None


def test_workers_keep_remote_paths_as_written(project):
    s = config.load()
    by = {n: (h, p) for n, h, p in s.workers}
    assert by["one"] == ("box", "D:/work/one")
    assert by["here"][0] == "local"
    remote = [p for (_, h, _), p in zip(s.workers, s.worktrees) if h != "local"]
    assert all(type(p) is PurePosixPath for p in remote)
    assert [str(p) for p in remote] == ["D:/work/one", "D:/work/two"]


@pytest.mark.parametrize("bad", [
    {"hosts": {"box": {"budget": {"capacity": -1}}}},
    {"hosts": {"bad label": {}}},
    {"hosts": {"box": {"budget": {"capacity": 2, "resources": {"x": {"cost": "1"}}}}}},
    {"worktrees": [{"path": "D:/w/a", "host": "nowhere"}]},
    {"worktrees": [{"path": "D:/w/a", "host": "box"}, {"path": "D:/v/a", "host": "box"}]},
])
def test_bad_config_is_refused(project, bad):
    cfg = {**project["cfg"], **bad}
    project["config"].write_text(json.dumps(cfg), encoding="utf-8")
    s = config.load()
    with pytest.raises(ValueError):
        s.hosts, s.workers  # noqa: B018


def test_standin_is_a_no_checkout_worktree_named_after_the_remote_one(project):
    s = config.load(str(project["repo"]))
    path = s.checkout_for("one")
    assert os.path.basename(str(path)) == "one"
    top = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert os.path.basename(top) == "one"
    assert s.checkout_for("one") == path  # reused, not recreated


# ------------------------------------------------------------- host.py

def test_two_editors_fill_the_box_and_a_build_waits(project):
    assert host_py(project, "reserve", "box", "one", "editor")[1]["granted"]
    assert host_py(project, "reserve", "box", "two", "editor")[1]["granted"]
    code, out = host_py(project, "reserve", "box", "one", "build")
    assert code == 3 and not out["granted"] and "2+2 > 2" in out["reason"]
    host_py(project, "release", "box", "one")
    host_py(project, "release", "box", "two")
    assert host_py(project, "reserve", "box", "one", "build")[1]["granted"]


def test_an_unheld_editor_seen_running_still_counts(project):
    mirror(project, editor=(1, []))
    assert host_py(project, "reserve", "box", "one", "editor")[1]["granted"]
    code, out = host_py(project, "reserve", "box", "two", "build")
    assert code == 3 and "editor x1" in out["reason"]


def test_the_requesters_own_process_is_not_counted_twice(project):
    mirror(project, editor=(2, ["one", "two"]))
    code, _ = host_py(project, "reserve", "box", "one", "editor")
    assert code == 0


def test_screens_are_per_machine(project):
    assert host_py(project, "screen-reserve", "box", "one")[1]["granted"]
    code, out = host_py(project, "screen-reserve", "box", "two")
    assert code == 3 and "one" in out["reason"]
    assert host_py(project, "screen-reserve", "local", "here")[1]["granted"]


def test_a_worktree_cannot_hold_another_machines_budget(project):
    code, out = host_py(project, "reserve", "local", "one", "editor")
    assert code == 3 and "runs on box" in out["reason"]


def test_board_shows_each_machine(project):
    host_py(project, "reserve", "box", "one", "editor")
    host_py(project, "screen-reserve", "box", "two")
    (project["state"] / "STATE.md").write_text("# State\n", encoding="utf-8")
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "board.py"), "--once", "--width", "70", str(project["state"])],
                       capture_output=True, text=True, encoding="utf-8", env=os.environ.copy())
    import re
    text = re.sub(r"\x1b\[[0-9;]*m|\x1b\]8;;[^\x1b]*\x1b\\\\", "", r.stdout)
    assert "HOSTS" in text
    assert "box 1/2 · screen 1/1" in text
    assert "one editor" in text and "two screen" in text
