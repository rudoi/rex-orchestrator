# Rex Orchestrator

Run a coding-agent coordinator and a live board side by side in Rex. Workers run in their own Git worktrees and report gates and results to the coordinator. The kit dispatches prompts, watches worker stops, records decisions, and suggests provider choices using your routing policy and quota ledger.

## Requirements

- **Rex** with its server running and the `rex` CLI available in your terminal.
- **Claude Code** for the default coordinator and workers. **Codex CLI** and **Antigravity CLI** (`agy`) are optional.
- **Git**, **Bash**, **Python 3.10+**, and **jq**. The launcher and Rex integration were developed on macOS. Running the tests also requires **pytest**. The tests use fake provider and Rex commands.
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

You can also copy the kit into a new `~/.claude/orchestrator` directory. The launcher works from either installation or directly from the clone. No provider hooks are required.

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
| `worktrees` | Paths to existing checkouts. Basenames must be unique and paths must contain no whitespace. |
| `merge_rules` | Operator-maintained merge and authorization rules. Defaults to `RULES.md` in the state directory. |
| `task_backend` | Adapter argv. Defaults to `["keitora"]`. |
| `providers` | Provider aliases and their drivers, such as `{"reviewer":"claude","builder":"codex"}`. A driver can be `claude`, `codex`, `agy`, or `manual`. |
| `routing_policy` | Path to your policy JSON. The [bundled policy](policy.json) is the default. |
| `integration_ref` | Locally verified target ref for completed workflows and merge reports. Defaults to `refs/remotes/origin/main`. |
| `quota_scratch_dir` | Working directory for optional quota probes. Defaults to the kit checkout. |

Relative paths are resolved against the config file's directory. Set `ORCH_REPO` to select a project from another directory, or `ORCH_STATE` to override its state path. Linked checkouts discover the same config by default.

## Quick start

1. Open a Rex session for workers and start an agent in each existing worktree. Set `worker_session` to that session label.
2. In the project's main checkout, run `"$KIT/scripts/orch.sh" up`. It opens the coordinator and board and seeds the local state files, including an empty routing ledger. Edit the configured merge rules before dispatching repository changes.
3. From the project checkout run `"$KIT/scripts/survey.sh"`. Choose an idle worker, run `"$KIT/scripts/tasks.py" list`, then claim the task with `"$KIT/scripts/tasks.py" --repo "$WORKER_PATH" claim "$TASK_ID"`.
4. Follow the [dispatch playbook](playbooks/dispatch.md) to record the pane IDs and preview a plain task. Start the [watcher](playbooks/tabs.md) to see the worker's progress and gates. Finish the task with the adapter after checking the result.

Plain prompts work with any project. For staged dispatch, add a worker workflow to your project and implement the [STOP.json protocol](docs/worker-stops.md).

## Board

The right pane shows assignments, stages, providers, holds, screen reservations, and quota snapshots. **Needs you** includes operator requests recorded in state and current worker stops addressed to the user. View a one-shot board with `scripts/board.sh --once` from the project, or add a board beside the current Rex pane with `scripts/orch.sh board`. See [narrow and wide examples](docs/board.md) rendered from fake data.

See the [routing playbook](playbooks/routing.md) and [ledger schema](docs/ledger.md) for model selection, usage snapshots, and quality tracking.

## Local checks

Install pytest in your Python environment, then run from the kit checkout:

```bash
test -x scripts/tasks.py
python3 scripts/scrub.py
python3 -m pytest -q scripts/tests
```

The scrub check catches machine paths, emails, runtime files, and common credential formats. CI runs these generic checks on pushes and pull requests.

For project-specific terms, copy [the example](scrub-denylist.example) to `${XDG_CONFIG_HOME:-$HOME/.config}/rex-orchestrator/scrub-denylist` and fill it in locally. Keep the populated file outside version control. The scanner loads it automatically when present. To scan with a specific list, use `python3 scripts/scrub.py --denylist "$SCRUB_DENYLIST"`. Entries are literal words or phrases, one per line. They ignore case by default. Prefix an entry with `case:` to match its capitalization exactly. Blank lines and lines starting with `#` are skipped.

The repository is licensed under [MIT](LICENSE).
