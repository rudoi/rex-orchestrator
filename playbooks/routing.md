# Model routing and tracking

Choose a provider, model, and effort for each stage. Match the difficulty to the work and use [dated example priors](model-priors.md) as a starting point. Record each result so later decisions can use your runs.

## Configure providers and policy

The project config maps provider aliases to CLI drivers, for example `{"reviewer":"claude","builder":"codex"}`. The bundled [commented example policy](../policy.json) automatically uses those aliases for its built-in providers. For a custom policy, use your aliases directly in its model, preference, eligibility, and quota sections. Set a default model and effort per provider and optionally override them by stage. Use the actual model IDs and effort values accepted by the provider. A manually managed provider needs its own model in a custom policy, ledger entries, and quota samples.

Copy the bundled policy to a local file and set `routing_policy` in your project config to customize it. Keys named `_comment` are explanatory fields in valid JSON. Stage and design gate eligibility, excluded model families, effort floors, categories, continuity, protected quota, and escalation thresholds all live in the policy. Keep effective timestamps and supersession links for replay.

Three optional `eligibility` keys narrow the choice. `opt_in_stages`, such as `{"helper":["plan"]}`, keeps a provider out of a stage unless a `require` preference in scope names it. `required_tags` and `excluded_tags` make the scheduler refuse and escalate tasks outside the project.

## Pick and compare

```bash
scripts/route.sh "$TASK_ID" implementing --tags bug --desc "Fix the parser"
scripts/route.sh "$TASK_ID" implementing --tags bug --desc "Fix the parser" --no-tasks --line
scripts/route_replay.py --since "$START_DATE" --verbose
scripts/route_replay.py --shadow --verbose
```

The scheduler returns JSON and a short summary. It includes the selected provider, model, effort, escalation reasons, and each candidate's score. Without explicit tags and description, the adapter supplies the task's tags and title. It caches that lookup in the local state directory.

1. Apply configured providers, stage eligibility, opt-in stages, required and excluded tags, quota caps, weekly reserves, and any five-hour caps.
2. Apply active dated policy rules. A preference can require or exclude a provider, or change the scores of eligible providers.
3. Score eligible providers by historical fit plus policy bias, slack, and continuity, minus projected quota overspend. Fit combines outcomes for the stage and task category with policy priors. Reopened stages contribute negative evidence. Burn estimates come from consecutive quota samples and run hours, with policy defaults when history is thin.
4. With fresh quotas, keep the task's previous provider at a continuity stage while its projected use stays within the pacing target. This settles close scores.
5. Escalate on stale or missing quota, close scores, policy conflicts, unknown stages, or no eligible provider. Read the explanation before acting.

A dispatch records the operator's actual choice. With `ROUTE_SHADOW` enabled, it also logs what the scheduler would have picked, using data available before dispatch. Set `ROUTE_SHADOW=0` to disable this. Replay applies dated policies to past dispatches. Shadow agreement measures how often the two choices match. Use accepted outcomes and verified defects to measure quality.

## Track quota and quality

Record quota manually with `ledger.sh quota` or run `quota_snapshot.py` with your configured CLI sessions. The snapshot uses temporary Rex panes for Claude Code and Codex, and the Antigravity driver's usage command. The timer makes a full read every fourth hour and checks Antigravity on intervening hours when enabled. A failed read keeps its old timestamp, which lets routing identify stale data.

Log outcome, friction, and quality after verification. Review run counts, reopened stages, utilization, and the effort spent addressing review findings. `quality.py` groups staging counts by the model and effort that implemented each task. `codex_tokens.py` reads only session logs you pass, groups counts by model and task context, and can estimate cost from a file of configured rates. `daily_report.py` summarizes local Git changes, stage runs, trials, quota, quality, follow-ups, and open decisions. Use `--out` for a self-contained local report.

See the [ledger schema and examples](../docs/ledger.md).
