# Providers

Start each provider interactively in its assigned checkout. Verify the pane's working directory, provider, and model. Configure only installed providers in the project config and edit the routing policy to match the models you can use.

| Provider | Worker command | Dispatch behavior |
| --- | --- | --- |
| Claude Code | `claude` | Clears the conversation and sends the selected model and effort commands. |
| Codex | `codex` | Starts a new conversation and attempts to select the session model and effort from the picker. |
| Antigravity CLI | `agy` | Attempts a new conversation. Inspect the pane and confirm the expected model and effort. |

Provider interfaces can change. Use the pane footer to verify a model switch. If automation cannot select the model, set it in the worker pane before dispatch and verify the routing ledger. Claude Code can persist model changes in its own settings. Decide how to handle workspace trust and tool permissions before dispatching.

The default Keitora status feed can include provider hooks. Without hooks, the watcher uses the typed stop and recognizable pane output. See [Tabs](tabs.md).
