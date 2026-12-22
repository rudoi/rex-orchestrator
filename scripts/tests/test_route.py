"""Tests for route.py / route_replay.py. Run: uv run --with pytest pytest scripts/tests -q"""
import copy
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
import ledger as L  # noqa: E402
import route as R  # noqa: E402
import route_replay as RR  # noqa: E402

AT = datetime(2000, 1, 16, 12, 0, tzinfo=timezone.utc)
RESET = AT + timedelta(days=3.5)  # half the week elapsed
BASE_POLICY = R.load_policy(os.path.join(os.path.dirname(SCRIPTS), "policy.json"))


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def quota(at=AT - timedelta(hours=1), claude=40, codex=40, agy=40, reset=RESET, **extra):
    q = {"ev": "quota", "claude": claude, "codex": codex, "agy": agy, "ts": iso(at)}
    for p in ("claude", "codex", "agy"):
        q[f"{p}_reset"] = reset.isoformat()
    q.update(extra)
    return q


def policy(**over):
    """Real policy with only the always-on preferences, so formula tests aren't steered by dated entries."""
    pol = copy.deepcopy(BASE_POLICY)
    pol["preferences"] = [p for p in pol["preferences"] if p["kind"] == "require"] + over.pop("prefs", [])
    for k, v in over.items():
        pol[k] = v
    return pol


def lookup_from(d):
    return lambda task: d.get(task)


def cand(r, p):
    return next(c for c in r["candidates"] if c["provider"] == p)


TAGS = ["project", "bug"]


# ------------------------------------------------------------- hard rules

@pytest.mark.parametrize("stage", ["staging", "pr_open", "review_gate", "finalization"])
def test_agy_never_runs_late_stages(stage):
    r = R.route(1, stage, TAGS, "", [quota()], policy(), at=AT)
    assert not cand(r, "agy")["eligible"]
    assert r["provider"] != "agy"


def test_review_gate_goes_to_claude():
    r = R.route(1, "review_gate", TAGS, "", [quota()], policy(), at=AT)
    assert r["provider"] == "claude"
    assert [c["provider"] for c in r["candidates"] if c["eligible"]] == ["claude"]


def test_design_judgment_plan_goes_to_claude():
    r = R.route(1, "plan", ["project", "vfx"], "rework the settings look", [quota()], policy(), at=AT)
    assert r["provider"] == "claude" and r["bucket"] == "visual"
    assert "design-judgment plan" in r["reason"]


def test_bug_tag_makes_visual_work_code():
    bucket, _, src = R.classify(["project", "bug", "vfx"], "", BASE_POLICY)
    assert (bucket, src) == ("code", "tags")
    r = R.route(1, "plan", ["project", "bug", "vfx"], "restyle", [quota()], policy(), at=AT)
    assert cand(r, "codex")["eligible"]  # the title word doesn't override tags


def test_untagged_design_words_force_claude_plan():
    r = R.route(1, "plan", ["project"], "pick the new settings look", [quota()], policy(), at=AT)
    assert r["provider"] == "claude"


def test_repository_routing_accepts_arbitrary_tags():
    result = R.route(1, "implementing", ["custom", "bug"], "", [quota()], policy(), at=AT)
    assert result["provider"] is not None
    assert result["bucket"] == "code"


def test_untagged_work_can_be_routed():
    result = R.route(1, "implementing", [], "fix parser", [quota()], policy(), at=AT)
    assert result["provider"] is not None


def test_fable_is_refused_in_policy():
    pol = copy.deepcopy(BASE_POLICY)
    pol["models"]["claude"]["model"] = "fable"
    with pytest.raises(R.PolicyError):
        R.validate_policy(pol)


def test_hard_cap_excludes():
    r = R.route(1, "review_gate", TAGS, "", [quota(claude=97)], policy(), at=AT)
    assert not cand(r, "claude")["eligible"] and "hard cap" in cand(r, "claude")["excluded_by"][0]
    assert r["provider"] is None and "no provider is eligible" in r["escalate_why"]


