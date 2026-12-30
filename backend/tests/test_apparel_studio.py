from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.application.design_batches import design_batch_recipe
from app.persistence.atomic import atomic_write_json
from app.routers import apparel as apparel_router
from scripts.report_production_metrics import design_metrics


def _studio_request() -> dict[str, object]:
    return {
        "brief": "original frost raven sigil for premium dark streetwear",
        "count": 3,
        "product": "black t-shirt",
        "project_id": "brier-playeras",
        "project_name": "Brier Playeras",
        "collection_id": "conceptos-2026",
        "collection_name": "Conceptos 2026",
    }


def _seed_completed_batch(tmp_path: Path) -> tuple[str, str]:
    runtime = apparel_router.runtime
    runtime.initialize()
    inputs = {
        "brief": "original frost raven sigil for premium dark streetwear",
        "count": 1,
        "product": "black t-shirt",
        "directions": ["a sharp asymmetrical raven insignia"],
        "negative_prompt": "",
        "width": 256,
        "height": 256,
        "steps": 12,
        "cfg": 7.0,
        "seed": 42,
        "retries": 0,
        "timeout_per_design": 60.0,
        "target_width_px": 240,
        "target_height_px": 300,
        "dpi": 100,
        "artwork_maximum_cm": 6.0,
        "background_tolerance": 36,
        "studio": {
            "project_id": "brier-playeras",
            "project_name": "Brier Playeras",
            "collection_id": "conceptos-2026",
            "collection_name": "Conceptos 2026",
            "colorways": ["dark_garment", "light_garment"],
            "print_methods": ["DTG", "DTF"],
        },
    }
    run, _ = runtime.engine.create_run(design_batch_recipe(), inputs, force=True)
    run_id = str(run["run_id"])
    workspace = runtime.engine.workspace_root / str(run["workspace"])
    candidate_root = workspace / "artifacts" / "design-batch" / "01"
    candidate_root.mkdir(parents=True, exist_ok=True)
    technical_path = candidate_root / "candidate-normalized.png"
    image = Image.new("RGBA", (240, 300), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.polygon([(120, 30), (195, 145), (150, 245), (75, 220), (45, 105)], fill="#17120f")
    draw.line([(72, 192), (168, 78)], fill="#e8a24a", width=11)
    image.save(technical_path, dpi=(100, 100))
    digest = hashlib.sha256(technical_path.read_bytes()).hexdigest()
    manifest_path = candidate_root.parent / "manifest.json"
    atomic_write_json(
        manifest_path,
        {
            "schema": "forja-design-batch/8",
            "recipe_id": "design-batch-v1",
            "recipe_version": 8,
            "operator_version": "8",
            "execution_mode": "native",
            "run_id": run_id,
            "brief": inputs["brief"],
            "product": inputs["product"],
            "requested": 1,
            "completed": 1,
            "failed": 0,
            "candidates": [
                {
                    "index": 1,
                    "direction": inputs["directions"][0],
                    "prompt": "test prompt",
                    "prompt_id": "prompt-1",
                    "model": "test.safetensors",
                    "seed": 42,
                    "source_image": "test.png",
                    "source_path": "artifacts/design-batch/01/candidate-normalized.png",
                    "technical_path": "artifacts/design-batch/01/candidate-normalized.png",
                    "sha256": digest,
                    "qa": {"isolation": {"source_margin_ratio": 0.1}},
                    "attempts": 1,
                }
            ],
            "failures": [],
        },
    )
    artifact = runtime.artifacts.put_file(technical_path, kind="output")
    lease = "studio-test-lease"
    assert runtime.repository.claim_run(run_id, lease)
    stage_run_id, _ = runtime.repository.start_stage(
        run_id,
        "produce",
        "design_batch_produce",
        "8",
        inputs,
        lease_token=lease,
    )
    relative = technical_path.relative_to(workspace).as_posix()
    runtime.repository.complete_stage(
        stage_run_id,
        {"candidate_count": 1},
        [
            (artifact.digest, "design_source_01", relative),
            (artifact.digest, "candidate_technical_01", relative),
        ],
        lease_token=lease,
    )
    runtime.repository.set_run_status(run_id, "completed", lease_token=lease)
    return run_id, digest


def test_studio_creates_lists_and_reads_persistent_batches(
    client: TestClient, monkeypatch
) -> None:
    submit = AsyncMock()
    monkeypatch.setattr(apparel_router.runtime.scheduler, "submit", submit)

    created_response = client.post("/api/v1/atelier/studio/batches", json=_studio_request())

    assert created_response.status_code == 202
    created = created_response.json()
    assert created["recipe_id"] == "design-batch-v1"
    assert created["recipe_version"] == 8
    assert created["status_url"].endswith(created["run_id"])
    submit.assert_awaited_once()

    status_response = client.get(created["status_url"])
    assert status_response.status_code == 200
    status = status_response.json()
    assert status["requested"] == 3
    assert status["studio"]["collection_id"] == "conceptos-2026"

    listed = client.get("/api/v1/atelier/studio/batches").json()
    assert [item["run_id"] for item in listed] == [created["run_id"]]


def test_studio_selects_candidate_without_inferring_human_approvals(
    client: TestClient, tmp_path: Path, monkeypatch
) -> None:
    run_id, digest = _seed_completed_batch(tmp_path)
    submit = AsyncMock()
    monkeypatch.setattr(apparel_router.runtime.scheduler, "submit", submit)
    url = f"/api/v1/atelier/studio/batches/{run_id}/candidates/1/select"

    spoofed = client.post(url, json={"authority": "Reviewer"})
    assert spoofed.status_code == 422

    first_response = client.post(url, json={})

    assert first_response.status_code == 201, first_response.text
    first = first_response.json()
    assert first["deduplicated"] is False
    assert first["source"] == {
        "design_batch_run_id": run_id,
        "candidate_index": 1,
        "sha256": digest,
    }
    assert first["design"]["project_id"] == "brier-playeras"
    assert first["design"]["design_id"].startswith("FORJA-")
    assert first["run"]["parent_run_id"] == run_id
    assert first["run"]["inputs"]["design_batch_source"]["candidate_index"] == 1
    assert first["approvals"] == []
    assert first["run"]["inputs"]["design_batch_source"]["selection_state"] == (
        "selected_for_review"
    )
    submit.assert_awaited_once()

    readiness = client.get(
        f"/api/v1/atelier/designs/brier-playeras/{first['design']['design_id']}/readiness"
    ).json()
    assert readiness["gate_status"] == {}
    assert readiness["missing_gates"] == [
        "reviewer_art_approved",
        "reviewer_technical_approved",
        "commercial_rights",
        "supplier_specification",
        "physical_sample",
    ]

    apparel_router.runtime.repository.set_run_status(
        first["run"]["run_id"],
        "blocked",
        error={"code": "missing_gates", "gates": ["reviewer_direction_approved"]},
    )
    second_response = client.post(url, json={})
    assert second_response.status_code == 201
    second = second_response.json()
    assert second["deduplicated"] is True
    assert second["run"]["run_id"] == first["run"]["run_id"]
    assert second["approvals"] == []
    assert second["run"]["status"] == "blocked"
    assert submit.await_count == 1

    status = client.get(f"/api/v1/atelier/studio/batches/{run_id}").json()
    assert status["candidates"][0]["selection"]["design_id"] == first["design"]["design_id"]
    assert status["candidates"][0]["technical_url"]
    assert "final_url" not in status["candidates"][0]


def test_studio_preserves_imported_original_as_canonical_source(
    client: TestClient, tmp_path: Path, monkeypatch
) -> None:
    runtime = apparel_router.runtime
    runtime.initialize()
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    source = allowed / "original.png"
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.polygon(((54, 58), (128, 24), (202, 58), (180, 218), (76, 218)), fill="black")
    image.save(source)
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    monkeypatch.setenv("FORJA_IMPORT_ROOTS", str(allowed))
    batch, _ = runtime.engine.create_run(
        design_batch_recipe(),
        {
            "brief": "standalone imported insignia",
            "count": 1,
            "product": "black t-shirt",
            "directions": ["clean imported silhouette"],
            "retries": 5,
            "target_width_px": 240,
            "target_height_px": 300,
            "dpi": 100,
            "artwork_maximum_cm": 6.0,
            "background_tolerance": 30,
            "execution_mode": "imported",
            "imported_sources": [
                {"source_path": str(source), "sha256": source_digest}
            ],
        },
        workspace="batches/imported-studio",
        force=True,
    )
    executed = asyncio.run(runtime.engine.execute_run(str(batch["run_id"])))
    assert executed["status"] == "completed"
    candidate = executed["stages"][0]["outputs"]["candidates"][0]
    assert candidate["sha256"] != source_digest

    submit = AsyncMock()
    monkeypatch.setattr(runtime.scheduler, "submit", submit)
    response = client.post(
        f"/api/v1/atelier/studio/batches/{batch['run_id']}/candidates/1/select",
        json={
            "project_id": "imported-project",
            "project_name": "Imported Project",
            "collection_id": "imports",
            "collection_name": "Imports",
            "design_id": "IMP-001",
            "name": "Imported Original",
        },
    )

    assert response.status_code == 201, response.text
    selected = response.json()
    provenance = selected["run"]["inputs"]["design_batch_source"]
    spec = selected["run"]["inputs"]["apparel_spec"]
    assert selected["source"]["sha256"] == source_digest
    assert provenance["execution_mode"] == "imported"
    assert provenance["source_sha256"] == source_digest
    assert provenance["technical_sha256"] == candidate["sha256"]
    assert spec["approved_source_sha256"] == source_digest
    assert selected["approvals"] == []
    metrics = design_metrics(
        runtime.database.path,
        project_id="imported-project",
        design_id="IMP-001",
        version=1,
    )
    assert metrics["identity"]["source_sha256"] == source_digest
    assert metrics["metrics"]["candidate_count"] == 1
    assert metrics["metrics"]["native_candidate_count"] == 0
    assert metrics["metrics"]["imported_candidate_count"] == 1
    assert metrics["metrics"]["gpu_time"] == 0.0
    assert metrics["metrics"]["generation_cost"] == 0.0
