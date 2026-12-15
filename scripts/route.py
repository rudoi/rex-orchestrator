#!/usr/bin/env python3
"""Local stage scheduler: pick provider + model + effort for one workflow stage.

  route.sh <task> <stage> [--tags a,b] [--desc TEXT] [--prev PROVIDER] [--at ISO] [--line]
  route.sh shadow <task> <stage> <real_provider> [model=M] [effort=E] [--tags ..] [--desc ..] [--before ISO] [--quiet]

Prints one JSON object on the first line and a one-line summary on the second (--line: summary only).
Tags and description default to the task adapter (tags + title), cached in the state dir.
`shadow` appends an ev=shadow line to the ledger: route.py's pick next to the orchestrator's real one.
ledger.sh dispatch runs it by itself in the background (ROUTE_SHADOW=0 turns that off).

Order of decisions:
  1. Eligibility: configured providers, required and excluded tags, stage rules, opt-in stages,
     quota caps and protected reserves.
  2. Policy (policy.json): require/exclude entries, then prefer biases. Entries apply from their
     `effective` time until an active entry supersedes them.
  3. Score each eligible provider:
       U = fit + policy bias - pace penalty + slack bonus + continuity bonus
     fit:  success rate per (provider, stage group, bucket) from ledger notes and reopened runs,
           shrunk toward the provider's rate on its other buckets in that stage group, which is
           shrunk toward the stage group average over all providers.
     pace: lambda_p * (max(0, u+b-eT)^2 - max(0, u-eT)^2): only the overspend this stage adds.
           u = used% + burn reserved by live runs, b = this stage's estimated burn,
           e = fraction of the provider's week elapsed, T = target end-of-week use.
  4. With fresh quotas, keep an eligible previous provider while its projected use fits the pacing
     target. Otherwise escalate when the top two are within the margin. Stale quota data, no
     eligible provider and out-of-scope tasks always escalate.

Env: ORCH_STATE (state dir), ROUTE_POLICY (policy path), ROUTE_NO_TASKS=1 (skip lookups).
"""
import json
import os
import portable
import re
import config
import tasks
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ledger as L  # noqa: E402

ORCH = os.path.dirname(HERE)
POLICY_PATH = os.path.join(ORCH, "policy.json")
PROVIDERS = ("claude", "codex", "agy")
WORKFLOW_STAGES = [s for s in L.ORDER if s not in ("none", "complete")]
EFFORTS = ["minimal", "low", "medium", "high", "xhigh", "max"]
WEEK = timedelta(days=7)


# ---------------------------------------------------------------- io

def ts(s):
    return L.ts(s) if isinstance(s, str) else s


def iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def state_dir():
    return str(config.load().state_dir)


def ledger_path():
    return os.path.join(state_dir(), "ledger.jsonl")


def load_events(path):
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
                ts(e["ts"])
            except (json.JSONDecodeError, KeyError, ValueError, TypeError):
                continue
            out.append(e)
    return out


def before(events, at):
    return [e for e in events if ts(e["ts"]) < at]


class PolicyError(Exception):
    pass


def load_policy(path=None):
    settings = config.load()
    policy_path = path or settings.routing_policy
    with open(policy_path, encoding="utf-8") as f:
        pol = json.load(f)
    if os.path.abspath(policy_path) == POLICY_PATH:
        aliases = {driver: name for name, driver in settings.providers.items() if driver in config.DRIVERS}
        # The bundled policy uses the built-in names. Rename its keys and references
        # together so user aliases work with the default policy immediately.
        def rename(value):
            if isinstance(value, dict):
                return {aliases.get(k, k): rename(v) for k, v in value.items()}
            if isinstance(value, list):
                return [rename(v) for v in value]
            return aliases.get(value, value) if isinstance(value, str) else value
        pol = rename(pol)
    validate_policy(pol)
    return pol


def validate_policy(pol):
    blocked_models = pol.get("excluded_models", [])
    for model in pol["models"].values():
        variants = [model, *model.get("by_stage", {}).values()]
        for variant in variants:
            name = variant.get("model", "").casefold()
            if any(blocked.casefold() in name for blocked in blocked_models):
                raise PolicyError(f"policy excludes model {name}")
    ids = [p["id"] for p in pol.get("preferences", [])]
    if len(ids) != len(set(ids)):
        raise PolicyError("duplicate preference ids in policy.json")
    for p in pol.get("preferences", []):
        for s in p.get("supersedes", []):
            if s not in ids:
                raise PolicyError(f"{p['id']} supersedes unknown id {s}")
        ts(p["effective"])


