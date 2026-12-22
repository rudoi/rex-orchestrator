# Board layouts

Run `orch.sh up` from the project's main checkout. Rex opens an orchestrator window with a board beside the coordinator. The Watch pane below it polls the workers for live titles, stops, and stage updates. Set `providers` and `worker_session` in the project config first.

The board runs in a terminal pane. Rex's file viewer shows plain text without color and does not follow changes to a file.

The board shows worktree assignments, stages, progress and provider names, stop summaries, items that need your decision, reservations, holds, the queue, and quota. Weekly pace is expressed in percentage points relative to the elapsed week. When a pool has a shorter window, the wide layout also shows its reset countdown.

These terminal examples were rendered from fabricated assignments and quota values. Grab a one-shot view with `scripts/board.sh --once --width 32` or `--width 80`.

## Narrow

```text
ORCH 10:00  ●poll ○quota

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

─ QUOTA 10:00 ──────────────────

 builder 35% ▼-8  ↻4d0h
 reviewer 41% =-2  ↻4d0h
 helper 20% ▼-9  ↻5d0h 5h24%
```

## Wide

```text
ORCHESTRATOR  Tue 10:00:00  demo-state   ● poller  ○ quota loop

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

─ QUOTA 10:00 ──────────────────────────────────────────────────────────────────

 builder 35% ▼-8  ↻4d0h
 reviewer 41% =-2  ↻4d0h
 helper  20% ▼-9  ↻5d0h 5h24% ↻2h00
```