def test_reserve_only_for_designated_stages():
    q = [quota(claude=89.5)]  # + ~1% burn crosses the 90% reserve line
    impl = R.route(1, "implementing", ["project", "dialogue"], "", q, policy(), at=AT)  # prose implementing requires claude
    assert not cand(impl, "claude")["eligible"] and "reserve" in cand(impl, "claude")["excluded_by"][0]
    gate = R.route(1, "review_gate", TAGS, "", q, policy(), at=AT)
    assert gate["provider"] == "claude"


def test_agy_five_hour_window():
    full = [quota(agy_5h=96, agy_5h_reset=iso(AT + timedelta(hours=2)))]
    r = R.route(1, "implementing", TAGS, "", full, policy(), at=AT)
    assert not cand(r, "agy")["eligible"]
    rolled = [quota(agy_5h=96, agy_5h_reset=iso(AT - timedelta(minutes=5)))]
    r = R.route(1, "implementing", TAGS, "", rolled, policy(), at=AT)
    assert cand(r, "agy")["eligible"]


def test_effort_floor():
    pol = policy()
    pol["models"]["codex"]["effort"] = {"default": "medium"}
    pol["models"]["codex"].pop("by_stage", None)
    m = pol["models"]["codex"]["model"]
    assert R.pick_effort("codex", "plan", pol) == (m, "high")
    assert R.pick_effort("codex", "implementing", pol) == (m, "medium")


def test_by_stage_model():
    pol = policy()
    pol["models"]["claude"]["by_stage"] = {"implementing": {"model": "sonnet", "effort": "medium"},
                                           "plan": {"model": "sonnet", "effort": "low"}}
    assert R.pick_effort("claude", "implementing", pol) == ("sonnet", "medium")
    assert R.pick_effort("claude", "plan", pol) == ("sonnet", "high")   # effort floor still wins
    assert R.pick_effort("claude", "refine", pol)[0] == pol["models"]["claude"]["model"]


# ------------------------------------------------------------- policy as data

def test_supersession_follows_effective_dates():
    pol = BASE_POLICY
    ids = lambda t: {p["id"] for p in R.active_prefs(pol, t)}
    t_p4 = datetime(2000, 1, 13, 2, 0, tzinfo=timezone.utc)
    t_p5 = datetime(2000, 1, 13, 4, 0, tzinfo=timezone.utc)
    assert "P4-one-in-three-codex" in ids(t_p4) and "P2a-neon-implementing-default" not in ids(t_p4)
    assert "P5a-codex-default-code" not in ids(t_p4)
    assert "P5a-codex-default-code" in ids(t_p5) and "P4-one-in-three-codex" not in ids(t_p5)
    assert "P2a-neon-implementing-default" in ids(datetime(2000, 1, 12, 21, 0, tzinfo=timezone.utc))


def test_expired_entry_drops_out():
    pol = policy(prefs=[{"id": "X", "effective": "2000-01-01T00:00:00Z", "expires": "2000-01-10T00:00:00Z",
                         "kind": "prefer", "provider": "agy", "bias": 0.5, "scope": {"stages": "*", "buckets": "*"}}])
    assert "X" not in {p["id"] for p in R.active_prefs(pol, AT)}


def test_unknown_supersedes_rejected():
    pol = copy.deepcopy(BASE_POLICY)
    pol["preferences"][0]["supersedes"] = ["nope"]
    with pytest.raises(R.PolicyError):
        R.validate_policy(pol)


def test_policy_conflict_escalates():
    pol = policy(prefs=[{"id": "Rx", "effective": "2000-01-01T00:00:00Z", "kind": "require", "provider": "codex",
                         "scope": {"stages": ["refine"], "buckets": "*"}}])
    r = R.route(1, "refine", TAGS, "", [quota()], pol, at=AT)
    assert r["escalate"] and any("policy conflict" in w for w in r["escalate_why"])


