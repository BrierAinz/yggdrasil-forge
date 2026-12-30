# Disaster recovery runbook

This runbook covers loss of a process, machine, workspace or provider connection.
It does not authorize human decisions, supplier gates or commercial release. The
current production-stability audit remains the authority for what is certified.

## Recovery order

1. Declare the incident and stop new submissions.
2. Preserve the original SQLite file, WAL/SHM files, ArtifactStore and logs.
3. Record the last known commit, schema, run IDs, provider IDs and lease owners.
4. Restore into a new folder or machine using [BACKUP_RESTORE_RUNBOOK.md](BACKUP_RESTORE_RUNBOOK.md).
5. Run migration verification, `PRAGMA quick_check` and [INTEGRITY_RUNBOOK.md](INTEGRITY_RUNBOOK.md).
6. Start Forja in a bounded recovery profile and reconcile before accepting work.
7. Verify lineage and exact artifact hashes, then document the outcome.

Never repair the only copy, delete an orphan prompt, or resubmit an ambiguous
provider job. Ambiguity requires manual intervention and evidence preservation.

## Scenario matrix

| Scenario | Expected disposition |
| --- | --- |
| Crash before provider submit | `RETRYABLE` after durable job inspection |
| Crash after provider acceptance | `RECOVERED` by exact external ID; never duplicate submit |
| Crash before artifact registration | `MANUAL_INTERVENTION_REQUIRED` unless the normal idempotent path proves safe |
| Expired worker/GPU lease | `RECOVERED` or `RETRYABLE`; stale writes must be fenced |
| Database locked | `RETRYABLE`; preserve files and inspect the owning process |
| Missing or mismatched blob | `TERMINAL_FAILURE` for the affected evidence until restored from backup |
| Provider unavailable | `RETRYABLE` with bounded policy; no silent drop |

## Closure evidence

Record incident ID, operator, timestamps, before/after IDs, backup and integrity
hashes, recovery classification, remaining ambiguity and the exact next action.
Use [RECOVERY_RUNBOOK.md](RECOVERY_RUNBOOK.md) for normal reconciliation details.

