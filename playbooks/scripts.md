# Scripts

| Commands | Purpose |
| --- | --- |
| `orch.sh`, `briefing.sh`, `board.sh` | Open the Rex orchestrator window, brief the agent, or show the board. |
| `config.py`, `tasks.py` | Read repository config and call its task backend. |
| `survey.sh`, `dispatch.sh` | Find worker panes and dispatch to a selected worker. |
| `launch.sh` | Start a provider in a worker pane that is at a shell. `dispatch.sh` runs it first. |
| `restart_self.sh` | Restart a Claude coordinator on the installed version and resume its conversation, from a helper pane. |
| `heavy_cargo.sh` | Run one heavy Cargo job at a time across a repository's worktrees. |
| `claude_default.py` | Restore the default model in Claude Code's settings after `/model`. |
| `watcher.sh`, `inbox.sh` | Watch the workers from a Rex pane, and read the events it queued. `orch.sh panes` opens the pane. |
| `tell.sh` | Send a message to a coordinator's inbox or a worker pane without touching a draft. Workers run it without `--to` to reach their coordinator. |
| `run_locked.py` | Hold a lock while a command runs. `heavy_cargo.sh` uses it. |
| `tabs.sh`, `watch_filter.py`, `wait_event.sh`, `stop.py` | Track worker turns and surface typed stops. |
| `state.py`, `ledger.sh` | Maintain local state and record routing events. |
| `route.sh`, `route_replay.py` | Recommend a stage route or replay earlier choices. |
| `usage.sh`, `quota_snapshot.py`, `codex_tokens.py` | Show provider usage in the Usage pane, read it once, or summarize explicitly selected session logs. |
| `quality.py`, `daily_report.py` | Summarize review findings and activity. |
| `host.py`, `remote.sh`, `probe.ps1` | Per-machine budgets and screens, and probes of a remote machine's worktrees through Rex. |
| `focuser.sh` | Optional screen focus helper on macOS and Windows (`focuser.ps1`). |
| `py`, `portable.sh`, `portable.py` | Run a Python helper with a working interpreter (`py scripts/tasks.py list`), and the platform setup the other scripts share. |

Run any command with `--help` to see its arguments.
