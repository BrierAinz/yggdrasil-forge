"""Fail-closed, read-only SQLite and ArtifactStore integrity audit."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.persistence.atomic import atomic_write_json
from app.persistence.paths import artifact_root, database_path, workspace_root


SCHEMA = "forja-integrity-audit/1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SAMPLE_LIMIT = 20


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha256(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _read_only_connection(path: Path) -> sqlite3.Connection:
    resolved = path.expanduser().resolve(strict=True)
    connection = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _issue(items: list[dict[str, Any]], kind: str, **evidence: Any) -> None:
    items.append({"kind": kind, **evidence})


def _registered_artifacts(
    connection: sqlite3.Connection,
    root: Path,
    failures: list[dict[str, Any]],
) -> tuple[set[str], int, int]:
    registered_paths: set[str] = set()
    checked = 0
    checked_bytes = 0
    resolved_root = root.resolve(strict=True)
    rows = connection.execute(
        "SELECT digest, algorithm, size_bytes, relative_path FROM artifacts ORDER BY digest"
    ).fetchall()
    for row in rows:
        digest = str(row["digest"])
        relative_raw = str(row["relative_path"])
        relative = Path(relative_raw)
        expected = (Path("sha256") / digest[:2] / digest).as_posix()
        if (
            row["algorithm"] != "sha256"
            or SHA256.fullmatch(digest) is None
            or relative.is_absolute()
            or relative.anchor
            or ".." in relative.parts
            or relative.as_posix() != expected
        ):
            _issue(
                failures,
                "invalid_registered_path",
                digest=digest,
                relative_path=relative_raw,
            )
            continue
        registered_paths.add(expected)
        candidate = root / relative
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(resolved_root)
        except (OSError, ValueError):
            _issue(failures, "missing_or_escaped_blob", digest=digest, path=expected)
            continue
        if not resolved.is_file() or candidate.is_symlink():
            _issue(failures, "invalid_blob_type", digest=digest, path=expected)
            continue
        actual_digest, actual_size = _sha256(resolved)
        checked += 1
        checked_bytes += actual_size
        expected_size = int(row["size_bytes"])
        if actual_size != expected_size:
            _issue(
                failures,
                "artifact_size_mismatch",
                digest=digest,
                expected=expected_size,
                actual=actual_size,
            )
        if actual_digest != digest:
            _issue(
                failures,
                "artifact_hash_mismatch",
                digest=digest,
                actual=actual_digest,
            )
    return registered_paths, checked, checked_bytes


def _filesystem_inventory(
    root: Path,
    registered: set[str],
    warnings: list[dict[str, Any]],
    failures: list[dict[str, Any]],
) -> tuple[int, int, int]:
    orphan_count = 0
    unexpected_count = 0
    lock_count = 0
    resolved_root = root.resolve(strict=True)
    for candidate in root.rglob("*"):
        if not candidate.is_file() and not candidate.is_symlink():
            continue
        relative = candidate.relative_to(root).as_posix()
        if candidate.name.startswith(".") and candidate.name.endswith(".lock"):
            lock_count += 1
            continue
        if candidate.name.startswith(".") and candidate.name.endswith(".tmp"):
            unexpected_count += 1
            _issue(warnings, "temporary_artifact_file", path=relative)
            continue
        if candidate.is_symlink():
            _issue(failures, "artifact_filesystem_symlink", path=relative)
            continue
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(resolved_root)
        except (OSError, ValueError):
            _issue(failures, "artifact_filesystem_escape", path=relative)
            continue
        parts = Path(relative).parts
        canonical = (
            len(parts) == 3
            and parts[0] == "sha256"
            and len(parts[1]) == 2
            and SHA256.fullmatch(parts[2]) is not None
            and parts[1] == parts[2][:2]
        )
        if canonical and relative not in registered:
            orphan_count += 1
            _issue(warnings, "orphan_blob", path=relative, digest=parts[2])
        elif not canonical:
            unexpected_count += 1
            _issue(warnings, "unexpected_artifact_file", path=relative)
    return orphan_count, unexpected_count, lock_count


def _lineage_checks(
    connection: sqlite3.Connection,
    failures: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> tuple[int, int]:
    foreign_rows = connection.execute("PRAGMA foreign_key_check").fetchall()
    for row in foreign_rows:
        _issue(
            failures,
            "foreign_key_violation",
            table=str(row["table"]),
            rowid=row["rowid"],
            parent=str(row["parent"]),
        )

    invalid_lineage = 0
    parent_rows = connection.execute(
        "SELECT run_id, parent_run_id FROM pipeline_runs WHERE parent_run_id IS NOT NULL"
    ).fetchall()
    parents = {str(row["run_id"]): str(row["parent_run_id"]) for row in parent_rows}
    for run_id in sorted(parents):
        seen = {run_id}
        current = run_id
        while current in parents:
            current = parents[current]
            if current in seen:
                invalid_lineage += 1
                _issue(failures, "pipeline_parent_cycle", run_id=run_id)
                break
            seen.add(current)

    path_queries = (
        (
            "pipeline_stage_artifacts",
            "SELECT workspace_relative_path AS path FROM pipeline_stage_artifacts",
        ),
        (
            "provider_execution_artifacts",
            "SELECT workspace_relative_path AS path FROM provider_execution_artifacts",
        ),
    )
    for table, query in path_queries:
        for row in connection.execute(query).fetchall():
            path = Path(str(row["path"]))
            if path.is_absolute() or path.anchor or ".." in path.parts:
                invalid_lineage += 1
                _issue(failures, "invalid_workspace_reference", table=table, path=str(path))

    semantic_queries = (
        (
            "archive_snapshot_source_missing",
            "SELECT snapshot_sha256 AS identity FROM archive_import_snapshots AS s "
            "LEFT JOIN artifacts AS a ON a.digest = s.source_blob_sha256 "
            "WHERE a.digest IS NULL",
        ),
        (
            "promotion_source_missing",
            "SELECT promotion_id AS identity FROM apparel_promotion_records AS p "
            "LEFT JOIN artifacts AS a ON a.digest = p.source_artifact_sha256 "
            "WHERE a.digest IS NULL",
        ),
        (
            "invalidation_current_artifact_missing",
            "SELECT invalidation_id AS identity FROM apparel_decision_invalidations AS i "
            "LEFT JOIN artifacts AS a ON a.digest = i.current_artifact_sha256 "
            "WHERE a.digest IS NULL",
        ),
    )
    for kind, query in semantic_queries:
        for row in connection.execute(query).fetchall():
            invalid_lineage += 1
            _issue(failures, kind, identity=str(row["identity"]))

    unreferenced_imports = 0
    attempt_rows = connection.execute(
        "SELECT attempt_id, snapshot_sha256, status FROM archive_import_attempts "
        "WHERE status IN ('applied', 'noop')"
    ).fetchall()
    for row in attempt_rows:
        exists = connection.execute(
            "SELECT 1 FROM archive_import_snapshots WHERE snapshot_sha256 = ?",
            (row["snapshot_sha256"],),
        ).fetchone()
        if exists is None:
            unreferenced_imports += 1
            _issue(
                warnings,
                "unreferenced_import_attempt",
                attempt_id=int(row["attempt_id"]),
                snapshot_sha256=str(row["snapshot_sha256"]),
            )
    return len(foreign_rows) + invalid_lineage, unreferenced_imports


def _stale_workspace_files(
    root: Path | None, warnings: list[dict[str, Any]], *, now: datetime
) -> tuple[int, int]:
    if root is None or not root.exists():
        return 0, 0
    cutoff = now - timedelta(hours=24)
    stale = 0
    lock_count = 0
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.name.endswith(".lock"):
            lock_count += 1
            continue
        if not path.name.endswith(".tmp"):
            continue
        modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if modified <= cutoff:
            stale += 1
            _issue(
                warnings,
                "stale_workspace_file",
                path=path.relative_to(root).as_posix(),
                modified_iso=modified.isoformat(),
            )
    return stale, lock_count


def integrity_audit(
    database: Path,
    artifacts: Path,
    *,
    workspaces: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Hash registered content and classify integrity without repairing anything."""
    captured = now or _now()
    artifact_path = artifacts.expanduser().resolve(strict=True)
    failures: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    with closing(_read_only_connection(database)) as connection:
        quick_check = str(connection.execute("PRAGMA quick_check").fetchone()[0])
        if quick_check != "ok":
            _issue(failures, "sqlite_quick_check", detail=quick_check)
        version_row = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        schema_version = int(version_row[0]) if version_row and version_row[0] else 0
        registered, checked, checked_bytes = _registered_artifacts(
            connection, artifact_path, failures
        )
        orphan_count, unexpected_count, lock_count = _filesystem_inventory(
            artifact_path, registered, warnings, failures
        )
        invalid_lineage, unreferenced_imports = _lineage_checks(
            connection, failures, warnings
        )
    stale_count, workspace_locks = _stale_workspace_files(
        workspaces, warnings, now=captured
    )
    status = "FAIL" if failures else "WARN" if warnings else "PASS"
    return {
        "schema": SCHEMA,
        "captured_at": captured.isoformat(),
        "status": status,
        "database": {
            "quick_check": quick_check,
            "schema_version": schema_version,
            "opened_read_only": True,
        },
        "artifact_store": {
            "registered": len(registered),
            "content_checked": checked,
            "content_bytes_checked": checked_bytes,
            "orphan_blobs": orphan_count,
            "unexpected_files": unexpected_count,
            "lock_files_ignored": lock_count,
        },
        "lineage": {
            "invalid": invalid_lineage,
            "unreferenced_imports": unreferenced_imports,
        },
        "workspace": {
            "stale_files": stale_count,
            "lock_files_ignored": workspace_locks,
        },
        "failures": {"count": len(failures), "samples": failures[:SAMPLE_LIMIT]},
        "warnings": {"count": len(warnings), "samples": warnings[:SAMPLE_LIMIT]},
        "repair": {"performed": False, "automatic_repair_allowed": False},
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="forja integrity audit", description=__doc__)
    parser.add_argument("--database", type=Path, default=database_path())
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--workspaces", type=Path, default=workspace_root())
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    artifacts = args.artifacts or artifact_root(args.database)
    report = integrity_audit(args.database, artifacts, workspaces=args.workspaces)
    if args.output is not None:
        atomic_write_json(args.output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 1 if report["status"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
