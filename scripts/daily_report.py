#!/usr/bin/env python3
"""Daily orchestrator report for one repository.

  daily_report.py --since ISO_TIMESTAMP [--state DIR] [--repo DIR] [--out page.html]

Sections: merges since (from the local integration ref and ledger notes), stage runs per provider/model/effort,
trial tallies (ledger notes carrying "TRIAL <NAME>"), quota pace per pool
(claude, codex, agy Gemini, agy Claude/GPT = agyc, 5h windows), follow-ups filed (task adapter),
and Needs you (STATE.md). Writes markdown to stdout and, with --out, a self-contained HTML
page. Keep generated reports in local storage.
"""
import html
import json
import config
import tasks
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger  # noqa: E402
import quality  # noqa: E402

TRIAL = re.compile(r"\bTRIAL\s+([A-Z][A-Z0-9_-]*)\b")


def arg(name, default=None):
    a = sys.argv[1:]
    return a[a.index(name) + 1] if name in a else default


def sh(cmd, cwd=None):
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout
    except Exception:
        return ""


def parse_since(s):
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.astimezone(timezone.utc)


def merges(repo, since):
    """Landing commits on the configured local integration ref, or merged pull requests from the
    GitHub CLI when the config sets "merge_source": "github" (one row per PR, so a rebase-merged
    series is not listed commit by commit)."""
    settings = config.load(repo)
    if settings.data.get("merge_source") == "github":
        out = sh(["gh", "pr", "list", "--state", "merged", "--limit", "200", "--search",
                  f"merged:>={since.strftime('%Y-%m-%dT%H:%M:%SZ')}", "--json", "number,title,mergeCommit,mergedAt"], cwd=repo)
        try:
            prs = json.loads(out)
        except json.JSONDecodeError:
            prs = []
        rows = []
        for pr in sorted(prs, key=lambda p: p.get("mergedAt") or ""):
            task = re.search(r"#([0-9]+)", pr["title"])
            rows.append({"commit": ((pr.get("mergeCommit") or {}).get("oid") or "")[:9],
                         "task": int(task[1]) if task else None, "subject": f"PR #{pr['number']} {pr['title']}"})
        return rows
    ref = settings.integration_ref
    out = sh(["git", "log", "--first-parent", f"--since={since.isoformat()}",
              "--format=%h%x09%s", ref, "--"], cwd=repo)
    rows = []
    for line in out.splitlines():
        commit, _, subject = line.partition("\t")
        task = re.search(r"#([0-9]+)", subject)
        rows.append({"commit": commit, "task": int(task[1]) if task else None, "subject": subject})
    return rows


def provider_of(task, events):
    for e in reversed(events):
        if e.get("task") == task and e.get("ev") in ("note", "dispatch") and e.get("provider"):
            return f"{e['provider']} {e.get('model') or ''}".strip()
    return ""


def stage_table(events):
    rs = ledger.runs(events)
    t = defaultdict(lambda: {"runs": 0, "hours": 0.0, "reopened": 0})
    for r in rs:
        if r["stage"] in ("none", "complete", ""):
            continue
        row = t[(r["provider"], ledger.mlabel(r))]
        row["runs"] += 1
        row["hours"] += ((r["end"] or ledger.now()) - r["start"]).total_seconds() / 3600
        row["reopened"] += 1 if r["reopened_by"] else 0
    return sorted(t.items(), key=lambda kv: -kv[1]["runs"])


def trials(events):
    t = defaultdict(lambda: {"dispatched": 0, "notes": []})
    by_task = {}
    for e in events:
        text = " ".join(str(e.get(k, "")) for k in ("reason", "text"))
        m = TRIAL.search(text)
        name = m.group(1) if m else by_task.get(e.get("task"))
        if e.get("ev") == "dispatch" and m:
            by_task[e.get("task")] = name
            t[name]["dispatched"] += 1
        elif e.get("ev") == "note" and name:
            t[name]["notes"].append(f"#{e.get('task')}: {e.get('outcome', '')} {e.get('text', '')}".strip())
    return t


def quota(events):
    qs = [e for e in events if e.get("ev") == "quota"] or [e for e in ledger.load() if e.get("ev") == "quota"]
    if not qs:
        return None, []
    q, rows = qs[-1], []
    for key in ledger.quota_pools(q):
        if key not in q:
            continue
        r = {"pool": key, "used": q[key], "pace": None, "left": "", "h5": q.get(f"{key}_5h")}
        if q.get(f"{key}_reset"):
            left = ledger.ts(q[f"{key}_reset"]) - ledger.now()
            elapsed = max(0.0, min(1.0, 1 - left / ledger.WEEK))
            r["pace"] = round(q[key] - elapsed * 100)
            r["left"] = f"{left.days}d{left.seconds // 3600}h"
        rows.append(r)
    return q["ts"], rows


