from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from app.application.archive_imports import (
    ArchiveImportConflictError,
    ArchiveImportService,
    ArchiveSnapshotValidationError,
)
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write(root: Path, relative: str, data: bytes) -> tuple[str, str]:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return relative, _sha(path)


def _snapshot_fixture(tmp_path: Path) -> tuple[Path, Path, dict[str, Any]]:
    root = tmp_path / "archive-source"
    root.mkdir()
    source_path, source_sha = _write(root, "artifacts/source.png", b"source-rgba")
    master_path, master_sha = _write(root, "artifacts/master.png", b"print-master")
    decision_path, decision_sha = _write(root, "evidence/decision.json", b"decision")
    technical_path, technical_sha = _write(root, "evidence/technical.json", b"technical")
    repair_path, repair_sha = _write(root, "evidence/repair.json", b"repair")
    now = "2026-08-10T00:00:00+00:00"
    snapshot: dict[str, Any] = {
        "schema": "archive-creative-os/forja-snapshot/1",
        "exporter_version": "0.3.4",
        "source": {
            "system": "StudioArchive",
            "project_id": "studio",
            "project_name": "Studio",
            "design_id": "SEA-001",
            "design_name": "Dawn",
            "franchise": "Sea Atlas",
            "design_state": "in_review",
            "design_style_formula": "ink + stipple",
            "project_style_formula": "ink + stipple",
            "creative_authority": "Reviewer",
            "metadata": {"capsule": "ANI-SEA-01"},
            "current_revision_id": "rev-2",
        },
        "revision": {
            "id": "rev-2",
            "ordinal": 2,
            "source_artifact_id": 10,
            "source_blob_sha256": source_sha,
            "review_bundle_sha256": "b" * 64,
            "supersedes_revision_id": "rev-1",
            "created_by_recipe_run_id": None,
            "created_at": now,
            "concept": {"concept_name": "Dawn v2", "recorded_at": now},
        },
        "artifacts": [
            {
                "id": 10,
                "project_id": "studio",
                "design_id": "SEA-001",
                "kind": "highres_rgba",
                "path": source_path,
                "sha256": source_sha,
                "size_bytes": len(b"source-rgba"),
                "version": "v2",
                "provenance": "fixture",
                "created_at": now,
                "roles": ["highres_rgba", "revision_source", "technical_verified"],
            },
            {
                "id": 11,
                "project_id": "studio",
                "design_id": "SEA-001",
                "kind": "back_print_master",
                "path": master_path,
                "sha256": master_sha,
                "size_bytes": len(b"print-master"),
                "version": "v2",
                "provenance": "fixture",
                "created_at": now,
                "roles": ["back_print_master", "technical_verified"],
            },
        ],
        "lineage": [
            {
                "parent_artifact_id": 10,
                "child_artifact_id": 11,
                "relation": "print_master",
                "created_at": now,
            }
        ],
        "review_bundles": [
            {
                "design_revision_id": "rev-2",
                "review_bundle_sha256": "b" * 64,
                "workspace_path": "review/rev-2",
                "created_at": now,
            }
        ],
        "technical_verifications": [
            {
                "id": "verify-2",
                "project_id": "studio",
                "design_id": "SEA-001",
                "design_revision_id": "rev-2",
                "verifier_id": "ArchiveTechnicalVerifier",
                "evidence_path": technical_path,
                "evidence_sha256": technical_sha,
                "verified_artifact_ids": [10, 11],
                "recorded_at": now,
            }
        ],
        "repairs": {
            "technical": [],
            "creative_replacement": [],
            "local": [
                {
                    "id": "repair-1",
                    "project_id": "studio",
                    "design_id": "SEA-001",
                    "source_design_revision_id": "rev-1",
                    "source_decision_id": "decision-1",
                    "result_design_revision_id": "rev-2",
                    "source_candidate_sha256": source_sha,
                    "old_rgba_sha256": "c" * 64,
                    "new_rgba_sha256": source_sha,
                    "repair_kind": "alpha_extraction",
                    "tool_version": "tool-1",
                    "parameters": {"contract": 0, "feather": 1},
                    "qa_evidence_path": repair_path,
                    "qa_evidence_sha256": repair_sha,
                    "recipe_run_id": None,
                    "relay_run_id": "local-fixture",
                    "recorded_at": now,
                }
            ],
        },
        "decisions": [
            {
                "id": "decision-1",
                "project_id": "studio",
                "design_id": "SEA-001",
                "design_revision_id": "rev-1",
                "actor_id": "Reviewer",
                "actor_role": "creative_authority",
                "decision": "approved",
                "scope": "art",
                "exclusions": [],
                "review_bundle_sha256": "a" * 64,
                "evidence_path": decision_path,
                "evidence_sha256": decision_sha,
                "recorded_at": now,
                "source_session": "session-1",
                "forja_authority": "audit_only",
                "can_satisfy_forja_human_gate": False,
                "included_because": "repair_lineage",
            }
        ],
        "evidence_files": [
            {
                "category": "approval_decision",
                "record_id": "decision-1",
                "path": decision_path,
                "sha256": decision_sha,
            },
            {
                "category": "technical_verification",
                "record_id": "verify-2",
                "path": technical_path,
                "sha256": technical_sha,
            },
            {
                "category": "local_repair_qa",
                "record_id": "repair-1",
                "path": repair_path,
                "sha256": repair_sha,
            },
        ],
        "authority_policy": {
            "forja_is_canonical_runtime": True,
            "archive_decisions_are_audit_only": True,
            "archive_decisions_can_satisfy_forja_human_gates": False,
        },
    }
    snapshot_path = root / "snapshots" / "SEA-001_rev-2.json"
    snapshot_path.parent.mkdir(parents=True)
    snapshot_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )
    return root, snapshot_path, snapshot