class TagLookup:
    """Task id -> {"tags": [...], "title": str} from the task adapter, cached as JSON in the state dir."""

    def __init__(self, cache_path=None, use_tasks=None):
        self.path = cache_path or os.path.join(state_dir(), "route_cache.json")
        self.use = use_tasks if use_tasks is not None else os.environ.get("ROUTE_NO_TASKS") != "1"
        try:
            with open(self.path, encoding="utf-8") as f:
                self.cache = json.load(f)
        except (OSError, json.JSONDecodeError):
            self.cache = {}
        self.dirty = False

    def __call__(self, task):
        key = str(task)
        if key in self.cache:
            return self.cache[key]
        if not self.use:
            return None
        try:
            d = tasks.read("show", key)
            info = {"tags": d.get("tags") or [], "title": d.get("title") or ""}
        except Exception:
            return None
        self.cache[key] = info
        self.dirty = True
        return info

    def save(self):
        if self.dirty:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                json.dump(self.cache, f, indent=0, sort_keys=True)
            portable.replace(tmp, self.path)
            self.dirty = False


# ---------------------------------------------------------------- features

def words(text):
    return set(re.findall(r"[a-z0-9_\-]+", (text or "").lower()))


def classify(tags, desc, pol):
    """Primary bucket + all matched buckets. Tags are curated, so they decide when they match;
    the description only fills in when no tag lands in a bucket."""
    cfg = pol["buckets"]
    tagset = {t.lower() for t in tags or []}
    def match(ws):
        return [b for b in cfg["priority"] if ws & set(cfg["keywords"].get(b, []))]
    for t, b in cfg.get("override_tags", {}).items():
        if t in tagset:
            return b, [b] + [x for x in match(tagset) if x != b], "tags"
    found = match(tagset)
    src = "tags"
    if not found:
        found = match(words(desc))
        src = "desc"
    bucket = found[0] if found else "general"
    return bucket, found, (src if found else "none")


def stage_group(stage, pol):
    return pol["stage_groups"].get(stage, stage)


# ---------------------------------------------------------------- policy

def active_prefs(pol, at):
    live = [p for p in pol.get("preferences", []) if ts(p["effective"]) <= at
            and (not p.get("expires") or ts(p["expires"]) > at)]
    dead = {s for p in live for s in p.get("supersedes", [])}
    return [p for p in live if p["id"] not in dead]


def in_scope(pref, stage, bucket):
    sc = pref.get("scope", {})
    st, bk = sc.get("stages", "*"), sc.get("buckets", "*")
    return (st == "*" or stage in st) and (bk == "*" or bucket in bk)


# ---------------------------------------------------------------- quota

def latest_quota(events):
    qs = [e for e in events if e.get("ev") == "quota"]
    return qs[-1] if qs else None


def quota_state(q, at, pol):
    """Per provider: used fraction, elapsed fraction, staleness. Missing data counts as stale."""
    out = {}
    stale_h = pol["escalation"]["stale_hours"]
    for p in pol["models"]:
        s = {"used": 0.0, "elapsed": 0.0, "stale": True, "why": "no quota snapshot", "five_h": None}
        if q and p in q:
            read = ts(q.get(f"{p}_read") or q["ts"])
            age = (at - read).total_seconds() / 3600
            s.update(used=float(q[p]) / 100, read_age_h=round(age, 1), stale=False, why="")
            if age > stale_h.get(p, 6):
                s.update(stale=True, why=f"{p} quota read {age:.0f}h ago")
            reset = q.get(f"{p}_reset")
            if reset:
                left = ts(reset) - at
                if left.total_seconds() <= 0:  # week rolled over since the read: the number is last week's
                    s.update(used=0.0, elapsed=min(1.0, -left / WEEK), stale=True, why=f"{p} weekly reset passed since the read")
                else:
                    s["elapsed"] = max(0.0, min(1.0, 1 - left / WEEK))
            else:
                s.update(stale=True, why=f"{p} has no reset time")
            if f"{p}_5h" in q:
                r5 = q.get(f"{p}_5h_reset")
                live5 = not r5 or ts(r5) > at
                s["five_h"] = float(q[f"{p}_5h"]) if live5 else 0.0
        out[p] = s
    return out


