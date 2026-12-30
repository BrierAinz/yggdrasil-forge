from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path

from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from scripts.integrity_audit import integrity_audit


NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)


def _store(tmp_path: Path) -> tuple[Database, Path, Path, str]:
    database = Database(tmp_path / "forja.sqlite3")
    database.migrate()
    root = tmp_path / "artifacts"
    root.mkdir()
    source = tmp_path / "source.bin"
    source.write_bytes(b"immutable artifact")
    record = ArtifactStore(database, root).put_file(source, kind="output")
    return database, root, record.path, record.digest


def test_integrity_audit_passes_a_valid_store_and_ignores_lock_markers(
    tmp_path: Path,
) -> None:
    database, root, _, _ = _store(tmp_path)
    report = integrity_audit(database.path, root, now=NOW)

    assert report["status"] == "PASS"
    assert report["database"] == {
        "quick_check": "ok",
        "schema_version": 18,
        "opened_read_only": True,
    }
    assert report["artifact_store"]["content_checked"] == 1
    assert report["artifact_store"]["lock_files_ignored"] == 1
    assert report["repair"]["performed"] is False


def test_integrity_audit_warns_for_orphan_content_without_repair(tmp_path: Path) -> None:
    database, root, _, _ = _store(tmp_path)
    orphan_digest = "f" * 64
    orphan = root / "sha256" / "ff" / orphan_digest
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"orphan")

    report = integrity_audit(database.path, root, now=NOW)

    assert report["status"] == "WARN"
    assert report["artifact_store"]["orphan_blobs"] == 1
    assert orphan.is_file()
    assert report["repair"]["automatic_repair_allowed"] is False


def test_integrity_audit_fails_on_content_mismatch_and_parent_cycle(tmp_path: Path) -> None:
    database, root, blob, _ = _store(tmp_path)
    blob.write_bytes(b"tampered")
    with database.transaction() as connection:
        connection.execute(
            "INSERT INTO pipeline_recipes(recipe_id, version, fingerprint, definition_json, "
            "created_iso) VALUES ('fixture', 1, ?, '{}', ?)",
            ("1" * 64, NOW.isoformat()),
        )
        connection.execute(
            "INSERT INTO pipeline_runs(run_id, recipe_id, recipe_version, recipe_fingerprint, "
            "input_fingerprint, dedupe_key, inputs_json, workspace_rel, status, created_iso, "
            "updated_iso, parent_run_id) VALUES ('run', 'fixture', 1, ?, ?, ?, '{}', "
            "'runs/run', 'queued', ?, ?, NULL)",
            ("1" * 64, "2" * 64, "3" * 64, NOW.isoformat(), NOW.isoformat()),
        )
        connection.execute("UPDATE pipeline_runs SET parent_run_id = 'run' WHERE run_id = 'run'")

    report = integrity_audit(database.path, root, now=NOW)

    assert report["status"] == "FAIL"
    kinds = {item["kind"] for item in report["failures"]["samples"]}
    assert "artifact_size_mismatch" in kinds
    assert "artifact_hash_mismatch" in kinds
    assert "pipeline_parent_cycle" in kinds
    assert blob.read_bytes() == b"tampered"


def test_integrity_audit_fails_when_registered_blob_is_missing(tmp_path: Path) -> None:
    database, root, blob, _ = _store(tmp_path)
    blob.unlink()

    report = integrity_audit(database.path, root, now=NOW)

    assert report["status"] == "FAIL"
    assert report["failures"]["samples"][0]["kind"] == "missing_or_escaped_blob"


def test_integrity_audit_ignores_persistent_locks_but_warns_on_stale_temp(
    tmp_path: Path,
) -> None:
    database, root, _, _ = _store(tmp_path)
    workspaces = tmp_path / "workspaces"
    workspaces.mkdir()
    lock = workspaces / ".state.json.lock"
    temporary = workspaces / ".state.json.abandoned.tmp"
    lock.write_text("1", encoding="ascii")
    temporary.write_text("partial", encoding="ascii")
    old = datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp()
    os.utime(lock, (old, old))
    os.utime(temporary, (old, old))

    report = integrity_audit(database.path, root, workspaces=workspaces, now=NOW)

    assert report["status"] == "WARN"
    assert report["workspace"] == {"stale_files": 1, "lock_files_ignored": 1}
    assert report["warnings"]["samples"][0]["kind"] == "stale_workspace_file"
