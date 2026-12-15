#!/usr/bin/env python3
"""state.py: edit STATE.md sections without hand-editing the whole file.

Usage: state.py [--state DIR] <command> [args]      (DIR defaults to the configured state directory)
  needs-add "<text>"          add a bullet to "## Needs you" (skipped if already there)
  needs-rm <pattern>          remove bullets in that section matching the pattern (regex or text, case-insensitive)
  assign-set <wt> "<block>"   replace or add the "### " block for a worktree; first line is the heading
  assign-free <wt> "<note>"   replace the worktree's block with "### <wt>: free (<note>)"
  done-add "<entry>"          prepend the entry to the first line under "## Done today"
  queue-add "<text>" | queue-rm <pattern>     same as needs-*, for "## Queue (next up)"
  hold-add "<text>" | hold-rm <pattern>       same as needs-*, for "## Holds"
  show <section>              print a section (needs, assign, done, queue, holds, or any heading text)
Everything else in the file is left alone. Commands are idempotent. Warns on stderr past 150 lines.

A worktree's block is the "### " block whose heading names it as owner: "### worker-a: free", or
"### #<id> update docs: worker-a, claude opus high" (owner = worktree basename after start, ": " or ", ").
If none matches, a block whose body has a line "worktree: <wt>" is used. Otherwise a new block is appended.
"""
import os
import portable
import config
import re
import sys
import tempfile

SECTIONS = {"needs": "Needs you", "assign": "Assignments", "done": "Done today",
            "queue": "Queue", "holds": "Holds", "hold": "Holds"}
MAX_LINES = 150


def warn(msg):
    print("state.py: " + msg, file=sys.stderr)


def find_section(lines, name):
    """(start, end): start = heading index, end = index of next '## ' heading (or len)."""
    title = SECTIONS.get(name.lower(), name)
    key = title.lower()
    settings = config.load()
    start = None
    for i, ln in enumerate(lines):
        if ln.startswith("## "):
            if start is not None:
                return start, i
            if key in ln[3:].lower() or settings.heading_matches(ln[3:], title):
                start = i
    return (start, len(lines)) if start is not None else (None, None)


def ensure_section(lines, name):
    s, e = find_section(lines, name)
    if s is None:
        title = SECTIONS.get(name.lower(), name)
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(["## " + title, ""])
        s, e = find_section(lines, name)
    return s, e


def last_content(lines, s, e):
    """Index of the last non-blank line in (s, e), or s if the body is empty."""
    for i in range(e - 1, s, -1):
        if lines[i].strip():
            return i
    return s


def bullet_add(lines, section, text):
    s, e = ensure_section(lines, section)
    entry = "- " + text.strip()
    if any(ln.strip() == entry for ln in lines[s + 1:e]):
        return False
    at = last_content(lines, s, e)
    if at == s:  # empty body: keep a blank line after the heading
        lines[s + 1:s + 1] = ["", entry]
        if s + 3 < len(lines) and lines[s + 3].strip():
            lines.insert(s + 3, "")
    else:
        lines.insert(at + 1, entry)
    return True


def bullet_rm(lines, section, pattern):
    s, e = find_section(lines, section)
    if s is None:
        return 0
    try:
        rx = re.compile(pattern, re.I)
    except re.error:
        rx = re.compile(re.escape(pattern), re.I)
    removed, i = 0, s + 1
    while i < e:
        if lines[i].lstrip().startswith("- ") and rx.search(lines[i]):
            j = i + 1  # continuation lines: indented, non-bullet
            while j < e and lines[j].startswith((" ", "\t")) and not lines[j].lstrip().startswith("- "):
                j += 1
            del lines[i:j]
            e -= j - i
            removed += 1
        else:
            i += 1
    return removed


def blocks(lines):
    s, e = find_section(lines, "assign")
    if s is None:
        return None, None, []
    idx = [i for i in range(s + 1, e) if lines[i].startswith("### ")]
    out = []
    for n, i in enumerate(idx):
        end = idx[n + 1] if n + 1 < len(idx) else e
        while end > i + 1 and not lines[end - 1].strip():
            end -= 1
        out.append((i, end))
    return s, e, out


