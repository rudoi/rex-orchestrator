# Worker tabs and watcher

Use a dedicated Rex session for workers and one pane per worktree. The watcher reads `assign.txt` from the project state directory. Each line holds a mode (`wf` or `task`), worktree path, task ID, window ID, pane ID, and a short title. Worktree paths in this format must have unique basenames and contain no whitespace.

```bash
STATE_DIR=$(scripts/config.py state_dir)
WORKER_SESSION=$(scripts/config.py worker_session)
scripts/tabs.sh "$WORKER_SESSION" "$STATE_DIR/assign.txt" |
  scripts/watch_filter.py "$STATE_DIR"
```

The watcher updates worker titles, records stage and provider transitions, and emits a change when a valid stop appears or changes. A hand means the worker yielded, a question mark indicates a question, a lock indicates a permission wait, and a stop sign indicates a block or offline pane. The board shows who acts next. For a single blocking wake use `scripts/wait_event.sh`.

Typed stops follow the [worker protocol](../docs/worker-stops.md). Pane text and task-backend turn state provide fallback signals. A live spinner, or Claude waiting on its own background agents, counts as busy even when the backend says idle.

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
