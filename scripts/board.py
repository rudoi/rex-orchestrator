#!/usr/bin/env python3
"""Orchestrator board: the Rex pane beside the orchestrator. Redraws every 15 s.

Width-responsive. It re-measures the pane on every redraw:
  narrow (< 48 cols, designed for 32): one line per assignment, two-letter
          providers, needs wrapped to two lines each, compact quota.
  wide   (>= 48 cols): full tab titles, provider names, longer needs, quota with
          the five-hour reset.

Reads: assign.txt, .tabs_last/<wt> (live tab title), <wt>.ledger
("<id> <stage> <provider>") and <wt>.stop (the worker's STOP.json as stop.py read it)
written by tabs.sh, STATE.md's "Needs you" and "Holds" sections, and the latest
quota snapshot in ledger.jsonl. Read-only.

A flagged row with a stop gets a second line: "↳ kind → who: summary" (yellow when
user, cyan when the orchestrator; "*" = a plan gate shown as the orchestrator's
though the file named the user). Stops that need user are also listed under NEEDS YOU.

Usage: board.py [state-dir] [--once] [--width N]
"""
import os
import config
import inbox
import watcher
import portable
import re
import shutil
import sys
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger  # noqa: E402  (load, ts, now, WEEK)
import json  # noqa: E402

B, D, Y, R, G, C, N = "\033[1m", "\033[2m", "\033[33m", "\033[31m", "\033[32m", "\033[36m", "\033[0m"
FLAGS = "✋❓🔐⛔"
PROV = {"claude": "cl", "codex": "cx", "agy": "ag", "agyc": "ag-cl"}  # agyc = agy Claude/GPT pool
STAGE = {"plan": "plan", "refine": "rfn", "fracture": "frac", "singletonize": "sngl", "loss_check": "loss",
         "sequencing": "seq", "implementing": "impl", "testing": "test", "staging": "stg",
         "review_gate": "gate", "finalization": "fin", "complete": "done", "none": "—"}


def cw(ch):
    if unicodedata.combining(ch) or ch in "️‍":
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" or ord(ch) >= 0x1F300 else 1


ESC_RE = re.compile(r"\033\]8;;[^\033]*\033\\|\033\[[0-9;]*m")


def link(text, url):
    """OSC 8 hyperlink: terminals that support it show clickable text; others show the text."""
    return f"\033]8;;{url}\033\\\033[94;4m{text}\033[24;39m\033]8;;\033\\"


def width(s):
    return sum(cw(c) for c in ESC_RE.sub("", s))


def lpad(s, w):
    """Left-align s in w display columns (emoji-aware)."""
    return s + " " * max(0, w - width(s))


def rpad(s, w):
    return " " * max(0, w - width(s)) + s


def clip(s, w):
    """Cut plain text to w display columns, with an ellipsis when cut."""
    if width(s) <= w:
        return s
    out, used, i = "", 0, 0
    while i < len(s):
        m = ESC_RE.match(s, i)
        if m:
            out += m.group(0)
            i = m.end()
            continue
        c = s[i]
        if used + cw(c) > w - 1:
            break
        out += c
        used += cw(c)
        i += 1
    if "\033]8;;" in out and not out.endswith("\033]8;;\033\\"):
        out += "\033[24;39m\033]8;;\033\\"
    return out + "…"


def wrap(s, w, lines):
    words, out, cur = s.split(), [], ""
    for wd in words:
        if not cur:
            cur = wd
        elif width(cur) + 1 + width(wd) <= w:
            cur += " " + wd
        else:
            out.append(cur)
            cur = wd
    if cur:
        out.append(cur)
    if len(out) > lines:
        out = out[:lines]
        last = out[-1]
        out[-1] = last + " …" if width(last) + 2 <= w else last + "…" if width(last) == w - 1 else clip(last, w - 1)
    return [clip(x, w) for x in out]


def read(path, default=""):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return default


def section(state, name):
    out, on = [], False
    settings = config.load()
    for line in read(os.path.join(state, "STATE.md")).splitlines():
        if line.startswith("## "):
            on = settings.heading_matches(line[3:], name)
            continue
        if on and line.strip():
            out.append(line)
    return out


