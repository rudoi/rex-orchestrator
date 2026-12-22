# Running the orchestrator with Codex or Antigravity

Use `scripts/orch.sh up codex` or `scripts/orch.sh up agy` from the project checkout. Both start with the role prompt and the same local state. The Orchestrator role works with `scripts/inbox.sh --wait 540` in a foreground loop, which returns when the Watch pane queues an event. Tell the operator in the Rex pane when their input is needed.
