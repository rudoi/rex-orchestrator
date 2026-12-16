#!/usr/bin/env python3
"""Read a worker's typed STOP.json for one assignment.

  stop.py read <worktree> <task> [--state WORKFLOW_STATE.json] [--out FILE] [--facts FILE] [--json]  < pane-tail

Prints one event fragment for tabs.sh, e.g.
  stop=gate needs=orchestrator was=user "Approve the build script plan."
  stop=question needs=user "Keep the current labels, or reset?"
  stop=unknown(stale: commit is not HEAD) scrape="Awaiting user: pick A or B"
--out writes the full record as JSON for the board (board.py reads .tabs_last/<wt>.stop).
Pane text on stdin (optional) is the fallback: when no valid stop exists, the last line matching
policy.json stops.scrape_patterns is reported as scrape="...".

Contract (docs/worker-stops.md): the stop lives at
plans/<work>-<Description>/STOP.json in the assigned worktree. The poller checks ownership, validates
the record, checks stage and PR against WORKFLOW_STATE.json and commit against HEAD (for `done`, the
merged SHA against the integration ref), and treats a missing, ambiguous, invalid or stale record as unknown.
Nothing here grants approval or permission; it only says who should look next.
For a worktree on another machine, <worktree> is the local mirror of its files (remote.sh) and
--facts names a JSON file with what that host's probe saw: {"head": "<sha>", "on_ref": ["<sha>"]}.
The commit checks then use those facts instead of git, and the config comes from the project.

Reclassification (policy.json `stops`): a plan-approval gate marked needs=user is shown as
needs=orchestrator unless the task's tags fall in a design bucket or its summary/options name design
or scope. No other stop is ever reclassified, and the file's value stays visible as was=user.
A `needs` value listed in the config's operator_names is read as "user".
"""
import config
import glob
import json
import os
import portable
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

KEYS = ["commit", "evidence", "kind", "needs", "options", "pr_url", "stage", "summary", "version"]
KINDS = ("gate", "question", "blocked", "done", "screen_request", "host_request")
STAGES = ("plan", "refine", "fracture", "singletonize", "loss_check", "sequencing",
          "implementing", "testing", "staging", "review_gate", "finalization", "complete")
NEEDS = ("orchestrator", "user")


# ------------------------------------------------------------- validation (mirrors docs/validate-stop.jq)

def _text(v):
    return isinstance(v, str) and re.search(r"\S", v) is not None


def validate(rec):
    """None if valid, else the first rule it breaks. Mirrors docs/validate-stop.jq;
    tests/test_stop.py checks the two agree."""
    if not isinstance(rec, dict):
        return "not an object"
    host = rec.get("kind") == "host_request"
    if sorted(rec) != (sorted(KEYS + ["resource"]) if host else KEYS):
        return ("host_request needs the nine fields of version 1 plus resource" if host
                else "fields are not exactly the nine of version 1")
    if rec["version"] != 1 or isinstance(rec["version"], bool):
        return "version is not 1"
    if rec["kind"] not in KINDS:
        return "unknown kind"
    if rec["stage"] not in STAGES:
        return "unknown stage"
    if not _text(rec["summary"]):
        return "blank summary"
    opts = rec["options"]
    if not isinstance(opts, list) or not all(
            isinstance(o, dict) and sorted(o) == ["label", "recommended"] and _text(o["label"])
            and isinstance(o["recommended"], bool) for o in opts):
        return "bad options"
    if sum(1 for o in opts if o["recommended"]) > 1:
        return "more than one recommended option"
    if rec["needs"] not in NEEDS:
        return "unknown needs"
    if not isinstance(rec["evidence"], list) or not all(_text(e) for e in rec["evidence"]):
        return "bad evidence"
    if not (isinstance(rec["commit"], str) and re.fullmatch(r"[0-9a-f]{40}", rec["commit"])):
        return "commit is not a 40-hex sha"
    pr = rec["pr_url"]
    if not (pr is None or (isinstance(pr, str) and re.fullmatch(r"https://\S+", pr))):
        return "bad pr_url"
    if (rec["kind"] == "done") != (rec["stage"] == "complete"):
        return "done and complete must go together"
    if rec["kind"] == "done" and not (rec["needs"] == "orchestrator" and opts == [] and pr is not None):
        return "done needs orchestrator, no options and a PR"
    if rec["kind"] == "screen_request" and rec["needs"] != "orchestrator":
        return "screen_request needs orchestrator"
    if host and not (rec["needs"] == "orchestrator" and _text(rec["resource"])):
        return "host_request needs orchestrator and a resource"
    if rec["kind"] == "gate" and rec["stage"] == "review_gate" and rec["needs"] != "user":
        return "review_gate gate needs user"
    return None


