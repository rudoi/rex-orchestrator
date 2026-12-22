#!/usr/bin/env python3
"""Routing ledger: one JSON object per line in <state-dir>/ledger.jsonl.

tabs.sh appends `stage`, `provider` and `model` events on its own (model/effort read off the pane
footer where it shows them: codex and agy; claude's model comes from the dispatch). The orchestrator adds the
judgement events with this script:

  ledger.sh dispatch <task> <stage> <provider> [model=M] [effort=E] <reason...>   why this provider/model/effort for this stage
        (also logs route.py's pick for the same stage as an ev=shadow line, in the background; ROUTE_SHADOW=0 skips it)
  ledger.sh note <task> [stage=S] [outcome=O] [friction=F] [quality=1-5] [rework=N] [text...]
        outcome:  accepted | sent_back | redo | abandoned
        friction: none | clarify | redo   (how the stage's handoff landed on the next provider)
  ledger.sh quota PROVIDER=PERCENT [PROVIDER_reset=ISO_TIMESTAMP]
  ledger.sh report [--since YYYY-MM-DD]
  ledger.sh pace                  compact quota lines for the board: used%, pace mark (▲ ahead / = on / ▼ behind) and pace points, ↻ time to reset,
                                  then the five-hour window where the provider has one (agy)

State lives in the configured state directory.
"""
import config
import json, os, sys
from collections import defaultdict
from datetime import datetime, timezone, timedelta

STATE = str(config.load().state_dir)
LEDGER = os.path.join(STATE, "ledger.jsonl")
ORDER = ["none", "plan", "refine", "fracture", "singletonize", "loss_check", "sequencing",
         "implementing", "testing", "staging", "pr_open", "review_gate", "finalization", "complete"]
WEEK = timedelta(days=7)


def now():
    return datetime.now(timezone.utc)


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def append(ev):
    os.makedirs(os.path.dirname(os.path.abspath(LEDGER)), exist_ok=True)
    ev["ts"] = now().strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(LEDGER, "a", encoding="utf-8", newline="") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    print(json.dumps(ev, ensure_ascii=False))


def load(since=None, path=None):
    out = []
    path = path or LEDGER
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if since and ts(e["ts"]) < since:
                continue
            out.append(e)
    return out


STALE_HOURS = 6  # quota_loop.sh reads every provider at least every 4 hours


def quota_age(q, pool):
    """Hours since this pool was really read, when that is long enough to distrust the number, else None."""
    age = (now() - ts(q.get(f"{pool}_read") or q["ts"])).total_seconds() / 3600
    return int(age) if age > STALE_HOURS else None


def latest_quota(before=None):
    """The newest reading of each quota pool, or None. Quota belongs to the account, so this also
    reads the ledgers in the config's quota_ledgers. A snapshot copies forward a pool it could not
    read, so each pool comes from the snapshot with its latest real read (<pool>_read)."""
    paths = {os.path.realpath(p): p for p in [LEDGER, *map(str, config.load().quota_ledgers)]}
    events = [e for p in paths.values() for e in load(path=p) if e.get("ev") == "quota" and e.get("ts")
              and (before is None or ts(e["ts"]) < before)]
    if not events:
        return None
    events.sort(key=lambda e: ts(e["ts"]))
    merged = {"ev": "quota", "ts": events[-1]["ts"]}
    for pool in dict.fromkeys(name for e in reversed(events) for name in quota_pools(e)):
        best = max((e for e in events if pool in e),
                   key=lambda e: (ts(e.get(f"{pool}_read") or e["ts"]), ts(e["ts"])))
        for suffix in ("", "_read", "_reset", "_5h", "_5h_reset"):
            if pool + suffix in best:
                merged[pool + suffix] = best[pool + suffix]
    return merged


KEY = __import__("re").compile(r"^[A-Za-z_][A-Za-z0-9_-]*=")


def kv(args):
    pairs, text = {}, []
    for a in args:
        if KEY.match(a) and not text:  # a quoted reason containing "planning >= high" is text, not a pair
            k, v = a.split("=", 1)
            pairs[k] = int(v) if v.isdigit() else v
        else:
            text.append(a)
    if text:
        pairs["text"] = " ".join(text)
    return pairs


def quota_pools(snapshot):
    return [name for name, value in snapshot.items()
            if isinstance(value, (float, int)) and not isinstance(value, bool)
            and not name.endswith(("_read", "_reset", "_5h"))]


def rank(stage):
    return ORDER.index(stage) if stage in ORDER else -1


