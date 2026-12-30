# Docker acceptance runbook

Current local status: **PASS** on 2026-08-11 for source commit `0bcf685`.
The durable machine-readable record is
`DOCKER_ACCEPTANCE_2026-08-11.json`.
The runtime changes through `80c89fd` were dynamically revalidated against the
same contract; see
`DOCKER_REVALIDATION_2026-08-11_80c89fd.json`.
The current HEAD `0e9445a` was then revalidated in an isolated disposable
worktree; see
`DOCKER_REVALIDATION_2026-08-11_0e9445a.json`,
Relay artifact `artifact_db709bd77db24e2d`, SHA-256
`f6008ecc8359d3fd586616fdd8e7a60cf8d03cd1887317305a5a2b7b816920c6`.
The local candidate source `3606720` was subsequently revalidated in the same
isolated manner; see
`DOCKER_REVALIDATION_2026-08-11_3606720.json`,
SHA-256 `7a23f3649af2dcb5eb2c0c18064d4edc2efaa6d2dba93cf83fdff78c598c35aa`.
The current HEAD `a4117cd` was then revalidated in the same isolated manner; see
`DOCKER_REVALIDATION_2026-08-11_a4117cd.json`.

Static Compose validation and CI configuration do not satisfy dynamic acceptance.
Run this drill only when the daemon is healthy and from an isolated repository
worktree/copy whose `data/` bind mount is disposable. Never point the drill at the
only production database or ArtifactStore.

## Preflight

```powershell
docker info
docker compose --profile creator config --quiet
docker compose --profile creator build api frontend
```

Verify that `docker compose config` shows API and frontend ports bound to loopback,
`./data:/app/data:rw`, models read-only and `FORJA_TRUSTED_PROXIES=frontend`. Do not
enable `datastore` or `gpu-experimental`; neither belongs to creator acceptance.

## Start and health

```powershell
docker compose --profile creator up -d --build
docker compose --profile creator ps
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
Invoke-RestMethod http://127.0.0.1:8000/api/v1/readiness
Invoke-WebRequest http://127.0.0.1:5173/
docker compose exec -T api python -m app.persistence.cli status
```

Require healthy services, readiness, schema 18, `PRAGMA quick_check = ok` and no unexpected
public bind. If readiness fails, inspect logs before retrying; do not bypass it.

## Persistence identity drill

Create one deterministic synthetic pipeline run through the API:

```powershell
$acceptanceValue = "docker-acceptance-$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())"
$body = @{
  recipe_id = "synthetic"
  recipe_version = 1
  inputs = @{ value = $acceptanceValue }
  force = $true
} | ConvertTo-Json -Depth 5
$created = Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8000/api/v1/pipelines/runs `
  -ContentType application/json -Body $body
$runId = $created.run.run_id
```

Poll `GET /api/v1/pipelines/runs/$runId` until terminal. Save the returned run JSON,
stage attempts, event sequence and artifact digest. Confirm that the registered
artifact exists beneath the container ArtifactStore and matches its SHA-256.

Destroy and recreate only the containers:

```powershell
docker compose --profile creator down
docker compose --profile creator up -d --build --force-recreate
```

Fetch the same run, events and artifact again. PASS requires identical canonical
identity, inputs, attempts, terminal state, event sequence and artifact hash:

```text
create state -> destroy container -> recreate -> state identical
```

Container IDs may change; canonical data must not.

## Restart, proxy and shutdown

1. Run `docker compose restart api`, then recheck readiness and the same run/artifact.
2. Confirm browser mutations accept the configured frontend Origin and reject a
   hostile or `null` Origin. Confirm direct non-browser loopback clients may omit
   Origin and remain subject to transport policy.
3. Confirm progress WebSockets reject unallowed Host/Origin.
4. Run `docker compose --profile creator stop` and require a clean scheduler/broker
   shutdown without a corrupted WAL or abandoned live lease.
5. Start again and verify reconciliation through the recovery state and integrity
   audit.

## Backup and restore from containers

With API running, create the verified SQLite backup inside the bind mount:

```powershell
docker compose exec -T api python -m app.persistence.cli backup
```

Record the returned path and its host-side SHA-256. Stop the API before restore, then
use a one-shot container against the same isolated bind mount:

```powershell
docker compose --profile creator stop api frontend
docker compose --profile creator run --rm api `
  python -m app.persistence.cli restore /app/data/backups/<verified-backup>.sqlite3
docker compose --profile creator up -d api frontend
```

Require quick check, schema 18, matching run/artifact identity and a clean integrity
audit. The broader DB + ArtifactStore + config drill is defined in
[BACKUP_RESTORE_RUNBOOK.md](BACKUP_RESTORE_RUNBOOK.md).

## Acceptance record

Capture daemon/Compose versions, image IDs, commands, health results, before/after
canonical JSON hashes, backup hash, logs and operator. Only a complete passing drill
may set `DOCKER_ACCEPTANCE_PASS`. On failure, fix deployment first; do not redesign
core contracts without a demonstrated violation.
