# Durable Agent

A recoverable AI tool-execution workflow that pauses for human approval and never repeats a sample refund when a worker crashes.

Built and tested on sample data.

![Durable Agent architecture](docs/diagrams/architecture.svg)

<!-- ![Demo](docs/media/demo.gif) -->

## Quickstart

Docker with Compose is required. Clone this repo, enter its directory and run exactly the commands of the `quickstart` CI job. No API key is needed: the scripted sample provider stands in for the model.

```sh
cp .env.example .env
docker compose up --build -d --wait
docker compose exec -T api python -m durable_agent.demo
docker compose down -v
```

Before the teardown command, open the trace URL printed by the demo, inspect workflow history in the [Temporal UI](http://localhost:8080) or read the [API docs](http://localhost:8000/docs). To see a safe failure:

```sh
docker compose exec -T api python -m durable_agent.demo --fault malformed_tool_output
docker compose exec -T api python -m durable_agent.demo --fault wrong_tool
```

The full test suite, including the real worker kill, runs with Python and the Temporal SDK test server, as in the `pytest` CI job:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
pytest -q
```

The SDK may download the Temporal test server on its first run.

## Failures and what catches them

| Failure | What catches it | Test |
|---|---|---|
| Worker killed after the refund commits, before the Activity completes | Temporal redelivery + receipt stored in the same transaction | `test_worker_process_killed_after_commit_resumes` |
| Provider timeout / rate limit | Activity deadline and bounded backoff | `test_transient_provider_retry` |
| Malformed model JSON | Schema validation and one repair | `test_schema_repair` |
| Repeated invalid schema / wrong tool / malformed tool response | Safe terminal outcome, no write | `test_unsafe_outputs_stop_without_effect` |
| Duplicate event / write retry | Stable workflow identity and unique operation key | `test_duplicate_delivery_approval_and_write`, `test_atomic_refund_deduplicates` |
| Approval expires / is rejected | Durable timer and matching signal | `test_approval_timeout`, `test_approval_rejected` |
| Read through MCP | Protocol session and strict output contract | `test_real_mcp_read` |
| Trace correlation | Actual OpenTelemetry exporter | `test_actual_otel_span_matches_local_trace` |
| Fault injection against a live model without opt-in | Explicit `AGENT_SAMPLE_FAULTS=1` guard | `test_live_faults_require_explicit_opt_in` |
| Provider omits token usage | Usage stays null, never imputed | `test_evidence_never_invents_missing_usage` |

All of these pass in the [main CI run](https://github.com/Rsjii/durable-agent/actions/runs/50623289230). The worker-kill test terminates a real worker process after the commit; the replacement retries the Activity, returns the stored receipt and leaves the refund written once. [Recorded recovery evidence](docs/evidence/worker-recovery.json).

## How it works

1. **Request.** `api.py` receives a refund request with a stable event ID. A repeated event reuses the same Temporal workflow instead of starting a second one.
2. **Plan.** `workflow.py` asks the model for one tool call through an Activity in `activities.py`. `providers.py` holds the scripted provider and the LiteLLM provider; the provider call has a deadline and a token ceiling.
3. **Validate.** `contracts.py` rejects malformed or unknown output. One repair is allowed per planning step, then the run fails safely.
4. **Policy.** A deterministic check in `workflow.py` allows only `lookup_order` first, then a `refund_order` whose arguments match the request and the looked-up order. Anything else ends as `policy_denied` before any write.
5. **Approval.** The refund waits for a human signal bound to the exact action. A durable timer rejects it when the deadline passes.
6. **Write.** `storage.py` writes the refund and an idempotency key, `sha256(event_id, tool, args)`, as a primary key in the same SQLite transaction. A retried Activity finds the key and returns the existing receipt.
7. **Trace.** `telemetry.py` emits OpenTelemetry spans and a JSON trace with attempts, outcomes and latency. Provider tokens and estimated cost are recorded when the provider returns them.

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

[Architecture and boundaries](docs/ARCHITECTURE.md) · [Code reading guide](docs/LEARN.md) · [Recording guide](docs/VIDEO.md)

## Live run

Not run yet. The manually dispatched [Live model run](.github/workflows/live-run.yml) needs the `ANTHROPIC_API_KEY` repository secret (or `OPENAI_API_KEY` with a `gpt*` model in the `LLM_MODEL` variable). It runs the real model against the sample scenarios and uploads [live-run.md](docs/evidence/live-run.md) with the raw traces. No paid calls run on regular PRs. To attach a real provider locally, set `AGENT_PROVIDER=litellm`, `LLM_MODEL` and its key in `.env`; set `AGENT_SAMPLE_FAULTS=1` only in the isolated sample stack.

## Scope

A deliberately narrow sample, not a production deployment. The sample refund is idempotent within its SQLite transaction; external payment or CRM APIs need their own persisted idempotency keys or reconciliation. The local API has no authentication. Live-model quality and external OTLP delivery need separate verification.

## Credits

Adapted with MIT license notices from [Temporal AI Agent](https://github.com/temporal-community/temporal-ai-agent) and [Temporal Python samples](https://github.com/temporalio/samples-python). See [provenance](CREDITS.md) and [MIT license](LICENSE).