def test_prefer_bias_moves_pick():
    base = R.route(1, "implementing", TAGS, "", [quota()], policy(), at=AT)
    tilt = {"id": "T", "effective": "2000-01-01T00:00:00Z", "kind": "prefer", "provider": "agy", "bias": 0.5,
            "scope": {"stages": ["implementing"], "buckets": ["code"]}}
    r = R.route(1, "implementing", TAGS, "", [quota()], policy(prefs=[tilt]), at=AT)
    assert r["provider"] == "agy" and "T" in r["policy_ids"]
    assert cand(r, "agy")["utility"] == pytest.approx(cand(base, "agy")["utility"] + 0.5, abs=1e-3)


# ------------------------------------------------------------- pacing

def pen(pol, p, used, b, e):
    T = pol["pacing"]["target_end_pct"] / 100
    o0, o1 = max(0, used - e * T), max(0, used + b - e * T)
    return pol["pacing"]["lambda"][p] * (o1 ** 2 - o0 ** 2)


def test_no_penalty_under_pace():
    r = R.route(1, "implementing", TAGS, "", [quota(codex=10)], policy(), at=AT)
    assert cand(r, "codex")["pace_pen"] == 0


def test_penalty_is_incremental_overspend_only():
    pol = policy()
    r = R.route(1, "implementing", TAGS, "", [quota(codex=60)], pol, at=AT)
    c = cand(r, "codex")
    want = pen(pol, "codex", 0.60, c["burn_pct"] / 100, 0.5)
    assert c["pace_pen"] == pytest.approx(want, abs=1e-3)
    # the same overspend charged in full would be far larger: we only charge what this stage adds
    T = pol["pacing"]["target_end_pct"] / 100
    assert c["pace_pen"] < pol["pacing"]["lambda"]["codex"] * (0.60 + c["burn_pct"] / 100 - 0.5 * T) ** 2


def test_crossing_the_line_charges_only_the_part_above_it():
    pol = policy()
    T = pol["pacing"]["target_end_pct"] / 100
    used = 0.5 * T - 0.002  # just under pace; this stage's burn tips it over
    r = R.route(1, "implementing", TAGS, "", [quota(codex=used * 100)], pol, at=AT)
    c = cand(r, "codex")
    b = c["burn_pct"] / 100
    assert c["pace_pen"] == pytest.approx(pol["pacing"]["lambda"]["codex"] * (used + b - 0.5 * T) ** 2, abs=1e-3)


def run_events(task, wt, provider, stage, start):
    return [{"ev": "stage", "task": task, "wt": wt, "from": "plan", "to": stage, "provider": provider, "ts": iso(start)}]


def test_live_runs_count_as_reserved():
    q = quota(codex=40)
    live = run_events(7, "worker-b", "codex", "implementing", AT - timedelta(minutes=10))  # after the snapshot
    r = R.route(1, "implementing", TAGS, "", [q] + live, policy(), at=AT)
    c = cand(r, "codex")
    assert c["reserved_pct"] == pytest.approx(c["burn_pct"], abs=0.05)  # whole burn: started after snapshot
    assert r["reserved"]["codex"] == ["#7 implementing"]
    early = run_events(7, "worker-b", "codex", "implementing", AT - timedelta(hours=2))  # before the snapshot
    c2 = cand(R.route(1, "implementing", TAGS, "", [q] + early, policy(), at=AT), "codex")
    assert c2["reserved_pct"] == pytest.approx(c["reserved_pct"] / 2, abs=0.05)


def test_reserved_ignores_idle_stale_and_own_task():
    q = quota()
    evs = [q] + run_events(7, "a", "codex", "review_gate", AT - timedelta(minutes=5)) \
        + run_events(8, "b", "codex", "implementing", AT - timedelta(hours=30)) \
        + run_events(1, "c", "codex", "implementing", AT - timedelta(minutes=5))
    r = R.route(1, "testing", TAGS, "", evs, policy(), at=AT)
    assert cand(r, "codex")["reserved_pct"] == 0


