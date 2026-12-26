# Providers

Start each provider interactively in its assigned checkout. Verify the pane's working directory, provider, and model. Configure only installed providers in the project config and edit the routing policy to match the models you can use.

| Provider | Worker command | Dispatch behavior |
| --- | --- | --- |
| Claude Code | `claude` | Clears the conversation and sends the selected model and effort commands. |
| Codex | `codex` | Starts a new conversation and attempts to select the session model and effort from the picker. |
| Antigravity CLI | `agy` | Attempts a new conversation. Inspect the pane and confirm the expected model and effort. |

Provider interfaces can change. Use the pane footer to verify a model switch. If automation cannot select the model, set it in the worker pane before dispatch and verify the routing ledger. Claude Code can persist model changes in its own settings. Decide how to handle workspace trust and tool permissions before dispatching.

The default Keitora status feed can include provider hooks. Without hooks, the watcher uses the typed stop and recognizable pane output. See [Tabs](tabs.md).

## Copy guard

A worker's shell can end up in the home folder by accident: a search finds nothing, `cd $EMPTY` goes home, and the next `cp -R` takes everything. With `copy_guard_gb` in the config, `launch.sh` puts `scripts/guard` first in the PATH of the worker's commands. The programs there look at where the paths really lead, then run the real program or stop with exit code 3 before anything is copied.

- Refused: the home folder and the folders above it, login folders, an empty path, and more than the limit in total. A move on one disk and an APFS clone (`cp -c`) do not count towards the limit.
- A worker that needs a larger copy asks the coordinator. After a yes it runs that one command with `COPY_GUARD_MAX_GB=<GB>` in front. There is no such way around the other rules.
- It catches accidents, not intent. `/bin/cp`, `bash -lc`, `env -i` and Python's `shutil` get past it.
- It applies to workers that `launch.sh` starts. Restart running workers to give it to them. A worker that Rex resumes after a server restart comes back without it unless Rex is set up to keep it (README, "Restarting Rex"): check with `command -v cp` in the worker.

`block_login_reads` closes the ways around it for logins. macOS then refuses to let any program in a Claude worker's shell commands read `~/.ssh`, `~/.aws`, `~/.docker`, `~/.kube`, `~/.gemini`, `~/.tripo` and `~/.config` (except `gh`, `git` and `fish`), or list the home folder. Commands that need those folders fail, such as Git over SSH with a key file. `~/.claude` stays readable. It uses Claude Code's `CLAUDE_CODE_SHELL_PREFIX`, which is meant for logging, so try it on one worker first and test it again after an update.
