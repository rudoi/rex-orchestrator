# Dispatch

1. Use `scripts/survey.sh` to match the configured worktrees with the worker panes. Check who owns the pane and whether the worker is idle.
2. Use `scripts/tasks.py list` and `scripts/tasks.py show "$TASK_ID"`. Claim the selected task with `scripts/tasks.py --repo "$WORKER_PATH" claim "$TASK_ID"`.
3. Write a context file with the scope, verification, and any existing approvals. Put one line containing the Rex window ID and pane ID, separated by a space, in the state directory's `<worktree-basename>_ids.txt`.
4. Preview `scripts/dispatch.sh "$WORKER" "$TASK_ID" claude opus high "$CONTEXT" --plain --dry-run`. Remove `--dry-run` to dispatch once the selected pane is ready. The script resets the idle agent's current conversation.
5. Start the [watcher](tabs.md). Record the reason for choosing the provider and model in the ledger.

Plain tasks use a normal provider prompt and end with `RESULT #<id>: done` or `RESULT #<id>: blocked`. Review the result and verify it before changing task state. A plain worker can also publish a STOP.json during a wait.

Omit `--plain` only when the repository already provides the worker's `/workflow` or `$workflow` command. It must accept a numeric task ID and trailing context. For a stage handoff, tell the worker the exact stage, checkpoint SHA, plan path, stop boundary, and existing decisions. Have the worker verify those against the current branch before proceeding.
