# Board layouts

Run `orch.sh up` from the project's main checkout. Rex opens an orchestrator window with a board beside the coordinator and, below it, a Usage and a Watch pane. The Watch pane polls the workers for live titles, stops, and stage updates. Set `providers` and `worker_session` in the project config first.

The board runs in a terminal pane. Rex's file viewer shows plain text without color and does not follow changes to a file.

The board shows worktree assignments, stages, progress and provider names, stop summaries, items that need your decision, reservations, holds, and the queue. When the pane is too short, the board first drops blank lines and then cuts the queue, and says how many items are left out.

The Usage pane shows how much of each provider's weekly quota is used. Pace is in percentage points relative to the elapsed week: ▲ is ahead of it, ▼ behind. When a pool has a shorter window, that follows, in the wide layout with its reset countdown. The pane reads each provider once an hour, without a model call. Orchestrators that list each other's ledger in `quota_ledgers` share the readings, so only one of them reads.

These terminal examples were rendered from fabricated assignments and quota values. Grab a one-shot view with `scripts/board.sh --once --width 32` or `--width 80`. `scripts/usage.sh` takes the same options.

## Narrow

```text
ORCH 10:00  ●poll

─ WORK 2 ───────────────────────

build      7 🔨2/4 Fix… impl bu
review     8 👀✋ Revi… gate re
   ↳ gate → you: Approve the
   setup docs.

─ SCREEN ───────────────────────

 • Available after capture

─ NEEDS YOU 1 ──────────────────

 • #8 review (stop): Approve the
   setup docs.

─ HOLDS ────────────────────────

 • Waiting for test runner

─ QUEUE 1 ──────────────────────

 • Review setup guide
```

## Wide

```text
ORCHESTRATOR  Tue 10:00:00  demo-state   ● poller

─ WORK 2 ───────────────────────────────────────────────────────────────────────

 build   7  🔨2/4  Fix parser   implementing  builder
 review  8  👀✋   Review docs  review_gate   reviewer
   ↳ gate → you: Approve the setup docs.

─ SCREEN ───────────────────────────────────────────────────────────────────────

 • Available after capture

─ NEEDS YOU 1 ──────────────────────────────────────────────────────────────────

 • #8 review (stop): Approve the setup docs.

─ HOLDS ────────────────────────────────────────────────────────────────────────

 • Waiting for test runner

─ QUEUE 1 ──────────────────────────────────────────────────────────────────────

 • Review setup guide
```

## Usage

```text
USAGE  read 10:00
 builder   35% ▼-8  ↻4d0h
 reviewer  41% =-2  ↻4d0h
 helper    20% ▼-9  ↻5d0h 5h 24% ↻2h00
```