def plain(md):
    md = re.sub(r"^\s*[-*]\s*", "", md)
    md = re.sub(r"\*\*|`", "", md)
    md = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", lambda m: link(m.group(1).replace(" ", "\u00a0"), m.group(2)), md)
    md = re.sub(r"(?<![;(])\b(https?://\S+?)([),.;:!?]?)(?=\s|$)", lambda m: link("page", m.group(1)) + m.group(2), md)
    return md.strip()


def ere(text):
    """Escape literal text for pgrep's extended regex (re.escape also escapes harmless characters)."""
    return re.sub(r"([\\.+*?()\[\]{}|^$])", r"\\\1", text)


def running(script, state=None):
    """Whether a kit script runs, for this state directory when one is given."""
    pattern = script
    if state:
        pattern += ".*" + ere(str(state).replace("\\", "/").rstrip("/") + "/")
    return bool(portable.processes(pattern))


def screen_holders(state):
    """{worktree: pid} for running processes that match the config's screen_process."""
    rule_ = config.load().screen_process
    if not rule_:
        return {}
    names = {a["wt"] for a in assignments(state)} | {p.name for p in config.load().worktrees}
    found = {}
    for row in portable.processes(ere(rule_["match"])):
        pid, _, command = row.partition(" ")
        if any(text in command for text in rule_.get("exclude", [])):
            continue
        parts = command.replace("\\", "/").split("/")
        found.setdefault(next((part for part in parts if part in names), "?"), f"pid {pid}")
    return found


def assignments(state):
    rows = []
    for line in read(os.path.join(state, "assign.txt")).splitlines():
        f = line.split()
        if len(f) < 5 or f[0] not in ("wf", "task"):
            continue
        wt, tid, desc = config.assignment(f[1])[0], f[2], " ".join(f[5:])
        title = read(os.path.join(state, ".tabs_last", wt), f"{wt} {tid} … {desc}")
        led = read(os.path.join(state, ".tabs_last", wt + ".ledger")).split()
        stage = led[1] if len(led) > 1 else "?"
        prov = led[2] if len(led) > 2 else "?"
        m = re.match(rf"{re.escape(wt)} {tid} (\S+)", title)
        glyphs = m.group(1) if m else "…"
        flagged = any(c in title for c in FLAGS)
        since = read(os.path.join(state, ".tabs_last", f"{wt}.{tid}.finished")).split()
        minutes = int(time.time() - int(since[0])) // 60 if since and since[0].isdigit() else 0
        rows.append(dict(wt=wt, id=tid, desc=desc, title=title, glyphs=glyphs, stage=stage, prov=prov,
                         finished=minutes if minutes >= 10 else 0, flagged=flagged, stop=read_stop(state, wt, tid) if flagged else None))
    return rows


def read_stop(state, wt, tid):
    """tabs.sh's last read of the worker's STOP.json, or None."""
    try:
        with open(os.path.join(state, ".tabs_last", wt + ".stop"), encoding="utf-8") as f:
            r = json.load(f)
    except (OSError, ValueError):
        return None
    return r if str(r.get("task")) == str(tid) else None


def stop_text(st):
    """(colour, text) for a stop record, or None when there is nothing worth a line."""
    if not st:
        return None
    if st.get("status") == "ok":
        who = "orch" if st["needs"] == "orchestrator" else "you"
        star = "*" if st.get("reclassified") else ""
        rec = f" [{st['recommended']}]" if st.get("recommended") else ""
        return (Y if st["needs"] == "user" else C), f"↳ {st['kind']} → {who}{star}: {st['summary']}{rec}"
    if st.get("scrape"):
        return D, f"↳ ? {st['scrape']}"
    if st.get("why") and st["why"] != "missing":
        return D, f"↳ stop {st['why']}"
    return None