def run_hours(r, end_default):
    end = r["end"] or end_default
    return max(0.0, (end - r["start"]).total_seconds() / 3600)


def busy_runs(rs, pol):
    idle = set(pol["pacing"]["idle_stages"])
    return [r for r in rs if r["provider"] in pol["models"] and r["stage"] not in idle]


def burn_model(events, rs, pol, at):
    """Estimated weekly-% burn of one stage run per (provider, stage group).
    rate = quota delta between consecutive snapshots / provider run-hours in that window;
    burn = rate * median run duration, shrunk toward policy defaults by burn_prior_runs."""
    pc = pol["pacing"]
    cap = pc["max_run_hours"]
    busy = busy_runs(rs, pol)
    qs = [e for e in events if e.get("ev") == "quota"]
    rate = {}
    for p in pol["models"]:
        num = den = 0.0
        for a, b in zip(qs, qs[1:]):
            if p not in a or p not in b or a.get(f"{p}_reset") != b.get(f"{p}_reset"):
                continue
            d = float(b[p]) - float(a[p])
            if d < 0:
                continue
            t0, t1 = ts(a["ts"]), ts(b["ts"])
            hrs = 0.0
            for r in busy:
                if r["provider"] != p:
                    continue
                s, e = max(r["start"], t0), min(r["end"] or at, t1, r["start"] + timedelta(hours=cap))
                hrs += max(0.0, (e - s).total_seconds() / 3600)
            if hrs > 0:
                num, den = num + d, den + hrs
        rate[p] = num / den if den > 0 else None
    durs = defaultdict(list)
    for r in busy:
        if r["end"]:
            durs[(r["provider"], stage_group(r["stage"], pol))].append(min(cap, run_hours(r, at)))
    k = pc["burn_prior_runs"]
    defaults = pc["default_burn_pct"]

    def burn(p, stage):
        g = stage_group(stage, pol)
        prior = defaults.get(p, {}).get(g, 1.5)
        ds = durs.get((p, g), [])
        if rate.get(p) is None or not ds:
            return prior
        learned = rate[p] * median(ds)
        return (len(ds) * learned + k * prior) / (len(ds) + k)
    burn.rate = rate
    return burn


def reserved(rs, at, q_ts, burn, exclude_task, pol):
    """Weekly % already promised to runs that are live (dispatched, not finished). A run that started
    after the snapshot counts its whole estimated burn; one already running at the snapshot, half."""
    pc = pol["pacing"]
    max_age = timedelta(hours=pc["reserved_max_age_hours"])
    out = defaultdict(float)
    detail = defaultdict(list)
    for r in busy_runs(rs, pol):
        if r["end"] is not None or r["task"] == exclude_task or at - r["start"] > max_age:
            continue
        share = 1.0 if (q_ts is None or r["start"] >= q_ts) else 0.5
        amt = burn(r["provider"], r["stage"]) * share
        out[r["provider"]] += amt
        detail[r["provider"]].append(f"#{r['task']} {r['stage']}")
    return out, detail


# ---------------------------------------------------------------- fit

def note_provider(n, rs, events, providers=PROVIDERS):
    if n.get("provider") in providers:
        return n["provider"]
    t, stage = ts(n["ts"]), n.get("stage")
    cands = [r for r in rs if r["task"] == n["task"] and (stage is None or r["stage"] == stage) and r["start"] <= t
             and r["provider"] in providers]
    if cands:
        return cands[-1]["provider"]
    ds = [d for d in events if d.get("ev") == "dispatch" and d.get("task") == n["task"]
          and (stage is None or d.get("stage") == stage) and ts(d["ts"]) <= t]
    return ds[-1]["provider"] if ds else None


def note_score(n, pol):
    """1 success, 0 failure, None not an outcome."""
    oc = pol["outcomes"]
    o = str(n.get("outcome", "")).lower()
    if o in oc["success"]:
        s = 1.0
    elif o in oc["failure"]:
        s = 0.0
    else:
        return None
    q = n.get("quality")
    if isinstance(q, int) and q <= oc["low_quality_max"]:
        s = 0.0
    s = max(0.0, s - oc["friction_penalty"].get(str(n.get("friction", "")).lower(), 0.0))
    return s