def _service(tmp_path: Path) -> tuple[ArchiveImportService, Database, ArtifactStore]:
    database = Database(tmp_path / "forja.sqlite3")
    database.migrate()
    artifacts = ArtifactStore(database, tmp_path / "forja-artifacts")
    return ArchiveImportService(database, artifacts), database, artifacts


def _count(database: Database, table: str) -> int:
    with database.connect() as connection:
        return int(connection.execute(f"SELECT COUNT(*) AS value FROM {table}").fetchone()["value"])


def test_plan_verifies_snapshot_without_import_mutations(tmp_path: Path) -> None:
    source_root, snapshot_path, _ = _snapshot_fixture(tmp_path)
    service, database, _ = _service(tmp_path)
    before_artifacts = _count(database, "artifacts")

    plan = service.plan(
        source_root=source_root,
        snapshot_path=snapshot_path.relative_to(source_root),
        source_label="archive-test",
    )

    assert plan["state"] == "new"
    assert plan["counts"]["artifacts"] == 2
    assert plan["counts"]["lineage"] == 1
    assert plan["counts"]["records"] == 7
    assert plan["authority"]["human_gates_written"] is False
    assert _count(database, "archive_import_snapshots") == 0
    assert _count(database, "archive_import_attempts") == 0
    assert _count(database, "artifacts") == before_artifacts


def test_apply_copies_canonical_blobs_and_never_projects_human_gates(tmp_path: Path) -> None:
    source_root, snapshot_path, snapshot = _snapshot_fixture(tmp_path)
    service, database, artifacts = _service(tmp_path)

    result = service.apply(
        source_root=source_root,
        snapshot_path=snapshot_path.relative_to(source_root),
        source_label="archive-test",
        idempotency_key="import-rev-2",
    )

    assert result["status"] == "applied"
    assert result["human_gates_written"] is False
    assert result["operational_apparel_design_created"] is False
    assert result["summary"]["artifact_count"] == 2
    assert result["summary"]["lineage_count"] == 1
    assert result["summary"]["record_count"] == 7
    assert _count(database, "archive_import_snapshots") == 1
    assert _count(database, "archive_import_artifacts") == 2
    assert _count(database, "archive_import_lineage") == 1
    assert _count(database, "archive_import_records") == 7
    assert _count(database, "archive_import_attempts") == 1
    assert _count(database, "apparel_approvals") == 0
    assert _count(database, "pipeline_gate_decisions") == 0

    for artifact in snapshot["artifacts"]:
        assert artifacts.resolve(str(artifact["sha256"])) is not None
    for evidence in snapshot["evidence_files"]:
        assert artifacts.resolve(str(evidence["sha256"])) is not None

    with database.connect() as connection:
        decision = connection.execute(
            "SELECT authority_scope, payload_json FROM archive_import_records "
            "WHERE record_kind = 'decision' AND external_id = 'decision-1'"
        ).fetchone()
        revision_mapping = connection.execute(
            "SELECT canonical_kind, canonical_id FROM archive_import_mappings "
            "WHERE entity_kind = 'revision' AND external_id = 'rev-2'"
        ).fetchone()
    assert decision["authority_scope"] == "audit_only"
    payload = json.loads(str(decision["payload_json"]))
    assert payload["can_satisfy_forja_human_gate"] is False
    assert revision_mapping["canonical_kind"] == "archive_revision"
    assert str(revision_mapping["canonical_id"]).startswith("brv_")


def test_apply_is_idempotent_and_new_key_becomes_noop(tmp_path: Path) -> None:
    source_root, snapshot_path, _ = _snapshot_fixture(tmp_path)
    service, database, _ = _service(tmp_path)
    relative = snapshot_path.relative_to(source_root)

    first = service.apply(
        source_root=source_root,
        snapshot_path=relative,
        idempotency_key="same-key",
    )
    replay = service.apply(
        source_root=source_root,
        snapshot_path=relative,
        idempotency_key="same-key",
    )
    noop = service.apply(
        source_root=source_root,
        snapshot_path=relative,
        idempotency_key="new-key",
    )

    assert first["status"] == "applied"
    assert replay["status"] == "applied" and replay["replayed"] is True
    assert noop["status"] == "noop" and noop["replayed"] is False
    assert _count(database, "archive_import_snapshots") == 1
    assert _count(database, "archive_import_attempts") == 2