# ------------------------------------------------------------- locating

def work_number(dirname):
    m = re.match(r"(\d+)-", os.path.basename(dirname))
    return int(m.group(1)) if m else None


def find(worktree, task, state_file=None):
    """(path, why): the stop for this assignment, or None and why not."""
    if state_file:
        d = os.path.dirname(os.path.abspath(state_file))
        if os.path.basename(os.path.dirname(d)) == "plans" and "/archive/" not in d + "/":
            p = os.path.join(d, "STOP.json")
            return (p, None) if os.path.isfile(p) else (None, "missing")
    hits = [p for p in glob.glob(os.path.join(worktree, "plans", "*-*", "STOP.json"))
            if work_number(os.path.dirname(p)) == int(task)]
    if not hits:
        return None, "missing"
    if len(hits) > 1:
        return None, "ambiguous"
    return hits[0], None


# ------------------------------------------------------------- staleness

def git(worktree, *args):
    r = subprocess.run(["git", "-C", worktree, "--no-optional-locks", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
    return r.returncode, r.stdout.strip()


RANK = {s: i for i, s in enumerate(STAGES)}


def stale(rec, worktree, state, facts=None):
    """None if the record matches the worktree now, else why not."""
    if rec["kind"] == "done":
        if facts is not None:
            on_ref = rec["commit"] in facts.get("on_ref", [])
        else:
            code, _ = git(worktree, "merge-base", "--is-ancestor", rec["commit"], config.load(worktree).integration_ref)
            on_ref = code == 0
        return None if on_ref else "done not verified: commit not on the integration ref"
    if facts is not None:
        head = facts.get("head") or ""
        code = 0 if head else 1
    else:
        code, head = git(worktree, "rev-parse", "HEAD")
    if code != 0:
        return "no HEAD"
    if head != rec["commit"]:
        return "commit is not HEAD"
    if state:
        cur = state.get("stage")
        nxt = (state.get("handoff") or {}).get("next_stage")
        if cur in RANK and rec["stage"] not in (cur, nxt) and RANK[rec["stage"]] < RANK[cur]:
            return f"stage {rec['stage']} is behind state {cur}"
        if state.get("pr_url") and rec["pr_url"] and state["pr_url"] != rec["pr_url"]:
            return "pr_url differs from state"
    return None


# ------------------------------------------------------------- reclassification

def words(text):
    return " " + re.sub(r"[^a-z0-9\- ]+", " ", (text or "").lower()) + " "


def classify_needs(rec, task, pol, lookup=None):
    """(needs, why). Only a plan gate marked user can move, and only to orchestrator."""
    cfg = pol.get("stops", {})
    if not (cfg.get("reclassify_plan_gates") and rec["kind"] == "gate" and rec["stage"] == "plan"
            and rec["needs"] == "user"):
        return rec["needs"], None
    text = words(rec["summary"] + " " + " ".join(o["label"] for o in rec["options"]))
    hit = [w for w in cfg.get("design_scope_words", []) if f" {w} " in text]
    if hit:
        return "user", f"plan names {hit[0]}"
    try:
        import route as R
        info = (lookup or R.TagLookup())(int(task))
        if info:
            bucket = R.classify(info["tags"], info["title"], pol)[0]
            if bucket in cfg.get("design_buckets", []):
                return "user", f"task is {bucket} work"
        else:
            return "user", "task tags unknown"
    except Exception:  # noqa: BLE001 - when unsure, leave it with user
        return "user", "task tags unreadable"
    return "orchestrator", "routine plan gate"


# ------------------------------------------------------------- scrape fallback

def scrape(pane, pol):
    pats = pol.get("stops", {}).get("scrape_patterns", [])
    if not pane or not pats:
        return None
    rx = re.compile("|".join(re.escape(p) for p in pats))
    for line in reversed(pane.splitlines()):
        if rx.search(line):
            return clean(line, 100)
    return None


def clean(s, n):
    s = re.sub(r"\s+", " ", s.replace('"', "'")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


# ------------------------------------------------------------- read

def read(worktree, task, state_file=None, pane=None, pol=None, lookup=None, facts=None):
    if pol is None:
        pol = json.loads(portable.read_text(config.load(None if facts is not None else worktree).routing_policy))
    out = {"status": "unknown", "task": int(task), "path": None}
    path, why = find(worktree, task, state_file)
    state = None
    if state_file:
        try:
            state = portable.read_json(state_file)
        except (OSError, ValueError):
            state = None
    if path:
        out["path"] = path
        rec = None
        try:
            rec = portable.read_json(path)
        except (PermissionError, FileNotFoundError):
            why = "missing"  # deleted, or still locked after retries (being written or replaced)
        except (OSError, ValueError) as e:
            why = f"invalid: {e.__class__.__name__}"
        if rec is not None:
            # Workers may name the operator; everything after this line says "user".
            if isinstance(rec, dict) and config.load(worktree).is_operator(rec.get("needs")):
                rec["needs"] = "user"
            bad = validate(rec)
            if bad:
                why = f"invalid: {bad}"
            else:
                old = stale(rec, worktree, state, facts)
                why = f"stale: {old}" if old else None
        if not why:
            needs, reason = classify_needs(rec, task, pol, lookup)
            rec_label = next((o["label"] for o in rec["options"] if o["recommended"]), None)
            out.update(status="ok", kind=rec["kind"], stage=rec["stage"], needs=needs, needs_file=rec["needs"],
                       reclassified=needs != rec["needs"], why=reason, summary=rec["summary"],
                       options=[o["label"] for o in rec["options"]], recommended=rec_label,
                       evidence=rec["evidence"], pr_url=rec["pr_url"], commit=rec["commit"])
            return out
    out["why"] = why
    s = scrape(pane, pol)
    if s:
        out["scrape"] = s
    return out


def fragment(r):
    if r["status"] == "ok":
        was = f" was={r['needs_file']}" if r["reclassified"] else ""
        return f"stop={r['kind']} needs={r['needs']}{was} \"{clean(r['summary'], 160)}\""
    frag = f"stop=unknown({r['why']})"
    if r.get("scrape"):
        frag += f" scrape=\"{r['scrape']}\""
    return frag


def write_out(out, r):
    """The record for the board. Best effort: on Windows board.py may hold the file open past
    the retries, and then the board keeps the previous record until the next pass. The temp
    name is unique because two pollers (the watcher and wait_event.sh) can write the same out."""
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(out)),
                                   prefix=os.path.basename(out) + ".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            json.dump(r, f, ensure_ascii=False)
        portable.replace(tmp, out)
    except OSError:
        if tmp is None:
            return
        try:
            os.remove(tmp)
        except OSError:
            pass


def main(argv):
    if argv in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if len(argv) < 3 or argv[0] != "read":
        print("usage: stop.py read <worktree> <task> [--state F] [--out F] [--facts F] [--json] < pane", file=sys.stderr)
        return 2
    opt = {}
    rest = argv[3:]
    i = 0
    while i < len(rest):
        if rest[i] == "--json":
            opt["json"] = True
        elif rest[i] in ("--state", "--out", "--facts"):
            opt[rest[i][2:]] = rest[i + 1]
            i += 1
        i += 1
    pane = None if sys.stdin.isatty() else sys.stdin.read()
    facts = portable.read_json(opt["facts"]) if opt.get("facts") else None
    r = read(argv[1], argv[2], opt.get("state") or None, pane, facts=facts)
    if opt.get("out"):
        write_out(opt["out"], r)
    print(json.dumps(r, ensure_ascii=False) if opt.get("json") else fragment(r))
    return 0


if __name__ == "__main__":
    portable.utf8_stdio()
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as e:  # noqa: BLE001 - the poller must never die on a bad stop
        print(f"stop=unknown(reader error: {e.__class__.__name__})")
        sys.exit(0)
