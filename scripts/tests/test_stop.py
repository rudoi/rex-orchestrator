"""Tests for stop.py. Run: uv run --with pytest pytest scripts/tests -q"""
import copy
import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
import stop as S  # noqa: E402

with open(os.path.join(os.path.dirname(SCRIPTS), "policy.json"), encoding="utf-8") as f:
    POL = json.load(f)


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    sh(wt, "git", "init", "-q", "-b", "main")
    sh(wt, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
    return wt


def head(wt):
    return sh(wt, "git", "rev-parse", "HEAD")


def rec(commit, **kw):
    r = {"version": 1, "kind": "gate", "stage": "plan", "summary": "Approve the plan for the parser fix.",
         "options": [{"label": "Approve", "recommended": True}, {"label": "Revise", "recommended": False}],
         "needs": "user", "evidence": [], "commit": commit, "pr_url": None}
    r.update(kw)
    return r


def put(wt, task, record, name="Foo", state=None):
    d = wt / "plans" / f"{task}-{name}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STOP.json").write_text(json.dumps(record), encoding="utf-8")
    sf = None
    if state is not None:
        sf = d / "WORKFLOW_STATE.json"
        sf.write_text(json.dumps(state), encoding="utf-8")
    return d, sf


CODE = lambda task: {"tags": ["project", "bug"], "title": "fix"}  # noqa: E731
VISUAL = lambda task: {"tags": ["project", "vfx"], "title": "settings look"}  # noqa: E731
UNKNOWN = lambda task: None  # noqa: E731


# ------------------------------------------------------------- validation

GOOD = rec("0" * 40)
BAD_CASES = {
    "extra field": dict(GOOD, extra=1),
    "version 2": dict(GOOD, version=2),
    "kind": dict(GOOD, kind="wait"),
    "stage": dict(GOOD, stage="research"),
    "blank summary": dict(GOOD, summary="  "),
    "two recommended": dict(GOOD, options=[{"label": "a", "recommended": True}, {"label": "b", "recommended": True}]),
    "option keys": dict(GOOD, options=[{"label": "a"}]),
    "needs": dict(GOOD, needs="worker-a"),
    "short sha": dict(GOOD, commit="abc"),
    "upper sha": dict(GOOD, commit="A" * 40),
    "http pr": dict(GOOD, pr_url="http://x"),
    "done not complete": dict(GOOD, kind="done"),
    "complete not done": dict(GOOD, stage="complete"),
    "done without pr": dict(GOOD, kind="done", stage="complete", needs="orchestrator", options=[]),
    "screen for user": dict(GOOD, kind="screen_request"),
    "review gate for orch": dict(GOOD, stage="review_gate", needs="orchestrator"),
    "evidence blank": dict(GOOD, evidence=[""]),
    "host without resource": dict(GOOD, kind="host_request", needs="orchestrator"),
    "host blank resource": dict(GOOD, kind="host_request", needs="orchestrator", resource=" "),
    "host for user": dict(GOOD, kind="host_request", resource="build"),
    "resource on a gate": dict(GOOD, resource="build"),
}
GOOD_CASES = {
    "plan gate": GOOD,
    "done": dict(GOOD, kind="done", stage="complete", needs="orchestrator", options=[], pr_url="https://github.com/x/1"),
    "screen": dict(GOOD, kind="screen_request", needs="orchestrator", options=[]),
    "question free text": dict(GOOD, kind="question", stage="refine", options=[]),
    "host": dict(GOOD, kind="host_request", needs="orchestrator", options=[], resource="build"),
}


@pytest.mark.parametrize("name", sorted(BAD_CASES))
def test_validator_rejects(name):
    assert S.validate(BAD_CASES[name]) is not None


@pytest.mark.parametrize("name", sorted(GOOD_CASES))
def test_validator_accepts(name):
    assert S.validate(GOOD_CASES[name]) is None