def runs(events):
    """Stage runs per task: (task, stage, provider, start, end|None, reopened_from|None).
    A provider switch splits a run. A transition to an earlier stage marks the run of the
    target stage it reopens."""
    by_task = defaultdict(list)
    for e in events:
        if e.get("ev") in ("stage", "provider", "model"):
            by_task[e["task"]].append(e)
    result = []
    for task, evs in by_task.items():
        evs.sort(key=lambda e: e["ts"])
        cur = None
        last_run_of = {}
        for e in evs:
            t = ts(e["ts"])
            if cur:
                cur["end"] = t
            if e["ev"] == "stage":
                # Parking ('none') and 'complete' are where every task ends up, not a stage redone:
                # going back to them never reopens anything.
                if (cur and e["to"] not in ("none", "complete") and rank(e["to"]) < rank(cur["stage"])
                        and e["to"] in last_run_of):
                    last_run_of[e["to"]]["reopened_by"] = cur["stage"]
                cur = {"task": task, "stage": e["to"], "provider": e.get("provider", "none"),
                       "start": t, "end": None, "reopened_by": None, **me(e)}
            elif e["ev"] == "provider":  # provider switch mid-stage
                stage = cur["stage"] if cur else e.get("stage", "none")
                cur = {"task": task, "stage": stage, "provider": e["to"], "start": t,
                       "end": None, "reopened_by": None, "switched_from": e.get("from"), **me(e)}
            else:  # model/effort change mid-stage, same provider
                stage = cur["stage"] if cur else e.get("stage", "none")
                cur = {"task": task, "stage": stage, "provider": e.get("provider", cur["provider"] if cur else "none"),
                       "start": t, "end": None, "reopened_by": None, **me(e)}
            last_run_of[cur["stage"]] = cur
            result.append(cur)
    # Fill what the pane didn't show from the dispatch that started the run (claude's model, mostly).
    disp = sorted((e for e in events if e.get("ev") == "dispatch"), key=lambda e: e["ts"])
    for r in result:
        if r["model"] and r["effort"]:
            continue
        cands = [d for d in disp if d["task"] == r["task"] and d.get("provider") == r["provider"]
                 and ts(d["ts"]) <= r["start"] + timedelta(minutes=5)]
        same = [d for d in cands if d.get("stage") == r["stage"]]
        d = (same or cands or [None])[-1]
        if d:
            r["model"] = r["model"] or d.get("model")
            r["effort"] = r["effort"] or d.get("effort")
    return result


def me(e):
    """model/effort from an event; '-' or missing means unknown."""
    return {k: (e.get(k) if e.get(k) not in (None, "", "-") else None) for k in ("model", "effort")}


def mlabel(r):
    return f"{r.get('model') or '?'}/{r.get('effort') or '?'}"


def report(args):
    since = None
    if "--since" in args:
        since = datetime.fromisoformat(args[args.index("--since") + 1]).replace(tzinfo=timezone.utc)
    events = load(since)
    rs = runs(events)
    table = defaultdict(lambda: {"runs": 0, "hours": 0.0, "reopened": 0, "live": 0})
    for r in rs:
        if r["stage"] in ("complete", "none"):
            continue
        row = table[(r["provider"], mlabel(r), r["stage"])]
        row["runs"] += 1
        end = r["end"] or now()
        row["hours"] += (end - r["start"]).total_seconds() / 3600
        row["reopened"] += 1 if r["reopened_by"] else 0
        row["live"] += 0 if r["end"] else 1
    print(f"Stage runs since {since.date() if since else 'start'} ({len(rs)} runs, {len(events)} events)\n")
    print(f"{'provider':8} {'model/effort':26} {'stage':13} {'runs':>4} {'live':>4} {'hours':>7} {'reopened':>8}")
    for (p, m, s), row in sorted(table.items(), key=lambda kv_: (kv_[0][0], kv_[0][1], rank(kv_[0][2]))):
        print(f"{p:8} {m:26} {s:13} {row['runs']:4} {row['live']:4} {row['hours']:7.1f} {row['reopened']:8}")

    notes = [e for e in events if e.get("ev") == "note"]
    if notes:
        agg = defaultdict(lambda: defaultdict(int))
        # attribute a note to the provider that ran that task+stage most recently
        for n in notes:
            stage = n.get("stage")
            cands = [r for r in rs if r["task"] == n["task"] and (stage is None or r["stage"] == stage)
                     and r["start"] <= ts(n["ts"])]
            prov = f"{cands[-1]['provider']} {mlabel(cands[-1])}" if cands else n.get("provider", "?")
            for k in ("outcome", "friction", "quality"):
                if k in n:
                    agg[prov][f"{k}={n[k]}"] += 1
        print("\nNotes by provider and model/effort:")
        for p, c in sorted(agg.items()):
            print(f"  {p:34} " + ", ".join(f"{k} x{v}" for k, v in sorted(c.items())))

    q = latest_quota()
    if q:
        print(f"\nQuota (snapshot {q['ts']}):")
        for p in quota_pools(q):
            if p not in q:
                continue
            line = f"  {p:8} {q[p]:>3}% used"
            reset = q.get(f"{p}_reset")
            if reset:
                left = ts(reset) - now()
                elapsed = max(0.0, min(1.0, 1 - left / WEEK))
                pace = q[p] - elapsed * 100
                verdict = "ahead of pace" if pace > 5 else "behind pace" if pace < -5 else "on pace"
                line += f", {elapsed*100:.0f}% of week gone, {left.days}d{left.seconds//3600}h to reset -> {verdict} ({pace:+.0f})"
            if quota_age(q, p) is not None:
                line += f"; STALE: last read {quota_age(q, p)}h ago"
            print(line)
    disp = [e for e in events if e.get("ev") == "dispatch"]
    if disp:
        c = defaultdict(int)
        for d in disp:
            c[f"{d['provider']} {d.get('model') or '?'}/{d.get('effort') or '?'}"] += 1
        print("\nDispatches: " + ", ".join(f"{p} x{n}" for p, n in sorted(c.items())))