def test_burn_learned_from_snapshots():
    t0 = AT - timedelta(hours=10)
    evs = [quota(at=t0, codex=10)]
    evs += [{"ev": "stage", "task": 9, "wt": "a", "from": "plan", "to": "implementing", "provider": "codex", "ts": iso(t0 + timedelta(hours=1))},
            {"ev": "stage", "task": 9, "wt": "a", "from": "implementing", "to": "none", "provider": "codex", "ts": iso(t0 + timedelta(hours=3))}]
    evs += [quota(at=t0 + timedelta(hours=4), codex=14)]  # 4% over 2 run-hours
    pol = policy()
    burn = R.burn_model(evs, L.runs(evs), pol, AT)
    assert burn.rate["codex"] == pytest.approx(2.0)
    k, prior = pol["pacing"]["burn_prior_runs"], pol["pacing"]["default_burn_pct"]["codex"]["implementing"]
    assert burn("codex", "implementing") == pytest.approx((1 * 4.0 + k * prior) / (1 + k))
    assert burn("agy", "implementing") == pol["pacing"]["default_burn_pct"]["agy"]["implementing"]


# ------------------------------------------------------------- fit

def note(task, stage, outcome, provider, t, **kw):
    return {"ev": "note", "task": task, "stage": stage, "outcome": outcome, "provider": provider, "ts": iso(t), **kw}


def test_no_data_fit_equals_stage_average():
    pol = policy()
    fit = R.fit_model([], pol)
    f = pol["fit"]
    assert fit("codex", "implementing", "code")[0] == pytest.approx(f["global_prior"])
    assert fit("codex", "implementing", "code")[1] == 0


def test_shrinkage_sparse_vs_dense():
    pol = policy()
    pol["fit"]["priors"] = []
    history = [("codex", "implementing", "code", 1.0, 1.0)] * 30 + [("agy", "implementing", "visual", 1.0, 1.0)] * 10
    before_ = R.fit_model(history, pol)("agy", "implementing", "code")[0]
    p1, n1 = R.fit_model(history + [("agy", "implementing", "code", 0.0, 1.0)], pol)("agy", "implementing", "code")
    assert n1 == 1 and before_ - 0.15 < p1 < before_  # one failure nudges, doesn't sink
    many = [("agy", "implementing", "code", 0.0, 1.0)] * 40 + [("codex", "implementing", "code", 1.0, 1.0)] * 40
    dense = R.fit_model(many, pol)
    assert dense("agy", "implementing", "code")[0] < 0.25
    assert dense("codex", "implementing", "code")[0] > 0.8


def test_parent_levels_leave_out_the_child():
    pol = policy()
    pol["fit"]["priors"] = []
    f = pol["fit"]
    fit = R.fit_model([("codex", "plan", "code", 1.0, 1.0)] * 30, pol)
    # agy has no data: its plan estimate comes from codex's record via the stage average, not from nowhere
    assert fit("agy", "plan", "code")[0] > f["global_prior"]
    # codex's own 30 successes are not also its prior: one failure in another bucket shows up
    fit2 = R.fit_model([("codex", "plan", "code", 1.0, 1.0)] * 30 + [("codex", "plan", "docs", 0.0, 1.0)] * 5, pol)
    assert fit2("codex", "plan", "docs")[0] < fit2("codex", "plan", "code")[0] - 0.2


def test_sparse_cell_borrows_from_provider_stage():
    pol = policy()
    pol["fit"]["priors"] = []
    obs = [("agy", "implementing", "code", 0.0, 1.0)] * 20
    fit = R.fit_model(obs, pol)
    assert fit("agy", "implementing", "timing")[0] < fit("codex", "implementing", "timing")[0]


def test_note_scores():
    pol = BASE_POLICY
    assert R.note_score({"outcome": "merged"}, pol) == 1.0
    assert R.note_score({"outcome": "sent_back"}, pol) == 0.0
    assert R.note_score({"outcome": "info"}, pol) is None
    assert R.note_score({"outcome": "accepted", "friction": "redo"}, pol) == 0.5
    assert R.note_score({"outcome": "accepted", "quality": 2}, pol) == 0.0


