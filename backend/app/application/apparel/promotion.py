"""Explicit Archive snapshot to Apparel promotion and invalidation rules."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.domain.apparel import ApparelDesignSpec, ApparelValidationError
from app.persistence.database import Database

PROMOTION_SCHEMA = "forja.apparel-promotion/1"


class ApparelPromotionConflictError(ValueError):
    """An immutable promotion target already contains different content."""


@dataclass(frozen=True)
class ApparelPromotionPlan:
    schema: str
    source_snapshot_sha256: str
    source_revision_id: str
    source_artifact_sha256: str
    spec_sha256: str
    spec: dict[str, Any]
    status: str

    def to_dict(self) -> dict[str, Any]:
        return {"schema": self.schema, "source_snapshot_sha256": self.source_snapshot_sha256, "source_revision_id": self.source_revision_id, "source_artifact_sha256": self.source_artifact_sha256, "spec_sha256": self.spec_sha256, "spec": self.spec, "status": self.status}


def _sha256(value: object, label: str) -> str:
    text = str(value).lower()
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise ApparelValidationError(f"{label} must be a SHA-256 digest")
    return text


def _json_sha256(value: dict[str, Any]) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def _prepare(database: Database, snapshot_sha256: str, payload: dict[str, Any]) -> ApparelPromotionPlan:
    snapshot_sha256 = _sha256(snapshot_sha256, "source_snapshot_sha256")
    for key in ("source_snapshot_sha256", "source_revision_id", "approved_source_sha256"):
        if key not in payload:
            raise ApparelValidationError("ApparelSpec must bind source snapshot, revision, and artifact")
    if str(payload["source_snapshot_sha256"]).lower() != snapshot_sha256:
        raise ApparelPromotionConflictError("ApparelSpec source snapshot differs from requested snapshot")
    source_revision_id = str(payload["source_revision_id"])
    source_artifact_sha256 = _sha256(payload["approved_source_sha256"], "approved_source_sha256")
    spec_payload = dict(payload)
    spec_payload.pop("source_snapshot_sha256", None)
    spec_payload.pop("source_revision_id", None)
    spec_payload["approved_source_sha256"] = source_artifact_sha256
    spec_payload.setdefault("gate_status", {})
    parsed = ApparelDesignSpec.from_dict(spec_payload)
    canonical = parsed.to_dict()
    canonical.update({"source_snapshot_sha256": snapshot_sha256, "source_revision_id": source_revision_id})
    spec_sha256 = _json_sha256(canonical)
    with database.connect() as connection:
        row = connection.execute("SELECT snapshot_json FROM archive_import_snapshots WHERE snapshot_sha256 = ?", (snapshot_sha256,)).fetchone()
        if row is None:
            raise ValueError("Archive snapshot has not been imported")
        snapshot = json.loads(str(row["snapshot_json"]))
        revision = snapshot.get("revision", {})
        if str(revision.get("id")) != source_revision_id:
            raise ApparelPromotionConflictError("source revision is not the imported snapshot revision")
        if str(revision.get("source_blob_sha256", "")).lower() != source_artifact_sha256:
            raise ApparelPromotionConflictError("source artifact does not match imported revision")
        if connection.execute("SELECT 1 FROM artifacts WHERE digest = ?", (source_artifact_sha256,)).fetchone() is None:
            raise ValueError("source artifact is not present in Forja ArtifactStore")
        existing = connection.execute("SELECT spec_sha256 FROM apparel_promotion_records WHERE project_id = ? AND design_id = ? AND design_version = ?", (parsed.project_id, parsed.design_id, parsed.version)).fetchone()
    status = "noop" if existing is not None and str(existing["spec_sha256"]) == spec_sha256 else "planned"
    if existing is not None and status != "noop":
        raise ApparelPromotionConflictError("Apparel design version already has a different promotion")
    return ApparelPromotionPlan(PROMOTION_SCHEMA, snapshot_sha256, source_revision_id, source_artifact_sha256, spec_sha256, canonical, status)


def plan_apparel_promotion(database: Database, *, snapshot_sha256: str, spec: dict[str, Any]) -> dict[str, Any]:
    return _prepare(database, snapshot_sha256, spec).to_dict()


def apply_apparel_promotion(database: Database, *, snapshot_sha256: str, spec: dict[str, Any], promotion_id: str | None = None) -> dict[str, Any]:
    plan = _prepare(database, snapshot_sha256, spec)
    if plan.status == "noop":
        return {**plan.to_dict(), "promotion_id": promotion_id}
    parsed = ApparelDesignSpec.from_dict(plan.spec)
    now = datetime.now(timezone.utc).isoformat()
    promotion_id = promotion_id or uuid4().hex
    with database.transaction() as connection:
        connection.execute("INSERT INTO apparel_projects(project_id, name, source_manifest, policy_json, created_iso, updated_iso) VALUES (?, ?, NULL, '{}', ?, ?) ON CONFLICT(project_id) DO NOTHING", (parsed.project_id, parsed.project_id, now, now))
        connection.execute("INSERT INTO apparel_collections(project_id, collection_id, name, metadata_json, created_iso) VALUES (?, ?, ?, '{}', ?) ON CONFLICT(project_id, collection_id) DO NOTHING", (parsed.project_id, parsed.collection_id, parsed.collection_id, now))
        connection.execute("INSERT INTO apparel_designs(project_id, design_id, version, collection_id, name, fingerprint, spec_json, created_iso) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (parsed.project_id, parsed.design_id, parsed.version, parsed.collection_id, parsed.name, parsed.fingerprint, json.dumps(parsed.to_dict(), sort_keys=True), now))
        connection.execute("INSERT INTO apparel_promotion_records(promotion_id, schema_name, source_snapshot_sha256, source_revision_id, source_artifact_sha256, spec_sha256, project_id, collection_id, design_id, design_version, status, created_iso) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'applied', ?)", (promotion_id, PROMOTION_SCHEMA, plan.source_snapshot_sha256, plan.source_revision_id, plan.source_artifact_sha256, plan.spec_sha256, parsed.project_id, parsed.collection_id, parsed.design_id, parsed.version, now))
    return {**plan.to_dict(), "status": "applied", "promotion_id": promotion_id}


def invalidate_apparel_decisions(database: Database, *, project_id: str, design_id: str, design_version: int, previous_artifact_sha256: str | None, current_artifact_sha256: str, reason: str) -> list[str]:
    current = _sha256(current_artifact_sha256, "current_artifact_sha256")
    previous = None if previous_artifact_sha256 is None else _sha256(previous_artifact_sha256, "previous_artifact_sha256")
    now = datetime.now(timezone.utc).isoformat()
    ids: list[str] = []
    with database.transaction() as connection:
        for gate in ("reviewer_art_approved", "reviewer_technical_approved", "physical_sample"):
            invalidation_id = uuid4().hex
            connection.execute("INSERT INTO apparel_decision_invalidations(invalidation_id, project_id, design_id, design_version, gate_name, previous_artifact_sha256, current_artifact_sha256, reason, created_iso) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (invalidation_id, project_id, design_id, design_version, gate, previous, current, reason, now))
            ids.append(invalidation_id)
    return ids
