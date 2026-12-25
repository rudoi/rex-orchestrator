# Coordinate shared resources

Record each reservation that is not a machine budget or screen (see Machines below) in the **Holds** section of the state file. A single-machine setup can keep using the **Screen** section. Include the task, resource, and expected release. Give a worker a slot only after the previous holder releases it. Typical resources include a shared test environment, a device, a screen, or a merge queue.

Agents message each other with `scripts/tell.sh`. Plain `rex send --submit` lands inside whatever the operator is typing and submits it. Use `--urgent` only when the message cannot wait for the end of the coordinator's turn. If it reports that nothing was sent, try again later.

When a worker stalls, inspect that worker and identify any lock holder before relaunching. Follow the project rules for device access and any command that changes shared state. On macOS and Windows, `scripts/focuser.sh` can bring an explicitly named process forward during an approved screen reservation.

## Machines

Workers can run on more than one machine. Each machine in the config's `hosts` has its own screens and, optionally, a resource budget. Use `scripts/host.py` for both, not the state file:

- `host.py status [host]` shows each machine's budget, holds, what its latest probe saw running, and its screens.
- `host.py reserve <host> <wt> <resource> --task ID` grants a budget slot or refuses with the reason (exit 3). It counts processes the probe saw even without a hold, so something started by hand still uses the budget.
- `host.py release <host> <wt> [resource]` drops the holds once the worker says it is done.
- `host.py screen-reserve` and `screen-release` work the same way. A machine's screens are independent of every other machine's.

When a worker publishes a `host_request` stop, run `reserve` for its `resource`. If it is refused, tell the worker what is in the way. When a holder on the same machine must stop first, ask that worker to stop and release before granting the request. Answer the worker only after the grant.

A budget expresses rules such as "a build needs the whole machine". For example, capacity 2 with an editor cost of 1 and a build cost of 2 lets two editors run together, or one build with no editors.

## Remote workers

A worktree with a `host` other than `local` lives on that machine. The watcher, survey, dispatch and `tell.sh` reach its panes through `rex -S <server>`. They never read its files directly. Instead, `scripts/remote.sh snapshot <host>` runs `probe.ps1` in a probe session on the machine. The probe reports each worktree's branch, HEAD, stops and workflow state, and its resource use. The result is mirrored under `<state>/remote/<host>`. When the machine cannot be reached, the scripts keep the last good mirror and show the worktree as unreachable.

The task tracker's database may live only on this machine. Remote workers then do not run task commands: dispatch tells them so. Run claims and updates here with `scripts/tasks.py --worker <name>`. That runs the tracker from a local stand-in checkout named after the remote worktree (`git worktree add --detach --no-checkout`, created on first use under `standin_dir`), so ownership still matches the worktree's name.