def filed(since, repo):
    try:
        d = tasks.read("list", "--all", cwd=repo)
    except (OSError, ValueError, subprocess.SubprocessError):
        return ["Task adapter unavailable."]
    d = d if isinstance(d, list) else d.get("tasks", [])
    tag = config.load(repo).data.get("report_tag")
    rows = []
    for t in d:
        c = t.get("created_at") or t.get("created") or ""
        try:
            cd = datetime.fromisoformat(c.replace(" ", "T")) if c else None
            cd = cd.replace(tzinfo=timezone.utc) if cd and not cd.tzinfo else cd
            if cd and cd >= since and (not tag or tag in (t.get("tags") or [])):
                rows.append(t)
        except Exception:
            continue
    return [f"#{t['id']} {t['title']}" for t in sorted(rows, key=lambda t: t["id"])]


def needs(state_dir):
    try:
        txt = open(os.path.join(state_dir, "STATE.md"), encoding="utf-8").read()
    except OSError:
        return []
    settings, out, on = config.load(), [], False
    for line in txt.splitlines():
        if line.startswith("## "):
            on = settings.heading_matches(line[3:], "Needs you")
        elif on and line.strip():
            out.append(line.strip("- ").strip())
    return out


def build(since, state_dir, repo):
    ledger.LEDGER = os.path.join(state_dir, "ledger.jsonl")
    events = ledger.load(since)
    secs = []
    mg = merges(repo, since)
    secs.append(("Merged since " + since.strftime("%b %d %H:%M UTC"),
                 [f"{m['commit']} {m['subject']}" + (f" ({provider_of(m['task'], events)})" if m["task"] else "") for m in mg]
                 or ["Nothing merged."]))
    secs.append(("Stage runs by provider and model",
                 [f"{p} {mdl}: {r['runs']} runs, {r['hours']:.1f} h, {r['reopened']} reopened" for (p, mdl), r in stage_table(events)]))
    qrows = quality.collect(since)
    secs.append(("Quality: defects caught in staging, by implementing model",
                 [f"{m}: {x['tasks']} tasks, simplify fixes {x['simplify_fixes']/x['tasks']:.1f}/task, review findings {x['review_findings']/x['tasks']:.1f}/task, bugs {x['review_serious']/x['tasks']:.2f}/task, rework {x['rework']/x['tasks']:.2f}/task"
                  for m, x in quality.table(qrows)] or ["No staging notes recorded."]))
    tr = trials(events)
    secs.append(("Model trials", [f"{n}: {v['dispatched']} dispatched; " + ("; ".join(v["notes"][-4:]) or "no outcome notes yet")
                                  for n, v in sorted(tr.items())] or ["No trial activity."]))
    asof, qr = quota(events)
    secs.append((f"Quota (snapshot {asof})", [
        f"{r['pool']}: {r['used']}% used" + (f", {r['pace']:+d} vs pace, resets in {r['left']}" if r["pace"] is not None else "")
        + (f", 5h window {r['h5']}% used" if r["h5"] is not None else "") for r in qr] or ["No snapshot."]))
    secs.append(("Follow-ups filed", filed(since, repo) or ["None."]))
    secs.append(("Needs you", needs(state_dir) or ["Nothing."]))
    return secs


def to_md(secs):
    return "\n\n".join(f"## {h}\n" + "\n".join(f"- {i}" for i in items) for h, items in secs) + "\n"


def to_html(secs, title):
    body = "".join(f"<h2>{html.escape(h)}</h2><ul>" + "".join(f"<li>{html.escape(i)}</li>" for i in items) + "</ul>"
                   for h, items in secs)
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
            "<style>body{font:15px/1.5 system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:rgb(34 34 34)}"
            "h2{font-size:1.1rem;margin-top:1.6rem;border-bottom:1px solid rgb(221 221 221)}li{margin:.2rem 0}"
            "@media(prefers-color-scheme:dark){body{background:rgb(22 22 22);color:rgb(221 221 221)}h2{border-color:rgb(51 51 51)}}</style>"
            f"</head><body><h1>{html.escape(title)}</h1>{body}</body></html>")


def main():
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return
    repo = arg("--repo")
    settings = config.load(repo)
    if repo:
        os.environ["ORCH_REPO"] = str(settings.repo)
    since = parse_since(arg("--since", datetime.now(timezone.utc).replace(hour=0, minute=0).isoformat()))
    state = arg("--state", str(settings.state_dir))
    repo = str(settings.repo)
    secs = build(since, state, repo)
    sys.stdout.write(to_md(secs))
    if arg("--out"):
        open(arg("--out"), "w", encoding="utf-8", newline="").write(to_html(secs, f"Orchestrator report since {since:%b %d}"))


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    main()
