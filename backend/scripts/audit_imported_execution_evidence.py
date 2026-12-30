"""Audit imported Wave 1 execution evidence without granting production credit."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from app.persistence.atomic import atomic_write_json
from app.persistence.paths import database_path
from scripts.admit_production_wave import admit_wave
from scripts.preflight_production_wave import preflight


SCHEMA = "forja-imported-execution-evidence/1"
EXPECTED_CASES = ("A_clean", "B_alpha_edges", "C_revision")
FAIL_CLOSED_AUTHORITY = {
    "human_decisions_written": False,
    "commercial_release_authorized": False,
    "gpu_authorized": False,
}


class ImportedExecutionAuditError(ValueError):
    """The imported evidence cannot be audited without changing its meaning."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _object(value: object, *, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ImportedExecutionAuditError(f"{field} must be an object")
    return value


def _relative(raw: object, *, field: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ImportedExecutionAuditError(f"{field} must be a non-empty string")
    path = Path(raw)
    if path.is_absolute() or path.anchor or ".." in path.parts:
        raise ImportedExecutionAuditError(f"{field} must remain workspace-relative")
    return path


def _resolve_asset(workspace: Path, raw: object, roots: tuple[Path, ...]) -> Path:
    relative = _relative(raw, field="asset_path")
    try:
        path = (workspace / relative).resolve(strict=True)
    except OSError as exc:
        raise ImportedExecutionAuditError("asset_path does not exist") from exc
    if not path.is_file() or not any(path.is_relative_to(root) for root in roots):
        raise ImportedExecutionAuditError("asset_path escapes its configured roots")
    return path


def _trusted_roots(workspace: Path, raw: object) -> tuple[Path, ...]:
    if not isinstance(raw, list) or not raw:
        raise ImportedExecutionAuditError("asset_roots must be a non-empty list")
    roots: list[Path] = []
    for item in raw:
        relative = _relative(item, field="asset_root")
        try:
            root = (workspace / relative).resolve(strict=True)
        except OSError as exc:
            raise ImportedExecutionAuditError("asset_root does not exist") from exc
        if not root.is_dir():
            raise ImportedExecutionAuditError("asset_root is not a directory")
        roots.append(root)
    return tuple(roots)


def _load_json(path: Path, *, field: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ImportedExecutionAuditError(f"{field} is not valid JSON") from exc
    return _object(value, field=field)


def _fingerprint(value: dict[str, Any]) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _manifest_evidence(
    workspace: Path,
    item: dict[str, Any],
    *,
    roots: tuple[Path, ...],
) -> dict[str, Any]:
    configured_asset = _relative(item.get("asset_path"), field="asset_path")
    asset = _resolve_asset(workspace, item.get("asset_path"), roots)
    manifest_path = asset.with_name("manifest.json")
    if not manifest_path.is_file():
        raise ImportedExecutionAuditError(f"manifest is missing for {item.get('case')}")
    manifest = _load_json(manifest_path, field="manifest")
    paths = _object(manifest.get("paths"), field="manifest.paths")
    hashes = _object(manifest.get("sha256"), field="manifest.sha256")
    actual_asset_sha = _sha256(asset)
    design_id = str(item.get("design_id") or "")
    expected_collection_id = item.get("collection_id") or design_id.partition("-")[0]
    checks = {
        "manifest_schema": manifest.get("schema") == "forja-apparel-candidate/1",
        "project_id": manifest.get("project_id") == item.get("project_id"),
        "collection_id": manifest.get("collection_id") == expected_collection_id,
        "design_id": manifest.get("design_id") == design_id,
        "design_name": manifest.get("design_name") == item.get("name"),
        "print_master_path": paths.get("print_master") == asset.name,
        "print_master_config_sha256": actual_asset_sha == item.get("asset_sha256"),
        "print_master_manifest_sha256": hashes.get("print_master") == actual_asset_sha,
    }
    return {
        # Preserve the logical workspace path. A trusted asset root may be a junction
        # whose resolved target intentionally lives in the archive.
        "print_master_path": configured_asset.as_posix(),
        "print_master_sha256": actual_asset_sha,
        "manifest_path": configured_asset.with_name("manifest.json").as_posix(),
        "manifest_sha256": _sha256(manifest_path),
        "manifest_schema": manifest.get("schema"),
        "collection_id": manifest.get("collection_id"),
        "historical_artistic_review": manifest.get("artistic_review"),
        "historical_artistic_review_accepted_as_current_authority": False,
        "checks": checks,
    }


def audit_imported_execution(
    database: Path,
    workspace: Path,
    config: dict[str, Any],
    stored_admission: dict[str, Any],
) -> dict[str, Any]:
    """Verify imported identity and QA while keeping every authority gate closed."""
    workspace = workspace.expanduser().resolve(strict=True)
    admission_contract = _object(config.get("admission"), field="admission")
    if admission_contract != {
        "gate": "WAVE1_ADMISSION_LOCKED",
        "state": "SELECTED_NOT_PROCESSED",
        "production_canaries_credited": 0,
    }:
        raise ImportedExecutionAuditError("admission must remain unprocessed with zero credit")
    if config.get("authority") != FAIL_CLOSED_AUTHORITY:
        raise ImportedExecutionAuditError("authority boundary is not fail-closed")
    cases = config.get("cases")
    if not isinstance(cases, list) or [item.get("case") for item in cases] != list(
        EXPECTED_CASES
    ):
        raise ImportedExecutionAuditError("Wave 1 requires the exact A/B/C case order")

    fresh_admission = admit_wave(database, workspace, config)
    if fresh_admission.get("status") != "PASS":
        raise ImportedExecutionAuditError("fresh Wave 1 admission no longer passes")
    if fresh_admission.get("admission_fingerprint") != stored_admission.get(
        "admission_fingerprint"
    ):
        raise ImportedExecutionAuditError("stored admission evidence is stale")
    if stored_admission.get("production_canaries_credited") != 0:
        raise ImportedExecutionAuditError("stored admission cannot credit canaries")

    technical = preflight(workspace, config)
    if technical.get("status") != "PASS":
        raise ImportedExecutionAuditError("technical preflight no longer matches expectations")
    technical_cases = {
        str(item["case"]): item
        for item in technical.get("results", [])
        if isinstance(item, dict) and isinstance(item.get("case"), str)
    }
    frontier_cases = {
        str(item["case"]): item
        for item in fresh_admission.get("cases", [])
        if isinstance(item, dict) and isinstance(item.get("case"), str)
    }
    roots = _trusted_roots(workspace, config.get("asset_roots"))
    results: list[dict[str, Any]] = []
    for item in cases:
        case_id = str(item["case"])
        technical_case = technical_cases.get(case_id)
        frontier_case = frontier_cases.get(case_id)
        if technical_case is None or frontier_case is None:
            raise ImportedExecutionAuditError(f"evidence is incomplete for {case_id}")
        manifest = _manifest_evidence(workspace, item, roots=roots)
        observed = _object(frontier_case.get("observed"), field="frontier.observed")
        expected_result = item.get("expected_result")
        actual_result = technical_case.get("actual_result")
        checks = {
            **manifest["checks"],
            "technical_preflight": technical_case.get("status") == "PASS",
            "expected_qa_outcome": actual_result == expected_result,
            "pipeline_blocked": observed.get("pipeline_status") == "blocked",
            "native_candidate_count_zero": observed.get("native_candidate_count") == 0,
            "imported_candidate_count_zero": observed.get("imported_candidate_count") == 0,
            "verified_local_approval_count_zero": observed.get(
                "verified_local_approval_count"
            )
            == 0,
            "human_challenge_count_zero": observed.get("human_challenge_count") == 0,
            "commercial_release_count_zero": observed.get("commercial_release_count")
            == 0,
        }
        state = (
            "QA_VERIFIED_AUDIT_ONLY"
            if actual_result == "pass"
            else "QA_REJECTED_AUDIT_ONLY"
        )
        results.append(
            {
                "case": case_id,
                "project_id": item.get("project_id"),
                "collection_id": manifest.get("collection_id"),
                "design_id": item.get("design_id"),
                "design_version": item.get("design_version"),
                "evidence_state": state,
                "status": "PASS" if all(checks.values()) else "FAIL",
                "manifest": {key: value for key, value in manifest.items() if key != "checks"},
                "qa": {
                    "expected_result": expected_result,
                    "actual_result": actual_result,
                    "metrics": technical_case.get("qa_metrics"),
                    "error": technical_case.get("qa_error"),
                },
                "frontier_observed": observed,
                "checks": checks,
                "accepted_imported_execution_record_created": False,
                "production_canary_completion_credited": 0,
                "next_required_action": (
                    "REAL_REPLACEMENT_REVISION_INPUT"
                    if case_id == "C_revision"
                    else "FRESH_TECHNICAL_ATTESTATION_AND_EXPLICIT_HUMAN_REVIEW"
                ),
            }
        )

    body = {
        "wave_id": config.get("wave_id"),
        "interpretation": "AUDIT_ONLY_IMPORTED_IDENTITY_AND_CPU_QA",
        "selection_state": "SELECTED_NOT_PROCESSED",
        "production_canaries_credited": 0,
        "admission_fingerprint": fresh_admission["admission_fingerprint"],
        "admission_evidence_sha256": _fingerprint(stored_admission),
        "cases": results,
    }
    passed = len(results) == 3 and all(item["status"] == "PASS" for item in results)
    return {
        "schema": SCHEMA,
        "status": "PASS" if passed else "FAIL",
        "gate": None,
        "evidence_fingerprint": _fingerprint(body),
        **body,
        "authority": {
            "database_opened_read_only": True,
            "artifact_store_written": False,
            "gpu_used": False,
            "human_decisions_written": False,
            "commercial_release_authorized": False,
        },
        "accepted_imported_execution_record_created": False,
        "next_required_action": (
            "REAL_REPLACEMENT_REVISION_INPUT_AND_EXPLICIT_HUMAN_AUTHORITY"
            if passed
            else "REPAIR_AUDIT_EVIDENCE"
        ),
    }


def main() -> int:
    workspace_default = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=workspace_default)
    parser.add_argument("--database", type=Path, default=database_path())
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument(
        "--admission",
        type=Path,
        default=Path("Docs/PRODUCTION_WAVE_1_ADMISSION.json"),
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve(strict=True)
    config_path = args.config if args.config.is_absolute() else workspace / args.config
    admission_path = (
        args.admission if args.admission.is_absolute() else workspace / args.admission
    )
    report = audit_imported_execution(
        args.database,
        workspace,
        _load_json(config_path, field="config"),
        _load_json(admission_path, field="admission evidence"),
    )
    if args.output is not None:
        output = args.output if args.output.is_absolute() else workspace / args.output
        atomic_write_json(output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