def quota_rows():
    q = ledger.latest_quota()
    if not q:
        return None, []
    rows, now = [], ledger.now()
    for p in ledger.quota_pools(q):
        if p not in q:
            continue
        r = dict(p=p, used=q[p], mark="", pace=None, left="", h5=None, h5left="", age=ledger.quota_age(q, p))
        if q.get(f"{p}_reset"):
            left = ledger.ts(q[f"{p}_reset"]) - now
            r["pace"] = round(q[p] - max(0.0, min(1.0, 1 - left / ledger.WEEK)) * 100) + 0
            r["mark"] = "▲" if r["pace"] > 5 else "▼" if r["pace"] < -5 else "="
            r["left"] = f"{left.days}d{left.seconds // 3600}h" if left.days else f"{left.seconds // 3600}h"
        if f"{p}_5h" in q:
            r["h5"] = q[f"{p}_5h"]
            if q.get(f"{p}_5h_reset"):
                l5 = ledger.ts(q[f"{p}_5h_reset"]) - now
                r["h5left"] = f"{l5.seconds // 3600}h{(l5.seconds // 60) % 60:02d}" if l5.total_seconds() > 0 else "reset"
        rows.append(r)
    return ledger.ts(q["ts"]).astimezone(), rows


def rule(label, w, color=B):
    tail = max(0, w - width(label) - 3)
    return f"{D}─{N} {color}{label}{N} {D}{'─' * tail}{N}"


def hosts_lines(state, w, sec):
    """HOSTS: each machine's budget use, holds and screens, from hosts.json and the latest
    remote mirror. Read-only and probe-free; shown only when a machine other than this one is
    configured or something is held."""
    try:
        settings = config.load()
    except Exception:
        return []
    try:
        with open(os.path.join(state, "hosts.json"), encoding="utf-8") as f:
            led = json.load(f)
    except (OSError, ValueError):
        led = {}
    labels = list(settings.hosts)
    if len(labels) < 2 and not any(e.get("holds") or e.get("screens") for e in led.values()):
        return []
    out = sec("HOSTS", w)
    for label in labels:
        spec = settings.hosts[label]
        entry = led.get(label, {})
        holds, screens = entry.get("holds", []), entry.get("screens", [])
        seen, bad = {}, ""
        if label != config.LOCAL:
            try:
                with open(os.path.join(state, "remote", label, "meta.json"), encoding="utf-8-sig") as f:
                    seen = json.load(f).get("resources", {})
            except (OSError, ValueError):
                pass
            if os.path.exists(os.path.join(state, "remote", label + ".error")):
                bad = f" {R}unreachable{N}"
        cap = spec["budget"]["capacity"]
        used = 0
        for name, res in spec["budget"]["resources"].items():
            held = sum(1 for h in holds if h.get("resource") == name)
            used += res.get("cost", 1) * max(held, seen.get(name, {}).get("count", 0))
        budget = f"{used}/{cap}" if cap is not None else "no budget"
        scr = f"screen {len(screens)}/{spec['screens']}"
        out.append(f" {B}{clip(label, 12)}{N} {D}{budget} · {scr}{N}{bad}")
        items = [f"{h['wt']} {h['resource']}" + (f" #{h['task']}" if h.get("task") else "") for h in holds]
        items += [f"{s_['wt']} screen" + (f" #{s_['task']}" if s_.get("task") else "") for s_ in screens]
        items += [f"{k} x{v['count']} running" for k, v in seen.items() if v.get("count")]
        for it in items:
            out.append(f"   {D}•{N} {clip(it, w - 5)}")
    return out


