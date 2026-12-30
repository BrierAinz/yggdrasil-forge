# Supplier runbook

Supplier records are operational data. They do not approve art, satisfy a human
gate or authorize release.

## Handoff

1. Select an exact Apparel design revision and art-master SHA-256.
2. Record supplier ID, garment/model, material, color, print method, print area,
   profile, DPI, format and constraints.
3. Bind the specification to an existing evidence artifact and immutable fingerprint.
4. Verify the append-only record and capture its ID and hash.
5. Request the separate supplier-specification decision through the existing
   authority path; do not infer it from record creation.

## Change and invalidation

A changed supplier constraint creates a new specification revision and may
invalidate technical approval or a physical sample. It does not mutate the art
master or silently revoke art approval. A new design revision re-evaluates its own
dependencies.

## Evidence

Keep supplier identity, specification ID, exact design/version, artifact hashes,
recorder, timestamp and decision receipt together. Missing evidence means
`PENDING`, never `PASS`.

