# Recovery runbook

Use this runbook after an unclean shutdown, expired worker, provider interruption or
suspected incomplete artifact registration. Recovery preserves evidence and makes no
human or commercial decision.

## First response

1. Stop new submissions and record the UTC time, affected run/job IDs and visible
   provider IDs.
2. Do not delete a workspace, SQLite WAL file, ArtifactStore blob or provider prompt.
3. If storage corruption is suspected, stop Forja before copying evidence. Never run
   an automatic repair against the only copy.
4. Capture supported status before restart when possible:

```powershell
.\scripts\forja.ps1 status -Json
Set-Location backend
uv run python -m app.persistence.cli status
uv run python scripts/integrity_audit.py --output ../data/acceptance/recovery-integrity.json
```

The integrity audit is read-only. `FAIL` requires evidence preservation and restore
from a verified backup; it is not permission to delete or rewrite corrupt records.

## Restart and reconciliation

```powershell
Set-Location ..
.\scripts\forja.ps1 stop
.\scripts\forja.ps1 start -Profile creator
.\scripts\forja.ps1 status -Json
```

After startup, inspect the affected run, child runs, broker job, events, provider
execution and artifacts. Compare exact IDs; do not create a replacement merely
because the original is slow.

Expected outcomes:

| Interruption | Durable outcome |
| --- | --- |
| Pipeline worker dies with an active lease | Lease expires; stage becomes `orphaned`, run becomes `paused`, stale token is fenced. |
| Supported unattended design-batch parent is recovered | Only its documented safe recovery path may resume; unsafe child failures stay blocked/paused. |
| Broker job dies before provider acceptance | Durable job is claimable again without a recorded external prompt. |
| Provider accepted and `external_prompt_id` is durable | Recovery observes that exact prompt and never resubmits it. |
| Provider may have accepted before ID persistence | State is ambiguous; stop and reconcile provider history manually. Never guess or submit a duplicate. |
| Crash before artifact registration | No artifact is inferred from a workspace file; register only through the normal verified path or rerun a proven-safe stage. |
| Queued cancellation | Job reaches terminal `cancelled`; ComfyUI must never execute it. |
| Active owned cancellation | Only the exact Forja-owned provider prompt may be stopped. |
| Foreign provider prompt exists | It remains untouched. |
| GPU owner expires | The next owner receives a newer fence; stale output cannot commit. |

## Evidence checks

- `PRAGMA quick_check` and migration checksums pass.
- The integrity report contains no missing blob, hash mismatch, invalid lineage or
  foreign-key violation.
- A recovered job retains its original run/job/provider identity.
- No child execution was duplicated and no stale owner wrote terminal state.
- Cancellation history names only the exact owned prompt.
- Any artifact claimed by a terminal stage exists in the ArtifactStore and matches
  its registered SHA-256.
- Review, supplier, sample and release gates are unchanged unless a separately
  authorized, evidence-bound decision was actually consumed.

## Executable rehearsals

These tests exercise recovery without using a real GPU:

```powershell
Set-Location backend
uv run python scripts/smoke_pipeline_leases.py
uv run pytest -q tests/test_p1c_pipeline_leases.py `
  tests/test_generation_broker.py `
  tests/test_generation_broker_worker.py `
  tests/test_observability_r8.py `
  tests/test_p1b_cancellation.py
```

For full-machine loss, use [BACKUP_RESTORE_RUNBOOK.md](BACKUP_RESTORE_RUNBOOK.md).
For a real ComfyUI certification, use [GPU_RUNBOOK.md](GPU_RUNBOOK.md) only after
explicit GPU authorization.

## Incident closure

Record the initial state, commands, before/after IDs, integrity report hash, operator,
decision and remaining ambiguity. Classify a contract violation as `BUGFIX`; do not
redesign broker, lease, persistence or authority semantics inside incident response.

