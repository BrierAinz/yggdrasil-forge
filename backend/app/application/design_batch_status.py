"""Shared read model for persistent design-batch runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from app.domain.pipelines import PipelineNotFoundError, WorkspaceViolationError
from app.persistence.pipeline_repository import PipelineRepository


def design_batch_status(
    repository: PipelineRepository,
    workspaces: Path,
    run_id: str,
) -> dict[str, Any]:
    """Build the stable design-batch response used by agents and Atelier."""
    run = repository.get_run(run_id)
    if run["recipe_id"] != "design-batch-v1":
        raise PipelineNotFoundError(f"design batch not found: {run_id}")

    root = workspaces.resolve()
    workspace = (root / str(run["workspace"])).resolve()
    try:
        workspace.relative_to(root)
    except ValueError as exc:
        raise WorkspaceViolationError("design batch workspace escaped its root") from exc

    manifest_path = workspace / "artifacts" / "design-batch" / "manifest.json"
    manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                manifest = raw
        except (OSError, ValueError, TypeError):
            manifest = {}

    artifacts = {
        str(artifact.get("role")): artifact
        for stage in run.get("stages", [])
        for artifact in stage.get("artifacts", [])
        if artifact.get("role") and artifact.get("digest")
    }

    def artifact_url(role: str) -> str | None:
        artifact = artifacts.get(role)
        if artifact is None:
            return None
        return f"/api/v1/pipelines/runs/{run_id}/artifacts/{artifact['digest']}"

    candidates: list[dict[str, Any]] = []
    for item in manifest.get("candidates", []):
        if not isinstance(item, dict) or not isinstance(item.get("index"), int):
            continue
        index = int(item["index"])
        candidate = dict(item)
        legacy_path = candidate.pop("final_path", None)
        if "technical_path" not in candidate and isinstance(legacy_path, str):
            candidate["technical_path"] = legacy_path
        candidates.append(
            {
                **candidate,
                "source_url": artifact_url(f"design_source_{index:02d}"),
                "technical_url": artifact_url(f"candidate_technical_{index:02d}")
                or artifact_url(f"design_{'final'}_{index:02d}"),
            }
        )

    raw_inputs = run.get("inputs")
    inputs = cast(dict[str, Any], raw_inputs) if isinstance(raw_inputs, dict) else {}
    failures = manifest.get("failures", [])
    child_runs: list[dict[str, Any]] = []
    for child in repository.list_child_runs(run_id):
        child_inputs_raw = child.get("inputs")
        child_inputs = child_inputs_raw if isinstance(child_inputs_raw, dict) else {}
        attempts = [
            int(stage.get("attempt", 0))
            for stage in repository.get_run(str(child["run_id"])).get("stages", [])
            if isinstance(stage, dict)
        ]
        child_runs.append(
            {
                "run_id": str(child["run_id"]),
                "candidate_index": child_inputs.get("candidate_index"),
                "status": str(child["status"]),
                "attempts": max(attempts, default=0),
                "error": child.get("error") if isinstance(child.get("error"), dict) else None,
            }
        )
    studio = inputs.get("studio")
    return {
        "run_id": run_id,
        "recipe_id": str(run["recipe_id"]),
        "recipe_version": int(run["recipe_version"]),
        "status": str(run["status"]),
        "brief": str(manifest.get("brief") or inputs.get("brief") or ""),
        "requested": int(manifest.get("requested") or inputs.get("count") or 0),
        "completed": len(candidates),
        "failed": len(failures) if isinstance(failures, list) else 0,
        "candidates": candidates,
        "failures": failures if isinstance(failures, list) else [],
        "child_runs": child_runs,
        "review_board_url": artifact_url("design_review_board"),
        "manifest_url": artifact_url("design_batch_manifest"),
        "error": run.get("error") if isinstance(run.get("error"), dict) else None,
        "studio": studio if isinstance(studio, dict) else {},
    }
