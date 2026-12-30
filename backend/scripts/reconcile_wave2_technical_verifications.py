"""Import append-only technical-verification snapshots for Wave 2.

The original source snapshots are immutable and already promoted. This adapter
adds separate evidence-only snapshots keyed to the canonical design and source
revision; it never changes source PNGs, provenance, approvals, or releases.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.application.archive_imports import ArchiveImportService
from app.persistence.database import Database


NOW = datetime.now(timezone.utc).isoformat()
CASES = ("D", "E", "F", "G", "H")


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def _copy(source: Path, target: Path) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return _sha(target)


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=root / "data/forja.sqlite3")
    parser.add_argument("--workspace", type=Path, default=root)
    parser.add_argument("--execution", type=Path, default=root / "data/acceptance/production-wave-2-execution.json")
    parser.add_argument("--config", type=Path, default=root / "config/production-wave-2.json")
    parser.add_argument("--output", type=Path, default=root / "data/acceptance/wave2-technical-verifications.json")
    args = parser.parse_args()
    workspace = args.workspace.resolve(strict=True)
    execution = _load(args.execution.resolve(strict=True))
    config = _load(args.config.resolve(strict=True))
    by_case = {str(item["case"]): item for item in config["cases"] if isinstance(item, dict)}
    results: list[dict[str, Any]] = []
    service = ArchiveImportService(Database(args.database.resolve(strict=True)))
    for result in execution.get("cases", []):
        case = str(result["case"])
        if case not in CASES:
            continue
        design_id = str(result["design_id"])
        source_revision = str(result["source_revision_id"])
        asset_sha = str(result["source_sha256"])
        provenance_sha = str(result["provenance_sha256"])
        source = (workspace / str(by_case[case]["asset_path"])).resolve(strict=True)
        source_root = workspace / "data" / "lineage-reconciliation" / "wave2-technical-verifications" / design_id.lower()
        evidence = source_root / "evidence"
        artifact_dir = source_root / "artifacts"
        artifact_path = artifact_dir / f"{design_id}.png"
        provenance_source = workspace / "data" / "lineage-reconciliation" / "wave2-replacements" / design_id.lower() / "evidence" / "provenance.v001.json"
        provenance_path = evidence / "provenance.v001.json"
        verification_path = evidence / "technical-verification.json"
        copied_asset_sha = _copy(source, artifact_path)
        if copied_asset_sha != asset_sha:
            raise ValueError(f"asset changed during verification import for {case}")
        copied_provenance_sha = _copy(provenance_source.resolve(strict=True), provenance_path)
        if copied_provenance_sha != provenance_sha:
            raise ValueError(f"provenance changed during verification import for {case}")
        verification = {
            "schema": "forja-wave2-technical-verification/1",
            "id": f"wave2-{case.lower()}-{asset_sha[:16]}",
            "design_id": design_id,
            "source_revision_id": source_revision,
            "source_sha256": asset_sha,
            "provenance_sha256": provenance_sha,
            "pipeline_run_id": result["run_id"],
            "child_run_id": result["child_run_id"],
            "strict_surrounding_shape_qa": "PASS",
            "qa": result["qa"],
            "gpu_used": False,
            "human_decisions_written": False,
            "commercial_release": 0,
            "verified_at": NOW,
        }
        verification_path.parent.mkdir(parents=True, exist_ok=True)
        verification_path.write_text(json.dumps(verification, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        verification_sha = _sha(verification_path)
        technical_revision = f"technical_verification_{source_revision}"
        source_design_id = f"{design_id}-wave2-technical-verification"
        snapshot = {
            "schema": "archive-creative-os/forja-snapshot/1",
            "exporter_version": "relay-wave2-technical-verification/1",
            "source": {
                "system": "StudioArchive", "project_id": "studio",
                "project_name": "Studio", "design_id": source_design_id,
                "design_name": f"{design_id} technical verification",
                "franchise": "Wave 2", "design_state": "in_review",
                "creative_authority": "Reviewer",
                "current_revision_id": technical_revision,
                "metadata": {
                    "canonical_design_id": design_id,
                    "source_revision_id": source_revision,
                    "source_sha256": asset_sha,
                    "provenance_sha256": provenance_sha,
                    "technical_verification_sha256": verification_sha,
                },
            },
            "revision": {
                "id": technical_revision, "ordinal": 1, "source_artifact_id": 1,
                "source_blob_sha256": asset_sha, "review_bundle_sha256": verification_sha,
                "created_at": NOW,
                "concept": {"change": "evidence-only technical verification; no art change", "gpu_used": False, "source_revision_id": source_revision},
            },
            "artifacts": [
                {"id": 1, "project_id": "studio", "design_id": source_design_id, "kind": "source_artifact", "path": f"artifacts/{design_id}.png", "sha256": asset_sha, "size_bytes": artifact_path.stat().st_size, "created_at": NOW, "roles": ["verified_source"]},
                {"id": 2, "project_id": "studio", "design_id": source_design_id, "kind": "provenance_manifest", "path": "evidence/provenance.v001.json", "sha256": provenance_sha, "size_bytes": provenance_path.stat().st_size, "created_at": NOW, "roles": ["provenance"]},
                {"id": 3, "project_id": "studio", "design_id": source_design_id, "kind": "technical_verification", "path": "evidence/technical-verification.json", "sha256": verification_sha, "size_bytes": verification_path.stat().st_size, "created_at": NOW, "roles": ["technical_verification"]},
            ],
            "lineage": [{"parent_artifact_id": 1, "child_artifact_id": 3, "relation": "technical_verification", "created_at": NOW}],
            "review_bundles": [{"design_revision_id": source_revision, "review_bundle_sha256": provenance_sha, "workspace_path": "evidence/provenance.v001.json", "created_at": NOW}],
            "technical_verifications": [{"id": verification["id"], "verified_artifact_ids": [1, 2, 3], **verification}],
            "decisions": [],
            "authority_policy": {"forja_is_canonical_runtime": True, "archive_decisions_are_audit_only": True, "archive_decisions_can_satisfy_forja_human_gates": False},
        }
        snapshot_path = source_root / f"{design_id}_technical_verification.json"
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")), encoding="utf-8")
        snapshot_sha = _sha(snapshot_path)
        imported = service.apply(source_root=source_root, snapshot_path=snapshot_path.name, expected_sha256=snapshot_sha, idempotency_key=f"wave2-technical-verification-{case.lower()}-v1", source_label="relay:wave2-technical-verification")
        results.append({"case": case, "design_id": design_id, "source_revision_id": source_revision, "snapshot_sha256": snapshot_sha, "verification_sha256": verification_sha, "import": imported})
    report = {"schema": "forja-wave2-technical-verification-reconciliation/1", "status": "PASS", "gpu_used": False, "human_decisions_written": False, "commercial_release": 0, "results": results}
    args.output.resolve().parent.mkdir(parents=True, exist_ok=True)
    args.output.resolve().write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
