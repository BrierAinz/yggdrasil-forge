# Backup and restore runbook

The acceptance drill snapshots SQLite online, copies every DB-registered artifact,
captures configuration and migration checksums, restores everything into a separate
temporary installation, runs migrations, `quick_check`, and the full integrity audit,
then removes only that isolated scratch copy.

```powershell
New-Item -ItemType Directory -Force data\acceptance\restore-drills | Out-Null

backend\.venv\Scripts\python.exe backend\scripts\backup_restore_drill.py `
  --database data\forja.sqlite3 `
  --artifacts data\artifacts `
  --config-root config `
  --migrations-root backend\app\persistence\migrations `
  --scratch-root data\acceptance\restore-drills `
  --output data\acceptance\backup-restore-drill.json
```

The scratch volume must have room for two complete ArtifactStore copies plus two
SQLite files and a 1 GiB safety margin. The command refuses overlapping source and
scratch roots, rejects symlinks and non-canonical artifact paths, and verifies each
artifact while copying. A changing or corrupt source aborts the drill.

`PASS` proves:

- SQLite online backup and restored `quick_check`;
- schema and all migration checksums are identical;
- every registered artifact was copied and rehashed in the restored store;
- configuration files match their snapshot hashes;
- restored foreign keys and semantic lineage pass the integrity audit;
- no live database or ArtifactStore was replaced;
- the verified temporary drill directory was removed.

The JSON report is evidence of a drill, not a retained backup. Production retention
must copy the generated backup bundle to separately managed storage and test that
retained copy on its own schedule. Never treat a manifest without its database and
artifact payload as a recoverable backup.

## Retained backup set

A recoverable retained set contains all of the following from one declared cut:

- SQLite online backup, including committed WAL state;
- the complete content-addressed ArtifactStore;
- configuration snapshot;
- committed migration inventory and checksums;
- a manifest containing hashes, sizes, schema version, source commit and UTC time.

Pause new writes or use a coordinated snapshot boundary before copying the
ArtifactStore. Store the retained set outside the live `data/` tree and record its
own storage hash. Do not overwrite the previous known-good set until the new set has
passed a restore drill.

## New-folder restore exercise

Restore into a new machine or isolated folder, never over the only live copy:

```text
restore SQLite -> restore artifacts -> restore config -> apply migrations
       -> PRAGMA quick_check -> integrity audit -> start -> verify lineage
```

Require exact migration checksums, no missing/hash-mismatched blob, no invalid
lineage, and successful lookup of selected historical run/design/artifact IDs. A
schema migration during restore is allowed only through committed migrations and
must preserve the pre-migration backup.

For container execution and recreate acceptance, follow
[DOCKER_RUNBOOK.md](DOCKER_RUNBOOK.md). For crash-state reconciliation, follow
[RECOVERY_RUNBOOK.md](RECOVERY_RUNBOOK.md). Neither restore nor integrity tooling may
create a human approval, physical-sample result or commercial release.