@pytest.fixture(scope="module")
def jq_validator():
    if not shutil.which("jq"):
        pytest.fail("jq is required to validate the worker stop protocol")
    return os.path.join(os.path.dirname(SCRIPTS), "docs", "validate-stop.jq")


@pytest.mark.parametrize("name", sorted(BAD_CASES) + sorted(GOOD_CASES))
def test_python_validator_matches_canonical_jq(name, jq_validator, tmp_path):
    record = {**BAD_CASES, **GOOD_CASES}[name]
    f = tmp_path / "STOP.json"
    f.write_text(json.dumps(record), encoding="utf-8")
    jq_ok = subprocess.run(["jq", "-esf", str(jq_validator), str(f)], capture_output=True).returncode == 0
    assert jq_ok == (S.validate(record) is None)


# ------------------------------------------------------------- facts from a remote probe

def test_facts_replace_git_for_remote_worktrees(tmp_path):
    """A remote worktree's mirror is not a checkout: the probe's head and on_ref decide."""
    sha = "a" * 40
    r = rec(sha)
    assert not S.stale(r, str(tmp_path), None, facts={"head": sha, "on_ref": []})
    assert S.stale(r, str(tmp_path), None, facts={"head": "b" * 40, "on_ref": []})
    done = dict(r, kind="done", stage="complete", needs="orchestrator", options=[], pr_url="https://x/1")
    assert S.stale(done, str(tmp_path), None, facts={"head": sha, "on_ref": []})
    assert not S.stale(done, str(tmp_path), None, facts={"head": "b" * 40, "on_ref": [sha]})


# ------------------------------------------------------------- locating

def test_find_beside_state(repo):
    d, sf = put(repo, "21", rec(head(repo)), state={"work_number": "21", "stage": "plan"})
    assert S.find(str(repo), 21, str(sf)) == (str(d / "STOP.json"), None)


def test_find_by_work_number_without_state(repo):
    d, _ = put(repo, "0099", rec(head(repo)))
    assert S.find(str(repo), 99) == (str(d / "STOP.json"), None)


def test_find_missing_ambiguous_archive_tmp(repo):
    assert S.find(str(repo), 5) == (None, "missing")
    arch = repo / "plans" / "archive" / "5-Old"
    arch.mkdir(parents=True)
    (arch / "STOP.json").write_text("{}", encoding="utf-8")
    tmpd = repo / "plans" / "5-New"
    tmpd.mkdir()
    (tmpd / "STOP.json.tmp").write_text("{}", encoding="utf-8")
    assert S.find(str(repo), 5) == (None, "missing")
    put(repo, "5", rec("0" * 40), name="A")
    put(repo, "5", rec("0" * 40), name="B")
    assert S.find(str(repo), 5) == (None, "ambiguous")


def test_state_without_stop_is_missing(repo):
    _, sf = put(repo, "7", rec(head(repo)), state={"stage": "plan"})
    os.remove(os.path.join(os.path.dirname(sf), "STOP.json"))
    assert S.find(str(repo), 7, str(sf)) == (None, "missing")


# ------------------------------------------------------------- staleness

def test_fresh_record_ok(repo):
    _, sf = put(repo, "1", rec(head(repo)), state={"stage": "plan"})
    r = S.read(str(repo), 1, str(sf), pol=POL, lookup=CODE)
    assert r["status"] == "ok" and r["kind"] == "gate"


def test_commit_not_head_is_stale(repo):
    put(repo, "1", rec("f" * 40))
    r = S.read(str(repo), 1, pol=POL, lookup=CODE)
    assert r["status"] == "unknown" and r["why"] == "stale: commit is not HEAD"


