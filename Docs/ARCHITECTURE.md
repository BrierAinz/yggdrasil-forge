# Forja Framework v1 architecture

This document describes the production architecture implemented by Framework v1.
The immutable acceptance baseline remains `e0ef7a2`, schema 15; the current additive
runtime is schema 18. A newer schema does not rewrite the accepted baseline.

## System boundary

```text
Archive read-only snapshot
        |
        v
Forja import -> canonical Apparel identity -> versioned design
        |                                      |
        |                                      v
        |                              pipeline / candidate children
        |                                      |
        v                                      v
ArtifactStore <-------------------------- technical QA
        |                                      |
        +------------------------------> Review Inbox
                                               |
                                      verified human decision
                                               |
                            supplier specification / physical sample
                                               |
                                  append-only commercial release
```

ComfyUI and other providers are workers, not authorities. Atelier projections and
dashboards are read-only views, not gates. Local Relay proves a human decision through
an exact, one-use attestation; Forja consumes and records it against one immutable
revision and artifact digest.

## Runtime layers

| Layer | Responsibility | Representative paths |
| --- | --- | --- |
| React frontend | Operator UI and read-only operational projections | `frontend/src/` |
| HTTP/WebSocket boundary | Validation, Host/Origin policy, transport auth, schemas | `backend/app/routers/`, `middleware/`, `api/schemas/` |
| Application | Pipelines, design batches, generation broker, recovery policy | `backend/app/application/` |
| Domain | Immutable contracts, retry taxonomy, Apparel/manufacturing/release records | `backend/app/domain/` |
| Persistence | SQLite transactions, repositories, migrations, ArtifactStore | `backend/app/persistence/` |
| Adapters | ComfyUI, Seedream, manual import, Pillow and exporters | `backend/app/adapters/` |

Routers do not own durable state. Application services coordinate domain contracts;
repositories perform atomic state transitions. Provider SDK details stop at adapter
boundaries.

## Durable authorities

- SQLite in WAL mode is the authority for canonical identity, runs, leases, events,
  decisions, provider execution, manufacturing records and commercial releases.
- The content-addressed ArtifactStore is authoritative for immutable bytes. SQLite
  stores their SHA-256, size, media metadata and lineage.
- Workspace files are intermediate material. A workspace path is never proof that an
  artifact was registered.
- Archive remains authoritative for its source revision and exported evidence. Import
  copies bytes and records mappings; it never imports human authority.
- Local Relay remains authoritative for human attestations. Transport identity,
  technical QA and a read-only screen cannot satisfy a human gate.

Migrations are ordered, checksummed and forward-only. Schema 16 adds manufacturing
specifications, 17 physical samples, and 18 append-only commercial release records.
All three bind exact existing revisions and artifacts without mutating the artistic
master.

## Execution and recovery

The generation broker starts before the pipeline scheduler. Jobs, external provider
IDs, cancellation intent and GPU leases are durable. Pipeline runs use expiring
leases with heartbeats and fencing; a stale owner cannot renew or write after
recovery. Candidate work is represented by child runs, so retrying one candidate
does not duplicate the parent batch.

On startup, expired owners become honest `orphaned`/paused work. Only the explicitly
supported unattended design-batch policy may auto-resume; unknown failures remain
paused. A known ComfyUI external prompt is observed without resubmission. The narrow
crash window after provider acceptance but before external-ID persistence remains
ambiguous and fails closed for operator reconciliation.

See [RECOVERY_RUNBOOK.md](RECOVERY_RUNBOOK.md),
[PIPELINES.md](PIPELINES.md), and [GPU_RUNBOOK.md](GPU_RUNBOOK.md).

## Security and authority boundaries

- Mutation requests pass the central local/LAN, Host, Origin, body-size and audit
  boundary before reaching a router.
- Progress WebSockets require an allowed Host and, when present, an allowed Origin.
- Relative paths are resolved beneath configured roots; traversal and symlink escape
  fail closed.
- Secrets are redacted before persistence or support-bundle creation.
- Release authorization re-evaluates all five current gates in one transaction and
  records exact decision, supplier, specification, sample and artifact lineage.
- Release records are append-only and do not publish, deploy or push anything.

The executable mapping is in
[SECURITY_REGRESSION_MATRIX.md](SECURITY_REGRESSION_MATRIX.md).

## v1 change boundary

The project guardrail is:

> A new design consumes Forja; it does not develop Forja.

Recipes, configuration, assets and provider adapters are normal v1 work. A change to
broker semantics, leases, canonical identity, persistence semantics, human authority
or gate semantics must first be classified as a demonstrated `BUGFIX` or deferred to
`FEATURE_V2`. SQLite remains the supported authority until measured production data
proves it insufficient.

