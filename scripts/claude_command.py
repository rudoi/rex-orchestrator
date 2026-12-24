#!/usr/bin/env python3
"""Check that Claude Code ran a slash command, instead of taking it as text.

  claude_command.py NAME TEXT --since EPOCH [--wait SECS]

Claude Code turns a message that is long or has several lines into pasted text, and a command in it
never runs. The screen looks the same either way, so this reads the session transcripts written since
EPOCH for the command with TEXT in its arguments. Pick a TEXT no other session uses, such as the
path of the brief. Exit codes: 0 the command ran, 1 no sign of it.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time

TAIL_BYTES = 2_000_000  # transcripts can be huge, and the start is at the end


def projects():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


def recent_lines(since):
    for path in projects().glob("*/*.jsonl"):
        try:
            if path.stat().st_mtime < since:
                continue
            with open(path, "rb") as f:
                f.seek(max(0, path.stat().st_size - TAIL_BYTES))
                data = f.read()
        except OSError:
            continue
        yield from data.decode("utf-8", "replace").split("\n")


def ran(name, text, since):
    tag = f"<command-name>/{name}</command-name>"
    for line in recent_lines(since):
        if tag not in line:
            continue
        try:
            record = json.loads(line)
            at = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00")).timestamp()
            content = record["message"]["content"]
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if isinstance(content, list):
            content = " ".join(part.get("text", "") for part in content if isinstance(part, dict))
        # A command message starts with its tags. Text that only quotes them does not count.
        if record.get("type") == "user" and at >= since and str(content).lstrip().startswith("<command-") \
                and tag in content and text in content.partition("<command-args>")[2]:
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    parser.add_argument("text")
    parser.add_argument("--since", type=float, required=True)
    parser.add_argument("--wait", type=float, default=0)
    a = parser.parse_args()
    end = time.monotonic() + a.wait
    while True:
        if ran(a.name.lstrip("/"), a.text, a.since):
            return 0
        if time.monotonic() >= end:
            return 1
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
