# Dispatch

1. Use `scripts/survey.sh` to match the configured worktrees with the worker panes. Check who owns the pane and whether the worker is idle.
2. Use `scripts/tasks.py list` and `scripts/tasks.py show "$TASK_ID"`. Claim the selected task with `scripts/tasks.py --repo "$WORKER_PATH" claim "$TASK_ID"`.
3. Write a context file with the scope, verification, and any existing approvals. Put one line containing the Rex window ID and pane ID, separated by a space, in the state directory's `<worktree-basename>_ids.txt`.
4. Preview `scripts/dispatch.sh "$WORKER" "$TASK_ID" claude opus high "$CONTEXT" --plain --dry-run`. Remove `--dry-run` to dispatch once the selected pane is ready. The script starts the provider first when the pane is at a shell, and stops if the pane runs another provider or program. It then resets the idle agent's current conversation. If a trust prompt appears, it stops so you can answer it in the pane.
5. Start the [watcher](tabs.md). Record the reason for choosing the provider and model in the ledger.

Plain tasks use a normal provider prompt and end with `RESULT #<id>: done` or `RESULT #<id>: blocked`. Review the result and verify it before changing task state. A plain worker can also publish a STOP.json during a wait.

`dispatch.sh` sends Claude one short `/workflow <id>` line with the path of the brief, and saves the brief in `briefs/` in the state directory. Claude Code takes a long message, or one with several lines, as pasted text, and a command in it never runs. Keep to one short line when you type a command yourself. The script then looks for the command in the worker's transcript. Exit code 4 means it found none: capture the pane and start the command by hand. A worker cannot start the command itself when the command sets `disable-model-invocation`.

Set `"require_workflow": true` when every task has to go through the workflow, which then decides the steps a small task skips. `dispatch.sh` refuses `--plain`, and the Watch pane reports tasks without a workflow state. Never put a new task in a `tell.sh` message.

Omit `--plain` only when the repository already provides the worker's `/workflow` or `$workflow` command. It must accept a numeric task ID and trailing context. For a stage handoff, tell the worker the exact stage, checkpoint SHA, plan path, stop boundary, and existing decisions. Have the worker verify those against the current branch before proceeding.

## Show files to the operator

Recent Rex versions have a file viewer and a file browser pane. Put a plan, report or CSV beside the conversation with a viewer when the operator has to read it before deciding. The viewer shows CSV as a table. Check `rex --help` and the Rex skill for what the installed version supports. A decision still belongs in the state file and the typed stop, because the watcher and board do not read viewer panes.

## Heavy builds

When several worktrees share one machine, tell workers to run workspace-wide builds, tests and benches through `scripts/heavy_cargo.sh -- <command>`. The jobs queue and run one at a time.
