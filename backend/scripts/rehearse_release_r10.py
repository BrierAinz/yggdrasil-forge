"""Rehearse a project migration and SQLite rollback without touching source data."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any, cast

from app.persistence.atomic import atomic_write_json
from app.persistence.database import Database
from app.services.creative_projects import _load_manifest


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-manifest", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--apparel-report", type=Path)
    parser.add_argument("--max-workspace-bytes", type=int, default=2_147_483_648)
    return parser.parse_args()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inventory(root: Path) -> tuple[list[dict[str, Any]], int]:
    root = root.resolve()
    entries: list[dict[str, Any]] = []
    total = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        resolved = path.resolve()
        try:
            relative = resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"workspace entry escapes its root: {path}") from exc
        size = resolved.stat().st_size
        total += size
        entries.append(
            {
                "path": relative.as_posix(),
                "size_bytes": size,
                "sha256": _sha256(resolved),
            }
        )
    return entries, total


def _database_rehearsal(root: Path) -> dict[str, Any]:
    database = Database(root / "forja.sqlite3")
    migration = database.migrate()
    with database.transaction() as connection:
        connection.execute("CREATE TABLE release_probe(value TEXT NOT NULL)")
        connection.execute("INSERT INTO release_probe(value) VALUES ('before')")
    backup = database.create_backup()
    with database.transaction() as connection:
        connection.execute("UPDATE release_probe SET value = 'after'")
    rollback_safety_backup = database.restore_backup(backup)
    with database.connect() as connection:
        restored = connection.execute("SELECT value FROM release_probe").fetchone()[0]
    if restored != "before" or database.quick_check() != "ok":
        raise RuntimeError("SQLite backup/rollback rehearsal did not restore the original state")
    return {
        "schema_version": migration.current_version,
        "applied_migrations": list(migration.applied),
        "quick_check": "ok",
        "restored_probe": restored,
        "backup_sha256": _sha256(backup),
        "rollback_safety_backup_created": rollback_safety_backup is not None,
    }


def _apparel_evidence(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    report = json.loads(path.read_text(encoding="utf-8"))
    required = (
        report.get("passed") is True,
        report.get("design_id") == "SKY-004",
        report.get("database_quick_check") == "ok",
        report.get("light_master_comparison", {}).get("exact") is True,
        report.get("dark_master_comparison", {}).get("exact") is True,
        report.get("commercial_release_authorized") is False,
    )
    if not all(required):
        raise ValueError("the supplied SKY-004 acceptance report does not close the R10 gates")
    return {
        "sha256": _sha256(path),
        "design_id": report["design_id"],
        "run_id": report["run_id"],
        "passed": True,
        "commercial_release_authorized": False,
    }


def main() -> int:
    arguments = _arguments()
    manifest_path = arguments.project_manifest.resolve()
    workspace = arguments.workspace.resolve()
    output = arguments.output_root.resolve()
    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"rehearsal output must be empty: {output}")
    output.mkdir(parents=True, exist_ok=True)

    manifest = _load_manifest(manifest_path)
    project_copy = output / "project-copy" / "forja-project.json"
    project_copy.parent.mkdir(parents=True)
    shutil.copy2(manifest_path, project_copy)
    copied_manifest = _load_manifest(project_copy)
    if copied_manifest != manifest:
        raise RuntimeError("project manifest changed while copying it")

    inventory, workspace_bytes = _inventory(workspace)
    if workspace_bytes > arguments.max_workspace_bytes:
        raise RuntimeError(
            f"workspace uses {workspace_bytes} bytes; budget is {arguments.max_workspace_bytes}"
        )
    collections = manifest.get("collections", [])
    design_count = sum(len(item.get("designs", [])) for item in collections)
    database_rehearsal = _database_rehearsal(output / "database-rehearsal")
    apparel_acceptance = _apparel_evidence(arguments.apparel_report)
    inventory_after, workspace_bytes_after = _inventory(workspace)
    if inventory_after != inventory or workspace_bytes_after != workspace_bytes:
        raise RuntimeError("source workspace changed during the isolated rehearsal")
    if _sha256(manifest_path) != _sha256(project_copy):
        raise RuntimeError("source manifest changed during the isolated rehearsal")

    report = {
        "schema": "forja-r10-migration-rehearsal/1",
        "project": {
            "id": manifest["id"],
            "manifest_sha256": _sha256(manifest_path),
            "copy_sha256": _sha256(project_copy),
            "collections": len(collections),
            "designs": design_count,
        },
        "workspace": {
            "name": workspace.name,
            "files": len(inventory),
            "size_bytes": workspace_bytes,
            "budget_bytes": arguments.max_workspace_bytes,
            "inventory": inventory,
        },
        "database": database_rehearsal,
        "apparel_acceptance": apparel_acceptance,
        "source_data_modified": False,
        "passed": True,
    }
    atomic_write_json(output / "migration-rehearsal-report.json", report)
    workspace_report = cast(dict[str, Any], report["workspace"])
    print(
        json.dumps(
            {
                "schema": report["schema"],
                "project": report["project"],
                "workspace": {
                    key: workspace_report[key]
                    for key in ("name", "files", "size_bytes", "budget_bytes")
                },
                "database": report["database"],
                "apparel_acceptance": report["apparel_acceptance"],
                "source_data_modified": False,
                "passed": True,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
