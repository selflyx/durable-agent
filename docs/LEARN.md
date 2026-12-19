# Read the code

1. [contracts](../durable_agent/contracts.py): start with what can cross boundaries.
2. [storage](../durable_agent/storage.py): understand the unique receipt and transaction.
3. [providers](../durable_agent/providers.py), [MCP adapter](../durable_agent/mcp_tools.py): understand nondeterministic I/O.
4. [activities](../durable_agent/activities.py): follow validation, retries and outcomes.
5. [workflow](../durable_agent/workflow.py): trace the state machine and approval.
6. [API](../durable_agent/api.py), [worker](../durable_agent/worker.py), [telemetry](../durable_agent/telemetry.py): follow a complete run.
7. [failure tests](../tests/test_workflow.py): read the actual crash after commit test last.

## Background

- [Temporal Python SDK](https://docs.temporal.io/develop/python) — workflows, signals, activity retries and testing.
- [Temporal AI Agent](https://github.com/temporal-community/temporal-ai-agent) and [Python samples](https://github.com/temporalio/samples-python) — compare upstream patterns.
- [Pydantic](https://docs.pydantic.dev/) — strict contracts.
- [Model Context Protocol](https://modelcontextprotocol.io/) — protocol boundary.
- [LiteLLM](https://docs.litellm.ai/) — provider abstraction.
- [OpenTelemetry Python](https://opentelemetry.io/docs/languages/python/) — spans and exporters.

## CTO questions

| Question | Answer |
|---|---|
| What if the worker dies mid-run? | Temporal replays its persisted history and retries incomplete activities. |
| What if it dies after writing? | The activity returns the stored receipt on retry; the refund is not repeated in the sample transaction. |
| What if the webhook is repeated? | Event ID maps to one workflow and changed payloads are rejected. |
| What if the reviewer never answers? | A workflow timer expires, rejects the action and prevents the write. |
| Can a model bypass approval? | No; allowed action and matching signal are checked by workflow code before the mutation. |
| What if JSON is invalid? | A bounded repair is attempted; repeated invalid output terminates safely. |
| What if the provider returns a rate limit? | Retry policy backs off with a finite attempt and time budget. |
| Can you inspect cost and latency? | Per-attempt measured latency; real provider token usage and estimated cost when available. |
| Is this ready for customer traffic? | No. Authentication, remote idempotency, operational controls and load verification remain deployment work. |
| Is the crash behavior real? | The test terminates an OS worker process after commit and verifies the replacement completes the workflow. |
