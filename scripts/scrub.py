#!/usr/bin/env python3
"""Scan the publishable tree for private identifiers and credential signatures."""
import argparse
import math
import os
from collections import Counter
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

ROOT = Path(__file__).resolve().parents[1]

PRIVATE = {
    "home or volume path": re.compile(r"/(?:U[s]ers|V[o]lumes|home|mnt|media)/|[A-Z]:[\\/]+U[s]ers[\\/]", re.I),
    "machine socket": re.compile(r"(?:un[i]x://\S+|\b(?:server|rex)\.sock\b|Library/Applicatio[n](?:%20| )Support/)", re.I),
    "Rex instance identifier": re.compile(r"\b(?:session|block|window):[a-f0-9-]{8,}\b", re.I),
    "distribution or device data": re.compile(
        r"\b(?:app[_ -]?id|depot[_ -]?id|U[D]ID)\b"
        r"|\b\d{8}-[0-9A-F]{16}\b|\bcom\.[\w-]+\.[\w-]+(?:\.app)?\b", re.I),
    "real-looking task or review number": re.compile(r"(?<![\w#])#\d{3,}\b|\bpull/\d{2,}\b|\b(?:PR|task)[\s#:-]+\d{3,}\b", re.I),
    "email or private artifact link": re.compile(
        r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+|https?://(?:claude\.ai|chatgpt\.com)/", re.I),
}
SECRET = {
    "private key": re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"),
    "provider token": re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[\w]{30,}|(?:AKIA|ASIA)[A-Z0-9]{16}"
        r"|sk-(?:ant-|proj-|live_|test_)?[\w-]{24,}|xox[baprs]-[\w-]{14,}"
        r"|AIza[\w-]{35}|g(?:lp|lr|lt)at-[\w-]{20,}|npm_[A-Za-z0-9]{32,})\b"),
    "bearer or basic credential": re.compile(r"\bAuthorization[\s'\"=:]+(?:Bearer|Basic)\s+[A-Za-z0-9+/_.=-]{16,}", re.I),
    "URL with credentials": re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@[^\s/]+", re.I),
    "JWT": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
}
ASSIGNMENT = re.compile(
    r"\b(?:[A-Z0-9]+[_-])*(?:api[_-]?key|token|password|secret)\b[\"']?\s*[:=]\s*[\"']?([A-Z0-9+/_=-]{12,})",
    re.I,
)
RUNTIME = re.compile(
    r"(?:^|/)(?:\.env(?:\..+)?|\.rex-orchestrator\.json|\.tabs_last|\.evidence|"
    r"\.pytest_cache|__pycache__|STOP\.json(?:\.tmp)?|WORKFLOW_STATE\.json|ledger\.jsonl|"
    r"\.?scrub-denylist|route_cache\.json|.*_ids\.txt|.*\.bak[^/]*|.*\.(?:db|sqlite3?|pyc|pem|key|p12))(?:/|$)", re.I,
)


def default_denylist():
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config_home / "rex-orchestrator" / "scrub-denylist"


def load_denylist(path):
    terms = {False: set(), True: set()}
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = unicodedata.normalize("NFKC", line.strip())
        if not entry or entry.startswith("#"):
            continue
        exact = entry.startswith("case:")
        term = entry.removeprefix("case:").strip() if exact else entry
        if not term:
            raise ValueError("blank case-sensitive denylist entry")
        terms[exact].add(term if exact else term.casefold())
    return [(exact, re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(words))) + r")(?!\w)"))
            for exact, words in terms.items() if words]


def line_findings(line, denylist=()):
    if denylist:
        normalized = unicodedata.normalize("NFKC", line)
        if any(pattern.search(normalized if exact else normalized.casefold()) for exact, pattern in denylist):
            yield "local denylist match"
    for rules in (PRIVATE, SECRET):
        for name, pattern in rules.items():
            if pattern.search(line):
                yield name
    for assignment in ASSIGNMENT.finditer(line):
        token = assignment[1]
        entropy = -sum((n / len(token)) * math.log2(n / len(token)) for n in Counter(token).values())
        if entropy >= 3.0:
            yield "credential-like assignment"
            break


def release_paths(root):
    result = subprocess.run(
        ["git", "-C", str(root), "-c", "core.excludesFile=/dev/null", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True, check=True,
    )
    return sorted(set(result.stdout.decode().split("\0")) - {""})


def scan(root, files, denylist=()):
    for name in files:
        path = root / name
        if RUNTIME.search(name) and not (name == "templates/ledger.jsonl" and path.is_file() and path.stat().st_size == 0):
            yield name, 0, "runtime or credential file"
        for pattern in line_findings(name, denylist):
            yield name, 0, pattern
        if path.is_symlink():
            yield name, 0, "symlink requires removal from release"
            continue
        try:
            data = path.read_text(encoding="utf-8")
            if chr(0) in data:
                raise ValueError("binary data")
        except (OSError, UnicodeError, ValueError):
            yield name, 0, "unreadable or binary file"
            continue
        for line_number, line in enumerate(data.splitlines(), 1):
            for rule in line_findings(line, denylist):
                yield name, line_number, rule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--denylist", type=Path, help="local UTF-8 denylist (defaults to the per-user config file when present)")
    args = parser.parse_args()
    path = args.denylist if args.denylist is not None else default_denylist()
    try:
        denylist = load_denylist(path)
    except FileNotFoundError:
        if args.denylist is not None:
            parser.exit(2, "Scrub failed: the specified denylist is missing.\n")
        denylist = ()
    except (OSError, ValueError):
        parser.exit(2, "Scrub failed: could not read the local denylist.\n")
    files = release_paths(ROOT)
    if not files:
        print("Scrub failed: no release files found.", file=sys.stderr)
        return 1
    findings = list(scan(ROOT, files, denylist))
    paths = {name: i for i, name in enumerate(files, 1)}
    sensitive_paths = {name for name, line, _ in findings if line == 0}
    for name, line, rule in findings:
        location = f"release path #{paths[name]}" if name in sensitive_paths else name
        print(f"{location}:{line}: {rule}", file=sys.stderr)
    print(f"Scrub {'failed' if findings else 'passed'}: {len(files)} files, {len(findings)} findings.")
    return bool(findings)


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    sys.exit(main())