def test_notes_and_reopens_feed_fit_but_not_parking():
    t = AT - timedelta(hours=5)
    evs = [{"ev": "stage", "task": 5, "wt": "a", "from": "none", "to": "implementing", "provider": "agy", "ts": iso(t)},
           {"ev": "stage", "task": 5, "wt": "a", "from": "implementing", "to": "review_gate", "provider": "agy", "ts": iso(t + timedelta(hours=1))},
           {"ev": "stage", "task": 5, "wt": "a", "from": "review_gate", "to": "implementing", "provider": "agy", "ts": iso(t + timedelta(hours=2))},
           {"ev": "stage", "task": 5, "wt": "a", "from": "implementing", "to": "none", "provider": "agy", "ts": iso(t + timedelta(hours=3))},
           {"ev": "stage", "task": 6, "wt": "a", "from": "none", "to": "plan", "provider": "codex", "ts": iso(t + timedelta(hours=3.5))},
           {"ev": "stage", "task": 6, "wt": "a", "from": "plan", "to": "none", "provider": "codex", "ts": iso(t + timedelta(hours=4))},
           note(5, "implementing", "merged", "agy", t + timedelta(hours=3))]
    obs = R.observations(evs, L.runs(evs), lookup_from({5: {"tags": TAGS, "title": ""}}), BASE_POLICY)
    assert ("agy", "implementing", "code", 0.0, BASE_POLICY["outcomes"]["reopen_weight"]) in obs
    assert ("agy", "implementing", "code", 1.0, 1.0) in obs
    assert not [o for o in obs if o[1] == "none"]


def test_note_without_provider_attributed_to_run():
    t = AT - timedelta(hours=2)
    evs = [{"ev": "stage", "task": 5, "wt": "a", "from": "plan", "to": "implementing", "provider": "codex", "ts": iso(t)},
           {"ev": "note", "task": 5, "stage": "implementing", "outcome": "accepted", "ts": iso(t + timedelta(hours=1))}]
    assert R.note_provider(evs[1], L.runs(evs), evs) == "codex"


def test_continuity_bonus_for_same_agent_stages():
    t = AT - timedelta(hours=2)
    evs = [quota()] + run_events(1, "a", "codex", "implementing", t)
    r = R.route(1, "testing", TAGS, "", evs, policy(), at=AT)
    assert r["prev_provider"] == "codex"
    assert cand(r, "codex")["continuity"] == BASE_POLICY["continuity_bonus"]
    assert cand(r, "agy")["continuity"] == 0


# ------------------------------------------------------------- escalation

def test_margin_escalates():
    pol = policy()
    pol["escalation"]["margin"] = 5.0
    r = R.route(1, "implementing", TAGS, "", [quota()], pol, at=AT)
    assert r["escalate"] and any("within margin" in w for w in r["escalate_why"])
    assert r["provider"] is not None  # still says what it would pick


def test_clear_winner_no_escalation():
    tilt = {"id": "T", "effective": "2000-01-01T00:00:00Z", "kind": "prefer", "provider": "codex", "bias": 0.5,
            "scope": {"stages": "*", "buckets": "*"}}
    r = R.route(1, "implementing", TAGS, "", [quota()], policy(prefs=[tilt]), at=AT)
    assert r["provider"] == "codex" and not r["escalate"]


def test_stale_quota_escalates():
    old = quota(at=AT - timedelta(hours=10))
    r = R.route(1, "implementing", TAGS, "", [old], policy(), at=AT)
    assert r["escalate"] and any("stale quota" in w for w in r["escalate_why"])


def test_per_provider_read_time_wins_over_snapshot_time():
    q = quota(at=AT - timedelta(minutes=30), claude_read=iso(AT - timedelta(hours=9)),
              codex_read=iso(AT - timedelta(minutes=30)), agy_read=iso(AT - timedelta(minutes=30)))
    st = R.quota_state(q, AT, BASE_POLICY)
    assert st["claude"]["stale"] and not st["codex"]["stale"]


def test_reset_passed_is_stale_and_zeroed():
    q = quota(reset=AT - timedelta(hours=1))
    st = R.quota_state(q, AT, BASE_POLICY)
    assert st["codex"]["stale"] and st["codex"]["used"] == 0


def test_no_quota_escalates():
    r = R.route(1, "implementing", TAGS, "", [], policy(), at=AT)
    assert r["escalate"] and any("no quota snapshot" in w for w in r["escalate_why"])


