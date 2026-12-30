"""Canonical SQLite journal for Archive Creative OS snapshot imports."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable

from app.persistence.database import Database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


class ArchiveImportRepository:
    """Persist import lineage without projecting Archive state into Forja gates."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def snapshot_for_revision(
        self,
        *,
        source_system: str,
        source_project_id: str,
        source_design_id: str,
        source_revision_id: str,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM archive_import_snapshots "
                "WHERE source_system = ? AND source_project_id = ? "
                "AND source_design_id = ? AND source_revision_id = ?",
                (
                    source_system,
                    source_project_id,
                    source_design_id,
                    source_revision_id,
                ),
            ).fetchone()
        return None if row is None else dict(row)

    def snapshot(self, snapshot_sha256: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM archive_import_snapshots WHERE snapshot_sha256 = ?",
                (snapshot_sha256,),
            ).fetchone()
        return None if row is None else dict(row)

    def attempt(self, idempotency_key: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM archive_import_attempts WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["detail"] = json.loads(str(item.pop("detail_json")))
        return item

    def record_for_external(
        self,
        *,
        source_system: str,
        source_project_id: str,
        source_design_id: str,
        record_kind: str,
        external_id: str,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT r.* FROM archive_import_records AS r "
                "JOIN archive_import_snapshots AS s ON s.snapshot_sha256 = r.snapshot_sha256 "
                "WHERE s.source_system = ? AND s.source_project_id = ? "
                "AND s.source_design_id = ? AND r.record_kind = ? AND r.external_id = ? "
                "ORDER BY s.imported_iso LIMIT 1",
                (
                    source_system,
                    source_project_id,
                    source_design_id,
                    record_kind,
                    external_id,
                ),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["payload"] = json.loads(str(item.pop("payload_json")))
        return item

    def mapping(
        self,
        *,
        source_system: str,
        source_project_id: str,
        source_design_id: str,
        entity_kind: str,
        external_id: str,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM archive_import_mappings "
                "WHERE source_system = ? AND source_project_id = ? "
                "AND source_design_id = ? AND entity_kind = ? AND external_id = ?",
                (
                    source_system,
                    source_project_id,
                    source_design_id,
                    entity_kind,
                    external_id,
                ),
            ).fetchone()
        return None if row is None else dict(row)

    @staticmethod
    def _insert_mapping(
        connection: sqlite3.Connection,
        *,
        source_system: str,
        source_project_id: str,
        source_design_id: str,
        entity_kind: str,
        external_id: str,
        canonical_kind: str,
        canonical_id: str,
        snapshot_sha256: str,
        now: str,
    ) -> None:
        existing = connection.execute(
            "SELECT canonical_kind, canonical_id FROM archive_import_mappings "
            "WHERE source_system = ? AND source_project_id = ? "
            "AND source_design_id = ? AND entity_kind = ? AND external_id = ?",
            (
                source_system,
                source_project_id,
                source_design_id,
                entity_kind,
                external_id,
            ),
        ).fetchone()
        if existing is not None:
            if (
                str(existing["canonical_kind"]) != canonical_kind
                or str(existing["canonical_id"]) != canonical_id
            ):
                raise ValueError(
                    "Archive mapping conflict for "
                    f"{entity_kind}:{external_id}: existing "
                    f"{existing['canonical_kind']}:{existing['canonical_id']} != "
                    f"{canonical_kind}:{canonical_id}"
                )
            return
        connection.execute(
            "INSERT INTO archive_import_mappings("
            "source_system, source_project_id, source_design_id, entity_kind, "
            "external_id, canonical_kind, canonical_id, first_snapshot_sha256, created_iso"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source_system,
                source_project_id,
                source_design_id,
                entity_kind,
                external_id,
                canonical_kind,
                canonical_id,
                snapshot_sha256,
                now,
            ),
        )

    def record_attempt(
        self,
        *,
        idempotency_key: str,
        snapshot_sha256: str,
        source_label: str,
        source_snapshot_path: str,
        status: str,
        detail: dict[str, Any],
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM archive_import_attempts WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if str(existing["snapshot_sha256"]) != snapshot_sha256:
                    raise ValueError(
                        "idempotency key already belongs to another Archive snapshot"
                    )
                return dict(existing)
            connection.execute(
                "INSERT INTO archive_import_attempts("
                "idempotency_key, snapshot_sha256, source_label, source_snapshot_path, "
                "status, detail_json, created_iso, finished_iso"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    idempotency_key,
                    snapshot_sha256,
                    source_label,
                    source_snapshot_path,
                    status,
                    _json(detail),
                    now,
                    now,
                ),
            )
        return self.attempt(idempotency_key) or {}

    def apply_snapshot(
        self,
        *,
        snapshot_sha256: str,
        schema_name: str,
        source_system: str,
        source_project_id: str,
        source_design_id: str,
        source_revision_id: str,
        source_revision_ordinal: int,
        source_blob_sha256: str,
        source_label: str,
        source_snapshot_path: str,
        snapshot: dict[str, Any],
        mappings: Iterable[dict[str, str]],
        artifacts: Iterable[dict[str, Any]],
        lineage: Iterable[dict[str, Any]],
        records: Iterable[dict[str, Any]],
        idempotency_key: str,
        detail: dict[str, Any],
    ) -> None:
        """Atomically register one verified snapshot and its canonical references."""
        now = _now()
        with self.database.transaction() as connection:
            prior_attempt = connection.execute(
                "SELECT snapshot_sha256 FROM archive_import_attempts WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if prior_attempt is not None:
                if str(prior_attempt["snapshot_sha256"]) != snapshot_sha256:
                    raise ValueError(
                        "idempotency key already belongs to another Archive snapshot"
                    )
                return

            prior_revision = connection.execute(
                "SELECT snapshot_sha256 FROM archive_import_snapshots "
                "WHERE source_system = ? AND source_project_id = ? "
                "AND source_design_id = ? AND source_revision_id = ?",
                (
                    source_system,
                    source_project_id,
                    source_design_id,
                    source_revision_id,
                ),
            ).fetchone()
            if prior_revision is not None:
                prior_sha = str(prior_revision["snapshot_sha256"])
                if prior_sha != snapshot_sha256:
                    raise ValueError(
                        "Archive source revision was already imported from a different snapshot"
                    )
                connection.execute(
                    "INSERT INTO archive_import_attempts("
                    "idempotency_key, snapshot_sha256, source_label, source_snapshot_path, "
                    "status, detail_json, created_iso, finished_iso"
                    ") VALUES (?, ?, ?, ?, 'noop', ?, ?, ?)",
                    (
                        idempotency_key,
                        snapshot_sha256,
                        source_label,
                        source_snapshot_path,
                        _json(detail),
                        now,
                        now,
                    ),
                )
                return

            connection.execute(
                "INSERT INTO archive_import_snapshots("
                "snapshot_sha256, schema_name, source_system, source_project_id, "
                "source_design_id, source_revision_id, source_revision_ordinal, "
                "source_blob_sha256, source_label, source_snapshot_path, snapshot_json, imported_iso"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    snapshot_sha256,
                    schema_name,
                    source_system,
                    source_project_id,
                    source_design_id,
                    source_revision_id,
                    int(source_revision_ordinal),
                    source_blob_sha256,
                    source_label,
                    source_snapshot_path,
                    _json(snapshot),
                    now,
                ),
            )

            for mapping in mappings:
                self._insert_mapping(
                    connection,
                    source_system=source_system,
                    source_project_id=source_project_id,
                    source_design_id=source_design_id,
                    entity_kind=mapping["entity_kind"],
                    external_id=mapping["external_id"],
                    canonical_kind=mapping["canonical_kind"],
                    canonical_id=mapping["canonical_id"],
                    snapshot_sha256=snapshot_sha256,
                    now=now,
                )

            for artifact in artifacts:
                connection.execute(
                    "INSERT INTO archive_import_artifacts("
                    "snapshot_sha256, external_artifact_id, artifact_digest, source_path, "
                    "source_kind, source_version, source_provenance, roles_json"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        snapshot_sha256,
                        artifact["external_artifact_id"],
                        artifact["artifact_digest"],
                        artifact["source_path"],
                        artifact["source_kind"],
                        artifact.get("source_version"),
                        artifact.get("source_provenance"),
                        _json(artifact.get("roles", [])),
                    ),
                )

            for edge in lineage:
                connection.execute(
                    "INSERT INTO archive_import_lineage("
                    "snapshot_sha256, parent_artifact_digest, child_artifact_digest, "
                    "relation, source_created_at"
                    ") VALUES (?, ?, ?, ?, ?)",
                    (
                        snapshot_sha256,
                        edge["parent_artifact_digest"],
                        edge["child_artifact_digest"],
                        edge["relation"],
                        edge.get("source_created_at"),
                    ),
                )

            for record in records:
                connection.execute(
                    "INSERT INTO archive_import_records("
                    "snapshot_sha256, record_kind, external_id, canonical_id, authority_scope, "
                    "evidence_artifact_digest, payload_json"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        snapshot_sha256,
                        record["record_kind"],
                        record["external_id"],
                        record["canonical_id"],
                        record["authority_scope"],
                        record.get("evidence_artifact_digest"),
                        _json(record["payload"]),
                    ),
                )

            connection.execute(
                "INSERT INTO archive_import_attempts("
                "idempotency_key, snapshot_sha256, source_label, source_snapshot_path, "
                "status, detail_json, created_iso, finished_iso"
                ") VALUES (?, ?, ?, ?, 'applied', ?, ?, ?)",
                (
                    idempotency_key,
                    snapshot_sha256,
                    source_label,
                    source_snapshot_path,
                    _json(detail),
                    now,
                    now,
                ),
            )

    def import_summary(self, snapshot_sha256: str) -> dict[str, Any] | None:
        snapshot = self.snapshot(snapshot_sha256)
        if snapshot is None:
            return None
        with self.database.connect() as connection:
            artifact_count = int(
                connection.execute(
                    "SELECT COUNT(*) AS value FROM archive_import_artifacts WHERE snapshot_sha256 = ?",
                    (snapshot_sha256,),
                ).fetchone()["value"]
            )
            record_count = int(
                connection.execute(
                    "SELECT COUNT(*) AS value FROM archive_import_records WHERE snapshot_sha256 = ?",
                    (snapshot_sha256,),
                ).fetchone()["value"]
            )
            lineage_count = int(
                connection.execute(
                    "SELECT COUNT(*) AS value FROM archive_import_lineage WHERE snapshot_sha256 = ?",
                    (snapshot_sha256,),
                ).fetchone()["value"]
            )
        return {
            "snapshot_sha256": snapshot_sha256,
            "source_project_id": snapshot["source_project_id"],
            "source_design_id": snapshot["source_design_id"],
            "source_revision_id": snapshot["source_revision_id"],
            "source_revision_ordinal": snapshot["source_revision_ordinal"],
            "artifact_count": artifact_count,
            "record_count": record_count,
            "lineage_count": lineage_count,
            "imported_iso": snapshot["imported_iso"],
        }

    def lineage_view(self, snapshot_sha256: str) -> dict[str, Any] | None:
        """Return a redacted, read-only Archive → Apparel lineage projection."""
        with self.database.connect() as connection:
            snapshot = connection.execute(
                "SELECT snapshot_sha256, schema_name, source_system, source_project_id, "
                "source_design_id, source_revision_id, source_revision_ordinal, "
                "source_blob_sha256, source_label, imported_iso "
                "FROM archive_import_snapshots WHERE snapshot_sha256 = ?",
                (snapshot_sha256,),
            ).fetchone()
            if snapshot is None:
                return None
            promotions = connection.execute(
                "SELECT promotion_id, schema_name, source_revision_id, "
                "source_artifact_sha256, spec_sha256, project_id, collection_id, "
                "design_id, design_version, status, created_iso "
                "FROM apparel_promotion_records WHERE source_snapshot_sha256 = ? "
                "ORDER BY created_iso, promotion_id",
                (snapshot_sha256,),
            ).fetchall()
            invalidations = connection.execute(
                "SELECT invalidation_id, project_id, design_id, design_version, "
                "gate_name, previous_artifact_sha256, current_artifact_sha256, "
                "reason, created_iso FROM apparel_decision_invalidations "
                "WHERE current_artifact_sha256 = ? ORDER BY created_iso, invalidation_id",
                (str(snapshot["source_blob_sha256"]),),
            ).fetchall()
            counts = {
                "artifacts": connection.execute(
                    "SELECT COUNT(*) AS value FROM archive_import_artifacts "
                    "WHERE snapshot_sha256 = ?", (snapshot_sha256,)
                ).fetchone()["value"],
                "lineage": connection.execute(
                    "SELECT COUNT(*) AS value FROM archive_import_lineage "
                    "WHERE snapshot_sha256 = ?", (snapshot_sha256,)
                ).fetchone()["value"],
                "records": connection.execute(
                    "SELECT COUNT(*) AS value FROM archive_import_records "
                    "WHERE snapshot_sha256 = ?", (snapshot_sha256,)
                ).fetchone()["value"],
            }
        return {
            "snapshot": dict(snapshot),
            "counts": {key: int(value) for key, value in counts.items()},
            "promotions": [dict(row) for row in promotions],
            "invalidations": [dict(row) for row in invalidations],
            "authority_scope": "audit_only",
            "can_satisfy_forja_human_gate": False,
        }