def owner_rx(wt):
    return re.compile(r"(?:^### |: |, |\()" + re.escape(wt) + r"(?=[,:. )]|$)")


def find_block(lines, wt):
    s, e, bl = blocks(lines)
    rx = owner_rx(wt)
    hits = [b for b in bl if rx.search(lines[b[0]])]
    if not hits:
        brx = re.compile(r"^\s*-?\s*(?:worktree|wt)\s*[:=]\s*" + re.escape(wt) + r"\b", re.I)
        hits = [b for b in bl if any(brx.search(x) for x in lines[b[0] + 1:b[1]])]
    if len(hits) > 1:
        warn(f"{len(hits)} blocks name {wt}; using the first")
    return hits[0] if hits else None


def assign_put(lines, wt, text):
    new = text.strip("\n").split("\n")
    if not new[0].startswith("### "):
        new[0] = "### " + new[0]
    if not owner_rx(wt).search(new[0]):
        warn(f"heading does not name {wt} as owner; a later assign-set for it will not find this block")
    hit = find_block(lines, wt)
    if hit:
        if lines[hit[0]:hit[1]] == new:
            return False
        lines[hit[0]:hit[1]] = new
        return True
    s, e = ensure_section(lines, "assign")
    at = last_content(lines, s, e)
    lines[at + 1:at + 1] = [""] + new
    nxt = at + 2 + len(new)
    if nxt < len(lines) and lines[nxt].strip():
        lines.insert(nxt, "")
    return True


def done_add(lines, entry):
    s, e = ensure_section(lines, "done")
    entry = entry.strip()
    for i in range(s + 1, e):
        if lines[i].startswith("- "):
            body = lines[i][2:]
            if entry in [x.strip() for x in body.split(", ")]:
                return False
            lines[i] = "- " + entry + ", " + body
            return True
    return bullet_add(lines, "done", entry)


def show(lines, name):
    s, e = find_section(lines, name)
    if s is None:
        print(f"state.py: no section matching {name!r}", file=sys.stderr)
        return 1
    print("\n".join(lines[s:e]).rstrip("\n"))
    return 0


def main(argv):
    state = None
    if len(argv) >= 2 and argv[0] == "--state":
        state, argv = argv[1], argv[2:]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    state = state or str(config.load().state_dir)
    path = os.path.join(state, "STATE.md")
    if not os.path.exists(path):
        warn(f"{path} missing")
        return 1
    with open(path, encoding="utf-8") as f:
        text = f.read()
    lines = text.split("\n")  # a trailing newline stays as a final "" so the file round-trips
    cmd, a = argv[0], argv[1:]
    need = {"needs-add": 1, "needs-rm": 1, "assign-set": 2, "assign-free": 1, "done-add": 1, "queue-add": 1,
            "queue-rm": 1, "hold-add": 1, "hold-rm": 1, "show": 1}
    if cmd not in need or len(a) < need[cmd]:
        print(__doc__, file=sys.stderr)
        return 2
    changed = False
    if cmd == "show":
        return show(lines, a[0])
    if cmd.endswith("-add") and cmd != "done-add":
        changed = bullet_add(lines, cmd.split("-")[0], a[0])
    elif cmd.endswith("-rm"):
        n = bullet_rm(lines, cmd.split("-")[0], a[0])
        changed = n > 0
        print(f"removed {n}")
    elif cmd == "done-add":
        changed = done_add(lines, a[0])
    elif cmd == "assign-set":
        changed = assign_put(lines, a[0], a[1])
    elif cmd == "assign-free":
        note = a[1].strip() if len(a) > 1 else ""
        changed = assign_put(lines, a[0], f"### {a[0]}: free" + (f" ({note})" if note else ""))
    if changed:
        out = "\n".join(lines)
        if not out.endswith("\n"):
            out += "\n"
        fd, tmp = tempfile.mkstemp(dir=state, prefix=".STATE.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(out)
        portable.replace(tmp, path)
    else:
        print("no change")
    if len(lines) - (lines[-1] == "") > MAX_LINES:
        warn(f"STATE.md is {len(lines)} lines (over {MAX_LINES}); move history to journal.md")
    return 0


if __name__ == "__main__":
    portable.utf8_stdio()
    sys.exit(main(sys.argv[1:]))
