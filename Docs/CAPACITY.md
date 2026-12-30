# Production capacity and backpressure

Forja v1 reads bounded capacity policy from the process environment. Invalid
values fail closed; they are never silently clamped. Restart the process after
changing a limit.

| Environment variable | Default | Range | Meaning |
| --- | ---: | ---: | --- |
| `FORJA_MAX_ACTIVE_DESIGN_BATCHES` | 3 | 1–64 | Maximum admitted design batches in flight |
| `FORJA_MAX_GPU_JOBS` | 1 | exactly 1 | GPU concurrency ceiling; `gpu:0` remains fenced |
| `FORJA_MAX_PENDING_REVIEW` | 50 | 1–10,000 | Review Inbox pressure ceiling |
| `FORJA_MAX_PROVIDER_RETRIES` | 5 | 0–20 | Retry ceiling requested by one design batch |
| `FORJA_MAX_ARTIFACT_BYTES_PER_RUN` | 4 GiB | 1 B–1 TiB | Logical artifact bytes linked to one pipeline run |
| `FORJA_MAX_CANDIDATES_PER_DESIGN` | 20 | 1–20 | Candidate ceiling requested by one design batch |

## Admission states

- `accepted`: policy and capacity checks passed before persistence;
- `queued`: accepted work has a durable run/job and is waiting for execution;
- `backpressured`: a temporary concurrency or Review Inbox ceiling rejected new work;
- `blocked`: the request or produced artifact set violates a hard configured limit.

F6-A enforces provider retry and candidate limits before a run exists. It also
computes the projected artifact usage before registering any artifact from a
stage. An overflow records `stage_blocked` and `run_capacity_blocked`, with
`state=blocked`, `resource`, `limit`, and `observed`; no partial ArtifactStore
registration occurs.

F6-B performs the design-batch decision inside the same SQLite
`BEGIN IMMEDIATE` transaction that inserts the run. Exact idempotent replays are
returned before checking pressure. New work receives `429 backpressured` without
creating a run when the active-batch or Review Inbox ceiling is full; accepted
work is persisted explicitly as `queued`.

`GET /api/v1/pipelines/capacity` exposes a read-only snapshot of each resource.
It does not reserve capacity and cannot satisfy a gate. GPU work queues behind
the existing SQLite `gpu:0` fencing lease; v1 accepts only
`FORJA_MAX_GPU_JOBS=1`, so configuration can never imply unsupported parallel
GPU ownership.

The policy does not change human authority, release gates, canonical identity,
broker ownership, or lease semantics.