def observations(events, rs, lookup, pol):
    """(provider, stage group, bucket, score, weight) from notes and reopened runs."""
    obs = []
    bucket_of = {}

    def bucket(task):
        if task not in bucket_of:
            info = lookup(task) if lookup else None
            bucket_of[task] = classify(info["tags"], info["title"], pol)[0] if info else "general"
        return bucket_of[task]
    for n in events:
        if n.get("ev") != "note" or not n.get("stage") or not isinstance(n.get("task"), int):
            continue
        s = note_score(n, pol)
        if s is None:
            continue
        p = note_provider(n, rs, events, pol["models"])
        if p in pol["models"]:
            obs.append((p, stage_group(n["stage"], pol), bucket(n["task"]), s, 1.0))
    w = pol["outcomes"]["reopen_weight"]
    for r in rs:
        if r.get("reopened_by") and r["provider"] in pol["models"]:
            obs.append((r["provider"], stage_group(r["stage"], pol), bucket(r["task"]), 0.0, w))
    return obs


def fit_model(obs, pol):
    f = pol["fit"]
    S = defaultdict(float)
    N = defaultdict(float)
    for p, g, b, s, w in obs:
        for key in (("all",), ("g", g), ("pg", p, g), ("pgb", p, g, b)):
            S[key] += s * w
            N[key] += w
    p_glob = (S[("all",)] + f["global_weight"] * f["global_prior"]) / (N[("all",)] + f["global_weight"])

    def fit(p, stage_grp, bucket):
        # The provider level leaves out this bucket's own runs, so the cell's data isn't also its prior.
        # The stage average is everyone's (a provider with no data starts from how the stage goes).
        g, pg, pgb = ("g", stage_grp), ("pg", p, stage_grp), ("pgb", p, stage_grp, bucket)
        p_stage = (S[g] + f["stage_weight"] * p_glob) / (N[g] + f["stage_weight"])
        p_pg = (S[pg] - S[pgb] + f["provider_weight"] * p_stage) / (N[pg] - N[pgb] + f["provider_weight"])
        num, den = S[pgb], N[pgb]
        n = den
        for pr in f.get("priors", []):
            if pr["provider"] == p and pr["stage_group"] == stage_grp and pr["bucket"] in ("*", bucket):
                num += pr["weight"] * pr["p"]
                den += pr["weight"]
        m = f["provider_weight"]
        return (num + m * p_pg) / (den + m), n
    return fit


# ---------------------------------------------------------------- route

def prev_provider(task, stage, rs, events, providers=PROVIDERS):
    """Provider of the task's latest run (or dispatch) for a different stage."""
    for r in reversed(rs):
        if r["task"] == task and r["stage"] != stage and r["stage"] not in ("none", "complete") and r["provider"] in providers:
            return r["provider"]
    for d in reversed([e for e in events if e.get("ev") == "dispatch" and e.get("task") == task]):
        if d.get("stage") != stage and d.get("provider") in providers:
            return d["provider"]
    return None


def pick_effort(p, stage, pol):
    m = pol["models"][p]
    stage_model = m.get("by_stage", {}).get(stage)  # optional {"model": .., "effort": ..} per stage
    if stage_model:
        m = {**m, "model": stage_model.get("model", m["model"]),
             "effort": {**m["effort"], stage: stage_model.get("effort", m["effort"].get(stage, m["effort"].get("default", "high")))}}
    eff = m["effort"].get(stage, m["effort"].get("default", "high"))
    floor = pol.get("effort_floor", {}).get(stage)
    if floor and EFFORTS.index(eff) < EFFORTS.index(floor):
        eff = floor
    return m["model"], eff


