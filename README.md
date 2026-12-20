# Durable Agent

A recoverable AI tool-execution workflow that pauses for human approval and prevents duplicate sample refunds when a worker crashes.

Built and tested on sample data.

![Durable Agent architecture](docs/diagrams/architecture.svg)

## What it proves

- Workflow history survives worker termination; completed steps are replayed, not re-executed.
- A deterministic policy checks proposed tools and arguments before any write. Approval is bound to the proposed action and expires closed.
- The SQLite refund and idempotency record commit in the same transaction.
- Model and tool output are schema-checked; retries are bounded.
- Real OpenTelemetry spans and a live trace view expose attempts, outcomes and measured latency. Provider token usage and estimated cost are reported when available.

A request comes in with a stable event ID and a sample order.
Temporal persists the workflow, and a model activity proposes a tool call.
The schema and deterministic policy reject unsafe proposals before execution.
A refund waits for a matching human signal; expiry rejects it.
The tool writes the refund and receipt atomically; retry returns the existing receipt.
The trace shows the decision, retries and final outcome.

## Quickstart

Docker with Compose is required. Clone this repo, enter its directory and run exactly the commands used by the quickstart CI job. No API key is required for the scripted sample provider.

```sh
cp .env.example .env
docker compose up --build -d --wait
docker compose exec -T api python -m durable_agent.demo
docker compose down -v
```

Before the teardown command, open the trace URL printed by the demo, or inspect workflow history at [Temporal UI](http://localhost:8080). See [API docs](http://localhost:8000/docs). To demonstrate safe failure:

```sh
docker compose exec -T api python -m durable_agent.demo --fault malformed_tool_output
docker compose exec -T api python -m durable_agent.demo --fault wrong_tool
```

For the actual worker-kill test, use Python and the Temporal SDK test server:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
pytest -q -s tests/test_workflow.py::test_worker_process_killed_after_commit_resumes
pytest -q
```

The SDK may download the Temporal test server on its first run. The scripted provider makes failure paths reproducible; it is not a model-quality benchmark. To attach a real provider, copy `.env.example` to `.env`, set `AGENT_PROVIDER=litellm`, choose the model and its key. Fault injection is sample-only. Set `AGENT_SAMPLE_FAULTS=1` only in the isolated live sample stack.

## Live model evidence

The manually dispatched [Live model run](.github/workflows/live-run.yml) uses the repository variable `LLM_MODEL` and the matching provider secret. Select **Actions → Live model run → Run workflow**. It checks the key, runs the real model against the sample scenarios, and uploads [live-run.md](docs/evidence/live-run.md) and raw traces. No paid calls run on regular PRs. The refund always needs approval; CI signals the sample reviewer automatically.

[Recording guide](docs/VIDEO.md).

## Architecture (text version)

```mermaid
flowchart LR
  U[Request] -->|Event ID and goal| A[FastAPI]
  A -->|Start or reuse workflow| T[Temporal history]
  T -->|Workflow tasks and timers| W[Agent workflow]
  W -->|Plan activity| M[Model adapter]
  M -->|Validated proposal| W
  W -->|Pending action and expiry| H[Reviewer]
  H -->|Approve or reject signal| T
  W -->|Allowed tool and operation key| X[Tool activity]
  X -->|Atomic refund and receipt| D[(Sample CRM)]
  X -->|MCP read request| P[Sample MCP server]
  M -->|Attempt span| O[Trace store and OTel]
  X -->|Outcome span| O
  W -->|Decision audit activities| O
  O -->|Run trace| U
```

## Failure evidence

| Failure | What catches it | Test |
|---|---|---|
| Worker killed after commit, before Activity completion | Temporal retry + transaction receipt | `test_worker_process_killed_after_commit_resumes` |
| Provider timeout / rate limit | Activity timeout and backoff | `test_transient_provider_retry` |
| Malformed model JSON | Schema validation and repair | `test_schema_repair` |
| Repeated invalid schema / wrong tool / malformed tool response | Safe terminal outcome | `test_unsafe_outputs_stop_without_effect` |
| Duplicate event / write retry | Stable identity and unique operation receipt | `test_duplicate_delivery_approval_and_write`, `test_atomic_refund_deduplicates` |
| Approval expires / is rejected | Durable timer and matching signal | `test_approval_timeout`, `test_approval_rejected` |
| Read through MCP | Protocol session and strict output contract | `test_real_mcp_read` |
| Trace correlation | Actual OpenTelemetry exporter | `test_actual_otel_span_matches_local_trace` |

Observed recovery test: the worker was killed after the refund committed; the replacement retried the Activity, returned its existing receipt, and left exactly one write.

[Observed recovery evidence](docs/evidence/worker-recovery.json) · [Architecture and boundaries](docs/ARCHITECTURE.md) · [Code reading guide](docs/LEARN.md).

## Scope

This is a deliberately narrow sample, not a production deployment or a claim about every third-party API. The sample refund is idempotent within its SQLite transaction; external payment or CRM APIs need their own persisted idempotency keys or reconciliation. The local API has no authentication. Live-provider quality and external OTLP delivery require separate verification.

## Credits

Adapted with MIT license notices from [Temporal AI Agent](https://github.com/temporal-community/temporal-ai-agent) and [Temporal Python samples](https://github.com/temporalio/samples-python). See [provenance](CREDITS.md) and [MIT license](LICENSE).
