# ADR-013: Canonical Archive → Apparel promotion and invalidation

Status: accepted
Date: 2026-08-10

## Decision

The Archive snapshot importer remains evidence-only. Operational apparel state is
created only by the explicit `forja.apparel-promotion/1` plan/apply contract.

Promotion requires an imported snapshot, a complete `ApparelSpec`, and exact
bindings for source snapshot SHA-256, source revision, source artifact SHA-256,
canvas, DPI, colorways, print methods, and immutable design version. Archive
approvals are never copied into Forja human gates.

The apply operation is idempotent for the same source snapshot and spec. A
different source digest, specification, or version conflicts instead of
mutating an existing apparel design.

Changes that affect an approved artifact are represented by append-only
`apparel_decision_invalidations` events for the dependent art, technical, and
physical-sample gates. Gate projections must treat the latest invalidation as
authoritative; approval rows are not rewritten or deleted.

## Consequences

Forja remains the only operational runtime and authority for release gates.
Archive remains the source of domain evidence and policy. Promotion is auditable,
replayable, and safe to rehearse with `plan` before `apply`.
