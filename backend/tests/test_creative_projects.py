"""Integración de proyectos creativos con generación, historial y galería."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.services import creative_projects, history
from app.services.generation_engine import GenerationEngine


@pytest.fixture
def project_registry(monkeypatch, tmp_path: Path) -> dict:
    manifest = {
        "schema_version": 1,
        "id": "studio",
        "name": "Studio × Brier Goods",
        "client": "Studio",
        "generation_enabled": True,
        "prompt_policy": {
            "positive_prefix": ["wearable art"],
            "positive_suffix": ["standalone artwork only"],
            "negative_terms": ["t-shirt mockup", "watermark"],
        },
        "workflow": {
            "gates": {
                "concept": ["brief_approved"],
                "production": [
                    "brief_approved",
                    "commercial_rights",
                    "client_approval",
                ],
            }
        },
        "gate_status": {"brief_approved": True},
        "collections": [
            {
                "id": "originales",
                "name": "Originales",
                "rights_status": "original",
                "generation_enabled": True,
                "prompt_policy": {
                    "positive_prefix": ["original collection"],
                    "positive_suffix": ["two-color graphic"],
                    "negative_terms": ["franchise reference"],
                },
                "designs": [
                    {
                        "id": "chispa",
                        "name": "La Portadora de la Chispa",
                        "rights_status": "original",
                        "prompt_policy": {
                            "positive_prefix": ["ember bearer"],
                            "positive_suffix": ["bold silhouette"],
                            "negative_terms": ["tiny details"],
                        },
                        "gate_status": {
                            "commercial_rights": True,
                            "client_approval": True,
                        },
                    }
                ],
            },
            {
                "id": "franquicias",
                "name": "Franquicias pendientes",
                "generation_enabled": False,
                "designs": [{"id": "makima", "name": "Makima"}],
            },
        ],
    }
    path = tmp_path / "forja-project.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("FORJA_PROJECTS_DIR", str(tmp_path))
    return manifest


def test_list_and_get_project(client: TestClient, project_registry: dict):
    response = client.get("/api/v1/projects")
    assert response.status_code == 200
    assert response.json()["projects"] == [
        {
            "id": "studio",
            "name": "Studio × Brier Goods",
            "client": "Studio",
            "status": "active",
            "collections": 2,
            "designs": 2,
        }
    ]

    response = client.get("/api/v1/projects/studio")
    assert response.status_code == 200
    assert response.json()["workflow"] == project_registry["workflow"]


def test_prepare_concept_applies_prompt_policy(client: TestClient, project_registry: dict):
    response = client.post(
        "/api/v1/projects/studio/prepare",
        json={
            "prompt": "a fire-bearing figure",
            "negative_prompt": "blurry",
            "collection_id": "originales",
            "design_id": "chispa",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["prompt"] == (
        "wearable art, original collection, ember bearer, a fire-bearing figure, "
        "standalone artwork only, two-color graphic, bold silhouette"
    )
    assert body["negative_prompt"] == (
        "blurry, t-shirt mockup, watermark, franchise reference, tiny details"
    )
    assert body["project"]["id"] == "studio"
    assert body["project"]["design_id"] == "chispa"


def test_production_fails_closed_when_gates_are_missing(
    client: TestClient, project_registry: dict
):
    response = client.post(
        "/api/v1/projects/studio/prepare",
        json={"prompt": "x", "stage": "production", "collection_id": "originales"},
    )
    assert response.status_code == 409
    readiness = response.json()["detail"]["readiness"]
    assert readiness["ready"] is False
    assert "commercial_rights" in readiness["missing_gates"]
    assert "client_approval" in readiness["missing_gates"]


def test_production_design_can_pass_explicit_manifest_gates(
    client: TestClient, project_registry: dict
):
    response = client.get(
        "/api/v1/projects/studio/readiness",
        params={
            "stage": "production",
            "collection_id": "originales",
            "design_id": "chispa",
        },
    )
    assert response.status_code == 200
    assert response.json()["ready"] is True


def test_tracking_only_collection_cannot_generate(
    client: TestClient, project_registry: dict
):
    response = client.post(
        "/api/v1/projects/studio/prepare",
        json={
            "prompt": "makima variant",
            "collection_id": "franquicias",
            "design_id": "makima",
        },
    )
    assert response.status_code == 409
    assert response.json()["detail"]["readiness"]["missing_gates"][0] == (
        "generation_enabled"
    )


def test_generate_persists_prepared_project_context(
    client: TestClient, project_registry: dict, monkeypatch
):
    from app.routers import generation as generation_router

    class StubEngine:
        kwargs: dict | None = None

        async def generate(self, **kwargs) -> str:
            self.kwargs = kwargs
            return "project-pid"

    stub = StubEngine()
    monkeypatch.setattr(generation_router, "engine", stub)

    response = client.post(
        "/api/v1/generate",
        json={
            "prompt": "a fire-bearing figure",
            "project_id": "studio",
            "collection_id": "originales",
            "design_id": "chispa",
        },
    )
    assert response.status_code == 202, response.text
    assert stub.kwargs is not None
    assert stub.kwargs["prompt"].startswith("wearable art,")
    assert stub.kwargs["project"]["id"] == "studio"
    assert stub.kwargs["project"]["design_id"] == "chispa"
    assert stub.kwargs["project"]["_input_prompt"] == "a fire-bearing figure"


def test_project_history_preserves_raw_and_prepared_prompts_for_safe_reuse(
    client: TestClient,
    project_registry: dict,
):
    response = client.post(
        "/api/v1/generate",
        json={
            "prompt": "a fire-bearing figure",
            "negative_prompt": "blurry",
            "model": "sdxl-base.safetensors",
            "project_id": "studio",
            "collection_id": "originales",
            "design_id": "chispa",
            "project_stage": "concept",
        },
    )
    assert response.status_code == 202, response.text
    prompt_id = response.json()["prompt_id"]
    assert len(prompt_id) == 32

    entry = history.get_entry(prompt_id)
    assert entry is not None
    params = entry["params"]
    assert params["prompt"] == "a fire-bearing figure"
    assert params["negative_prompt"] == "blurry"
    assert params["prepared_prompt"].startswith("wearable art, original collection")
    assert params["prepared_negative_prompt"].startswith("blurry, t-shirt mockup")
    assert params["project_id"] == "studio"
    assert params["collection_id"] == "originales"
    assert params["design_id"] == "chispa"
    assert params["project_stage"] == "concept"
    assert params["project"]["id"] == "studio"
    assert "_input_prompt" not in params["project"]


def test_project_history_reexecution_reapplies_policy_once_and_rechecks_gates(
    client: TestClient,
    project_registry: dict,
):
    request = {
        "prompt": "a fire-bearing figure",
        "negative_prompt": "blurry",
        "model": "sdxl-base.safetensors",
        "project_id": "studio",
        "collection_id": "originales",
        "design_id": "chispa",
        "project_stage": "concept",
    }

    first = client.post("/api/v1/generate", json=request)
    assert first.status_code == 202, first.text
    first_prompt_id = first.json()["prompt_id"]
    first_entry = history.get_entry(first_prompt_id)
    assert first_entry is not None
    first_params = first_entry["params"]

    second = client.post("/api/v1/generate", json=first_params)
    assert second.status_code == 202, second.text
    second_prompt_id = second.json()["prompt_id"]
    assert second_prompt_id != first_prompt_id
    second_entry = history.get_entry(second_prompt_id)
    assert second_entry is not None
    second_params = second_entry["params"]
    assert second_params["prompt"] == request["prompt"]
    assert second_params["prepared_prompt"] == first_params["prepared_prompt"]

    registry_path = Path(os.environ["FORJA_PROJECTS_DIR"]) / "forja-project.json"
    manifest = json.loads(registry_path.read_text(encoding="utf-8"))
    manifest["gate_status"]["brief_approved"] = False
    registry_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    blocked = client.post("/api/v1/generate", json=first_params)
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["readiness"]["missing_gates"] == ["brief_approved"]


def test_agent_generate_accepts_project_context(
    client: TestClient, project_registry: dict, monkeypatch
):
    from app.routers import agent as agent_router
    from app.services import agent_auth

    monkeypatch.setattr(agent_auth, "get_agent_token", lambda: "tok")
    generate_sync = AsyncMock(
        return_value={"prompt_id": "agent-pid", "images": ["a.png"], "status": {}}
    )
    monkeypatch.setattr(GenerationEngine, "generate_sync", generate_sync)
    monkeypatch.setattr(
        agent_router.history,
        "get_entry",
        lambda prompt_id: {"params": {"seed": 7}},
    )

    response = client.post(
        "/api/v1/agent/generate",
        headers={"Authorization": "Bearer tok"},
        json={
            "prompt": "a fire-bearing figure",
            "project_id": "studio",
            "collection_id": "originales",
            "design_id": "chispa",
        },
    )
    assert response.status_code == 200, response.text
    kwargs = generate_sync.await_args.kwargs
    assert kwargs["project"]["id"] == "studio"
    assert kwargs["project"]["collection_id"] == "originales"
    assert kwargs["prompt"].startswith("wearable art,")


def test_history_and_gallery_filter_by_project(
    client: TestClient, project_registry: dict, tmp_path: Path
):
    image = tmp_path / "studio.png"
    image.write_bytes(b"not-a-real-png")
    other = tmp_path / "other.png"
    other.write_bytes(b"not-a-real-png")

    history.append_entry(
        "p-studio",
        {"prompt": "x", "project": {"id": "studio"}},
    )
    history.attach_images("p-studio", [image.name])
    history.append_entry("p-other", {"prompt": "y", "project": {"id": "other"}})
    history.attach_images("p-other", [other.name])

    response = client.get("/api/v1/history", params={"project": "studio"})
    assert response.status_code == 200
    assert [entry["prompt_id"] for entry in response.json()] == ["p-studio"]

    response = client.get("/api/v1/images", params={"project": "studio"})
    assert response.status_code == 200
    assert [entry["filename"] for entry in response.json()] == ["studio.png"]


def test_project_and_character_gallery_filters_are_mutually_exclusive(
    client: TestClient,
):
    response = client.get(
        "/api/v1/images",
        params={"project": "studio", "character": "moonfern"},
    )

    assert response.status_code == 422
    assert "no se pueden combinar" in response.json()["detail"]


def test_image_metadata_exposes_project_history_for_safe_gallery_reuse(
    client: TestClient,
    project_registry: dict,
):
    from app.services import gallery

    output = gallery.get_output_dir()
    output.mkdir(parents=True, exist_ok=True)
    image = output / "project-reuse.png"
    image.write_bytes(b"not-a-real-png")
    params = {
        "prompt": "a fire-bearing figure",
        "negative_prompt": "blurry",
        "prepared_prompt": "wearable art, a fire-bearing figure",
        "prepared_negative_prompt": "blurry, watermark",
        "project_id": "studio",
        "collection_id": "originales",
        "design_id": "chispa",
        "project_stage": "concept",
        "project": {
            "id": "studio",
            "name": "Studio × Brier Goods",
            "stage": "concept",
            "collection_id": "originales",
            "design_id": "chispa",
        },
    }
    history.append_entry("project-metadata", params)
    history.attach_images("project-metadata", [image.name])

    response = client.get(f"/api/v1/images/{image.name}/metadata")
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["history_params"]["prompt"] == "a fire-bearing figure"
    assert body["history_params"]["project_id"] == "studio"
    assert body["history_params"]["project"]["design_id"] == "chispa"


def test_design_without_project_is_rejected(client: TestClient):
    response = client.post(
        "/api/v1/generate",
        json={"prompt": "x", "design_id": "orphan"},
    )
    assert response.status_code == 422
    assert "requieren project_id" in response.json()["detail"]


def test_duplicate_project_ids_fail_closed(monkeypatch, tmp_path: Path):
    manifest = {"id": "dup", "name": "One", "collections": []}
    (tmp_path / "one.forja.json").write_text(json.dumps(manifest), encoding="utf-8")
    manifest["name"] = "Two"
    (tmp_path / "forja-project.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("FORJA_PROJECTS_DIR", str(tmp_path))

    with pytest.raises(creative_projects.ProjectRegistryError, match="duplicado"):
        creative_projects.list_projects()


def test_whitespace_prompt_is_rejected(client: TestClient, project_registry: dict):
    response = client.post(
        "/api/v1/projects/studio/prepare",
        json={"prompt": "   ", "collection_id": "originales"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "prompt no puede estar vacío"


def test_duplicate_collection_ids_fail_closed(monkeypatch, tmp_path: Path):
    manifest = {
        "id": "dup-collection",
        "name": "Duplicado",
        "collections": [
            {"id": "capsula", "name": "Una", "designs": []},
            {"id": "capsula", "name": "Dos", "designs": []},
        ],
    }
    (tmp_path / "forja-project.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("FORJA_PROJECTS_DIR", str(tmp_path))

    with pytest.raises(creative_projects.ProjectRegistryError, match="colección duplicada"):
        creative_projects.list_projects()


def test_duplicate_design_ids_fail_closed(monkeypatch, tmp_path: Path):
    manifest = {
        "id": "dup-design",
        "name": "Duplicado",
        "collections": [
            {
                "id": "uno",
                "name": "Uno",
                "designs": [{"id": "pieza", "name": "Primera"}],
            },
            {
                "id": "dos",
                "name": "Dos",
                "designs": [{"id": "pieza", "name": "Segunda"}],
            },
        ],
    }
    (tmp_path / "forja-project.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("FORJA_PROJECTS_DIR", str(tmp_path))

    with pytest.raises(creative_projects.ProjectRegistryError, match="diseño duplicado"):
        creative_projects.get_project("dup-design")


@pytest.mark.parametrize(
    ("invalid_field", "expected"),
    [
        ({"gate_status": {"approved": "yes"}}, "gate_status"),
        ({"prompt_policy": {"negative_terms": ["ok", ""]}}, "negative_terms"),
        ({"generation_enabled": "yes"}, "generation_enabled"),
    ],
)
def test_invalid_nested_scope_fails_closed(
    monkeypatch,
    tmp_path: Path,
    invalid_field: dict,
    expected: str,
):
    collection = {"id": "capsula", "name": "Cápsula", "designs": []}
    collection.update(invalid_field)
    manifest = {
        "id": "invalid-scope",
        "name": "Inválido",
        "collections": [collection],
    }
    (tmp_path / "forja-project.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    monkeypatch.setenv("FORJA_PROJECTS_DIR", str(tmp_path))

    with pytest.raises(creative_projects.ProjectRegistryError, match=expected):
        creative_projects.list_projects()