def test_unknown_stage_escalates():
    r = R.route(1, "research", TAGS, "", [quota()], policy(), at=AT)
    assert r["escalate"]


def test_future_events_are_invisible():
    later = quota(at=AT + timedelta(hours=1), codex=96)
    r = R.route(1, "implementing", TAGS, "", [quota(), later], policy(), at=AT)
    assert cand(r, "codex")["used_pct"] == 40


def test_reason_and_summary_built_from_inputs():
    r = R.route(42, "implementing", TAGS, "", [quota()], policy(), at=AT)
    assert r["reason"].startswith("implementing/code (from tags)")
    line = R.summary_line(r)
    assert line.startswith(f"route #42 implementing -> {r['provider']} ")


# ------------------------------------------------------------- shadow + replay

@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCH_STATE", str(tmp_path))
    monkeypatch.setenv("ROUTE_NO_TASKS", "1")
    return tmp_path


def write_ledger(path, events):
    with open(path, "w", encoding="utf-8", newline="") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")


def test_shadow_line(state):
    led = state / "ledger.jsonl"
    write_ledger(led, [quota(at=datetime.now(timezone.utc) - timedelta(minutes=10),
                             reset=datetime.now(timezone.utc) + timedelta(days=3))])
    ev = R.shadow(1, "review_gate", "codex", {"model": "x"}, {"tags": "project,bug", "desc": ""}, policy(),
                  R.TagLookup(use_tasks=False))
    assert ev["route"]["provider"] == "claude" and ev["real"]["provider"] == "codex" and ev["agree"] is False
    last = json.loads(led.read_text(encoding="utf-8").splitlines()[-1])
    assert last["ev"] == "shadow" and last["real"]["model"] == "x"


def test_shadow_ignores_lines_at_or_after_before(state):
    led = state / "ledger.jsonl"
    t = datetime.now(timezone.utc)
    write_ledger(led, [quota(at=t - timedelta(minutes=10), reset=t + timedelta(days=3)),
                       quota(at=t + timedelta(seconds=1), codex=99, reset=t + timedelta(days=3))])
    ev = R.shadow(1, "implementing", "codex", {}, {"tags": "project,bug", "desc": "", "before": iso(t)}, policy(),
                  R.TagLookup(use_tasks=False))
    assert ev["route"]["provider"] is not None  # the 99% line came at/after the dispatch: unseen


def test_replay_uses_only_the_past_and_reports_agreement():
    t = AT - timedelta(hours=6)
    evs = [quota(at=t - timedelta(minutes=5), claude=10, codex=10, agy=10, reset=t + timedelta(days=3.5)),
           {"ev": "dispatch", "task": 1, "stage": "review_gate", "provider": "claude", "ts": iso(t)},
           {"ev": "dispatch", "task": 2, "stage": "review_gate", "provider": "codex", "ts": iso(t + timedelta(minutes=1))},
           {"ev": "dispatch", "task": 3, "stage": "research", "provider": "claude", "ts": iso(t + timedelta(minutes=2))},
           # a later snapshot that would exclude claude: must not affect the earlier picks
           quota(at=t + timedelta(hours=1), claude=99, reset=t + timedelta(days=3.5))]
    lk = lookup_from({1: {"tags": TAGS, "title": ""}, 2: {"tags": TAGS, "title": ""}})
    rows, skipped = RR.replay(evs, policy(), lk)
    assert [r["route"] for r in rows] == ["claude", "claude"]
    assert [r["agree"] for r in rows] == [True, False]
    assert skipped == {"research": 1}
    s = RR.summarize(rows)
    assert s["agree"] == 1 and s["n"] == 2 and s["confusion"] == {"claude->claude": 1, "codex->claude": 1}


def test_replay_summarizes_shadow_lines():
    evs = [{"ev": "shadow", "task": 1, "stage": "plan", "real": {"provider": "codex"}, "route": {"provider": "codex"},
            "agree": True, "escalate": False, "ts": iso(AT)},
           {"ev": "shadow", "task": 2, "stage": "plan", "real": {"provider": "claude"}, "route": {"provider": "codex"},
            "agree": False, "escalate": True, "escalate_why": ["x within margin"], "ts": iso(AT)}]
    s = RR.summarize(RR.shadow_rows(evs))
    assert (s["n"], s["agree"], s["escalated"], s["agree_when_not_escalated"]) == (2, 1, 1, 1)


