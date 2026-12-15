#!/usr/bin/env python3
"""Offline replay of route.py over past dispatches, or a summary of live shadow lines.

  route_replay.py [--since YYYY-MM-DD] [--ledger PATH] [--policy PATH] [--verbose] [--json] [--no-tasks]
  route_replay.py --shadow [--since YYYY-MM-DD] [--verbose] [--json]

Replay: for every `dispatch` on a workflow stage, route.py sees only the ledger lines written before
that dispatch, and the policy entries in force at that time, then picks. The dispatch itself never
leaks in. Tags and titles come from the task adapter (cached).

Agreement is the share of dispatches where route.py picked the provider the orchestrator picked. It
measures imitation, not quality: a disagreement can be route.py being right. --verbose lists them.
"""
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import route as R  # noqa: E402


def pct(a, b):
    return f"{100 * a / b:.0f}%" if b else "-"


def summarize(rows, key_real="real", key_route="route"):
    n = len(rows)
    agree = sum(r["agree"] for r in rows)
    esc = [r for r in rows if r["escalate"]]
    calm = [r for r in rows if not r["escalate"]]
    out = {
        "n": n, "agree": agree, "agreement": agree / n if n else None,
        "escalated": len(esc), "escalation_rate": len(esc) / n if n else None,
        "agree_when_not_escalated": sum(r["agree"] for r in calm), "n_not_escalated": len(calm),
        "by_stage": {}, "by_real_provider": {}, "confusion": {}, "escalate_reasons": {},
    }
    for field, bucket in (("stage", "by_stage"), (key_real, "by_real_provider")):
        g = defaultdict(list)
        for r in rows:
            g[r[field]].append(r)
        out[bucket] = {k: {"n": len(v), "agree": sum(x["agree"] for x in v)} for k, v in sorted(g.items(), key=lambda kv: str(kv[0]))}
    conf = Counter((r[key_real], r[key_route] or "none") for r in rows)
    out["confusion"] = {f"{a}->{b}": c for (a, b), c in sorted(conf.items())}
    reasons = Counter()
    for r in esc:
        for w in r["escalate_why"]:
            reasons[w.split(":")[0].split(" (")[0]] += 1
    out["escalate_reasons"] = dict(reasons.most_common())
    return out


def print_summary(title, s, rows, verbose, key_real="real", key_route="route"):
    print(f"{title}: {s['n']} picks")
    if not s["n"]:
        return
    print(f"  agreement            {s['agree']}/{s['n']} = {pct(s['agree'], s['n'])}")
    print(f"  escalated            {s['escalated']}/{s['n']} = {pct(s['escalated'], s['n'])}")
    print(f"  agreement, not escalated {s['agree_when_not_escalated']}/{s['n_not_escalated']} = "
          f"{pct(s['agree_when_not_escalated'], s['n_not_escalated'])}")
    print("  by stage:     " + ", ".join(f"{k} {v['agree']}/{v['n']}" for k, v in s["by_stage"].items()))
    print("  by real pick: " + ", ".join(f"{k} {v['agree']}/{v['n']}" for k, v in s["by_real_provider"].items()))
    print("  real->route:  " + ", ".join(f"{k} x{v}" for k, v in s["confusion"].items()))
    if s["escalate_reasons"]:
        print("  escalations:  " + ", ".join(f"{k} x{v}" for k, v in s["escalate_reasons"].items()))
    if verbose:
        print("\n  disagreements:")
        for r in rows:
            if not r["agree"]:
                flag = " [esc]" if r["escalate"] else ""
                print(f"  {r['ts'][:16]} #{r['task']} {r['stage']}: real {r[key_real]} / route {r[key_route]}{flag}  {r.get('reason', '')}")


def replay(events, pol, lookup, since=None, providers=None):
    rows, skipped = [], Counter()
    for d in events:
        if d.get("ev") != "dispatch" or not isinstance(d.get("task"), int):
            continue
        at = R.ts(d["ts"])
        if since and at < since:
            continue
        if d.get("stage") not in R.WORKFLOW_STAGES:
            skipped[d.get("stage")] += 1
            continue
        info = lookup(d["task"]) or {}
        r = R.route(d["task"], d["stage"], info.get("tags", []), info.get("title", ""), events, pol, at=at, lookup=lookup, providers=providers)
        rows.append({"ts": d["ts"], "task": d["task"], "stage": d["stage"], "real": d["provider"],
                     "route": r["provider"], "agree": r["provider"] == d["provider"],
                     "escalate": r["escalate"], "escalate_why": r["escalate_why"], "reason": r["reason"],
                     "real_model": d.get("model"), "route_model": r["model"]})
    return rows, skipped


def shadow_rows(events, since=None):
    rows = []
    for e in events:
        if e.get("ev") != "shadow" or (since and R.ts(e["ts"]) < since):
            continue
        rows.append({"ts": e["ts"], "task": e["task"], "stage": e["stage"], "real": e["real"]["provider"],
                     "route": e["route"]["provider"], "agree": e["agree"], "escalate": e["escalate"],
                     "escalate_why": e.get("escalate_why", []), "reason": e.get("reason", "")})
    return rows


def main(argv):
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return 0
    opt = {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--shadow", "--verbose", "--json", "--no-tasks"):
            opt[a[2:]] = True
        elif a.startswith("--"):
            opt[a[2:]] = argv[i + 1]
            i += 1
        i += 1
    since = datetime.fromisoformat(opt["since"]).replace(tzinfo=timezone.utc) if opt.get("since") else None
    events = R.load_events(opt.get("ledger") or R.ledger_path())
    if opt.get("shadow"):
        rows = shadow_rows(events, since)
        s = summarize(rows)
        if opt.get("json"):
            print(json.dumps(s, indent=1))
        else:
            print_summary("Shadow (live)", s, rows, opt.get("verbose"))
        return 0
    pol = R.load_policy(opt.get("policy"))
    lookup = R.TagLookup(use_tasks=False if opt.get("no-tasks") else None)
    try:
        rows, skipped = replay(events, pol, lookup, since, R.config.load().providers)
    finally:
        lookup.save()
    s = summarize(rows)
    s["skipped_non_workflow_stages"] = dict(skipped)
    if opt.get("json"):
        print(json.dumps(s, indent=1))
    else:
        print_summary(f"Replay (policy v{pol.get('version')}, dated entries)", s, rows, opt.get("verbose"))
        if skipped:
            print("  skipped (not a workflow stage): " + ", ".join(f"{k} x{v}" for k, v in skipped.items()))
        print("\n  Agreement measures imitation of the orchestrator, not quality.")
    return 0


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    sys.exit(main(sys.argv[1:]))