def draw(state, w, compact=0):
    narrow = w < 48
    out = []
    # compact: 0 full, 1 one line per item, 2 blank line only above each heading, 3 no blank lines
    def sec(title, width_, col=None):
        r_ = [rule(title, width_, col) if col else rule(title, width_)]
        if compact >= 3:
            return r_
        if compact == 2:
            return [""] + r_
        return [""] + r_ + [""]
    poll = f"{G}●{N}" if running("scripts/tabs.sh", state) else f"{R}○{N}"
    quota_on = f"{G}●{N}" if running("scripts/quota_loop.sh") else f"{D}○{N}"
    clock = time.strftime("%H:%M")
    if narrow:
        out.append(f"{B}ORCH{N} {D}{clock}{N}  {poll}{D}poll{N} {quota_on}{D}quota{N}")
    else:
        out.append(f"{B}ORCHESTRATOR{N}  {D}{time.strftime('%a %H:%M:%S')}  {os.path.basename(state)}{N}"
                   f"   {poll} {D}poller{N}  {quota_on} {D}quota loop{N}")

    watch = inbox.health(state)
    if watcher.coordinator(state) and (not watch or watch["age"] > inbox.STALE_SECS):
        out.append(f"{R}{clip('WATCHER STOPPED: reopening it', w)}{N}")
    elif watch and watch.get("unread"):
        held = f" ({watch['held']})" if watch.get("held") else ""
        out.append(f"{Y}{clip(str(watch['unread']) + ' events waiting' + held, w)}{N}")

    rows = assignments(state)
    out += sec(f"WORK {len(rows)}", w)
    if not rows:
        out.append(f" {D}none{N}")
    for r in rows:
        col = Y if r["flagged"] else ""
        if narrow:
            # wt  id  glyphs  stage  prov
            stage = STAGE.get(r["stage"], r["stage"][:4])
            prov = PROV.get(r["prov"], r["prov"][:2])
            left = f"{clip(r['wt'], 7):<7} {r['id']:>4} {r['glyphs']}"
            right = f"{stage:>4} {prov}"
            room = w - width(left) - width(right) - 3
            if room >= 4:
                left += " " + clip(r["desc"], room)
            pad = max(1, w - width(left) - width(right) - 1)
            out.append(f"{col}{left}{N}{' ' * pad}{D}{right}{N}")
        else:
            # Table: wt | id | glyphs | desc (fills) | stage | provider, columns sized to the widest cell.
            cw_wt = max(width(x["wt"]) for x in rows)
            cw_id = max(width(x["id"]) for x in rows)
            cw_gl = max(width(x["glyphs"]) for x in rows)
            cw_st = max(width(x["stage"]) for x in rows)
            cw_pr = max(width(x["prov"]) for x in rows)
            fixed = 1 + cw_wt + 2 + cw_id + 2 + cw_gl + 2 + 2 + cw_st + 2 + cw_pr
            room = max(4, min(w - fixed, max(width(x["desc"]) for x in rows)))
            desc = clip(r["desc"], room)
            out.append(f" {col}{lpad(r['wt'], cw_wt)}  {rpad(r['id'], cw_id)}  {lpad(r['glyphs'], cw_gl)}  "
                       f"{lpad(desc, room)}{N}  {D}{lpad(r['stage'], cw_st)}  {lpad(r['prov'], cw_pr)}{N}")
        if r["finished"]:
            ago = f"{r['finished'] // 60}h" if r["finished"] >= 60 else f"{r['finished']}m"
            out.append(f"   {C}{clip(f'↳ finished {ago} ago, tab not freed', w - 3)}{N}")
        st = None if (r["id"] in ("0", "") and compact) else stop_text(r["stop"])
        if st:
            for line in wrap(st[1], w - 3, 1 if compact else (2 if narrow else 1)):
                out.append(f"   {st[0]}{line}{N}")

    fc = [plain(x) for x in section(state, "Screen")]
    holders = screen_holders(state)
    if fc or holders or config.load().screen_process:
        out += sec("SCREEN", w, B + R if holders else B)
    if not holders and config.load().screen_process:
        out.append(f" {G}free now{N}")
    if holders:
        out.append(f" {R}in use:{N} " + ", ".join(f"{k} ({v})" for k, v in holders.items()) + f" {D}hands off{N}")
    for x in (fc or []):
        lines = wrap(x, w - 3, 1 if compact else 2)
        out.append(f" {D}•{N} {lines[0]}")
        out += [f"   {y}" for y in lines[1:]]

    out += hosts_lines(state, w, sec)

    needs = [plain(x) for x in section(state, "Needs you")]
    for r in rows:  # a worker's typed stop asking for user, unless STATE already lists the task
        st = r["stop"]
        if st and st.get("status") == "ok" and st["needs"] == "user" and not any(f"#{r['id']}" in n for n in needs):
            needs.append(f"#{r['id']} {r['wt']} (stop): {st['summary']}")
    out += sec(f"NEEDS YOU {len(needs)}" if needs else "NEEDS YOU", w, B + Y if needs else B)
    if not needs:
        out.append(f" {D}nothing{N}")
    for n in needs:
        lines = wrap(n, w - 3, 1 if compact else (2 if narrow else 3))
        out.append(f" {Y}•{N} {lines[0]}")
        out += [f"   {x}" for x in lines[1:]]

    holds = [plain(x) for x in section(state, "Holds")]
    if holds:
        out += sec("HOLDS", w)
        for h in holds:
            out.append(f" • {clip(h, w - 3)}")

    queue = [x for x in section(state, "Queue") if x.lstrip().startswith(("-", "*"))]
    out += sec(f"QUEUE {len(queue)}" if queue else "QUEUE", w)
    if not queue:
        out.append(f" {D}empty{N}")
    for q in queue:
        lines = wrap(plain(q), w - 3, 1 if compact else (2 if narrow else 3))
        out.append(f" {D}•{N} {lines[0]}")
        out += [f"   {x}" for x in lines[1:]]
    asof, qrows = quota_rows()
    if compact >= 2 and qrows:  # one line: "quota  cl 22% =+5 · cx 30% ▲+9 · ag 28% ▲+14"
        parts = []
        for r in qrows:
            mc = R if r["mark"] == "▲" else C if r["mark"] == "▼" else ""
            pace = f" {mc}{r['mark']}{r['pace']:+d}{N}" if r["pace"] is not None else ""
            parts.append(f"{PROV.get(r['p'], r['p'])} {r['used']}%{pace}" + (f" {R}{r['age']}h old{N}" if r["age"] is not None else ""))
        if compact == 2:
            out.append("")
        out.append(f" {B}QUOTA{N} " + f" {D}·{N} ".join(parts))
        return out
    out += sec("QUOTA" + (f" {asof:%H:%M}" if asof else ""), w)
    if not qrows:
        out.append(f" {D}no snapshot{N}")
    for r in qrows:
        mc = R if r["mark"] == "▲" else C if r["mark"] == "▼" else ""
        pace = f"{r['mark']}{r['pace']:+d}" if r["pace"] is not None else ""
        pace = f"{mc}{pace:<4}{N}" if mc else f"{pace:<4}"
        name = PROV.get(r["p"], r["p"]) if narrow else r["p"]
        line = f" {name:<{3 if narrow else 7}}{r['used']:>3}% {pace} {D}↻{r['left']}{N}"
        if r["h5"] is not None:
            line += f" {D}5h{N}{r['h5']}%"
            if not narrow and r["h5left"]:
                line += f" {D}↻{r['h5left']}{N}"
        out.append(line)
        if r["age"] is not None:
            out.append(f"   {R}↳ last read {r['age']}h ago: reader failing or loop stopped{N}")

    return out


