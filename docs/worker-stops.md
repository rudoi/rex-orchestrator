# Worker stops

Workers should publish a version 1 JSON object before a gate, question, block, screen or host-resource reservation, or verified workflow completion. Use `plans/<id>-<name>/STOP.json` in the assigned checkout. Use a temporary sibling file and rename it into place after validating it. Remove the stop on accepted continuation. Keep it out of Git.

The reference [jq validator](validate-stop.jq) checks all nine fields. The reader additionally checks the assignment and revision.

| Field | Contract |
| --- | --- |
| `version` | Integer 1. |
| `kind` | `gate`, `question`, `blocked`, `screen_request`, `host_request`, or `done`. |
| `stage` | `plan`, `refine`, `fracture`, `singletonize`, `loss_check`, `sequencing`, `implementing`, `testing`, `staging`, `review_gate`, `finalization`, or `complete`. |
| `summary` | Short description of why the worker stopped. |
| `options` | Array of objects with a nonblank `label` and boolean `recommended`. At most one can be recommended. |
| `needs` | `user` or `orchestrator`. A screen request or host request needs the orchestrator. A review gate needs the user. The reader also accepts a name from the config's `operator_names` as `user`. |
| `evidence` | Array of local paths, or an empty array. |
| `commit` | Full lowercase commit SHA for the worker's current HEAD, or the verified integrated commit for `done`. |
| `pr_url` | HTTPS URL or JSON null. Required for `done`. |
| `resource` | Only on `host_request`, and required there: the name of a resource in the host's budget, such as `build`. No other kind carries a tenth field. |

When a workflow state file exists, use its stage and PR URL. For an unmerged stop, publish at the current HEAD. For verified workflow completion, use `kind: "done"`, `stage: "complete"`, `needs: "orchestrator"`, and empty options. The reader checks that the commit is on the configured integration ref. Plain tasks can report completion through their terminal result without a PR.

```bash
jq -esf "$KIT/docs/validate-stop.jq" "$PLAN/STOP.json.tmp" &&
  mv "$PLAN/STOP.json.tmp" "$PLAN/STOP.json"
```

A worker on a machine with a resource budget publishes `host_request` before it starts anything the budget counts, and waits. The orchestrator answers once `host.py reserve` grants the resource. When the worker is done it says so, and the orchestrator runs `host.py release`.

A stale or invalid stop is displayed as unknown. The routing policy can show a routine plan gate as needing the orchestrator. The board retains the value originally published by the worker.
