# Gates

Read the typed stop and, when needed, inspect the worker pane. Record the task, why it stopped, what evidence is available, and who should act. For a decision owned by the operator, relay their answer verbatim and confirm the worker received it. For a shared resource request, use the coordination playbook.

Use the configured merge rules and the exact published revision when checking review and merge authorization. Recheck after a revision changes. Close a plain task after checking its result and close a merge-backed task after verifying its integration. Use `scripts/tasks.py --repo "$WORKER_PATH" done "$TASK_ID"`.

Review pages and captures stay local. Share their paths with the operator. Workers clearing an accepted stop should remove only the stop for that assignment.
