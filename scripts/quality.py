#!/usr/bin/env python3
"""Quality ledger: defects caught in staging, per implementing model.

  quality.py [--since ISO]           table per implementing provider/model
  quality.py --rows [--since ISO]    one line per task

Source: ledger `note` events that carry staging counts, written at merge time by the orchestrator:
  ledger.sh note <task> stage=staging simplify_fixes=N review_findings=N review_serious=N review_fixed=N [rework=N]
    simplify_fixes   changes /simplify made (cleanups, dead code, duplication)
    review_findings  findings from the independent /code-review high (any severity)
    review_serious   of those, bugs (P0/P1 or "important")
    review_fixed     findings fixed before merge
    rework           times a stage was sent back (orchestrator or user)
The implementing model is read from the ledger's stage runs (last implementing run of the task),
so a model switch at a stage boundary is attributed to the model that wrote the code.
"""
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger  # noqa: E402

FIELDS = ("simplify_fixes", "review_findings", "review_serious", "review_fixed", "rework")


def impl_model(task, runs):
    rs = [r for r in runs if r["task"] == task and r["stage"] == "implementing"]
    if not rs:
        rs = [r for r in runs if r["task"] == task and r["stage"] not in ("none", "complete", "")]
    if not rs:
        return "?"
    r = rs[-1]
    return f"{r['provider']} {ledger.mlabel(r)}"


def collect(since=None):
    ev = ledger.load(since)
    allev = ledger.load()
    runs = ledger.runs(allev)
    rows = {}
    for e in ev:
        if e.get("ev") == "note" and any(k in e for k in FIELDS[:3]):
            t = e["task"]
            row = rows.setdefault((t, e.get("pr")), {"task": t, **{k: 0 for k in FIELDS}})
            for k in FIELDS:
                if k in e:
                    row[k] = int(e[k])
            row["model"] = e.get("impl") or impl_model(t, runs)
    return list(rows.values())


def table(rows):
    agg = defaultdict(lambda: {"tasks": 0, **{k: 0 for k in FIELDS}})
    for r in rows:
        a = agg[r["model"]]
        a["tasks"] += 1
        for k in FIELDS:
            a[k] += r[k]
    return sorted(agg.items(), key=lambda kv: -kv[1]["tasks"])


def main():
    a = sys.argv[1:]
    if "-h" in a or "--help" in a:
        print(__doc__)
        print("Usage: quality.py [--since ISO_TIMESTAMP] [--rows]")
        return
    since = None
    if "--since" in a:
        since = datetime.fromisoformat(a[a.index("--since") + 1])
        since = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
    rows = collect(since)
    if "--rows" in a:
        for r in sorted(rows, key=lambda r: r["task"]):
            print(f"#{r['task']:<5} {r['model']:34} simplify {r['simplify_fixes']:>2}  review {r['review_findings']:>2} (bugs {r['review_serious']}, fixed {r['review_fixed']})  rework {r['rework']}")
        return
    print(f"{'implementing model':34} {'tasks':>5} {'simplify/task':>13} {'findings/task':>13} {'bugs/task':>9} {'rework/task':>11}")
    for m, x in table(rows):
        n = x["tasks"]
        print(f"{m:34} {n:5} {x['simplify_fixes']/n:13.1f} {x['review_findings']/n:13.1f} {x['review_serious']/n:9.2f} {x['rework']/n:11.2f}")


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    main()
