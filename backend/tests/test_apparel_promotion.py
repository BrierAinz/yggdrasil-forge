from __future__ import annotations

from pathlib import Path

import pytest

from app.application.apparel.promotion import (
    ApparelPromotionConflictError,
    apply_apparel_promotion,
    invalidate_apparel_decisions,
    plan_apparel_promotion,
)

from tests.test_archive_imports import _service, _snapshot_fixture


def _imported_fixture(tmp_path: Path):
    source_root, snapshot_path, snapshot = _snapshot_fixture(tmp_path)
    service, database, _ = _service(tmp_path)
    service.apply(
        source_root=source_root,
        snapshot_path=snapshot_path.relative_to(source_root),
        idempotency_key="promotion-fixture",
    )
    with database.connect() as connection:
        snapshot_row = connection.execute(
            "SELECT snapshot_sha256 FROM archive_import_snapshots"
        ).fetchone()
    assert snapshot_row is not None
    source_sha = str(snapshot["revision"]["source_blob_sha256"])
    spec = {
        "project_id": "studio",
        "collection_id": "SEA",
        "design_id": "SEA-001",
        "version": 1,
        "name": "Dawn",
        "approved_source_sha256": source_sha,
        "source_snapshot_sha256": str(snapshot_row["snapshot_sha256"]),
        "source_revision_id": "rev-2",
        "canvas": {
            "width_px": 4500,
            "height_px": 5400,
            "dpi": 300,
            "maximum_dimension_cm": 45.72,
            "artwork_maximum_cm": 40.0,
        },
        "colorways": ["dark_garment", "light_garment"],
        "print_methods": ["DTF", "DTG", "SCREEN_PRINT"],
        "release_gates": [
            "reviewer_art_approved",
            "reviewer_technical_approved",
            "commercial_rights",
            "supplier_specification",
            "physical_sample",
        ],
    }
    return database, spec


def test_promotion_plan_apply_and_replay_preserve_authority_boundary(tmp_path: Path) -> None:
    database, spec = _imported_fixture(tmp_path)
    snapshot_sha = str(spec["source_snapshot_sha256"])

    plan = plan_apparel_promotion(database, snapshot_sha256=snapshot_sha, spec=spec)
    assert plan["schema"] == "forja.apparel-promotion/1"
    assert plan["status"] == "planned"

    applied = apply_apparel_promotion(
        database,
        snapshot_sha256=snapshot_sha,
        spec=spec,
        promotion_id="promotion-1",
    )
    replay = apply_apparel_promotion(database, snapshot_sha256=snapshot_sha, spec=spec)

    assert applied["status"] == "applied"
    assert replay["status"] == "noop"
    with database.connect() as connection:
        design = connection.execute(
            "SELECT project_id, design_id, version FROM apparel_designs"
        ).fetchone()
        approvals = connection.execute("SELECT COUNT(*) AS count FROM apparel_approvals").fetchone()
        gates = connection.execute(
            "SELECT COUNT(*) AS count FROM pipeline_gate_decisions"
        ).fetchone()
    assert dict(design) == {"project_id": "studio", "design_id": "SEA-001", "version": 1}
    assert int(approvals["count"]) == 0
    assert int(gates["count"]) == 0


def test_promotion_rejects_different_spec_for_same_immutable_version(tmp_path: Path) -> None:
    database, spec = _imported_fixture(tmp_path)
    snapshot_sha = str(spec["source_snapshot_sha256"])
    apply_apparel_promotion(database, snapshot_sha256=snapshot_sha, spec=spec)

    changed = dict(spec)
    changed["name"] = "Dawn changed"
    with pytest.raises(ApparelPromotionConflictError, match="different promotion"):
        plan_apparel_promotion(database, snapshot_sha256=snapshot_sha, spec=changed)


def test_invalidation_is_append_only_and_binds_previous_and_current_sha(tmp_path: Path) -> None:
    database, spec = _imported_fixture(tmp_path)
    apply_apparel_promotion(
        database,
        snapshot_sha256=str(spec["source_snapshot_sha256"]),
        spec=spec,
    )
    ids = invalidate_apparel_decisions(
        database,
        project_id="studio",
        design_id="SEA-001",
        design_version=1,
        previous_artifact_sha256="a" * 64,
        current_artifact_sha256="b" * 64,
        reason="source revision replaced",
    )
    assert len(ids) == 3
    with database.connect() as connection:
        rows = connection.execute(
            "SELECT gate_name, previous_artifact_sha256, current_artifact_sha256, reason "
            "FROM apparel_decision_invalidations ORDER BY gate_name"
        ).fetchall()
    assert [str(row["gate_name"]) for row in rows] == [
        "physical_sample",
        "reviewer_art_approved",
        "reviewer_technical_approved",
    ]
    assert all(str(row["previous_artifact_sha256"]) == "a" * 64 for row in rows)
    assert all(str(row["current_artifact_sha256"]) == "b" * 64 for row in rows)
    assert all(str(row["reason"]) == "source revision replaced" for row in rows)
