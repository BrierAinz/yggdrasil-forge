"""Exercise a full Forja backup and restore in an isolated temporary root."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

from app.persistence.atomic import atomic_write_json
from app.persistence.database import Database
from app.persistence.paths import artifact_root, database_path
from scripts.integrity_audit import integrity_audit


SCHEMA = "forja-backup-restore-drill/1"
MINIMUM_FREE_MARGIN = 1024 * 1024 * 1024


class BackupRestoreDrillError(RuntimeError):
    """The isolated drill could not prove an exact, recoverable snapshot."""


def _sha256(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _copy_verified(source: Path, target: Path, digest: str, size: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    actual = hashlib.sha256()
    copied = 0
    with source.open("rb") as origin, target.open("xb") as destination:
        for chunk in iter(lambda: origin.read(4 * 1024 * 1024), b""):
            destination.write(chunk)
            actual.update(chunk)
            copied += len(chunk)
        destination.flush()
        os.fsync(destination.fileno())
    if copied != size or actual.hexdigest() != digest:
        raise BackupRestoreDrillError(f"artifact changed or mismatched during copy: {digest}")


def _sqlite_backup(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    resolved = source.expanduser().resolve(strict=True)
    with (
        closing(sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)) as origin,
        closing(sqlite3.connect(target)) as destination,
    ):
        origin.backup(destination)
        destination.commit()
    with closing(sqlite3.connect(target)) as connection:
        quick_check = connection.execute("PRAGMA quick_check").fetchone()
    if quick_check is None or quick_check[0] != "ok":
        raise BackupRestoreDrillError("SQLite online backup failed quick_check")


def _config_snapshot(source: Path, target: Path) -> list[dict[str, Any]]:
    if not source.is_dir():
        raise BackupRestoreDrillError(f"config root does not exist: {source}")
    files: list[dict[str, Any]] = []
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        if path.is_symlink():
            raise BackupRestoreDrillError(f"config snapshot rejects symlink: {path}")
        relative = path.relative_to(source)
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
        digest, size = _sha256(destination)
        files.append(
            {"path": relative.as_posix(), "sha256": digest, "size_bytes": size}
        )
    return files


def _verify_config(root: Path, expected: list[dict[str, Any]]) -> None:
    for item in expected:
        path = root / str(item["path"])
        digest, size = _sha256(path)
        if digest != item["sha256"] or size != item["size_bytes"]:
            raise BackupRestoreDrillError(f"restored config mismatch: {item['path']}")


def _migration_inventory(
    connection: sqlite3.Connection, migrations: Path
) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT version, name, sha256 FROM schema_migrations ORDER BY version"
    ).fetchall()
    inventory: list[dict[str, Any]] = []
    for version, name, persisted in rows:
        path = migrations / str(name)
        if not path.is_file():
            raise BackupRestoreDrillError(f"migration file is missing: {name}")
        actual, size = _sha256(path)
        if persisted != actual:
            raise BackupRestoreDrillError(f"migration checksum mismatch: {name}")
        inventory.append(
            {
                "version": int(version),
                "name": str(name),
                "sha256": actual,
                "size_bytes": size,
            }
        )
    return inventory


def _artifact_inventory(
    connection: sqlite3.Connection,
) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT digest, size_bytes, relative_path FROM artifacts ORDER BY digest"
    ).fetchall()
    inventory: list[dict[str, Any]] = []
    for digest, size, relative_raw in rows:
        relative = Path(str(relative_raw))
        expected = Path("sha256") / str(digest)[:2] / str(digest)
        if (
            relative.is_absolute()
            or relative.anchor
            or ".." in relative.parts
            or relative.as_posix() != expected.as_posix()
        ):
            raise BackupRestoreDrillError(f"invalid registered artifact path: {relative_raw}")
        inventory.append(
            {
                "digest": str(digest),
                "size_bytes": int(size),
                "relative_path": relative.as_posix(),
            }
        )
    return inventory


def _copy_artifacts(
    source_root: Path,
    target_root: Path,
    inventory: list[dict[str, Any]],
) -> None:
    resolved_root = source_root.resolve(strict=True)
    for item in inventory:
        relative = Path(str(item["relative_path"]))
        unresolved = source_root / relative
        if unresolved.is_symlink():
            raise BackupRestoreDrillError(f"artifact symlink rejected: {item['digest']}")
        source = unresolved.resolve(strict=True)
        try:
            source.relative_to(resolved_root)
        except ValueError as exc:
            raise BackupRestoreDrillError("artifact source escaped its root") from exc
        if not source.is_file() or source.is_symlink():
            raise BackupRestoreDrillError(f"artifact is unavailable: {item['digest']}")
        _copy_verified(
            source,
            target_root / relative,
            str(item["digest"]),
            int(item["size_bytes"]),
        )


def _manifest_digest(manifest: dict[str, Any]) -> str:
    raw = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def backup_restore_drill(
    database: Path,
    artifacts: Path,
    *,
    config_root: Path,
    migrations_root: Path,
    scratch_root: Path,
) -> dict[str, Any]:
    """Copy, restore, migrate, and audit all authoritative data in isolation."""
    source_db = database.expanduser().resolve(strict=True)
    source_artifacts = artifacts.expanduser().resolve(strict=True)
    source_config = config_root.expanduser().resolve(strict=True)
    migrations = migrations_root.expanduser().resolve(strict=True)
    scratch = scratch_root.expanduser().resolve()
    for protected in (source_artifacts, source_config, migrations):
        if (
            scratch == protected
            or scratch in protected.parents
            or protected in scratch.parents
        ):
            raise BackupRestoreDrillError("scratch root overlaps a protected source")
    scratch.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(source_db)) as source_connection:
        artifact_bytes = int(
            source_connection.execute(
                "SELECT COALESCE(SUM(size_bytes), 0) FROM artifacts"
            ).fetchone()[0]
        )
    required_free = artifact_bytes * 2 + source_db.stat().st_size * 2 + MINIMUM_FREE_MARGIN
    available = shutil.disk_usage(scratch).free
    if available < required_free:
        raise BackupRestoreDrillError(
            f"insufficient scratch capacity: need {required_free}, have {available}"
        )

    temp_path: Path | None = None
    manifest_digest = ""
    restored_audit: dict[str, Any] = {}
    manifest: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="forja-restore-drill-", dir=scratch) as raw_temp:
        temp_path = Path(raw_temp).resolve(strict=True)
        try:
            temp_path.relative_to(scratch)
        except ValueError as exc:
            raise BackupRestoreDrillError("temporary drill root escaped scratch") from exc
        backup = temp_path / "backup"
        restore = temp_path / "restore"
        backup_db = backup / "database" / "forja.sqlite3"
        _sqlite_backup(source_db, backup_db)
        with closing(sqlite3.connect(backup_db)) as snapshot:
            artifacts_inventory = _artifact_inventory(snapshot)
            migrations_inventory = _migration_inventory(snapshot, migrations)
            schema_version = int(
                snapshot.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            )
        _copy_artifacts(
            source_artifacts,
            backup / "artifacts",
            artifacts_inventory,
        )
        config_inventory = _config_snapshot(source_config, backup / "config")
        database_digest, database_size = _sha256(backup_db)
        manifest = {
            "schema": "forja-backup-manifest/1",
            "database": {
                "sha256": database_digest,
                "size_bytes": database_size,
                "schema_version": schema_version,
            },
            "artifacts": artifacts_inventory,
            "artifact_count": len(artifacts_inventory),
            "artifact_bytes": sum(int(item["size_bytes"]) for item in artifacts_inventory),
            "config": config_inventory,
            "migrations": migrations_inventory,
        }
        manifest_digest = _manifest_digest(manifest)
        atomic_write_json(backup / "manifest.json", manifest)

        shutil.copytree(backup / "artifacts", restore / "artifacts")
        shutil.copytree(backup / "config", restore / "config")
        (restore / "database").mkdir(parents=True)
        shutil.copy2(backup_db, restore / "database" / "forja.sqlite3")
        restored_db = restore / "database" / "forja.sqlite3"
        restored_digest, restored_size = _sha256(restored_db)
        if restored_digest != database_digest or restored_size != database_size:
            raise BackupRestoreDrillError("restored SQLite file differs from backup")
        restored_database = Database(restored_db)
        restored_database.migrations_dir = migrations
        migration = restored_database.migrate()
        if migration.current_version != schema_version or migration.applied:
            raise BackupRestoreDrillError("restored database migration state changed")
        _verify_config(restore / "config", config_inventory)
        restored_audit = integrity_audit(restored_db, restore / "artifacts")
        if restored_audit["status"] != "PASS":
            raise BackupRestoreDrillError("restored integrity audit did not pass")

    cleaned = temp_path is not None and not temp_path.exists()
    if not cleaned:
        raise BackupRestoreDrillError("isolated scratch cleanup did not complete")
    return {
        "schema": SCHEMA,
        "status": "PASS",
        "capacity": {"required_bytes": required_free, "available_bytes": available},
        "backup": {
            "manifest_sha256": manifest_digest,
            "database_sha256": manifest["database"]["sha256"],
            "schema_version": manifest["database"]["schema_version"],
            "artifact_count": manifest["artifact_count"],
            "artifact_bytes": manifest["artifact_bytes"],
            "config_files": len(manifest["config"]),
            "migration_count": len(manifest["migrations"]),
        },
        "restore": {
            "quick_check": restored_audit["database"]["quick_check"],
            "integrity_status": restored_audit["status"],
            "invalid_lineage": restored_audit["lineage"]["invalid"],
            "artifact_count": restored_audit["artifact_store"]["registered"],
            "artifact_bytes_checked": restored_audit["artifact_store"][
                "content_bytes_checked"
            ],
        },
        "scratch": {"isolated": True, "cleaned": cleaned},
        "live_installation_replaced": False,
    }


def main() -> int:
    project = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=database_path())
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--config-root", type=Path, default=project / "config")
    parser.add_argument(
        "--migrations-root",
        type=Path,
        default=project / "backend" / "app" / "persistence" / "migrations",
    )
    parser.add_argument("--scratch-root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = backup_restore_drill(
        args.database,
        args.artifacts or artifact_root(args.database),
        config_root=args.config_root,
        migrations_root=args.migrations_root,
        scratch_root=args.scratch_root,
    )
    if args.output is not None:
        atomic_write_json(args.output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