def route(task, stage, tags, desc, events, pol, at=None, lookup=None, prev=None, providers=None, quota=None):
    """quota: the snapshot to use. By default it is the newest one in events."""
    providers = pol["models"] if providers is None else providers
    at = at or datetime.now(timezone.utc)
    events = before(events, at)
    tags = [t.strip() for t in (tags or []) if t.strip()]
    bucket, buckets, bsrc = classify(tags, desc, pol)
    grp = stage_group(stage, pol)
    rs = L.runs(events)
    q = quota or latest_quota(events)
    qst = quota_state(q, at, pol)
    q_ts = ts(q["ts"]) if q else None
    burn = burn_model(events, rs, pol, at)
    resv, resv_detail = reserved(rs, at, q_ts, burn, task, pol)
    fit = fit_model(observations(events, rs, lookup, pol), pol)
    prefs = active_prefs(pol, at)
    if prev is None and stage in pol["continuity_stages"]:
        prev = prev_provider(task, stage, rs, events, pol["models"])
    pc = pol["pacing"]
    T = pc["target_end_pct"] / 100
    escalate_why = []
    rules = []

    cands = {p: {"provider": p, "eligible": True, "excluded_by": []} for p in pol["models"]}

    def exclude(p, why):
        cands[p]["eligible"] = False
        cands[p]["excluded_by"].append(why)

    # 1. hard rules
    for provider in pol["models"]:
        if provider not in providers:
            exclude(provider, "provider disabled for this repository")
    if stage not in WORKFLOW_STAGES:
        escalate_why.append(f"unknown stage '{stage}': route it by hand")
    eligibility = pol.get("eligibility", {})
    for provider, stages in eligibility.get("stage_exclusions", {}).items():
        if provider in cands and stage in stages:
            exclude(provider, f"{provider} never runs {stage}")
    tagset = {t.casefold() for t in tags}
    needed = {t.casefold() for t in eligibility.get("required_tags", [])}
    barred = tagset & {t.casefold() for t in eligibility.get("excluded_tags", [])}
    if (needed and not needed <= tagset) or barred:
        why = (f"out of scope: tagged {', '.join(sorted(barred))}" if barred else
               f"out of scope: needs tags {', '.join(sorted(needed))}" if tags else "no tags: scope unknown")
        for provider in cands:
            exclude(provider, why)
        escalate_why.append(why)
    # tags decide when they classify the task; the design-word check is for untagged descriptions
    design_plan = grp in ("plan", "refine") and (bucket in ("prose", "design", "visual") or (
        bsrc != "tags" and bool(words(desc) & set(pol["buckets"]["design_plan_words"]))))
    gate = "review_gate" if stage == "review_gate" else "design-judgment plan" if design_plan and stage == "plan" else None
    required = eligibility.get("gate_providers", {}).get(gate)
    if required:
        for provider in cands:
            if provider != required:
                exclude(provider, f"{gate} goes to {required}")
        rules.append(f"{gate} -> {required}")

    # quota caps and reserves
    for p in pol["models"]:
        s = qst[p]
        b = burn(p, stage)
        u = s["used"] + resv[p] / 100
        cands[p].update(used_pct=round(s["used"] * 100), reserved_pct=round(resv[p], 1), burn_pct=round(b, 1),
                        elapsed_pct=round(s["elapsed"] * 100), stale=s["stale"])
        proj = (u + b / 100) * 100
        cap = pc["hard_cap_pct"].get(p, 97)
        reserve_limit = 100 - pc["reserve_pct"].get(p, 0)
        if proj > cap:
            exclude(p, f"over hard cap ({proj:.0f}% projected > {cap}%)")
        elif proj > reserve_limit and stage not in pc["reserve_for"].get(p, []):
            exclude(p, f"would use {p}'s protected reserve ({proj:.0f}% > {reserve_limit}%)")
        cap5 = pc.get("five_hour_cap_pct", {}).get(p)
        if cap5 is not None and s["five_h"] is not None and s["five_h"] >= cap5:
            exclude(p, f"five-hour window full ({s['five_h']:.0f}%)")

    # 2. policy require / exclude
    applied = []
    requires = [pr for pr in prefs if pr["kind"] == "require" and in_scope(pr, stage, bucket)]
    req_provs = {pr["provider"] for pr in requires}
    if len(req_provs) > 1:
        escalate_why.append("policy conflict: " + ", ".join(pr["id"] for pr in requires))
    for pr in requires:
        for p in pol["models"]:
            if p != pr["provider"]:
                exclude(p, f"policy {pr['id']} requires {pr['provider']}")
        applied.append(pr["id"])
    for pr in prefs:
        if pr["kind"] == "exclude" and pr["provider"] in cands and in_scope(pr, stage, bucket):
            exclude(pr["provider"], f"policy {pr['id']}")
            applied.append(pr["id"])

    # A provider that is opt-in for this stage runs it only when a policy entry requires it.
    for provider, stages in eligibility.get("opt_in_stages", {}).items():
        if provider in cands and stage in stages and req_provs != {provider}:
            exclude(provider, f"{provider} is opt-in for {stage}")

    # 3. score
    for p in pol["models"]:
        c = cands[p]
        s = qst[p]
        f, n = fit(p, grp, bucket)
        bias = 0.0
        for pr in prefs:
            if not in_scope(pr, stage, bucket):
                continue
            if pr["kind"] == "prefer" and pr["provider"] == p:
                bias += pr["bias"]
                applied.append(pr["id"])
            elif pr["kind"] == "prefer_order":
                bias += pr["order"].get(p, 0.0)
                applied.append(pr["id"])
        u = s["used"] + resv[p] / 100
        b = burn(p, stage) / 100
        e = s["elapsed"]
        over0, over1 = max(0.0, u - e * T), max(0.0, u + b - e * T)
        pen = pc["lambda"].get(p, 125) * (over1 ** 2 - over0 ** 2)
        slack = pc["slack_kappa"] * max(0.0, e * T - (u + b)) * e
        cont = pol["continuity_bonus"] if (prev == p and stage in pol["continuity_stages"]) else 0.0
        c.update(fit=round(f, 3), fit_n=round(n, 1), bias=round(bias, 3), pace_pen=round(pen, 3),
                 slack=round(slack, 3), continuity=round(cont, 3), pace_pts=round((s["used"] - e) * 100),
                 utility=round(f + bias - pen + slack + cont, 3))
    applied = sorted(set(applied))

    elig = sorted((c for c in cands.values() if c["eligible"]), key=lambda c: -c["utility"])
    pick = elig[0] if elig else None
    if not elig:
        escalate_why.append("no provider is eligible")
    # Continuity settles a close call: keep the task's provider while its projected use fits the
    # pacing target. Uses the unrounded estimates.
    stale = [qst[c["provider"]]["why"] for c in elig if qst[c["provider"]]["stale"]]
    prior = cands.get(prev)
    keep_prior = False
    if prior and prior["eligible"] and not stale:
        projected = qst[prev]["used"] + (resv[prev] + burn(prev, stage)) / 100
        keep_prior = projected <= qst[prev]["elapsed"] * T
    if keep_prior:
        pick = prior
        rules.append("continuity with room")
    elif len(elig) >= 2 and elig[0]["utility"] - elig[1]["utility"] < pol["escalation"]["margin"]:
        escalate_why.append(f"{elig[0]['provider']} and {elig[1]['provider']} within margin "
                            f"({elig[0]['utility']:.3f} vs {elig[1]['utility']:.3f})")
    if stale:
        escalate_why.append("stale quota: " + "; ".join(stale))

    model = effort = None
    if pick:
        model, effort = pick_effort(pick["provider"], stage, pol)
    reason = build_reason(stage, bucket, bsrc, rules, pick, elig, cands, applied, prev)
    return {
        "task": task, "stage": stage, "tags": tags, "bucket": bucket, "buckets": buckets,
        "provider": pick["provider"] if pick else None, "model": model, "effort": effort,
        "utility": pick["utility"] if pick else None,
        "escalate": bool(escalate_why), "escalate_why": escalate_why,
        "reason": reason, "policy_version": pol.get("version"), "policy_ids": applied,
        "prev_provider": prev, "quota_ts": q["ts"] if q else None, "at": iso(at),
        "reserved": {p: v for p, v in resv_detail.items()},
        "candidates": list(cands.values()),
    }


