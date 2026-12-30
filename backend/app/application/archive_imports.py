"""Verified Archive Creative OS snapshot import frontier.

This module deliberately stops before any operational apparel promotion. It
copies immutable bytes into Forja's content-addressed store and records Archive
state as imported lineage/evidence. Human decisions remain audit-only and never
write ``apparel_approvals`` or pipeline gate decisions.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.persistence.artifacts import ArtifactStore
from app.persistence.archive_import_repository import ArchiveImportRepository
from app.persistence.database import Database
from app.persistence.paths import artifact_root


SNAPSHOT_SCHEMA = "archive-creative-os/forja-snapshot/1"
_MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
_MAX_ARTIFACTS = 500
_MAX_EVIDENCE_FILES = 1000
_MAX_LINEAGE_EDGES = 2000
_MAX_RECORDS = 2500
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class ArchiveSnapshotValidationError(ValueError):
    """Snapshot bytes or referenced files violate the import contract."""


class ArchiveImportConflictError(ValueError):
    """The source identity already maps to different immutable content."""


@dataclass(frozen=True)
class _VerifiedFile:
    source_path: str
    resolved_path: Path
    digest: str
    size_bytes: int
    canonical_kind: str
    metadata: dict[str, Any]


@dataclass(frozen=True)
class _PreparedSnapshot:
    snapshot: dict[str, Any]
    snapshot_sha256: str
    snapshot_relative_path: str
    source_system: str
    source_project_id: str
    source_design_id: str
    source_revision_id: str
    source_revision_ordinal: int
    source_blob_sha256: str
    mappings: tuple[dict[str, str], ...]
    artifact_rows: tuple[dict[str, Any], ...]
    lineage_rows: tuple[dict[str, Any], ...]
    records: tuple[dict[str, Any], ...]
    files: tuple[_VerifiedFile, ...]


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _stable_id(prefix: str, *parts: str) -> str:
    payload = "\x1f".join(parts).encode("utf-8")
    return f"{prefix}_{hashlib.sha256(payload).hexdigest()[:24]}"


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _require_dict(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ArchiveSnapshotValidationError(f"{label} must be an object")
    return value


def _require_list(value: object, label: str, maximum: int) -> list[Any]:
    if not isinstance(value, list):
        raise ArchiveSnapshotValidationError(f"{label} must be an array")
    if len(value) > maximum:
        raise ArchiveSnapshotValidationError(
            f"{label} exceeds import limit {maximum}: {len(value)}"
        )
    return value


def _require_str(value: object, label: str, *, maximum: int = 512) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ArchiveSnapshotValidationError(f"{label} must be a non-empty string")
    text = value.strip()
    if len(text) > maximum:
        raise ArchiveSnapshotValidationError(f"{label} exceeds {maximum} characters")
    return text


def _require_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ArchiveSnapshotValidationError(f"{label} must be an integer")
    if value < 0:
        raise ArchiveSnapshotValidationError(f"{label} must be non-negative")
    return value


def _require_sha256(value: object, label: str) -> str:
    text = _require_str(value, label, maximum=64).lower()
    if _SHA256.fullmatch(text) is None:
        raise ArchiveSnapshotValidationError(f"{label} must be a SHA-256 digest")
    return text


def _resolve_relative_file(root: Path, value: object, label: str) -> tuple[str, Path]:
    relative_text = _require_str(value, label, maximum=2048)
    relative = Path(relative_text)
    if relative.is_absolute():
        raise ArchiveSnapshotValidationError(f"{label} must be relative to the source root")
    resolved = (root / relative).resolve(strict=True)
    try:
        normalized = resolved.relative_to(root).as_posix()
    except ValueError as exc:
        raise ArchiveSnapshotValidationError(f"{label} escapes the source root") from exc
    if not resolved.is_file():
        raise ArchiveSnapshotValidationError(f"{label} is not a regular file: {normalized}")
    return normalized, resolved


class ArchiveImportService:
    """Plan and apply immutable Archive snapshots into Forja's canonical store."""

    def __init__(
        self,
        database: Database,
        artifacts: ArtifactStore | None = None,
    ) -> None:
        self.database = database
        self.repository = ArchiveImportRepository(database)
        self.artifacts = artifacts or ArtifactStore(database, artifact_root(database.path))

    def _canonical_mapping(
        self,
        *,
        source_system: str,
        project_id: str,
        design_id: str,
        entity_kind: str,
        external_id: str,
        canonical_kind: str,
        canonical_id: str | None = None,
    ) -> dict[str, str]:
        return {
            "entity_kind": entity_kind,
            "external_id": external_id,
            "canonical_kind": canonical_kind,
            "canonical_id": canonical_id
            or _stable_id(
                "bri",
                source_system,
                project_id,
                design_id,
                entity_kind,
                external_id,
            ),
        }

    def _prepare(
        self,
        *,
        source_root: Path,
        snapshot_path: str | Path,
        expected_sha256: str | None,
    ) -> _PreparedSnapshot:
        root = source_root.expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ArchiveSnapshotValidationError("Archive source root must be a directory")
        snapshot_relative, snapshot_file = _resolve_relative_file(
            root, str(snapshot_path), "snapshot_path"
        )
        size = snapshot_file.stat().st_size
        if size > _MAX_SNAPSHOT_BYTES:
            raise ArchiveSnapshotValidationError(
                f"snapshot exceeds {_MAX_SNAPSHOT_BYTES} bytes: {size}"
            )
        raw = snapshot_file.read_bytes()
        snapshot_sha256 = hashlib.sha256(raw).hexdigest()
        if expected_sha256 is not None:
            expected = _require_sha256(expected_sha256, "expected_sha256")
            if snapshot_sha256 != expected:
                raise ArchiveSnapshotValidationError(
                    f"snapshot SHA-256 mismatch: expected {expected}, got {snapshot_sha256}"
                )
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ArchiveSnapshotValidationError("snapshot must be valid UTF-8 JSON") from exc
        snapshot = _require_dict(parsed, "snapshot")
        if snapshot.get("schema") != SNAPSHOT_SCHEMA:
            raise ArchiveSnapshotValidationError(
                f"unsupported Archive snapshot schema: {snapshot.get('schema')!r}"
            )

        policy = _require_dict(snapshot.get("authority_policy"), "authority_policy")
        expected_policy = {
            "forja_is_canonical_runtime": True,
            "archive_decisions_are_audit_only": True,
            "archive_decisions_can_satisfy_forja_human_gates": False,
        }
        if policy != expected_policy:
            raise ArchiveSnapshotValidationError(
                "Archive authority_policy does not preserve Forja canonical authority"
            )

        source = _require_dict(snapshot.get("source"), "source")
        revision = _require_dict(snapshot.get("revision"), "revision")
        source_system = _require_str(source.get("system"), "source.system", maximum=128)
        if source_system != "StudioArchive":
            raise ArchiveSnapshotValidationError(
                f"unsupported source system: {source_system}"
            )
        project_id = _require_str(source.get("project_id"), "source.project_id", maximum=256)
        design_id = _require_str(source.get("design_id"), "source.design_id", maximum=256)
        revision_id = _require_str(revision.get("id"), "revision.id", maximum=256)
        revision_ordinal = _require_int(revision.get("ordinal"), "revision.ordinal")
        source_artifact_id = str(
            _require_int(revision.get("source_artifact_id"), "revision.source_artifact_id")
        )
        source_blob_sha256 = _require_sha256(
            revision.get("source_blob_sha256"), "revision.source_blob_sha256"
        )

        artifact_items = _require_list(
            snapshot.get("artifacts"), "artifacts", _MAX_ARTIFACTS
        )
        artifact_by_id: dict[str, dict[str, Any]] = {}
        verified_files: list[_VerifiedFile] = []
        artifact_rows: list[dict[str, Any]] = []
        mappings: list[dict[str, str]] = [
            self._canonical_mapping(
                source_system=source_system,
                project_id=project_id,
                design_id=design_id,
                entity_kind="project",
                external_id=project_id,
                canonical_kind="archive_project",
                canonical_id=_stable_id("brp", source_system, project_id),
            ),
            self._canonical_mapping(
                source_system=source_system,
                project_id=project_id,
                design_id=design_id,
                entity_kind="design",
                external_id=design_id,
                canonical_kind="archive_design",
                canonical_id=_stable_id("brd", source_system, project_id, design_id),
            ),
            self._canonical_mapping(
                source_system=source_system,
                project_id=project_id,
                design_id=design_id,
                entity_kind="revision",
                external_id=revision_id,
                canonical_kind="archive_revision",
                canonical_id=_stable_id(
                    "brv", source_system, project_id, design_id, revision_id
                ),
            ),
        ]

        for index, raw_artifact in enumerate(artifact_items):
            artifact = _require_dict(raw_artifact, f"artifacts[{index}]")
            external_id = str(_require_int(artifact.get("id"), f"artifacts[{index}].id"))
            if external_id in artifact_by_id:
                raise ArchiveSnapshotValidationError(
                    f"duplicate Archive artifact id: {external_id}"
                )
            digest = _require_sha256(
                artifact.get("sha256"), f"artifacts[{index}].sha256"
            )
            relative, resolved = _resolve_relative_file(
                root, artifact.get("path"), f"artifacts[{index}].path"
            )
            actual, actual_size = _sha256_file(resolved)
            if actual != digest:
                raise ArchiveSnapshotValidationError(
                    f"Archive artifact {external_id} hash mismatch: expected {digest}, got {actual}"
                )
            roles_raw = _require_list(
                artifact.get("roles", []), f"artifacts[{index}].roles", 64
            )
            roles = sorted(
                {
                    _require_str(role, f"artifacts[{index}].roles[]", maximum=128)
                    for role in roles_raw
                }
            )
            source_kind = _require_str(
                artifact.get("kind"), f"artifacts[{index}].kind", maximum=128
            )
            artifact_by_id[external_id] = {
                **artifact,
                "id": external_id,
                "sha256": digest,
                "path": relative,
                "roles": roles,
            }
            verified_files.append(
                _VerifiedFile(
                    source_path=relative,
                    resolved_path=resolved,
                    digest=digest,
                    size_bytes=actual_size,
                    canonical_kind="archive_import",
                    metadata={
                        "source": "StudioArchive",
                        "source_project_id": project_id,
                        "source_design_id": design_id,
                        "source_revision_id": revision_id,
                        "source_artifact_id": external_id,
                    },
                )
            )
            artifact_rows.append(
                {
                    "external_artifact_id": external_id,
                    "artifact_digest": digest,
                    "source_path": relative,
                    "source_kind": source_kind,
                    "source_version": (
                        str(artifact["version"])
                        if artifact.get("version") is not None
                        else None
                    ),
                    "source_provenance": (
                        str(artifact["provenance"])
                        if artifact.get("provenance") is not None
                        else None
                    ),
                    "roles": roles,
                }
            )
            mappings.append(
                self._canonical_mapping(
                    source_system=source_system,
                    project_id=project_id,
                    design_id=design_id,
                    entity_kind="artifact",
                    external_id=external_id,
                    canonical_kind="artifact",
                    canonical_id=digest,
                )
            )

        source_artifact = artifact_by_id.get(source_artifact_id)
        if source_artifact is None:
            raise ArchiveSnapshotValidationError(
                "revision.source_artifact_id is absent from artifacts"
            )
        if source_artifact["sha256"] != source_blob_sha256:
            raise ArchiveSnapshotValidationError(
                "revision.source_blob_sha256 differs from the source artifact digest"
            )

        evidence_items = _require_list(
            snapshot.get("evidence_files", []),
            "evidence_files",
            _MAX_EVIDENCE_FILES,
        )
        evidence_digest_by_key: dict[tuple[str, str], str] = {}
        evidence_path_keys: set[tuple[str, str, str]] = set()
        for index, raw_evidence in enumerate(evidence_items):
            evidence = _require_dict(raw_evidence, f"evidence_files[{index}]")
            category = _require_str(
                evidence.get("category"), f"evidence_files[{index}].category", maximum=128
            )
            record_id = _require_str(
                evidence.get("record_id"),
                f"evidence_files[{index}].record_id",
                maximum=256,
            )
            digest = _require_sha256(
                evidence.get("sha256"), f"evidence_files[{index}].sha256"
            )
            relative, resolved = _resolve_relative_file(
                root, evidence.get("path"), f"evidence_files[{index}].path"
            )
            evidence_path_key = (category, record_id, relative)
            if evidence_path_key in evidence_path_keys:
                raise ArchiveSnapshotValidationError(
                    f"duplicate Archive evidence file: {category}/{record_id}/{relative}"
                )
            evidence_path_keys.add(evidence_path_key)
            actual, actual_size = _sha256_file(resolved)
            if actual != digest:
                raise ArchiveSnapshotValidationError(
                    f"Archive evidence {category}/{record_id} hash mismatch"
                )
            direct_key = (category, record_id)
            previous = evidence_digest_by_key.get(direct_key)
            if previous is not None and previous != digest:
                # Multiple evidence files for one record must use distinct categories.
                raise ArchiveSnapshotValidationError(
                    f"ambiguous evidence binding for {category}/{record_id}"
                )
            evidence_digest_by_key[direct_key] = digest
            verified_files.append(
                _VerifiedFile(
                    source_path=relative,
                    resolved_path=resolved,
                    digest=digest,
                    size_bytes=actual_size,
                    canonical_kind="archive_evidence",
                    metadata={
                        "source": "StudioArchive",
                        "source_project_id": project_id,
                        "source_design_id": design_id,
                        "source_revision_id": revision_id,
                        "evidence_category": category,
                        "external_record_id": record_id,
                    },
                )
            )
            evidence_external = f"{category}:{record_id}:{relative}"
            mappings.append(
                self._canonical_mapping(
                    source_system=source_system,
                    project_id=project_id,
                    design_id=design_id,
                    entity_kind="evidence_artifact",
                    external_id=evidence_external,
                    canonical_kind="artifact",
                    canonical_id=digest,
                )
            )

        lineage_items = _require_list(
            snapshot.get("lineage", []), "lineage", _MAX_LINEAGE_EDGES
        )
        lineage_rows: list[dict[str, Any]] = []
        lineage_keys: set[tuple[str, str, str]] = set()
        for index, raw_edge in enumerate(lineage_items):
            edge = _require_dict(raw_edge, f"lineage[{index}]")
            parent_id = str(
                _require_int(
                    edge.get("parent_artifact_id"),
                    f"lineage[{index}].parent_artifact_id",
                )
            )
            child_id = str(
                _require_int(
                    edge.get("child_artifact_id"),
                    f"lineage[{index}].child_artifact_id",
                )
            )
            relation = _require_str(
                edge.get("relation"), f"lineage[{index}].relation", maximum=128
            )
            if parent_id not in artifact_by_id or child_id not in artifact_by_id:
                raise ArchiveSnapshotValidationError(
                    f"lineage[{index}] references an artifact absent from the snapshot"
                )
            parent_digest = str(artifact_by_id[parent_id]["sha256"])
            child_digest = str(artifact_by_id[child_id]["sha256"])
            lineage_key = (parent_digest, child_digest, relation)
            if lineage_key in lineage_keys:
                continue
            lineage_keys.add(lineage_key)
            lineage_rows.append(
                {
                    "parent_artifact_digest": parent_digest,
                    "child_artifact_digest": child_digest,
                    "relation": relation,
                    "source_created_at": edge.get("created_at"),
                }
            )

        records: list[dict[str, Any]] = []

        def add_record(
            *,
            record_kind: str,
            external_id: str,
            payload: dict[str, Any],
            authority_scope: str,
            evidence_key: tuple[str, str] | None = None,
        ) -> None:
            canonical_id = _stable_id(
                "brr",
                source_system,
                project_id,
                design_id,
                record_kind,
                external_id,
            )
            records.append(
                {
                    "record_kind": record_kind,
                    "external_id": external_id,
                    "canonical_id": canonical_id,
                    "authority_scope": authority_scope,
                    "evidence_artifact_digest": (
                        evidence_digest_by_key.get(evidence_key)
                        if evidence_key is not None
                        else None
                    ),
                    "payload": payload,
                }
            )
            mappings.append(
                self._canonical_mapping(
                    source_system=source_system,
                    project_id=project_id,
                    design_id=design_id,
                    entity_kind=record_kind,
                    external_id=external_id,
                    canonical_kind="archive_record",
                    canonical_id=canonical_id,
                )
            )

        review_bundles = _require_list(
            snapshot.get("review_bundles", []), "review_bundles", _MAX_RECORDS
        )
        for index, raw_bundle in enumerate(review_bundles):
            bundle = _require_dict(raw_bundle, f"review_bundles[{index}]")
            external_id = _require_sha256(
                bundle.get("review_bundle_sha256"),
                f"review_bundles[{index}].review_bundle_sha256",
            )
            add_record(
                record_kind="review_bundle",
                external_id=external_id,
                payload=bundle,
                authority_scope="evidence_only",
            )

        verifications = _require_list(
            snapshot.get("technical_verifications", []),
            "technical_verifications",
            _MAX_RECORDS,
        )
        for index, raw_verification in enumerate(verifications):
            verification = _require_dict(
                raw_verification, f"technical_verifications[{index}]"
            )
            external_id = _require_str(
                verification.get("id"),
                f"technical_verifications[{index}].id",
                maximum=256,
            )
            verified_ids = _require_list(
                verification.get("verified_artifact_ids", []),
                f"technical_verifications[{index}].verified_artifact_ids",
                _MAX_ARTIFACTS,
            )
            for verified_id in verified_ids:
                if str(_require_int(verified_id, "verified_artifact_id")) not in artifact_by_id:
                    raise ArchiveSnapshotValidationError(
                        f"technical verification {external_id} references an absent artifact"
                    )
            add_record(
                record_kind="technical_verification",
                external_id=external_id,
                payload=verification,
                authority_scope="evidence_only",
                evidence_key=("technical_verification", external_id),
            )

        decisions = _require_list(
            snapshot.get("decisions", []), "decisions", _MAX_RECORDS
        )
        for index, raw_decision in enumerate(decisions):
            decision = _require_dict(raw_decision, f"decisions[{index}]")
            external_id = _require_str(
                decision.get("id"), f"decisions[{index}].id", maximum=256
            )
            if decision.get("forja_authority") != "audit_only":
                raise ArchiveSnapshotValidationError(
                    f"Archive decision {external_id} is not explicitly audit-only"
                )
            if decision.get("can_satisfy_forja_human_gate") is not False:
                raise ArchiveSnapshotValidationError(
                    f"Archive decision {external_id} attempts to satisfy a Forja human gate"
                )
            add_record(
                record_kind="decision",
                external_id=external_id,
                payload=decision,
                authority_scope="audit_only",
                evidence_key=("approval_decision", external_id),
            )

        repairs = _require_dict(snapshot.get("repairs", {}), "repairs")
        repair_contract = {
            "technical": ("repair_technical", "technical_repair"),
            "creative_replacement": ("repair_creative_replacement", None),
            "local": ("repair_local", "local_repair_qa"),
        }
        for source_category, (record_kind, evidence_category) in repair_contract.items():
            items = _require_list(
                repairs.get(source_category, []),
                f"repairs.{source_category}",
                _MAX_RECORDS,
            )
            for index, raw_repair in enumerate(items):
                repair = _require_dict(raw_repair, f"repairs.{source_category}[{index}]")
                external_id = _require_str(
                    repair.get("id"),
                    f"repairs.{source_category}[{index}].id",
                    maximum=256,
                )
                for field in (
                    "approved_source_artifact_id",
                    "stale_artifact_id",
                    "replacement_artifact_id",
                ):
                    value = repair.get(field)
                    if value is not None:
                        artifact_id = str(_require_int(value, f"{record_kind}.{field}"))
                        if artifact_id not in artifact_by_id:
                            raise ArchiveSnapshotValidationError(
                                f"{record_kind} {external_id} references absent artifact {artifact_id}"
                            )
                add_record(
                    record_kind=record_kind,
                    external_id=external_id,
                    payload=repair,
                    authority_scope="evidence_only",
                    evidence_key=(evidence_category, external_id)
                    if evidence_category is not None
                    else None,
                )

        for index, raw_evidence in enumerate(evidence_items):
            evidence = _require_dict(raw_evidence, f"evidence_files[{index}]")
            category = str(evidence["category"])
            record_id = str(evidence["record_id"])
            relative = str(evidence["path"])
            digest = str(evidence["sha256"])
            add_record(
                record_kind="evidence_file",
                external_id=f"{category}:{record_id}:{relative}",
                payload={
                    "category": category,
                    "record_id": record_id,
                    "source_path": relative,
                    "sha256": digest,
                },
                authority_scope="evidence_only",
                evidence_key=(category, record_id),
            )

        if len(records) > _MAX_RECORDS:
            raise ArchiveSnapshotValidationError(
                f"import record count exceeds {_MAX_RECORDS}: {len(records)}"
            )

        mapping_keys: set[tuple[str, str]] = set()
        for mapping in mappings:
            mapping_key = (mapping["entity_kind"], mapping["external_id"])
            if mapping_key in mapping_keys:
                raise ArchiveSnapshotValidationError(
                    f"duplicate canonical mapping: {mapping['entity_kind']}:{mapping['external_id']}"
                )
            mapping_keys.add(mapping_key)

        record_keys: set[tuple[str, str]] = set()
        for record in records:
            record_key = (record["record_kind"], record["external_id"])
            if record_key in record_keys:
                raise ArchiveSnapshotValidationError(
                    f"duplicate Archive record: {record['record_kind']}:{record['external_id']}"
                )
            record_keys.add(record_key)

        # Deduplicate file copies by digest while retaining the first safe source path.
        unique_files: dict[str, _VerifiedFile] = {}
        for file in verified_files:
            unique_files.setdefault(file.digest, file)

        return _PreparedSnapshot(
            snapshot=snapshot,
            snapshot_sha256=snapshot_sha256,
            snapshot_relative_path=snapshot_relative,
            source_system=source_system,
            source_project_id=project_id,
            source_design_id=design_id,
            source_revision_id=revision_id,
            source_revision_ordinal=revision_ordinal,
            source_blob_sha256=source_blob_sha256,
            mappings=tuple(mappings),
            artifact_rows=tuple(artifact_rows),
            lineage_rows=tuple(lineage_rows),
            records=tuple(records),
            files=tuple(unique_files.values()),
        )

    def _conflicts(self, prepared: _PreparedSnapshot) -> list[str]:
        conflicts: list[str] = []
        prior = self.repository.snapshot_for_revision(
            source_system=prepared.source_system,
            source_project_id=prepared.source_project_id,
            source_design_id=prepared.source_design_id,
            source_revision_id=prepared.source_revision_id,
        )
        if prior is not None and str(prior["snapshot_sha256"]) != prepared.snapshot_sha256:
            conflicts.append(
                "source revision already imported from snapshot "
                f"{prior['snapshot_sha256']}"
            )

        for mapping in prepared.mappings:
            existing = self.repository.mapping(
                source_system=prepared.source_system,
                source_project_id=prepared.source_project_id,
                source_design_id=prepared.source_design_id,
                entity_kind=mapping["entity_kind"],
                external_id=mapping["external_id"],
            )
            if existing is None:
                continue
            if (
                str(existing["canonical_kind"]) != mapping["canonical_kind"]
                or str(existing["canonical_id"]) != mapping["canonical_id"]
            ):
                conflicts.append(
                    "mapping changed for "
                    f"{mapping['entity_kind']}:{mapping['external_id']}"
                )

        for record in prepared.records:
            existing = self.repository.record_for_external(
                source_system=prepared.source_system,
                source_project_id=prepared.source_project_id,
                source_design_id=prepared.source_design_id,
                record_kind=record["record_kind"],
                external_id=record["external_id"],
            )
            if existing is None:
                continue
            if _canonical_json(existing["payload"]) != _canonical_json(record["payload"]):
                conflicts.append(
                    "immutable record changed for "
                    f"{record['record_kind']}:{record['external_id']}"
                )
        return sorted(set(conflicts))

    def plan(
        self,
        *,
        source_root: str | Path,
        snapshot_path: str | Path,
        expected_sha256: str | None = None,
        source_label: str = "archive",
    ) -> dict[str, Any]:
        label = _require_str(source_label, "source_label", maximum=128)
        prepared = self._prepare(
            source_root=Path(source_root),
            snapshot_path=snapshot_path,
            expected_sha256=expected_sha256,
        )
        conflicts = self._conflicts(prepared)
        existing = self.repository.snapshot(prepared.snapshot_sha256)
        state = "conflict" if conflicts else ("noop" if existing is not None else "new")
        return {
            "schema": "forja-archive-import-plan/1",
            "state": state,
            "snapshot_sha256": prepared.snapshot_sha256,
            "source_label": label,
            "source_snapshot_path": prepared.snapshot_relative_path,
            "source": {
                "system": prepared.source_system,
                "project_id": prepared.source_project_id,
                "design_id": prepared.source_design_id,
                "revision_id": prepared.source_revision_id,
                "revision_ordinal": prepared.source_revision_ordinal,
                "source_blob_sha256": prepared.source_blob_sha256,
            },
            "counts": {
                "artifacts": len(prepared.artifact_rows),
                "lineage": len(prepared.lineage_rows),
                "records": len(prepared.records),
                "files": len(prepared.files),
                "file_bytes": sum(item.size_bytes for item in prepared.files),
                "mappings": len(prepared.mappings),
            },
            "conflicts": conflicts,
            "authority": {
                "forja_is_canonical_runtime": True,
                "archive_decisions_imported_as": "audit_only",
                "human_gates_written": False,
                "operational_apparel_design_created": False,
            },
        }

    def _ensure_canonical_file(self, file: _VerifiedFile) -> None:
        existing = self.artifacts.resolve(file.digest)
        if existing is not None:
            return
        record = self.artifacts.put_file(
            file.resolved_path,
            kind=file.canonical_kind,
            metadata=file.metadata,
        )
        if record.digest != file.digest:
            raise ArchiveSnapshotValidationError(
                f"source file changed during import: {file.source_path}"
            )

    def apply(
        self,
        *,
        source_root: str | Path,
        snapshot_path: str | Path,
        idempotency_key: str,
        expected_sha256: str | None = None,
        source_label: str = "archive",
    ) -> dict[str, Any]:
        key = _require_str(idempotency_key, "idempotency_key", maximum=256)
        label = _require_str(source_label, "source_label", maximum=128)
        prepared = self._prepare(
            source_root=Path(source_root),
            snapshot_path=snapshot_path,
            expected_sha256=expected_sha256,
        )

        prior_attempt = self.repository.attempt(key)
        if prior_attempt is not None:
            if str(prior_attempt["snapshot_sha256"]) != prepared.snapshot_sha256:
                raise ArchiveImportConflictError(
                    "idempotency key already belongs to another Archive snapshot"
                )
            summary = self.repository.import_summary(prepared.snapshot_sha256)
            return {
                "schema": "forja-archive-import-result/1",
                "status": str(prior_attempt["status"]),
                "replayed": True,
                "snapshot_sha256": prepared.snapshot_sha256,
                "summary": summary,
                "human_gates_written": False,
            }

        conflicts = self._conflicts(prepared)
        if conflicts:
            self.repository.record_attempt(
                idempotency_key=key,
                snapshot_sha256=prepared.snapshot_sha256,
                source_label=label,
                source_snapshot_path=prepared.snapshot_relative_path,
                status="conflict",
                detail={"conflicts": conflicts},
            )
            raise ArchiveImportConflictError("; ".join(conflicts))

        existing = self.repository.snapshot(prepared.snapshot_sha256)
        if existing is not None:
            self.repository.record_attempt(
                idempotency_key=key,
                snapshot_sha256=prepared.snapshot_sha256,
                source_label=label,
                source_snapshot_path=prepared.snapshot_relative_path,
                status="noop",
                detail={"reason": "snapshot already imported"},
            )
            return {
                "schema": "forja-archive-import-result/1",
                "status": "noop",
                "replayed": False,
                "snapshot_sha256": prepared.snapshot_sha256,
                "summary": self.repository.import_summary(prepared.snapshot_sha256),
                "human_gates_written": False,
            }

        for file in prepared.files:
            self._ensure_canonical_file(file)

        detail = {
            "artifact_count": len(prepared.artifact_rows),
            "lineage_count": len(prepared.lineage_rows),
            "record_count": len(prepared.records),
            "mapping_count": len(prepared.mappings),
            "authority": "archive_audit_only",
        }
        try:
            self.repository.apply_snapshot(
                snapshot_sha256=prepared.snapshot_sha256,
                schema_name=SNAPSHOT_SCHEMA,
                source_system=prepared.source_system,
                source_project_id=prepared.source_project_id,
                source_design_id=prepared.source_design_id,
                source_revision_id=prepared.source_revision_id,
                source_revision_ordinal=prepared.source_revision_ordinal,
                source_blob_sha256=prepared.source_blob_sha256,
                source_label=label,
                source_snapshot_path=prepared.snapshot_relative_path,
                snapshot=prepared.snapshot,
                mappings=prepared.mappings,
                artifacts=prepared.artifact_rows,
                lineage=prepared.lineage_rows,
                records=prepared.records,
                idempotency_key=key,
                detail=detail,
            )
        except ValueError as exc:
            try:
                self.repository.record_attempt(
                    idempotency_key=key,
                    snapshot_sha256=prepared.snapshot_sha256,
                    source_label=label,
                    source_snapshot_path=prepared.snapshot_relative_path,
                    status="conflict",
                    detail={"message": str(exc)},
                )
            except ValueError:
                pass
            raise ArchiveImportConflictError(str(exc)) from exc

        summary = self.repository.import_summary(prepared.snapshot_sha256)
        return {
            "schema": "forja-archive-import-result/1",
            "status": "applied",
            "replayed": False,
            "snapshot_sha256": prepared.snapshot_sha256,
            "summary": summary,
            "human_gates_written": False,
            "operational_apparel_design_created": False,
        }
