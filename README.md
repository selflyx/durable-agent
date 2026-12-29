# Durable Agent

**An AI agent that waits for approval, survives a crash, and never pays the refund twice.**

[![Reliability tests](https://github.com/selflyx/durable-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/selflyx/durable-agent/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-101415)](LICENSE)

![The worker is killed right after it wrote the refund. A new worker runs the step again, finds the receipt, and the database still holds one refund.](docs/media/crash.png)

A model proposes the refund. Code checks it, a person approves that exact action, and the write happens once, even when the process
dies in the worst possible moment: after the database commit and before anyone was told. Built with
[Temporal](https://temporal.io), FastAPI, MCP and OpenTelemetry. Built and tested on sample data.

## Run it

You need Docker with Compose. No API key: a scripted provider stands in for the model.

```sh
git clone https://github.com/selflyx/durable-agent && cd durable-agent
cp .env.example .env
docker compose up --build -d --wait
```

A normal refund, then one where the worker is really killed (`SIGKILL`) after it wrote the refund:

```sh
docker compose exec -T api python -m durable_agent.demo
docker compose exec -T api python -m durable_agent.demo --fault kill_worker
```

```
The agent wants to refund $3.00 and waits.       Refunds in the database: 0
A reviewer approves this exact refund.
Worker killed right after it wrote the refund.   Refunds in the database: 1
A new worker runs the step again and finds the receipt.
Finished: completed, refund_committed.           Refunds in the database: 1
```

A model that asks for a tool it may not use changes nothing:

```sh
docker compose exec -T api python -m durable_agent.demo --fault wrong_tool
```

Open the trace link the demo prints, or the [Temporal UI](http://localhost:8080) and the [API docs](http://localhost:8000/docs). Stop everything with
`docker compose down -v`. CI runs these same commands on every push.

## What can go wrong, and what catches it

| Failure | What catches it | Test |
|---|---|---|
| The worker dies after the refund is written | Temporal runs the step again; the receipt was stored in the same transaction | `test_worker_process_killed_after_commit_resumes` |
| The same request arrives twice | One workflow per event, one key per write | `test_duplicate_delivery_approval_and_write`, `test_atomic_refund_deduplicates` |
| The model picks a wrong tool, or a tool returns garbage | A fixed policy and strict types; the run ends without a write | `test_unsafe_outputs_stop_without_effect` |
| The model returns broken JSON | Validation, one repair, then a safe stop | `test_schema_repair` |
| The provider times out or limits the rate | A deadline and a bounded retry | `test_transient_provider_retry` |
| Nobody approves, or the reviewer says no | A durable timer; no write | `test_approval_timeout`, `test_approval_rejected` |

Every test: [tests/](tests). A recorded recovery with the full trace: [worker-recovery.json](docs/evidence/worker-recovery.json).

## How it works

![Architecture](docs/diagrams/architecture.svg)

1. **Request.** `api.py` takes a refund request with an event ID. The same event never starts a second workflow.
2. **Plan.** The model proposes one tool call. It never runs anything itself.
3. **Check.** `contracts.py` rejects anything malformed. A fixed policy in `workflow.py` allows an order lookup, then a refund that matches the request and
   the order. Nothing else.
4. **Approve.** The refund waits for a person. The approval is bound to that action and expires.
5. **Write.** `storage.py` writes the refund and its key in one transaction. A second attempt finds the key and returns the first receipt.
6. **Trace.** Every step leaves an OpenTelemetry span: attempt, outcome, latency, and tokens and cost when the provider reports them.

[Architecture and boundaries](docs/ARCHITECTURE.md) · [Where to start reading the code](docs/LEARN.md)

## Use a real model

Set `AGENT_PROVIDER=litellm`, `LLM_MODEL` and the provider's key in `.env`. The adapter is in place and its request handling is tested, but **we have not
published a run with a real model yet**. The [Live model run](.github/workflows/live-run.yml) workflow records one, with cost and traces, when the repository has a key.

## Before you use this for real money

This is a small, complete example, not a payment system. The refund is safe because the write and its receipt share one database transaction. A payment
provider is another system: send it an idempotency key it enforces, or look up the payment before trying again. The API has no login, and
the reviewer's name is taken on trust. [What else is missing](docs/ARCHITECTURE.md#boundaries).

---

Built by [Selflyx](https://selflyx.com). We build AI agents and put them in production. [Start a conversation](https://selflyx.com/contact/)

<sub>[MIT](LICENSE) · adapted in part from [Temporal AI Agent](https://github.com/temporal-community/temporal-ai-agent) and [Temporal Python samples](https://github.com/temporalio/samples-python), with their notices: [credits](CREDITS.md)</sub>