def test_same_revision_with_changed_snapshot_conflicts_fail_closed(tmp_path: Path) -> None:
    source_root, snapshot_path, snapshot = _snapshot_fixture(tmp_path)
    service, database, _ = _service(tmp_path)
    relative = snapshot_path.relative_to(source_root)
    service.apply(
        source_root=source_root,
        snapshot_path=relative,
        idempotency_key="first",
    )

    changed = deepcopy(snapshot)
    changed["source"]["project_name"] = "Studio changed"
    changed_path = source_root / "snapshots" / "SEA-001_rev-2_changed.json"
    changed_path.write_text(
        json.dumps(changed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )

    plan = service.plan(
        source_root=source_root,
        snapshot_path=changed_path.relative_to(source_root),
    )
    assert plan["state"] == "conflict"
    assert "source revision already imported" in plan["conflicts"][0]
    with pytest.raises(ArchiveImportConflictError, match="source revision already imported"):
        service.apply(
            source_root=source_root,
            snapshot_path=changed_path.relative_to(source_root),
            idempotency_key="conflicting-snapshot",
        )
    assert _count(database, "archive_import_snapshots") == 1
    assert _count(database, "apparel_approvals") == 0
    assert _count(database, "pipeline_gate_decisions") == 0
    with database.connect() as connection:
        attempt = connection.execute(
            "SELECT status FROM archive_import_attempts WHERE idempotency_key = ?",
            ("conflicting-snapshot",),
        ).fetchone()
    assert attempt["status"] == "conflict"


def test_reused_external_artifact_id_with_new_digest_conflicts(tmp_path: Path) -> None:
    source_root, snapshot_path, snapshot = _snapshot_fixture(tmp_path)
    service, database, _ = _service(tmp_path)
    service.apply(
        source_root=source_root,
        snapshot_path=snapshot_path.relative_to(source_root),
        idempotency_key="revision-2",
    )

    changed = deepcopy(snapshot)
    changed["revision"]["id"] = "rev-3"
    changed["revision"]["ordinal"] = 3
    changed["source"]["current_revision_id"] = "rev-3"
    changed["revision"]["supersedes_revision_id"] = "rev-2"
    new_path, new_sha = _write(source_root, "artifacts/source-v3.png", b"source-rgba-v3")
    changed["artifacts"][0]["path"] = new_path
    changed["artifacts"][0]["sha256"] = new_sha
    changed["artifacts"][0]["size_bytes"] = len(b"source-rgba-v3")
    changed["revision"]["source_blob_sha256"] = new_sha
    changed["technical_verifications"] = []
    changed["repairs"] = {"technical": [], "creative_replacement": [], "local": []}
    changed["decisions"] = []
    changed["evidence_files"] = []
    changed_path = source_root / "snapshots" / "SEA-001_rev-3.json"
    changed_path.write_text(
        json.dumps(changed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )

    plan = service.plan(
        source_root=source_root,
        snapshot_path=changed_path.relative_to(source_root),
    )
    assert plan["state"] == "conflict"
    assert any("mapping changed for artifact:10" in item for item in plan["conflicts"])
    assert _count(database, "archive_import_snapshots") == 1


def test_tampered_artifact_is_rejected_during_plan(tmp_path: Path) -> None:
    source_root, snapshot_path, snapshot = _snapshot_fixture(tmp_path)
    service, database, _ = _service(tmp_path)
    (source_root / snapshot["artifacts"][0]["path"]).write_bytes(b"tampered")

    with pytest.raises(ArchiveSnapshotValidationError, match="hash mismatch"):
        service.plan(
            source_root=source_root,
            snapshot_path=snapshot_path.relative_to(source_root),
        )
    assert _count(database, "archive_import_snapshots") == 0
    assert _count(database, "artifacts") == 0


def test_snapshot_cannot_claim_forja_human_authority(tmp_path: Path) -> None:
    source_root, _, snapshot = _snapshot_fixture(tmp_path)
    service, database, _ = _service(tmp_path)
    snapshot["decisions"][0]["can_satisfy_forja_human_gate"] = True
    bad_path = source_root / "snapshots" / "bad-authority.json"
    bad_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ArchiveSnapshotValidationError, match="human gate"):
        service.plan(source_root=source_root, snapshot_path=bad_path.relative_to(source_root))
    assert _count(database, "apparel_approvals") == 0
    assert _count(database, "pipeline_gate_decisions") == 0


def test_snapshot_paths_cannot_escape_source_root(tmp_path: Path) -> None:
    source_root, _, snapshot = _snapshot_fixture(tmp_path)
    service, database, _ = _service(tmp_path)
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"source-rgba")
    snapshot["artifacts"][0]["path"] = "../outside.png"
    bad_path = source_root / "snapshots" / "escape.json"
    bad_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ArchiveSnapshotValidationError, match="escapes the source root"):
        service.plan(source_root=source_root, snapshot_path=bad_path.relative_to(source_root))
    assert _count(database, "archive_import_snapshots") == 0
