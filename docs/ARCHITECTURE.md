# Architecture

## Design choices

| Component | Responsibility | Why |
|---|---|---|
| `contracts.py` | Strict wire and result models | Reject unknown fields and invalid types before using data. |
| `api.py` | Register, start/reuse, query, signal and trace endpoints | Request arrival and execution are independent; duplicate events reuse identity. |
| `workflow.py` | Deterministic state machine, policy, bounded activities, approval timer | Temporal replays history after a worker is lost; nondeterministic I/O stays outside replay. |
| `activities.py` | Plan, validate and execute tools, audit | Each retry has its own attempt and deadline; never retry an entire mutation workflow blindly. |
| `storage.py` | Sample orders, event registration, receipts and trace rows | A unique key and a single transaction protect the sample business effect. |
| `providers.py` | Scripted and LiteLLM adapters | Contract and policy do not depend on one vendor. |
| `mcp_tools.py`, `sample_mcp.py` | Read-only allowlisted MCP session | Tools from another process still need strict result validation. |
| `telemetry.py` | Correlated OpenTelemetry spans and persistent JSON evidence | Inspect actual attempts, not just final model prose. |
| `worker.py` | Temporal client and activity registration | Independently restartable executor. |

## Crash window

```mermaid
sequenceDiagram
    participant T as Temporal
    participant W as Worker
    participant D as SQLite
    T->>W: Refund Activity with stable key
    W->>D: Begin transaction and check key
    D-->>W: Commit refund and receipt
    Note over W: Worker killed before acknowledgement
    T->>W: Redeliver Activity after timeout
    W->>D: Look up the same key
    D-->>W: Existing receipt; no mutation
    W-->>T: Return receipt and complete Activity
```

The database commits before the worker can acknowledge. The failure test kills a real worker process in that window and starts a replacement. Temporal redelivers the activity; the matching receipt prevents a second refund. The `kill_worker` demo does the same in Docker: the worker sends itself `SIGKILL` in that window, and Compose starts it again.

## Boundaries

The approval token is bound to action arguments and the request event. A durable timeout rejects; stale, mismatched and repeated signals cannot authorize a different write. The sample endpoint trusts the caller's reviewer identity; production needs authenticated identities, role checks and an audit retention policy. Workflow checks are backed by sample storage guards. For a remote side effect, a locally stored receipt alone is not a distributed transaction. Require a downstream idempotency contract and reconcile uncertain outcomes. Multiple replicas and database failover are outside this sample.

The provider call has a deadline and token ceiling; Temporal bounds attempts and total activity duration. The workflow caps planning steps and repairs. Unknown usage and cost remain null, not zero. Local trace persistence is separate from workflow history and may be incomplete if audit export fails; Temporal history remains authoritative.

The Compose stack uses Postgres for Temporal history and SQLite for sample business state. Fault injection, sample seeding and trace viewer are local-only features. Use separate test and production adapters; protect and redact production traces. The sample MCP connection only exposes an allowlisted read-only tool, not arbitrary tool execution.