def test_cli_route_and_bad_args(state):
    write_ledger(state / "ledger.jsonl", [quota(at=datetime.now(timezone.utc) - timedelta(minutes=5),
                                                reset=datetime.now(timezone.utc) + timedelta(days=3))])
    out = subprocess.run([sys.executable, os.path.join(SCRIPTS, "route.py"), "1", "review_gate", "--tags", "project,bug"],
                         capture_output=True, text=True, encoding="utf-8", env={**os.environ})
    lines = out.stdout.strip().splitlines()
    assert out.returncode == 0 and json.loads(lines[0])["provider"] == "claude"
    assert lines[1].startswith("route #1 review_gate -> claude opus/high")
    bad = subprocess.run([sys.executable, os.path.join(SCRIPTS, "route.py"), "1"], capture_output=True, text=True, encoding="utf-8")
    assert bad.returncode == 2 and bad.stderr.startswith("usage:")


def test_ledger_kv_keeps_quoted_reason_with_equals():
    assert L.kv(["model=m", "effort=high", "planning >= high; small"]) == {
        "model": "m", "effort": "high", "text": "planning >= high; small"}
    assert L.kv(["claude_read=2000-01-13T05:00:00Z"]) == {"claude_read": "2000-01-13T05:00:00Z"}


# ------------------------------------------------------------- scope tags, opt-in stages and continuity

def with_eligibility(pol, **keys):
    pol["eligibility"] = {**pol.get("eligibility", {}), **keys}
    return pol


def test_required_and_excluded_tags():
    pol = with_eligibility(policy(), required_tags=["project"], excluded_tags=["archive"])
    assert R.route(1, "implementing", TAGS, "", [quota()], pol, at=AT)["provider"]
    for tags in ([], ["bug"], ["project", "archive"]):
        r = R.route(1, "implementing", tags, "", [quota()], pol, at=AT)
        assert r["provider"] is None and r["escalate"]


def test_opt_in_stage_needs_a_scoped_requirement_and_still_checks_caps():
    req = {"id": "docs-only", "kind": "require", "effective": "2000-01-01T00:00:00Z",
           "provider": "agy", "scope": {"stages": ["plan"], "buckets": ["sim"]}}
    pol = with_eligibility(policy(prefs=[req]), opt_in_stages={"agy": ["plan"]})
    sim = ["project", "sim"]
    assert R.route(1, "plan", sim, "", [quota()], pol, at=AT)["provider"] == "agy"
    assert not cand(R.route(1, "plan", TAGS, "", [quota()], pol, at=AT), "agy")["eligible"]
    capped = R.route(1, "plan", sim, "", [quota(agy=98)], pol, at=AT)
    assert capped["provider"] is None and capped["escalate"]


def test_continuity_resolves_close_call_only_with_fresh_headroom():
    pol = policy()
    pol["escalation"]["margin"] = 1
    earlier = run_events(1, "a", "claude", "implementing", AT - timedelta(hours=2))
    # Halfway through an 85% target week. Include this run's burn and any live reservations.
    pol["pacing"]["default_burn_pct"]["claude"]["implementing"] = 0.5

    def decide(q, extra=()):
        return R.route(1, "testing", TAGS, "", earlier + [q] + list(extra), pol, at=AT)

    ok = decide(quota(claude=42))
    assert ok["provider"] == "claude" and not ok["escalate"] and "continuity with room" in ok["reason"]
    assert decide(quota(claude=42.1))["escalate"]
    live = run_events(2, "b", "claude", "implementing", AT - timedelta(minutes=5))
    assert decide(quota(claude=42), live)["escalate"]
    stale = decide(quota(claude=34, codex_read=iso(AT - timedelta(hours=10))))
    assert any("stale quota" in w for w in stale["escalate_why"])
    assert decide(quota(claude=98))["provider"] != "claude"
