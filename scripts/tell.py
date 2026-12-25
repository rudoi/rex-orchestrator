#!/usr/bin/env python3
"""Send a message to another agent without disturbing what the operator is typing.

  tell.py TEXT                 to the coordinator of this checkout
  tell.py --to TARGET TEXT     to a pane (block ID), or to a coordinator by its state directory

  --urgent      a coordinator hears it during its turn instead of after it
  --from NAME   who is writing (default: this checkout's folder name)
  --wait SECS   how long to wait for a worker's empty input box (default 60)
TEXT can be - to read standard input.

A coordinator's message goes into its inbox, and its watcher announces it when the input box is empty.
Coordinators are known from this checkout's config: its own, and the ones in quota_ledgers.
Any other pane has no inbox. The text is typed there once no prompt is open and the input box is empty,
even while the agent works. Only Claude Code's box can be checked, so other programs are refused.
A pane that this machine's Rex does not have is looked for on the configured hosts (rex -S).
Exit codes: 0 queued or sent, 3 not sent (the reason is printed), 2 wrong arguments.
"""
import argparse
from pathlib import Path
import sys
import time

import config
import inbox
import portable
import watcher


def find_coordinator(target, settings):
    """The state directory that target names, or None when it is some other pane."""
    if Path(target).is_dir():
        return Path(target).resolve()
    for state in [settings.state_dir, *(p.parent for p in settings.quota_ledgers)]:
        pane = watcher.coordinator(state)
        if pane and (pane == target or (len(target) >= 6 and pane.endswith(target))):
            return state
    return None


def find_server(pane, settings):
    """The Rex server that has this pane: "" for this machine, None when no configured host has it."""
    for spec in settings.hosts.values():
        if watcher.rex_json("block", "call", "-s", pane, "-b", pane, "process", "{}", server=spec["server"]) is not None:
            return spec["server"]
    return None


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--to")
    parser.add_argument("--from", dest="sender")
    parser.add_argument("--urgent", action="store_true")
    parser.add_argument("--wait", type=float, default=60)
    parser.add_argument("text")
    args = parser.parse_args(argv)
    text = (sys.stdin.read() if args.text == "-" else args.text).strip()
    if not text:
        parser.error("the message is empty")
    top = config.git_path(".", "rev-parse", "--show-toplevel")
    sender = " ".join((args.sender or (top or Path.cwd()).name).split())
    settings = config.load()
    state = find_coordinator(args.to, settings) if args.to else settings.state_dir
    if state:
        if not watcher.coordinator(state):
            print(f"tell: not sent: no coordinator is recorded in {state}", file=sys.stderr)
            return 3
        # Indented, so a line of the message cannot pass for an event of its own.
        body = text.replace("\n", "\n    ")
        inbox.add(state, f"MESSAGE from {sender}{' (URGENT)' if args.urgent else ''}: {body}",
                  **{"from": sender}, **({"urgent": True} if args.urgent else {}))
        beat = inbox.health(state)
        if not beat or beat["age"] > inbox.STALE_SECS:
            print("tell: queued, but that coordinator's watcher is not running, so nothing will announce it", file=sys.stderr)
        else:
            print("queued")
        return 0
    server = find_server(args.to, settings)
    if server is None:
        print("tell: not sent: pane not found on this machine or any configured host", file=sys.stderr)
        return 3
    how = {}
    if server:
        how = {"look": lambda pane, midturn: watcher.look(pane, midturn, server=server),
               "send": lambda line: watcher.rex("send", "--submit", "-s", args.to, "-b", args.to, line,
                                                server=server) is not None}
    end = time.time() + args.wait
    while True:
        why = watcher.type_line(args.to, f"[from {sender}] {text}", midturn=True, **how)
        if why is None:
            print("sent")
            return 0
        if why in ("not running Claude Code", "pane not found") or time.time() > end:
            print(f"tell: not sent: {why}", file=sys.stderr)
            return 3
        time.sleep(2)


if __name__ == "__main__":
    portable.utf8_stdio()
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError) as e:
        print(f"tell: not sent: {e}", file=sys.stderr)
        sys.exit(3)
