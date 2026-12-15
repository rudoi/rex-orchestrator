#!/usr/bin/env python3
"""Summarize Codex token usage from explicitly selected local session logs."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

TOKEN_KEYS = ("input_tokens", "cached_input_tokens", "output_tokens")
WORKFLOW_TASK = re.compile(r"\$workflow\s+#?([1-9]\d*)\b")


def counts(paths):
    summary = defaultdict(Counter)
    seen = set()
    for path in paths:
        task, worktree, latest = None, None, {}
        with path.open(encoding="utf-8") as source:
            for line in source:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                payload = event.get("payload") or {}
                if task is None:
                    match = WORKFLOW_TASK.search(line)
                    if match:
                        task = int(match[1])
                if worktree is None and payload.get("cwd"):
                    worktree = Path(payload["cwd"]).name
                if event.get("type") != "token_usage_record":
                    continue
                usage = payload.get("thread_token_usage") or payload.get("usage")
                if usage:
                    thread = payload.get("thread_id") or path.resolve()
                    latest[thread] = payload.get("model") or "unknown", usage
        for thread, (model, usage) in latest.items():
            if thread in seen:
                continue
            seen.add(thread)
            row = summary[(task, model, worktree)]
            for key in TOKEN_KEYS:
                row[key] += usage.get(key, 0)
            row["threads"] += 1
    return summary


def report(rows, rates):
    output = []
    for (task, model, worker), totals in sorted(rows.items(), key=lambda item: str(item[0])):
        row = {"task": task, "model": model, "worktree": worker, **totals}
        if model in rates:
            rate = rates[model]
            uncached = max(0, totals["input_tokens"] - totals["cached_input_tokens"])
            row["estimated_usd"] = round((uncached * rate["input"]
                                          + totals["cached_input_tokens"] * rate["cached_input"]
                                          + totals["output_tokens"] * rate["output"]) / 1_000_000, 6)
        output.append(row)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+", type=Path)
    parser.add_argument("--rates", type=Path, help="JSON mapping model IDs to input, cached_input, and output USD rates per million tokens")
    args = parser.parse_args()
    rates = json.loads(args.rates.read_text(encoding="utf-8")) if args.rates else {}
    print(json.dumps(report(counts(args.logs), rates), indent=2))


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    main()