def main():
    a = [x for x in sys.argv[1:]]
    if "-h" in a or "--help" in a:
        print(__doc__)
        return
    once = "--once" in a
    fixed = None
    if "--width" in a:
        fixed = int(a[a.index("--width") + 1])
    pos = [x for i, x in enumerate(a) if not x.startswith("--") and (i == 0 or a[i - 1] != "--width")]
    state = pos[0] if pos else str(config.load().state_dir)
    ledger.LEDGER = os.path.join(state, "ledger.jsonl")
    watched = time.time()  # when the watcher was last seen running, or last reopened
    while True:
        if not once:
            beat = inbox.health(state)
            if beat:
                watched = max(watched, time.time() - beat["age"])
            if time.time() - watched > inbox.STALE_SECS:
                watched = time.time()
                watcher.ensure_panes(state)
        ts = shutil.get_terminal_size((80, 24))
        # One column of slack: emoji width estimates can overrun and wrap.
        w = fixed or max(20, ts.columns - 1)
        try:
            lines = draw(state, w)
        except Exception as e:  # never let a bad input kill the pane
            lines = [f"{R}board error:{N} {clip(str(e), w - 13)}"]
        if once:
            print("\n".join(lines))
            return
        # Never print more rows than the pane holds: overflow scrolls, and each
        # redraw then stacks in scrollback (the "repeating board" bug).
        if not fixed and len(lines) > ts.lines - 1:
            for level in (1, 2, 3):  # too tall: one line per item, then drop spacer lines
                try:
                    lines = draw(state, w, compact=level)
                except Exception as e:
                    lines = [f"{R}board error:{N} {clip(str(e), w - 13)}"]
                    break
                if len(lines) <= ts.lines - 1:
                    break
        if not fixed and len(lines) > ts.lines - 1:
            hidden = len(lines) - (ts.lines - 2)
            lines = lines[: ts.lines - 2] + [f"{D}… {hidden} more lines below: make the pane taller{N}"]
        sys.stdout.write("\033[H\033[2J\033[3J" + "\n".join(lines))
        sys.stdout.flush()
        time.sleep(15)


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    main()
