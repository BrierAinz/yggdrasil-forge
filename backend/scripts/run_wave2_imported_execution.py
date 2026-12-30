"""Execute the locked Wave 2 replacement sources without provider/GPU work.

This is the bounded administrative execution for hash-locked imported sources.
It creates durable design-batch -> design-candidate lineage, runs deterministic
technical QA, and never writes human authority or commercial-release state.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from app.application.design_batches import design_batch_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.persistence.atomic import atomic_write_json
from app.persistence.database import Database
from app.persistence.paths import artifact_root, database_path, workspace_root
from scripts.backup_restore_drill import _sha256
from scripts.preflight_production_wave import _asset_path, _trusted_asset_roots
from scripts.run_imported_wave_cases import (
    _case_inputs,
    _runtime_environment,
    _stage_outputs,
)


SCHEMA = "forja-wave2-imported-execution/1"
CASES = ("D", "E", "F", "G", "H")


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def _selected(config: dict[str, Any], admission: dict[str, Any]) -> list[dict[str, Any]]:
    if admission.get("status") != "WAVE_2_PREFLIGHT_PASS":
        raise ValueError("Wave 2 admission is not locked at WAVE_2_PREFLIGHT_PASS")
    candidates = admission.get("candidates")
    if not isinstance(candidates, list) or len(candidates) != len(CASES):
        raise ValueError("Wave 2 admission must contain exactly five candidates")
    locked = {str(item.get("design_id")): item for item in candidates if isinstance(item, dict)}
    by_case = {str(item.get("case")): item for item in config.get("cases", []) if isinstance(item, dict)}
    result: list[dict[str, Any]] = []
    for case in CASES:
        item = by_case.get(case)
        if item is None or item.get("expected_result") != "pass":
            raise ValueError(f"missing passing config for case {case}")
        locked_item = locked.get(str(item["design_id"]))
        if locked_item is None or locked_item.get("source_sha256") != item.get("asset_sha256"):
            raise ValueError(f"config/admission mismatch for case {case}")
        result.append({**item, "design_version": locked_item.get("design_version"),
                       "source_revision_id": locked_item.get("source_revision_id"),
                       "provenance_sha256": locked_item.get("provenance_sha256"),
                       "profile": locked_item.get("profile")})
    return result


async def execute(*, workspace: Path, database: Path, artifacts: Path,
                  config_path: Path, admission_path: Path, output: Path) -> dict[str, Any]:
    config = _load(config_path)
    admission = _load(admission_path)
    selected = _selected(config, admission)
    roots = _trusted_asset_roots(workspace, config.get("asset_roots"))
    prepared: list[tuple[dict[str, Any], Path]] = []
    for item in selected:
        source = _asset_path(workspace, item["asset_path"], roots)
        digest, _ = _sha256(source)
        if digest != item["asset_sha256"]:
            raise ValueError(f"asset hash mismatch for {item['case']}")
        prepared.append((item, source))

    results: list[dict[str, Any]] = []
    with _runtime_environment(roots, artifacts, workspace_root().expanduser().resolve()):
        runtime = PipelineRuntime(Database(database))
        for item, source in prepared:
            identity = {
                "schema": SCHEMA,
                "wave_id": config.get("wave_id"),
                "case": item["case"],
                "project_id": item.get("project_id", "studio"),
                "design_id": item["design_id"],
                "design_version": item.get("design_version"),
                "source_revision_id": item.get("source_revision_id"),
                "source_sha256": item["asset_sha256"],
            }
            inputs = _case_inputs(config, item, source)
            inputs["admin_import_identity"] = identity
            inputs["retries"] = 0
            run, deduplicated = runtime.engine.create_run(
                design_batch_recipe(), inputs,
                workspace=f"production-wave-2/imported/{str(item['case']).lower()}",
                force=False,
            )
            run_id = str(run["run_id"])
            children_before = runtime.repository.list_child_runs(run_id)
            run = await runtime.engine.execute_run(run_id)
            run = runtime.repository.get_run(run_id)
            if str(run["status"]) != "completed":
                raise RuntimeError(f"{item['case']} ended in {run['status']}: {run.get('error')}")
            outputs = _stage_outputs(run, "produce")
            candidates = outputs.get("candidates")
            children = runtime.repository.list_child_runs(run_id)
            if not isinstance(candidates, list) or len(candidates) != 1 or len(children) != 1:
                raise RuntimeError(f"invalid candidate/lineage for {item['case']}")
            candidate = candidates[0]
            if (candidate.get("execution_mode") != "imported"
                    or candidate.get("source_sha256") != item["asset_sha256"]
                    or outputs.get("native_candidate_count") != 0
                    or outputs.get("imported_candidate_count") != 1
                    or str(children[0]["status"]) != "completed"):
                raise RuntimeError(f"invalid imported provenance for {item['case']}")
            results.append({
                "case": item["case"], "design_id": item["design_id"],
                "design_version": item.get("design_version"),
                "source_revision_id": item.get("source_revision_id"),
                "source_sha256": item["asset_sha256"],
                "provenance_sha256": item.get("provenance_sha256"),
                "run_id": run_id, "child_run_id": str(children[0]["run_id"]),
                "deduplicated": deduplicated,
                "preexisting_children": len(children_before),
                "technical_sha256": candidate.get("sha256"),
                "qa": candidate.get("qa"), "status": "completed",
                "frontier": "Review Inbox",
            })
    report = {
        "schema": SCHEMA, "wave_id": config.get("wave_id"),
        "status": "PASS" if len(results) == 5 else "FAIL",
        "gpu_used": False, "human_decisions_written": False,
        "commercial_release_authorized": False,
        "cases": results,
        "invariants": {
            "five_cases_completed": len(results) == 5,
            "one_candidate_per_case": all(item["preexisting_children"] <= 1 for item in results),
            "frontier": "Review Inbox",
        },
    }
    atomic_write_json(output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return report


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, default=root)
    parser.add_argument("--database", type=Path, default=database_path())
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--config", type=Path, default=root / "config/production-wave-2.json")
    parser.add_argument("--admission", type=Path, default=root / "Docs/PRODUCTION_WAVE_2_ADMISSION_2026-08-12.json")
    parser.add_argument("--output", type=Path, default=root / "data/acceptance/production-wave-2-execution.json")
    args = parser.parse_args()
    workspace = args.workspace.resolve(strict=True)
    database = args.database.resolve(strict=True)
    artifacts = (args.artifacts or artifact_root(database)).resolve(strict=True)
    report = asyncio.run(execute(workspace=workspace, database=database, artifacts=artifacts,
                                 config_path=args.config.resolve(strict=True),
                                 admission_path=args.admission.resolve(strict=True),
                                 output=args.output.resolve()))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