def pace(args):
    """One short line per provider: used %, pace vs week, time to reset."""
    q = latest_quota()
    if not q:
        return
    for p in quota_pools(q):
        if p not in q:
            continue
        reset = q.get(f"{p}_reset")
        if not reset:
            print(f"{p:7}{q[p]:>4}%")
            continue
        left = ts(reset) - now()
        pc = round(q[p] - max(0.0, min(1.0, 1 - left / WEEK)) * 100) + 0
        mark = "▲" if pc > 5 else "▼" if pc < -5 else "="
        line = f"{p:7}{q[p]:>4}%  {mark}{pc:+4d}  ↻{left.days}d{left.seconds//3600:<2}h"
        if f"{p}_5h" in q:
            line += f"  5h {q[f'{p}_5h']:>3}%"
            r5 = q.get(f"{p}_5h_reset")
            if r5:
                l5 = ts(r5) - now()
                line += f" ↻{l5.seconds//3600}h{(l5.seconds//60)%60:02d}" if l5.total_seconds() > 0 else " ↻reset"
        if quota_age(q, p) is not None:
            line += f"  STALE: read {quota_age(q, p)}h ago"
        print(line)
    print(f"as of {ts(q['ts']).astimezone().strftime('%a %H:%M')}")


def shadow_hook(ev):
    """Run route.py's pick for this dispatch in the background and log it as ev=shadow.
    Best effort: it never blocks, fails or changes the dispatch. ROUTE_SHADOW=0 turns it off."""
    if os.environ.get("ROUTE_SHADOW", "1") == "0":
        return
    route = os.path.join(os.path.dirname(os.path.abspath(__file__)), "route.py")
    if not os.path.exists(route):
        return
    args = [sys.executable, route, "shadow", str(ev["task"]), ev["stage"], ev["provider"]]
    args += [f"{k}={ev[k]}" for k in ("model", "effort") if ev.get(k)]
    args += ["--before", ev["ts"], "--quiet"]
    try:
        import subprocess
        with open(os.devnull, "r+") as sink:
            subprocess.Popen(args, stdin=sink, stdout=sink, stderr=sink,
                             start_new_session=True, env={**os.environ, "ORCH_STATE": STATE})
    except Exception:
        pass


def main():
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd, rest = a[0], a[1:]
    if cmd == "dispatch" and len(rest) >= 3:
        extra = kv(rest[3:])
        ev = {"ev": "dispatch", "task": int(rest[0]), "stage": rest[1], "provider": rest[2],
              **{k: v for k, v in extra.items() if k != "text"}, "reason": extra.get("text", "")}
        append(ev)
        shadow_hook(ev)
    elif cmd == "note" and rest:
        append({"ev": "note", "task": int(rest[0]), **kv(rest[1:])})
    elif cmd == "quota" and rest:
        append({"ev": "quota", **kv(rest)})
    elif cmd == "pace":
        pace(rest)
    elif cmd == "report":
        report(rest)
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    main()
