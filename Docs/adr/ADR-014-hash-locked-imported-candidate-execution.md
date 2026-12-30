# ADR-014: hash-locked imported candidate execution

- Status: accepted
- Date: 2026-08-11
- Depends on: ADR-004, ADR-009

## Context

Forja can receive masters produced outside its generation broker. A read-only audit
proves identity and CPU QA, but does not create the durable lineage required to count
the work as processed by Forja. An imported image must never be reported as native
GPU generation.

## Decision

`design-batch-v1@8` and `design-candidate-v1@2` accept explicit
`execution_mode=imported`. Every source is declared as `{source_path, sha256}` and
must be under `FORJA_IMPORT_ROOTS`. The adapter verifies format and digest, atomically
copies the original bytes to `imports/<sha256>.<ext>` in the child workspace, and only
then runs the same cleanup, isolation, normalization, and technical QA as native work.

Source and derivative are registered separately:

```text
design_source_NN       = canonical imported bytes
candidate_technical_NN = Forja-normalized PNG
```

Atelier selection preserves the imported digest as `approved_source_sha256`; the
normalized derivative is a semantic guide and technical artifact. Outputs split
`native_candidate_count` from `imported_candidate_count`.

An imported QA rejection is deterministic and persists `qa_rejected` with
`safe_to_retry=false`. This mode never calls the generation broker, creates a
`generation_jobs` row, acquires a GPU lease, or supplies prompt/model/seed values.

## Compatibility

Operators `design_batch_produce@7` and `design_candidate_produce@1` remain registered.
Recovered `design-batch-v1@7` runs continue creating `design-candidate-v1@1` children.
No table or migration is added; provenance lives in existing inputs, outputs, events,
and ArtifactStore records.

## Authority and wave credit

Imported QA never satisfies human, supplier, sample, or release gates. A completed
imported run proves Forja processing, not native generation. Production-wave credit
remains atomic: Wave 1 stays at zero until A, B, and a real replacement for C all have
acceptable durable runs, exact hashes, and QA evidence.

