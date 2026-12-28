# Rex Orchestrator

Run a coding-agent coordinator and a live board side by side in Rex. Workers run in their own Git worktrees and report gates and results to the coordinator. The kit dispatches prompts, watches worker stops, records decisions, and suggests provider choices using your routing policy and quota ledger.

## Requirements

- **Rex** with its server running and the `rex` CLI available in your terminal.
- **Claude Code** for the default coordinator and workers. **Codex CLI** and **Antigravity CLI** (`agy`) are optional.
- **Git**, **Bash**, **Python 3.10+**, and **jq**. The launcher and Rex integration were developed on macOS and also run on Windows under Git Bash (see [Windows](#windows)). Running the tests also requires **pytest**. The pane tests open temporary sessions on your running Rex server and close them afterwards. They are skipped when no server runs. Other tests use stand-in provider commands.
- **Keitora** is the default task backend. Install its CLI separately and set it up for the repository. Confirm it can read tasks from your checkout with `keitora task list --json`. Any task CLI can be used through a wrapper that implements the [adapter contract](docs/task-adapters.md).

## Install

Run from the directory where you keep local clones:

```bash
git clone https://github.com/rudoi/rex-orchestrator.git
cd rex-orchestrator
mkdir -p ~/.claude
if [ ! -e ~/.claude/orchestrator ] && [ ! -L ~/.claude/orchestrator ]; then
  ln -s "$PWD" ~/.claude/orchestrator
else
  printf '%s\n' 'Existing installation found. Use this checkout directly.'
fi
```

You can also copy the kit into a new `~/.claude/orchestrator` directory. The launcher works from either installation or directly from the clone. No provider hooks are required. On Windows, see [Windows](#windows) for the symlink step.

In the project you want to coordinate, copy the example to `.rex-orchestrator.json` at the main checkout root. Update the paths and worker session label. Omit `worktrees` to discover existing Git worktrees. Keep the config private. For a config outside the checkout, export its absolute path as `ORCH_CONFIG` before launching.

```bash
KIT="$HOME/.claude/orchestrator"  # Or the absolute path to your clone.
cp "$KIT/rex-orchestrator.example.json" .rex-orchestrator.json
"$EDITOR" .rex-orchestrator.json
```

| Config key | Purpose |
| --- | --- |
| `state_dir` | Local board and ledger data. Defaults to `rex-orchestrator` under the Git common directory. |
| `worker_session` | Rex session label or identifier containing the worker panes. |
| `worktrees` | Paths to existing checkouts. Basenames must be unique and paths must contain no whitespace. An entry can also be `{"path": "...", "host": "<label>"}` for a checkout on another machine; the path is as that machine sees it. |
| `hosts` | Optional machines, keyed by label. Each takes `server` (a `rex -S` host label or address; defaults to the label), `worker_session` (the Rex session with its worker panes there), `screens` (default 1), and `budget`: `{"capacity": N, "resources": {"<name>": {"cost": N, "processes": ["<process name>"]}}}`. `local` is always present and can be given a budget too. See [Coordination](playbooks/coordination.md). |
| `standin_dir` | Where local stand-in checkouts for remote worktrees go, used for task commands. Defaults to `standins` in the state directory. |
| `merge_rules` | Operator-maintained merge and authorization rules. Defaults to `RULES.md` in the state directory. |
| `task_backend` | Adapter argv. Defaults to `["keitora"]`. |
| `providers` | Provider aliases and their drivers, such as `{"reviewer":"claude","builder":"codex"}`. A driver can be `claude`, `codex`, `agy`, or `manual`. |
| `routing_policy` | Path to your policy JSON. The [bundled policy](policy.json) is the default. |
| `integration_ref` | Locally verified target ref for completed workflows and merge reports. Defaults to `refs/remotes/origin/main`. |
| `quota_scratch_dir` | Working directory for optional quota probes. Defaults to the kit checkout. |
| `quota_ledgers` | Ledger files of other orchestrators on the same provider accounts. The Usage pane and reports show the newest reading of each quota pool across them. |
| `operator_names` | Names that mean `user` in a worker's `needs` field and in a `## Needs <name>` heading, such as `["sam"]`. |
| `coordinator_args`, `worker_args` | Extra CLI arguments per driver, such as `{"claude":["--model","opus"]}`, for `orch.sh` and `launch.sh`. |
| `trust_workers` | `true` lets `launch.sh` accept folder and repository hook trust prompts. By default it stops and leaves them to you. |
| `require_workflow` | `true` makes every task start with the project's workflow command: `dispatch.sh` refuses `--plain`, and the Watch pane reports a task that shows no workflow state after 15 minutes. |
| `copy_guard_gb` | A number, such as `2`, turns on the copy guard for workers: `cp`, `mv`, `rsync`, `ditto`, `tar` and `zip` refuse the home folder, login folders, empty paths and more than that many GB. See [Copy guard](playbooks/providers.md#copy-guard). |
| `block_login_reads` | `true` runs a Claude worker's shell commands without read access to login folders such as `~/.ssh` (macOS only, off by default). |
| `dispatch_note` | Text added to the instructions of every dispatch. |
| `claude_default_model` | Model to restore in Claude Code's user settings after a dispatch, because `/model` rewrites that default. |
| `screen_process` | `{"match":"text","exclude":["text"]}`. While a process matches, the board shows that the screen is in use. |
| `merge_source` | `github` lists merged pull requests in the daily report through the `gh` CLI. The default reads local Git history. |
| `report_tag` | Limits completed tasks in the daily report to one tag. |

The kit reads `ORCH_CONFIG` first, then `config.json` in the `ORCH_STATE` directory, then `.rex-orchestrator.json` in the main checkout. A `config.json` beside the state serves commands that run outside any checkout. Give it an absolute `repo` path.

Relative paths are resolved against the config file's directory. Set `ORCH_REPO` to select a project from another directory, or `ORCH_STATE` to override its state path. Linked checkouts discover the same config by default.

### Keep private rules beside a shared clone

To run the kit from a clone and keep your own role, playbooks and routing policy out of it, make a private folder and link the scripts into it:

```text
~/.claude/orchestrator/
  ROLE.md       your role file (orch.sh passes the one beside scripts)
  playbooks/    your playbooks
  policy.json   your routing policy (set routing_policy to it)
  scripts       link to the clone's scripts directory
```

Update every machine with `git pull` in the clone.

## Windows

The scripts run under **Git Bash** (Git for Windows) on Windows 10 and 11. Run them from Git Bash or from an agent whose shell tool is Git Bash, as Claude Code's is. Native PowerShell and cmd cannot run them, and the WSL `bash.exe` in System32 cannot see Windows paths.

- **Python:** install Python 3.10+ from python.org with `python` on `PATH`. The kit's shell scripts use the first working interpreter (`python`, then `python3`, on Windows) and skip the Microsoft Store alias. Set `ORCH_PYTHON` to choose an interpreter. Running a helper through its shebang, as in `scripts/tasks.py list`, finds the Store alias for `python3` on most machines. Use `scripts/py scripts/tasks.py list` instead, or put a `python3` on the Git Bash `PATH` that runs your Python.
- **jq:** install it with `winget install jqlang.jq`. The scripts pass `-b` to it on Windows so its output has no carriage returns.
- **PowerShell 7** (`pwsh`) is used by `focuser.sh` and to see whether a `tabs.sh` poller is running. Without it the scripts fall back to Windows PowerShell (`powershell.exe`).
- **Keitora:** when `keitora.exe` is not on `PATH`, set `task_backend` to its full path with forward slashes, as a one-element array. It installs under `%LOCALAPPDATA%\Keitora\bin`. A path to the Keitora binary gets the same arguments as the default backend. Extensionless adapter scripts run through their shebang: Python ones with the kit's interpreter, bash ones with Git Bash.
- **Paths:** write config paths with forward slashes (`D:/repos/project`). `config.py` prints them that way, and the scripts accept backslashes and CRLF line endings in `assign.txt`.
- **Line endings:** `.gitattributes` keeps the scripts LF even with `core.autocrlf=true`. A clone made before this file existed needs a fresh checkout of the scripts.
- **Rex panes run PowerShell.** `orch.sh up` asks Rex which shell the new pane runs and sends a PowerShell launch line when it is `pwsh`. `orch.sh cmd` prints the PowerShell form on Windows. The board pane runs `board.py` directly.

Creating the `~/.claude/orchestrator` symlink with `ln -s` needs Developer Mode or an elevated shell, and Git Bash otherwise copies the directory silently. Choose one of these instead:

```bash
# A directory junction: no Developer Mode needed, and it follows the clone.
cmd //c mklink //J "$(cygpath -w ~/.claude/orchestrator)" "$(cygpath -w "$PWD")"
# Or a copy, which you update by copying again after pulling.
cp -r "$PWD" ~/.claude/orchestrator
```

You can also skip the install and point `KIT` at the clone.

Known limits on Windows:

- `launch.sh`, `restart_self.sh`, and the Watch pane have not been tried in real Rex panes on Windows.
- Rex starts pane commands natively, so run `restart_self.sh` through Git Bash: `rex split ... -- "C:/Program Files/Git/bin/bash.exe" scripts/restart_self.sh ...`.
- Codex installed through npm runs as `node.exe`, so Rex reports `node` for its pane. `tabs.sh` and `survey.sh` then cannot tell that the pane runs Codex: the ledger keeps the previous provider, and the Codex pane checks are skipped. A Codex install that runs as `codex.exe` is recognized. Claude Code (`claude.exe`) and Antigravity (`agy.exe`) are recognized.
- `quota_snapshot.py` reads Antigravity through its CLI on Windows. Its Claude and Codex readers have not been tested on Windows.
- `focuser.ps1` uses `SetForegroundWindow`. Windows can refuse it while another app holds the foreground, and the window then flashes in the taskbar instead.

## Quick start

1. Open a Rex session for workers and start an agent in each existing worktree. Set `worker_session` to that session label.
2. In the project's main checkout, run `"$KIT/scripts/orch.sh" up`. It opens the coordinator, the board and the watcher, and seeds the local state files, including an empty routing ledger. Run the same command whenever you want to get back to it: it keeps a running coordinator and only opens or starts what is missing. Edit the configured merge rules before dispatching repository changes.
3. From the project checkout run `"$KIT/scripts/survey.sh"`. Choose an idle worker, run `"$KIT/scripts/tasks.py" list`, then claim the task with `"$KIT/scripts/tasks.py" --repo "$WORKER_PATH" claim "$TASK_ID"`.
4. Follow the [dispatch playbook](playbooks/dispatch.md) to record the pane IDs and preview a plain task. Check the [Watch pane](playbooks/tabs.md) to see the worker's progress and gates. Finish the task with the adapter after checking the result.

Plain prompts work with any project. For staged dispatch, add a worker workflow to your project and implement the [STOP.json protocol](docs/worker-stops.md).

## Restarting Rex

After a server restart Rex resumes Claude Code by itself, but only with the options and environment variables its rules list. By default it does not resume a coordinator that `orch.sh` started, because of `--append-system-prompt-file`, and it resumes workers without the copy guard. Add this to Rex's config file, `~/.config/rex/init.lua` on macOS and Linux:

```lua
rex.set("resume.trust.claude.flags.--append-system-prompt-file", { "keep", values = 1 })
for _, name in ipairs({ "PATH", "ORCH_REPO", "ORCH_STATE", "ORCH_CONFIG", "COPY_GUARD_MAX_GB", "CLAUDE_CODE_SHELL_PREFIX" }) do
  rex.set("resume.trust.claude.env." .. name, "keep")
end
```

Run `rex config check`, then `rex config reload`. A mistake in these lines turns the whole `claude` rule off, and the check says so. This needs a Rex server whose rules can keep variables. It was tested with 1.1.0-preview.4 on macOS.

- The rule is for every Claude Code in Rex. A resumed one keeps the `PATH` it was started with.
- Rex saves the variables when Claude Code starts, resumes or runs `/clear`. One that is already running gets them saved the next time it does.
- `rex block call -b BLOCK program_resume_records` shows what a restart would run in a pane.
- Codex and Antigravity do not tell Rex which conversation they are in, so their panes come back as a shell. So do the Board, Usage and Watch panes: run `orch.sh panes` in the coordinator's pane. The briefing does that too.

## Free a tab

When a task is merged or closed, run `scripts/dispatch.sh --free NAME`. It marks the worktree or side tab free in `STATE.md`, removes its line from `assign.txt`, and sets the tab's title to `NAME 💤`. It refuses while the worker is working (`--force` skips that check), and running it again does no harm. If you delete the line by hand, the Watch pane resets the title. A title that you gave the tab yourself stays.

A finished task that keeps its tab for 10 minutes gets one reminder in the coordinator's inbox and a hint on the board. A task counts as finished when its workflow is complete, when its workflow state file was there and has been archived, or when a plain task reports `RESULT #<id>: done`.

## Board

The top right pane shows assignments, stages, providers, holds, screen reservations, and the queue. The Usage pane below it shows how much of each provider's quota is used. **Needs you** includes operator requests recorded in state and current worker stops addressed to the user. View a one-shot board with `scripts/board.sh --once` from the project, or put a new board beside the current Rex pane with `scripts/orch.sh board`. It replaces the board in the same Rex window and leaves other windows alone. See [narrow and wide examples](docs/board.md) rendered from fake data.

See the [routing playbook](playbooks/routing.md) and [ledger schema](docs/ledger.md) for model selection, usage snapshots, and quality tracking.

## Local checks

Install pytest in your Python environment, then run from the kit checkout (on Windows, use `python` in place of `python3`):

```bash
test -x scripts/tasks.py
python3 scripts/scrub.py
python3 -m pytest -q scripts/tests
```

The scrub check catches machine paths, emails, runtime files, and common credential formats. CI runs these generic checks on pushes and pull requests.

For project-specific terms, copy [the example](scrub-denylist.example) to `${XDG_CONFIG_HOME:-$HOME/.config}/rex-orchestrator/scrub-denylist` and fill it in locally. Keep the populated file outside version control. The scanner loads it automatically when present. To scan with a specific list, use `python3 scripts/scrub.py --denylist "$SCRUB_DENYLIST"`. Entries are literal words or phrases, one per line. They ignore case by default. Prefix an entry with `case:` to match its capitalization exactly. Blank lines and lines starting with `#` are skipped.

The repository is licensed under [MIT](LICENSE).
