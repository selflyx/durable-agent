# Credits and provenance

All Selflyx-authored code is MIT. Retained originals are in LICENSES.

| File | Basis | Upstream revision | License |
|---|---|---|---|
| durable_agent/providers.py | Adapted fenced JSON handling from activities/tool_activities.py; provider and validation rewritten | [temporal-ai-agent 215d555](https://github.com/temporal-community/temporal-ai-agent/commit/215d55570b45c00199959c0ec7635e6edc5f89e5) | MIT |
| durable_agent/workflow.py | Adapted activity scheduling and signal patterns from workflows/agent_goal_workflow.py and hello/hello_activity_retry.py, hello/hello_signal.py; new policy, approval and state machine | [temporal-ai-agent 215d555](https://github.com/temporal-community/temporal-ai-agent/commit/215d55570b45c00199959c0ec7635e6edc5f89e5), [samples-python 4ae0750](https://github.com/temporalio/samples-python/commit/4ae07500a3ae17f7a6dc7b6ff19e7257343ff863) | MIT |
| compose.yml | Adapted Temporal/Postgres service configuration | [temporal-ai-agent 215d555](https://github.com/temporal-community/temporal-ai-agent/commit/215d55570b45c00199959c0ec7635e6edc5f89e5) | MIT |
| All other application files, tests, fixtures and documentation | Authored for this showcase, using public SDK APIs | Selflyx | MIT |

No upstream branding or artwork is included. The sample data is newly authored and contains no actual customer records. Dependencies retain their own licenses.

Architecture drawings are original Selflyx layouts authored as editable Excalidraw scenes and exported using [Excalidraw](https://github.com/excalidraw/excalidraw) (MIT). No upstream diagram is copied.
