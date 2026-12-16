# Task adapter

All task operations enter through `scripts/tasks.py`. The default calls `keitora task <operation> … --json` or `keitora status --json`. To use a different CLI, set `task_backend` to an argv array such as `["./tools/task-adapter"]`. The executable receives the operation and arguments below and runs with the working directory set to the project, or to the checkout selected with `--repo`. `--worker NAME` selects a configured worktree by name. For a worktree on another machine, `--worker` (or `--repo` with its path) runs the adapter from a local stand-in checkout with the same basename, so a tracker whose data is local to this machine still sees the right owner. An executable path containing a slash resolves relative to the project config. Implement a wrapper when the underlying CLI has different flags or output.

| Invocation after the adapter executable | Standard output on success |
| --- | --- |
| `list [--all] [--mine]` | JSON array with one task object per row. `--all` includes closed tasks. `--mine` filters to the current worktree. |
| `show ID` | JSON task object. |
| `claim ID` | JSON task object assigned to the basename of the current worktree. |
| `update ID [--title TEXT] [--desc TEXT] [--priority LEVEL] [--status STATUS] [--branch REF] [--pr URL]` | JSON task object with the saved changes. |
| `done ID` | JSON task object with status `done`. |
| `block ID DEPENDENCY_ID` | JSON task object, now blocked by the dependency. |
| `new TITLE [-d TEXT] [-p LEVEL] [-t TAG,TAG]` | JSON task object including the new ID. |
| `status` (optional) | JSON object with a `worktrees` array for turn-state integration. |

Task rows need a positive integer `id`, string `title`, string `status` (including `active` for claims), `assigned_to` as a worktree basename or JSON null, and string array `tags`. Include `created_at` in ISO 8601 format to appear in the daily report. Use a nonzero exit code and stderr for failures or unsupported operations. Keep stdout parseable as one JSON value. Use numeric IDs in the wrapper if the underlying tracker uses a different format.

The optional worktree-status rows accept `name`, the effective `state` (`busy`, `idle`, `waiting`, or `offline`), and `agent` (`present` for a separately managed agent). When a backend has multiple status signals, its adapter chooses the newest usable one before returning the row. With no status implementation, it still reads STOP.json and looks for recognizable pane output. Confirm idle panes manually when surveying without status.

The adapter is a trusted local executable. Keep the project config and backend credentials out of Git. The kit invokes the adapter as argv without involving a shell.