def build_reason(stage, bucket, bsrc, rules, pick, elig, cands, applied, prev):
    parts = [f"{stage}/{bucket}" + (f" (from {bsrc})" if bsrc != "none" else "")]
    parts += rules
    out = [f"{c['provider']}: {c['excluded_by'][0]}" for c in cands.values() if not c["eligible"]]
    if out:
        parts.append("excluded " + "; ".join(out))
    if pick:
        def desc(c):
            bits = [f"fit {c['fit']:.2f} n={c['fit_n']:g}"]
            if c["bias"]:
                bits.append(f"policy {c['bias']:+.2f}")
            bits.append(f"pace {c['pace_pts']:+d}" + (f" pen {c['pace_pen']:.2f}" if c["pace_pen"] else ""))
            if c["reserved_pct"]:
                bits.append(f"reserved {c['reserved_pct']:g}%")
            if c["continuity"]:
                bits.append("same agent as last stage")
            return f"{c['provider']} U {c['utility']:.2f} (" + ", ".join(bits) + ")"
        parts.append(" vs ".join(desc(c) for c in elig[:2]))
    if applied:
        parts.append("policy " + ",".join(applied))
    return "; ".join(parts)


def summary_line(r):
    pick = f"{r['provider']} {r['model']}/{r['effort']}" if r["provider"] else "none"
    esc = "ESCALATE: " + "; ".join(r["escalate_why"]) if r["escalate"] else "no escalation"
    return f"route #{r['task']} {r['stage']} -> {pick} | {esc} | {r['reason']}"