def test_stage_behind_state_is_stale_next_stage_is_fine(repo):
    _, sf = put(repo, "1", rec(head(repo), stage="plan"), state={"stage": "implementing"})
    assert S.read(str(repo), 1, str(sf), pol=POL, lookup=CODE)["why"].startswith("stale: stage plan is behind")
    _, sf = put(repo, "2", rec(head(repo), stage="review_gate", needs="user"), state={"stage": "staging"})
    assert S.read(str(repo), 2, str(sf), pol=POL, lookup=CODE)["status"] == "ok"
    _, sf = put(repo, "3", rec(head(repo), stage="plan"), state={"stage": "refine", "handoff": {"next_stage": "plan"}})
    assert S.read(str(repo), 3, str(sf), pol=POL, lookup=CODE)["status"] == "ok"


def test_pr_mismatch_is_stale(repo):
    _, sf = put(repo, "1", rec(head(repo), stage="review_gate", pr_url="https://github.com/r/t/pull/2"),
                state={"stage": "review_gate", "pr_url": "https://github.com/r/t/pull/1"})
    assert S.read(str(repo), 1, str(sf), pol=POL, lookup=CODE)["why"] == "stale: pr_url differs from state"


def test_done_needs_merged_sha_on_origin_main(repo):
    done = rec(head(repo), kind="done", stage="complete", needs="orchestrator", options=[],
               pr_url="https://github.com/r/t/pull/1")
    put(repo, "1", done)
    assert S.read(str(repo), 1, pol=POL, lookup=CODE)["why"].startswith("stale: done not verified")
    sh(repo, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "parking moved on")
    r = S.read(str(repo), 1, pol=POL, lookup=CODE)
    assert r["status"] == "ok" and r["kind"] == "done"  # HEAD moved, but done checks the merged SHA


def test_invalid_json_is_unknown(repo):
    d = repo / "plans" / "1-X"
    d.mkdir(parents=True)
    (d / "STOP.json").write_text("{nope", encoding="utf-8")
    assert S.read(str(repo), 1, pol=POL, lookup=CODE)["why"] == "invalid: JSONDecodeError"


# ------------------------------------------------------------- reclassification

def needs_for(record, lookup=CODE):
    return S.classify_needs(record, 1, POL, lookup)


def test_routine_plan_gate_goes_to_orchestrator():
    assert needs_for(rec("0" * 40)) == ("orchestrator", "routine plan gate")


def test_plan_gate_naming_design_or_scope_stays_with_user():
    assert needs_for(rec("0" * 40, summary="Approve the plan; it changes scope to include deployment."))[0] == "user"
    assert needs_for(rec("0" * 40, options=[{"label": "Pick look A", "recommended": True}]))[0] == "user"


def test_plan_gate_on_design_tags_stays_with_user():
    assert needs_for(rec("0" * 40), VISUAL) == ("user", "task is visual work")


def test_unknown_tags_stay_with_user():
    assert needs_for(rec("0" * 40), UNKNOWN)[0] == "user"


@pytest.mark.parametrize("over", [
    {"kind": "question"},
    {"kind": "blocked"},
    {"stage": "review_gate"},
    {"stage": "sequencing"},
])
def test_only_plan_gates_move(over):
    assert needs_for(rec("0" * 40, **over)) == ("user", None)


def test_never_moves_toward_user():
    assert needs_for(rec("0" * 40, needs="orchestrator"), VISUAL) == ("orchestrator", None)


def test_reclassify_switch_off():
    pol = copy.deepcopy(POL)
    pol["stops"]["reclassify_plan_gates"] = False
    assert S.classify_needs(rec("0" * 40), 1, pol, CODE) == ("user", None)


# ------------------------------------------------------------- output

def test_fragment_shows_original_needs_and_cleans_summary(repo):
    put(repo, "1", rec(head(repo), summary='Approve "the" plan\nnow'))
    r = S.read(str(repo), 1, pol=POL, lookup=CODE)
    assert S.fragment(r) == "stop=gate needs=orchestrator was=user \"Approve 'the' plan now\""


