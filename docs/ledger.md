# Routing ledger

The launcher seeds an empty `ledger.jsonl` in the configured state directory. The shipped [template](../templates/ledger.jsonl) has zero bytes. Every recorded line is one UTF-8 JSON object with a string `ev` and an ISO 8601 timestamp `ts` with offset. Writers append as events occur. Keep the live ledger local. It can contain task text, branch context, and quota usage.

| Event | Fields besides `ev` and `ts` |
| --- | --- |
| `stage` | Integer `task`, worktree basename `wt`, stage strings `from` and `to`, and `provider`, `model`, `effort`. First observation can use an empty `from`. |
| `provider` | Integer `task`, `wt`, `stage`, previous and current provider aliases `from` and `to`, and current `model`, `effort`. |
| `model` | Integer `task`, `wt`, `stage`, `provider`, `model`, `effort`. |
| `dispatch` | Integer `task`, `stage`, `provider`, optional `model` and `effort`, and string `reason`. |
| `note` | Integer `task`, optional `stage`, `provider`, `model`, `effort`, `outcome`, `friction`, integer `quality` from 1 to 5, and free-form `text`. For review reporting, optional integer `simplify_fixes`, `review_findings`, `review_serious`, `review_fixed`, and `rework`. Use optional `pr` to separate PRs for one task and optional `impl` to override inferred implementing model/effort. |
| `quota` | For each pool, a numeric `<pool>` percentage used, `<pool>_reset` timestamp, and `<pool>_read` timestamp. Optional `<pool>_5h` and `<pool>_5h_reset` describe the shorter window. |
| `shadow` | Integer `task`, `stage`, nested `real` and `route` objects with `provider`, `model`, and `effort`, booleans `agree` and `escalate`, list `escalate_why`, `bucket`, `tags`, `policy_version`, `policy_ids`, and string `reason`. |

Provider fields use the configured aliases. Models are strings supplied by dispatch or observed from the provider. A dash means unknown in watcher events. The weekly quota pool is normally the alias. The Antigravity driver can emit a second pool (`agyc` for the default alias, or `<alias>_secondary` for a renamed provider). A failed read retains the last values and previous read timestamp.

The watcher records stage, provider, and model events. A return to an earlier stage marks that run as reopened. A dispatch can also start an asynchronous shadow comparison. The orchestrator records observations and review counts:

```bash
scripts/ledger.sh dispatch "$TASK_ID" implementing "$PROVIDER" model="$MODEL" effort=medium "Plan is approved"
scripts/ledger.sh note "$TASK_ID" stage=implementing outcome=accepted friction=none quality=4 "Targeted checks passed"
scripts/ledger.sh note "$TASK_ID" stage=staging simplify_fixes=1 review_findings=2 review_serious=1 review_fixed=2 rework=0
scripts/ledger.sh quota "$PROVIDER=$PERCENT_USED" "${PROVIDER}_reset=$RESET_AT" "${PROVIDER}_read=$READ_AT"
```

Inspect runs and notes with `ledger.sh report`, quota pace with `ledger.sh pace`, and review findings with `quality.py`. The [routing playbook](../playbooks/routing.md) explains how the scheduler uses them.
