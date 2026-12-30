# Integrity audit runbook

Run the administrative audit with Forja stopped or quiescent when a stable
full-store snapshot is required:

```powershell
backend\.venv\Scripts\python.exe backend\scripts\integrity_audit.py `
  --database data\forja.sqlite3 `
  --artifacts data\artifacts `
  --workspaces data\workspaces `
  --output data\acceptance\integrity-audit.json
```

The command opens SQLite read-only and hashes every registered blob. It checks:

- SQLite `quick_check`, schema version, and foreign keys;
- canonical `sha256/<prefix>/<digest>` paths and root containment;
- missing blobs, size mismatch, and SHA-256 mismatch;
- orphan and unexpected ArtifactStore files;
- pipeline parent cycles and escaping workspace references;
- Archive snapshot, Apparel promotion, and invalidation artifact lineage;
- applied/no-op import attempts without a corresponding snapshot;
- stale workspace `.tmp` files older than 24 hours.

Interpretation:

The latest committed read-only execution is
`INTEGRITY_AUDIT_2026-08-11_1737.json`:
schema 18, `quick_check=ok`, 1,331 registered blobs checked (18,272,949,149
bytes), zero orphan blobs, zero lineage issues, zero stale workspace files,
zero warnings and zero failures.

- `PASS`: no observed integrity issue;
- `WARN`: recoverable administrative residue such as an orphan blob or stale temp file;
- `FAIL`: corruption, missing registered content, unsafe path, or invalid lineage.

The audit never deletes, rewrites, relinks, or rehashes records. Preserve the JSON
report, take a DB and ArtifactStore snapshot, and diagnose the producing operation
before any repair. A repair must be a separate, explicit, evidenced action. Persistent
lock markers created by normal atomic writes are inventoried and ignored.
