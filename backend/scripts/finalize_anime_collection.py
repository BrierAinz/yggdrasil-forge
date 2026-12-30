"""Audit the 45-piece Atelier delivery without inferring human approval."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.persistence.atomic import atomic_write_json
from app.persistence.paths import workspace_root

REQUIRED_STAGES = {
    "validate_design",
    "register_checkpoints",
    "direction_gate",
    "art_gate",
    "freeze_source",
    "build_master",
    "create_openraster",
    "convert_krita",
    "validate_roundtrip",
    "build_review",
    "write_delivery",
}
REQUIRED_DELIVERY_ROLES = {
    "black_mask",
    "character",
    "character_mask",
    "character_underpaint",
    "dark_master",
    "dark_print_mask",
    "editable_validation",
    "effects",
    "ivory_mask",
    "ivory_outline",
    "krita",
    "light_master",
    "openraster",
    "orange_mask",
    "print_mask",
    "review_board",
}
EXTERNAL_GATES = {
    "commercial_rights",
    "supplier_specification",
    "physical_sample",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_file(workspace: Path, relative: str) -> Path:
    candidate = (workspace / relative).resolve()
    try:
        candidate.relative_to(workspace.resolve())
    except ValueError as exc:
        raise ValueError(f"delivery path escapes workspace: {relative}") from exc
    if not candidate.is_file():
        raise ValueError(f"delivery file is missing: {relative}")
    return candidate


def audit_run(run: dict[str, Any], root: Path) -> dict[str, Any]:
    run_id = str(run["run_id"])
    if run.get("status") != "blocked":
        raise ValueError(f"{run_id} is not ready for audit: {run.get('status')}")
    completed = {
        str(stage["stage_id"]): stage
        for stage in run.get("stages", [])
        if stage.get("status") == "completed"
    }
    missing_stages = sorted(REQUIRED_STAGES - set(completed))
    if missing_stages:
        raise ValueError(f"{run_id} is missing completed stages: {missing_stages}")

    workspace = (root / str(run["workspace"])).resolve()
    try:
        workspace.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"{run_id} workspace escapes root") from exc
    delivery_relative = str(
        completed["write_delivery"]["outputs"]["delivery_manifest_path"]
    )
    delivery_path = _safe_file(workspace, delivery_relative)
    delivery = json.loads(delivery_path.read_text(encoding="utf-8"))
    if delivery.get("schema") != "forja-apparel-delivery/1":
        raise ValueError(f"{run_id} has an unsupported delivery schema")
    if delivery.get("digital_master_validated") is not True:
        raise ValueError(f"{run_id} digital master is not validated")
    if delivery.get("commercial_release_authorized") is not False:
        raise ValueError(f"{run_id} claims premature commercial authorization")

    files = delivery.get("files")
    if not isinstance(files, list):
        raise ValueError(f"{run_id} delivery files are invalid")
    roles = {str(item.get("role")) for item in files if isinstance(item, dict)}
    missing_roles = sorted(REQUIRED_DELIVERY_ROLES - roles)
    if missing_roles:
        raise ValueError(f"{run_id} is missing delivery roles: {missing_roles}")
    checked_files = 0
    checked_bytes = 0
    for item in files:
        if not isinstance(item, dict):
            raise ValueError(f"{run_id} contains an invalid delivery entry")
        path = _safe_file(workspace, str(item["path"]))
        size = path.stat().st_size
        if size != int(item["size_bytes"]):
            raise ValueError(f"{run_id} size mismatch for {item['path']}")
        if _sha256(path) != str(item["sha256"]):
            raise ValueError(f"{run_id} hash mismatch for {item['path']}")
        checked_files += 1
        checked_bytes += size

    validation_relative = str(
        completed["validate_roundtrip"]["outputs"]["editable_validation_path"]
    )
    validation_path = _safe_file(workspace, validation_relative)
    validation = json.loads(validation_path.read_text(encoding="utf-8"))
    comparison = validation.get("comparison")
    if validation.get("status") != "validated_layered_master" or not isinstance(
        comparison, dict
    ):
        raise ValueError(f"{run_id} editable master did not pass roundtrip")
    if (
        float(comparison.get("exact_pixel_percent", -1)) != 100.0
        or float(comparison.get("alpha_equal_percent", -1)) != 100.0
        or float(comparison.get("mean_absolute_delta", -1)) != 0.0
    ):
        raise ValueError(f"{run_id} roundtrip is not pixel-exact")

    spec = run.get("inputs", {}).get("apparel_spec", {})
    design_id = str(spec.get("design_id", ""))
    if not design_id or delivery.get("design", {}).get("design_id") != design_id:
        raise ValueError(f"{run_id} design identity mismatch")
    return {
        "run_id": run_id,
        "design_id": design_id,
        "collection_id": str(spec.get("collection_id", "")),
        "delivery_manifest": delivery_relative,
        "delivery_sha256": _sha256(delivery_path),
        "editable_validation": validation_relative,
        "editable_validation_sha256": _sha256(validation_path),
        "roundtrip": {
            "exact_pixel_percent": 100.0,
            "alpha_equal_percent": 100.0,
            "mean_absolute_delta": 0.0,
        },
        "checked_files": checked_files,
        "checked_bytes": checked_bytes,
    }


def finalize(root: Path, output_root: Path, api_url: str) -> list[dict[str, Any]]:
    base = api_url.rstrip("/") + "/api/v1"
    run_ids = json.loads((output_root / "atelier-runs.json").read_text(encoding="utf-8"))[
        "run_ids"
    ]
    if len(run_ids) != 45 or len(set(run_ids)) != 45:
        raise ValueError("atelier-runs.json must contain 45 unique runs")
    with httpx.Client(timeout=60.0) as client:
        runs = [
            client.get(f"{base}/pipelines/runs/{run_id}").raise_for_status().json()
            for run_id in run_ids
        ]
        audits = [audit_run(run, root) for run in runs]

        for audit in audits:
            readiness = client.get(
                f"{base}/atelier/designs/anime-capsules/"
                f"{audit['design_id']}/readiness",
                params={"version": 1},
            ).raise_for_status().json()
            missing = set(readiness.get("missing_gates", []))
            expected_missing = EXTERNAL_GATES | {
                "reviewer_art_approved",
                "reviewer_technical_approved",
            }
            if readiness.get("release_ready") is not False or missing != expected_missing:
                raise ValueError(
                    f"{audit['design_id']} has unexpected release state: "
                    f"{readiness.get('release_ready')} {sorted(missing)}"
                )
            audit["release_status"] = "blocked-on-human-and-external-gates"
            audit["missing_gates"] = sorted(missing)

    acceptance = {
        "schema": "forja-anime-capsules-technical-acceptance/1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "authority": None,
        "project_id": "anime-capsules",
        "designs": len(audits),
        "checked_files": sum(int(item["checked_files"]) for item in audits),
        "checked_bytes": sum(int(item["checked_bytes"]) for item in audits),
        "artistic_status": "pending_human_review",
        "technical_status": "validated_pending_human_approval",
        "commercial_release_authorized": False,
        "external_gates": sorted(EXTERNAL_GATES),
        "items": audits,
    }
    atomic_write_json(output_root / "technical-acceptance.json", acceptance)
    return audits


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "exports" / "apparel" / "anime",
    )
    parser.add_argument("--api-url", default="http://127.0.0.1:8010")
    args = parser.parse_args()
    audits = finalize(
        workspace_root().resolve(), args.output_root.resolve(), args.api_url
    )
    print(f"technical_approved={len(audits)}")


if __name__ == "__main__":
    main()
