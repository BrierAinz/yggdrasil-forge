from __future__ import annotations

from pathlib import Path

import pytest

from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from scripts.backup_restore_drill import (
    BackupRestoreDrillError,
    backup_restore_drill,
)


def _fixture(tmp_path: Path) -> tuple[Database, Path, Path, Path, Path]:
    database = Database(tmp_path / "source" / "forja.sqlite3")
    database.migrate()
    artifacts = tmp_path / "source" / "artifacts"
    artifacts.mkdir()
    source = tmp_path / "artifact.bin"
    source.write_bytes(b"restorable artifact")
    ArtifactStore(database, artifacts).put_file(source, kind="output")
    config = tmp_path / "config"
    config.mkdir()
    (config / "policy.json").write_text('{"safe": true}\n', encoding="utf-8")
    migrations = Path(__file__).parents[1] / "app" / "persistence" / "migrations"
    # A sibling below the database directory is safe and matches the production
    # layout: data/forja.sqlite3 plus data/acceptance/restore-drills.
    scratch = database.path.parent / "acceptance" / "restore-drills"
    return database, artifacts, config, migrations, scratch


def test_full_backup_restore_drill_isolated_and_exact(tmp_path: Path) -> None:
    database, artifacts, config, migrations, scratch = _fixture(tmp_path)
    report = backup_restore_drill(
        database.path,
        artifacts,
        config_root=config,
        migrations_root=migrations,
        scratch_root=scratch,
    )

    assert report["status"] == "PASS"
    assert report["backup"]["schema_version"] == 18
    assert report["backup"]["artifact_count"] == 1
    assert report["backup"]["migration_count"] == 18
    assert report["restore"]["integrity_status"] == "PASS"
    assert report["restore"]["invalid_lineage"] == 0
    assert report["scratch"] == {"isolated": True, "cleaned": True}
    assert report["live_installation_replaced"] is False
    assert list(scratch.iterdir()) == []
    assert database.quick_check() == "ok"


def test_drill_fails_closed_if_registered_source_changed(tmp_path: Path) -> None:
    database, artifacts, config, migrations, scratch = _fixture(tmp_path)
    blob = next(
        path
        for path in artifacts.rglob("*")
        if path.is_file() and not path.name.endswith(".lock")
    )
    blob.write_bytes(b"tampered")

    with pytest.raises(BackupRestoreDrillError, match="changed or mismatched"):
        backup_restore_drill(
            database.path,
            artifacts,
            config_root=config,
            migrations_root=migrations,
            scratch_root=scratch,
        )

    assert list(scratch.iterdir()) == []
    assert blob.read_bytes() == b"tampered"
