# Production Review Inbox

The production Review Inbox is a read-only operational projection:

```text
GET /api/v1/atelier/review-inbox
```

It composes existing immutable records. It does not create a decision, inherit an
approval, consume a Relay challenge, resume a run, or satisfy a gate. Every
response therefore declares:

```json
{
  "authority_scope": "audit_only",
  "can_satisfy_human_gate": false
}
```

## Filters

The endpoint accepts exact, case-insensitive filters:

- `collection`: Apparel collection ID;
- `franchise`: Archive franchise when the design has imported lineage;
- `status`: projected workflow status;
- `failure`: exact failure code, or `any`;
- `revision`: Apparel version or Archive source revision ID;
- `limit`: 1–500 returned items.

Projected statuses are explicit:

- `review_pending`: a genuine Reviewer human gate remains missing;
- `failed` or `cancelled`: the latest Apparel run terminated accordingly;
- `release_ready`: every required append-only gate is satisfied;
- `blocked_external`: the run waits on rights, supplier, or physical sample;
- `queued`, `running`, or `paused`: current run state;
- `not_started`: registered design without a run and without a human review gate.

`missing_gates` reports the authority ledger. `pipeline_missing_gates` reports
the latest run's effective stop frontier. A blocked run that names only rights,
supplier, or sample gates is `blocked_external`; a design without such a run
remains `review_pending` when a genuine human gate is absent. Neither projection
infers that an unrecorded human decision exists.

## Revision and evidence projection

Each item exposes:

- current and previous Apparel versions;
- source SHA-256 and review bundle SHA-256;
- Archive snapshot, source revision, promotion, franchise, and verification count;
- changed fields and whether the immutable source changed;
- current and previous append-only decision summaries;
- invalidation records;
- latest Apparel run, stage status, artifact counts, retries, cancellations,
  recoveries, and lease health;
- technical status and a structured failure code when the run actually failed.

Previous decisions remain history. They are never copied into the current
revision. Read-only visibility in Atelier is not authority.