# ---------------------------------------------------------------- cli

USAGE = "usage: route.sh <task> <stage> [--tags a,b] [--desc ..] | route.sh shadow <task> <stage> <provider> [model=M] [effort=E]  (-h for help)"


def parse(argv):
    pos, opt, kv = [], {}, {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--line", "--quiet", "--no-tasks"):
            opt[a[2:]] = True
        elif a.startswith("--"):
            opt[a[2:]] = argv[i + 1]
            i += 1
        elif "=" in a and len(pos) >= 3:
            k, v = a.split("=", 1)
            kv[k] = v
        else:
            pos.append(a)
        i += 1
    return pos, opt, kv


def inputs(task, opt, lookup):
    tags = opt["tags"].split(",") if opt.get("tags") else None
    desc = opt.get("desc")
    if tags is None or desc is None:
        info = lookup(task) or {}
        tags = tags if tags is not None else info.get("tags", [])
        desc = desc if desc is not None else info.get("title", "")
    return tags, desc


def shared_quota(opt, at):
    """The newest reading across the configured ledgers: quota belongs to the account, not the project."""
    return None if opt.get("ledger") else L.latest_quota(before=at)


def shadow(task, stage, real, kv, opt, pol, lookup):
    at = ts(opt["before"]) if opt.get("before") else datetime.now(timezone.utc)
    tags, desc = inputs(task, opt, lookup)
    events = load_events(opt.get("ledger") or ledger_path())
    r = route(task, stage, tags, desc, events, pol, at=at, lookup=lookup, providers=config.load().providers,
              quota=shared_quota(opt, at))
    ev = {"ev": "shadow", "task": task, "stage": stage,
          "real": {"provider": real, "model": kv.get("model"), "effort": kv.get("effort")},
          "route": {"provider": r["provider"], "model": r["model"], "effort": r["effort"]},
          "agree": r["provider"] == real, "escalate": r["escalate"], "escalate_why": r["escalate_why"],
          "bucket": r["bucket"], "tags": tags, "policy_version": r["policy_version"],
          "policy_ids": r["policy_ids"], "reason": r["reason"],
          "ts": iso(datetime.now(timezone.utc))}
    with open(opt.get("ledger") or ledger_path(), "a", encoding="utf-8", newline="") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return ev


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    pol = load_policy(None)
    sub = argv[0] if argv[0] == "shadow" else None
    pos, opt, kv = parse(argv[1:] if sub else argv)
    lookup = TagLookup(use_tasks=False if opt.get("no-tasks") else None)
    try:
        if sub == "shadow":
            if len(pos) < 3:
                print(USAGE, file=sys.stderr)
                return 2
            ev = shadow(int(pos[0]), pos[1], pos[2], kv, opt, pol, lookup)
            if not opt.get("quiet"):
                print(json.dumps(ev, ensure_ascii=False))
            return 0
        if len(pos) < 2:
            print(USAGE, file=sys.stderr)
            return 2
        task = int(pos[0])
        tags, desc = inputs(task, opt, lookup)
        at = ts(opt["at"]) if opt.get("at") else None
        r = route(task, pos[1], tags, desc, load_events(opt.get("ledger") or ledger_path()), pol,
                  at=at, lookup=lookup, prev=opt.get("prev"),
                  providers=config.load().providers, quota=shared_quota(opt, at))
        if not opt.get("line"):
            print(json.dumps(r, ensure_ascii=False))
        print(summary_line(r))
        return 0
    finally:
        lookup.save()


if __name__ == "__main__":
    portable.utf8_stdio()
    if len(sys.argv) > 1 and sys.argv[1] == "shadow" and "--quiet" in sys.argv:
        # background hook from ledger.py: never raise into the dispatch, log failures instead
        try:
            sys.exit(main(sys.argv[1:]))
        except Exception as exc:  # noqa: BLE001
            with open(os.path.join(state_dir(), "route_shadow.err"), "a", encoding="utf-8", newline="") as f:
                f.write(f"{iso(datetime.now(timezone.utc))} {' '.join(sys.argv[1:])}: {exc!r}\n")
            sys.exit(0)
    sys.exit(main(sys.argv[1:]))
