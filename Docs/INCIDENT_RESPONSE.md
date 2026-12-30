# Incident response

## Severity and first actions

| Signal | First action |
| --- | --- |
| Provider failure or retry storm | Stop new submissions; preserve job/provider IDs |
| Artifact missing or hash mismatch | Stop release of the affected revision; run integrity audit |
| Foreign prompt mutation or stale write | Stop Forja; preserve logs; escalate as security/authority incident |
| Database or migration failure | Stop startup/retry loops; copy DB and restore from verified backup |
| Human-authority mismatch | Freeze the affected gate; do not consume or recreate a decision |

## Required record

Record incident ID, UTC timestamps, operator, commit/schema, affected design and
revision, run/job/provider IDs, lease owner, commands, evidence hashes, impact,
classification and next action. Redact secrets.

Classify the fix as `BUGFIX`, `ADAPTER`, `CONFIG`, `RECIPE` or `FEATURE_V2`.
Only a reproducible contract violation justifies a core bugfix. A design-specific
problem must not trigger an automatic broker, lease, persistence or authority
redesign.

## Closure

An incident closes only after the known state is terminal or explicitly marked
`MANUAL_INTERVENTION_REQUIRED`, evidence is durable, integrity is rechecked and
the relevant runbook/test reference is recorded. Closure never approves a human,
supplier, sample or commercial gate.
