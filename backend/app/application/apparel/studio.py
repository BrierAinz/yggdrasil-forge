"""Two-action apparel studio: generate a batch, then select one candidate."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from PIL import Image, UnidentifiedImageError

from app.application.apparel.recipe import apparel_v1_selected_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.domain.apparel import ApparelConflictError, ApparelDesignSpec, ApparelValidationError
from app.domain.pipelines import PipelineStateError
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.atomic import atomic_write_bytes

def selection_map(runtime: PipelineRuntime, batch_run_id: str) -> dict[int, dict[str, Any]]:
    """Resolve selected candidates from durable parent/child pipeline lineage."""
    selections: dict[int, dict[str, Any]] = {}
    for run in runtime.repository.list_child_runs(batch_run_id):
        if run.get("recipe_id") != "apparel-v1":
            continue
        inputs = run.get("inputs")
        source = inputs.get("design_batch_source") if isinstance(inputs, dict) else None
        spec = inputs.get("apparel_spec") if isinstance(inputs, dict) else None
        if not isinstance(source, dict) or not isinstance(spec, dict):
            continue
        raw_index = source.get("candidate_index")
        if isinstance(raw_index, bool) or not isinstance(raw_index, int):
            continue
        selections[raw_index] = {
            "project_id": str(spec.get("project_id", "")),
            "collection_id": str(spec.get("collection_id", "")),
            "design_id": str(spec.get("design_id", "")),
            "design_version": int(spec.get("version", 1)),
            "apparel_run_id": str(run["run_id"]),
            "status": str(run["status"]),
            "source_sha256": str(source.get("source_sha256", "")),
        }
    return selections


def decorate_selections(
    payload: dict[str, Any], runtime: PipelineRuntime
) -> dict[str, Any]:
    result = dict(payload)
    selections = selection_map(runtime, str(payload["run_id"]))
    candidates = []
    for raw in payload.get("candidates", []):
        if not isinstance(raw, dict):
            continue
        candidate = dict(raw)
        index = candidate.get("index")
        if isinstance(index, int) and index in selections:
            candidate["selection"] = selections[index]
        candidates.append(candidate)
    result["candidates"] = candidates
    return result


def _candidate_artifact(run: dict[str, Any], index: int) -> dict[str, Any]:
    role = f"candidate_technical_{index:02d}"
    legacy_role = f"design_{'final'}_{index:02d}"
    artifact = next(
        (
            item
            for stage in run.get("stages", [])
            for item in stage.get("artifacts", [])
            if item.get("role") in {role, legacy_role} and item.get("digest")
        ),
        None,
    )
    if artifact is None:
        raise ApparelValidationError(f"candidate {index} has no registered technical artifact")
    return cast(dict[str, Any], artifact)


def _candidate_source_artifact(run: dict[str, Any], index: int) -> dict[str, Any]:
    role = f"design_source_{index:02d}"
    artifact = next(
        (
            item
            for stage in run.get("stages", [])
            for item in stage.get("artifacts", [])
            if item.get("role") == role and item.get("digest")
        ),
        None,
    )
    if artifact is None:
        raise ApparelValidationError(f"candidate {index} has no registered source artifact")
    return cast(dict[str, Any], artifact)


def _design_summary(repository: ApparelRepository, spec: ApparelDesignSpec) -> dict[str, Any]:
    summary = next(
        (
            item
            for item in repository.list_designs(spec.project_id)
            if item["design_id"] == spec.design_id and int(item["version"]) == spec.version
        ),
        None,
    )
    if summary is None:
        raise ApparelConflictError("selected apparel design was not persisted")
    return summary


def _matching_child(
    runtime: PipelineRuntime, batch_run_id: str, candidate_index: int
) -> dict[str, Any] | None:
    for run in runtime.repository.list_child_runs(batch_run_id):
        inputs = run.get("inputs")
        source = inputs.get("design_batch_source") if isinstance(inputs, dict) else None
        if (
            run.get("recipe_id") == "apparel-v1"
            and isinstance(source, dict)
            and source.get("candidate_index") == candidate_index
        ):
            return runtime.repository.get_run(str(run["run_id"]))
    return None


async def _ensure_selected_run_ready(
    *,
    runtime: PipelineRuntime,
    run: dict[str, Any],
) -> dict[str, Any]:
    """Enqueue a selected run without inferring any human approval."""
    apparel_run_id = str(run["run_id"])
    refreshed = runtime.repository.get_run(apparel_run_id)
    if refreshed["status"] == "queued":
        await runtime.scheduler.submit(apparel_run_id, int(refreshed["priority"]))
    elif refreshed["status"] not in {
        "running",
        "blocked",
        "completed",
        "failed",
        "cancelled",
    }:
        raise PipelineStateError(
            f"selected apparel run cannot continue from status {refreshed['status']}"
        )
    return runtime.repository.get_run(apparel_run_id)


async def select_candidate(
    *,
    runtime: PipelineRuntime,
    repository: ApparelRepository,
    batch_status: dict[str, Any],
    candidate_index: int,
    options: dict[str, Any],
) -> dict[str, Any]:
    """Select a QA-passed candidate and start apparel-v1 behind human gates."""
    batch_run_id = str(batch_status["run_id"])
    candidate = next(
        (
            item
            for item in batch_status.get("candidates", [])
            if isinstance(item, dict) and item.get("index") == candidate_index
        ),
        None,
    )
    if candidate is None:
        raise ApparelValidationError(f"candidate {candidate_index} is not available")

    batch_run = runtime.repository.get_run(batch_run_id)
    technical_artifact = _candidate_artifact(batch_run, candidate_index)
    technical_digest = str(technical_artifact["digest"]).lower()
    execution_mode = str(candidate.get("execution_mode") or "native")
    artifact = (
        _candidate_source_artifact(batch_run, candidate_index)
        if execution_mode == "imported"
        else technical_artifact
    )
    digest = str(artifact["digest"]).lower()
    if execution_mode == "imported" and digest != candidate.get("imported_source_sha256"):
        raise ApparelValidationError("imported candidate source hash does not match provenance")
    stored = runtime.artifacts.resolve(digest)
    if stored is None:
        raise ApparelValidationError("candidate artifact content is unavailable")
    technical_stored = runtime.artifacts.resolve(technical_digest)
    if technical_stored is None:
        raise ApparelValidationError("candidate technical artifact content is unavailable")

    studio = batch_status.get("studio")
    defaults = studio if isinstance(studio, dict) else {}
    project_id = str(options.get("project_id") or defaults.get("project_id") or "brier-playeras")
    project_name = str(
        options.get("project_name") or defaults.get("project_name") or "Brier Playeras"
    )
    collection_id = str(
        options.get("collection_id") or defaults.get("collection_id") or "conceptos"
    )
    collection_name = str(
        options.get("collection_name") or defaults.get("collection_name") or "Conceptos"
    )
    design_id = str(
        options.get("design_id") or f"FORJA-{batch_run_id[:8].upper()}-{candidate_index:02d}"
    )
    design_name = str(options.get("name") or candidate.get("direction") or "Diseño Forja")
    existing_child = _matching_child(runtime, batch_run_id, candidate_index)
    if existing_child is not None:
        inputs = cast(dict[str, Any], existing_child["inputs"])
        spec = ApparelDesignSpec.from_dict(cast(dict[str, Any], inputs["apparel_spec"]))
        repaired = await _ensure_selected_run_ready(
            runtime=runtime,
            run=existing_child,
        )
        return {
            "deduplicated": True,
            "source": {
                "design_batch_run_id": batch_run_id,
                "candidate_index": candidate_index,
                "sha256": digest,
            },
            "design": _design_summary(repository, spec),
            "run": repaired,
            "approvals": repository.approvals_for(
                spec.project_id, spec.design_id, spec.version
            ),
        }

    payload = stored.read_bytes()
    guide_payload = technical_stored.read_bytes()
    try:
        with Image.open(stored) as image:
            image.verify()
        with Image.open(stored) as image:
            width, height = image.size
    except (UnidentifiedImageError, OSError) as exc:
        raise ApparelValidationError("candidate artifact is not a valid image") from exc

    batch_inputs = batch_run.get("inputs")
    source_inputs = batch_inputs if isinstance(batch_inputs, dict) else {}
    dpi = int(source_inputs.get("dpi", 300))
    maximum_dimension_cm = round(max(width, height) / dpi * 2.54, 4)
    artwork_maximum_cm = min(
        float(source_inputs.get("artwork_maximum_cm", 45.0)), maximum_dimension_cm
    )
    colorways = options.get("colorways") or defaults.get("colorways") or [
        "dark_garment",
        "light_garment",
    ]
    print_methods = options.get("print_methods") or defaults.get("print_methods") or [
        "DTG",
        "DTF",
    ]

    repository.register_project(project_id, project_name)
    repository.register_collection(
        project_id,
        collection_id,
        collection_name,
        {
            "origin": "forja-studio",
            "catalog_ready": True,
            "product": str(source_inputs.get("product", "t-shirt")),
        },
    )
    workspace_rel = Path("atelier") / project_id / design_id
    workspace = runtime.engine.workspace_root / workspace_rel
    inputs_dir = workspace / "inputs"
    raw_source_path = candidate.get("source_path")
    source_suffix = (
        Path(raw_source_path).suffix.lower()
        if isinstance(raw_source_path, str)
        and Path(raw_source_path).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
        else ".png"
    )
    source_name = f"approved_source-{digest[:12]}{source_suffix}"
    restored_name = f"restored_source-{digest[:12]}{source_suffix}"
    guide_name = f"semantic_guide-{technical_digest[:12]}.png"
    for name in (source_name, restored_name):
        atomic_write_bytes(inputs_dir / name, payload)
    atomic_write_bytes(inputs_dir / guide_name, guide_payload)

    spec = ApparelDesignSpec.from_dict(
        {
            "project_id": project_id,
            "collection_id": collection_id,
            "design_id": design_id,
            "version": 1,
            "name": design_name,
            "approved_source_sha256": digest,
            "canvas": {
                "width_px": width,
                "height_px": height,
                "dpi": dpi,
                "maximum_dimension_cm": maximum_dimension_cm,
                "artwork_maximum_cm": artwork_maximum_cm,
            },
            "colorways": colorways,
            "print_methods": print_methods,
            "gate_status": {},
        }
    )
    repository.save_design(spec)

    provenance = {
        "design_batch_run_id": batch_run_id,
        "candidate_index": candidate_index,
        "execution_mode": execution_mode,
        "source_sha256": digest,
        "technical_sha256": technical_digest,
        "brief": str(batch_status.get("brief", "")),
        "direction": str(candidate.get("direction", "")),
        "model": candidate.get("model"),
        "seed": candidate.get("seed"),
        "selection_state": "selected_for_review",
        "catalog": {
            "project_id": project_id,
            "collection_id": collection_id,
            "product": str(source_inputs.get("product", "t-shirt")),
        },
    }
    relative_paths = {
        "approved_source": f"inputs/{source_name}",
        "restored_source": f"inputs/{restored_name}",
        "semantic_guide": f"inputs/{guide_name}",
    }
    run_inputs = {
        "apparel_spec": spec.to_dict(),
        "approved_source_path": relative_paths["approved_source"],
        "restored_source_path": relative_paths["restored_source"],
        "semantic_guide_path": relative_paths["semantic_guide"],
        "checkpoint_paths": relative_paths,
        "krita_timeout_seconds": 600,
        "design_batch_source": provenance,
    }
    apparel_run, deduplicated = runtime.engine.create_run(
        apparel_v1_selected_recipe(),
        run_inputs,
        workspace=workspace_rel.as_posix(),
        parent_run_id=batch_run_id,
    )

    refreshed = await _ensure_selected_run_ready(
        runtime=runtime,
        run=apparel_run,
    )

    return {
        "deduplicated": deduplicated,
        "source": {
            "design_batch_run_id": batch_run_id,
            "candidate_index": candidate_index,
            "sha256": digest,
        },
        "design": _design_summary(repository, spec),
        "run": refreshed,
        "approvals": repository.approvals_for(project_id, design_id, spec.version),
    }
