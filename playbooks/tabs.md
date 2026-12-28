# Worker tabs and watcher

Use a dedicated Rex session for workers and one pane per worktree. The watcher reads `assign.txt` from the project state directory. Each line holds a mode (`wf` or `task`), worktree path, task ID, window ID, pane ID, and a short title. Worktree paths in this format must have unique basenames and contain no whitespace.

## Side tabs

A second tab in a worktree, or a tab whose folder is not a worktree, needs a name of its own. Start its task with `scripts/dispatch.sh <worktree or folder> <id> <provider> <model> <effort> <context-file> --side <name>`. That opens the tab, starts the workflow and writes the line with `<name>=<path>` in place of the path. By hand, write the same line.

- The name takes the worktree's place in the tab title, on the board and in `STATE.md`. It cannot be the name of a worktree.
- A side tab finds its workflow state by task number only. Its busy or idle state comes from its own pane, because the task backend knows one state per worktree.
- Two tabs in one worktree share its branch and files. Use a side tab when only one of them edits, or when they touch different files and one of them commits.
- When the task is done, remove the line and close the tab.

An agent that has worked for five minutes in a tab without a line is reported once: `ERROR tab "<name>" ...`. Put 💤 (free) or 💬 (conversation) in the name of a tab that should have no task. Extra panes in an assigned tab, such as a reviewer, are not reported.

Run `scripts/orch.sh panes` in the coordinator's Rex pane. It opens the Board, Usage and Watch panes that are missing, and does nothing when all three run. `orch.sh up` and the briefing do this for you.

The Watch pane polls the workers and puts each event in an inbox file. It keeps running when the coordinator restarts, clears its context or reaches a tool's time limit, so do not start a monitor for `tabs.sh`. When events are waiting and the coordinator runs Claude Code, it types one line that starts with `[watcher]`. Then run `scripts/inbox.sh` to print the events and mark them read.

- It types only when Claude Code is idle, no prompt is open and the input box is empty. While you have a draft, the events wait and the board shows how many.
- If the events stay unread, it repeats the line after ten minutes.
- A `[watcher]` line is automatic. It never approves anything and is never the operator's answer.
- A Codex or Antigravity coordinator gets no typed line. Use `scripts/inbox.sh --wait 540` in a loop.
- If the Board or the Watch pane closes, the other reopens it within about a minute. Both reopen the Usage pane. To stop them, close all three.

The watcher updates worker titles, records stage and provider transitions, and emits a change when a valid stop appears or changes. A hand means the worker yielded, a question mark indicates a question, a lock indicates a permission wait, and a stop sign indicates a block or offline pane. The board shows who acts next. Without the Watch pane, `scripts/wait_event.sh` waits for a single event.

Typed stops follow the [worker protocol](../docs/worker-stops.md). Pane text and task-backend turn state provide fallback signals. A live spinner, or Claude waiting on its own background agents, counts as busy even when the backend says idle.

With `require_workflow` in the config, a line that starts with `ERROR <worktree> #<id>` names a task that has run for 15 minutes without a workflow state file. It appears once per task.

Restarting the watcher re-arms tabs that stopped in the meantime. It does not repeat a stop it already reported.

## Title format

`<worktree> <task-id> <stage glyph>[progress][flag] <short title>`. For example, `worker-a 7 🔨2/4 Fix parser` or `worker-b 8 👀✋ Review docs`. When a worktree is free, remove its assignment and rename the Rex tab to `<worktree> 💤`.

| Stage | Glyph |
| --- | --- |
| Plan | 📝 |
| Refine | 🔍 |
| Fracture or singletonize | 🧩 |
| Loss check or sequencing | 🔢 |
| Implementing | 🔨 plus completed/total when available |
| Testing | 🧪 |
| Staging | 📦 |
| Review gate or PR open | 👀 |
| Finalization | 🏁 |
| Complete | ✅ |
| Plain task | 🔧 |
| No workflow state found | ❔ |

Flags can appear after the stage glyph. **✋** means a worker yielded, **❓** indicates a question, **🔐** indicates a permission wait, and **⛔** indicates a block or offline pane. A changed STOP.json can wake the watcher even when the stage and title stay the same. See the [board layouts](../docs/board.md).