def test_scrape_fallback(repo):
    pane = "working…\nRESULT #1 done\nAwaiting user: pick \"A\" or B\n? for shortcuts"
    r = S.read(str(repo), 1, pane=pane, pol=POL, lookup=CODE)
    assert S.fragment(r) == "stop=unknown(missing) scrape=\"Awaiting user: pick 'A' or B\""


def test_cli_writes_board_record_and_never_crashes(repo, tmp_path):
    put(repo, "1", rec(head(repo)))
    out = tmp_path / "wt.stop"
    env = {**os.environ, "ROUTE_NO_TASKS": "1", "ORCH_STATE": str(tmp_path)}
    (tmp_path / "route_cache.json").write_text(json.dumps({"1": {"tags": ["project", "bug"], "title": "fix"}}), encoding="utf-8")
    p = subprocess.run([sys.executable, os.path.join(SCRIPTS, "stop.py"), "read", str(repo), "1", "--out", str(out)],
                       input="", capture_output=True, text=True, encoding="utf-8", env=env)
    assert p.stdout.startswith("stop=gate needs=orchestrator was=user")
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "ok"
    bad = subprocess.run([sys.executable, os.path.join(SCRIPTS, "stop.py"), "read", "/nonexistent", "x"],
                         input="", capture_output=True, text=True, encoding="utf-8", env=env)
    assert bad.returncode == 0 and bad.stdout.startswith("stop=unknown(")


@pytest.mark.parametrize("err", [PermissionError(13, "sharing violation"), FileNotFoundError(2, "deleted")])
def test_locked_or_vanished_stop_file_reads_as_missing(repo, monkeypatch, err):
    put(repo, "1", rec(head(repo)))

    def gone(path, **kw):
        raise err
    monkeypatch.setattr(S.portable, "read_json", gone)
    r = S.read(str(repo), 1, pol=POL, lookup=CODE)
    assert S.fragment(r) == "stop=unknown(missing)"


def test_board_record_write_failure_is_quiet(tmp_path, monkeypatch):
    out = tmp_path / "wt.stop"
    out.write_text("old", encoding="utf-8")

    def held(src, dst, **kw):
        raise PermissionError(13, "board.py has it open")
    monkeypatch.setattr(S.portable, "replace", held)
    S.write_out(str(out), {"status": "unknown"})
    assert out.read_text(encoding="utf-8") == "old" and not list(tmp_path.glob("*.tmp"))


def test_board_record_temp_names_do_not_collide(tmp_path):
    out = tmp_path / "wt.stop"
    S.write_out(str(out), {"n": 1})
    S.write_out(str(out), {"n": 2})
    assert json.loads(out.read_text(encoding="utf-8")) == {"n": 2} and not list(tmp_path.glob("*.tmp"))


@pytest.mark.skipif(not S.portable.WINDOWS, reason="only Windows refuses to replace an open file")
def test_cli_reports_the_stop_while_the_board_holds_its_record(repo, tmp_path):
    put(repo, "1", rec(head(repo)))
    out = tmp_path / "wt.stop"
    out.write_text("old", encoding="utf-8")
    env = {**os.environ, "ROUTE_NO_TASKS": "1", "ORCH_STATE": str(tmp_path)}
    (tmp_path / "route_cache.json").write_text(json.dumps({"1": {"tags": ["project", "bug"], "title": "fix"}}), encoding="utf-8")
    with open(out, encoding="utf-8"):  # board.py mid-read for longer than the retries
        p = subprocess.run([sys.executable, os.path.join(SCRIPTS, "stop.py"), "read", str(repo), "1", "--out", str(out)],
                           input="", capture_output=True, text=True, encoding="utf-8", env=env)
    assert p.returncode == 0 and p.stdout.startswith("stop=gate needs=orchestrator was=user"), p.stdout
    assert out.read_text(encoding="utf-8") == "old" and not list(tmp_path.glob("*.tmp"))
