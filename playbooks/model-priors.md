# Model priors example

**Snapshot dated December 12, 2026.** This is an illustrative starting point for stage routing. Refresh it against current model availability, benchmarks, pricing, and your own review results before using it. The names are examples of model families and tiers. Use the model identifiers accepted by your provider CLI in `policy.json`.

| Stage | Example starting point | What to measure |
| --- | --- | --- |
| Planning and refinement | Claude Opus, high effort | Missed requirements, scope corrections, and how often a plan needs another pass |
| Implementation against an approved plan | Claude Sonnet or Codex Astra, medium effort | Accepted stages, targeted test failures, and defects found during staging |
| Debugging and test iteration | Codex Astra or Claude Sonnet, medium effort | Successful verification, rework, and quota per accepted task |
| Evidence collection and mechanical changes | Antigravity with Gemini Neon, or a model already working well for the category | Handoff clarity, required manual steps, and output quality |
| Code review | Claude Opus, high effort, with a second model on samples | Confirmed findings, missed defects, review time, and cost |
| Documentation | Claude Sonnet, low to medium effort | Correctness, editing effort, and whether the copy follows the project's conventions |

Track the exact model, effort, harness, date, and stage when comparing results. Use comparable tasks, record model switches, and keep vendor claims, independent benchmarks, and anecdotal reports identifiable by source. Give measured outcomes in your ledger more weight than these illustrative priors as the sample grows.
