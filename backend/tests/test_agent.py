"""Tests de la API de agentes (generación síncrona con token local)."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.services.agent_auth import require_agent_token
from app.services.comfyui_client import ComfyUIUnavailable, ComfyUIValidationError
from app.services.generation_engine import GenerationEngine

TOKEN = "tok"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def agent_token(monkeypatch):
    """Simula un token de agente configurado (sin tocar env ni disco real)."""
    from app.services import agent_auth

    monkeypatch.setattr(agent_auth, "get_agent_token", lambda: TOKEN)
    return TOKEN


@pytest.fixture
def no_agent_token(monkeypatch):
    """Simula la API sin configurar (fail-closed)."""
    from app.services import agent_auth

    monkeypatch.setattr(agent_auth, "get_agent_token", lambda: None)


def _mock_generate_sync(monkeypatch, return_value=None, side_effect=None):
    mock = AsyncMock(return_value=return_value, side_effect=side_effect)
    monkeypatch.setattr(GenerationEngine, "generate_sync", mock)
    return mock


class TestAgentAuth:
    def test_generate_503_sin_token_configurado(self, client: TestClient, no_agent_token):
        response = client.post("/api/v1/agent/generate", json={"prompt": "un lobo"})
        assert response.status_code == 503
        assert "no configurada" in response.json()["detail"]

    def test_health_503_sin_token_configurado(self, client: TestClient, no_agent_token):
        response = client.get("/api/v1/agent/health")
        assert response.status_code == 503

    def test_generate_401_sin_header(self, client: TestClient, agent_token):
        response = client.post("/api/v1/agent/generate", json={"prompt": "un lobo"})
        assert response.status_code == 401
        assert response.json()["detail"] == "Token de agente inválido o ausente"

    def test_generate_401_token_incorrecto(self, client: TestClient, agent_token):
        response = client.post(
            "/api/v1/agent/generate",
            json={"prompt": "un lobo"},
            headers={"Authorization": "Bearer no-es"},
        )
        assert response.status_code == 401

    def test_health_401_sin_token(self, client: TestClient, agent_token):
        response = client.get("/api/v1/agent/health")
        assert response.status_code == 401

    def test_dependencia_acepta_ambos_esquemas(self, client: TestClient, agent_token):
        """La dependencia extrae el token de Bearer (case-insensitive) o X-Forja-Token."""
        assert require_agent_token.__name__ == "require_agent_token"
        response = client.get("/api/v1/agent/health", headers={"Authorization": "bearer tok"})
        assert response.status_code == 200
        response = client.get("/api/v1/agent/health", headers={"X-Forja-Token": "tok"})
        assert response.status_code == 200


class TestAgentGenerate:
    def test_happy_path_con_bearer(self, client: TestClient, agent_token, monkeypatch):
        _mock_generate_sync(
            monkeypatch,
            return_value={"prompt_id": "pid-1", "images": ["a.png"], "status": {}},
        )
        from app.routers import agent as agent_router

        monkeypatch.setattr(
            agent_router.history,
            "get_entry",
            lambda prompt_id: {"prompt_id": prompt_id, "params": {"seed": 42}},
        )

        response = client.post(
            "/api/v1/agent/generate",
            json={"prompt": "un lobo", "steps": 10},
            headers=AUTH,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["prompt_id"] == "pid-1"
        assert body["images"] == ["a.png"]
        assert body["image_urls"] == ["/api/v1/images/a.png"]
        assert body["seed"] == 42
        assert body["elapsed_s"] >= 0

    def test_happy_path_con_x_forja_token(self, client: TestClient, agent_token, monkeypatch):
        _mock_generate_sync(
            monkeypatch,
            return_value={"prompt_id": "pid-2", "images": ["b.png"], "status": {}},
        )
        from app.routers import agent as agent_router

        monkeypatch.setattr(agent_router.history, "get_entry", lambda prompt_id: None)

        response = client.post(
            "/api/v1/agent/generate",
            json={"prompt": "un lobo"},
            headers={"X-Forja-Token": TOKEN},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["images"] == ["b.png"]
        assert body["image_urls"] == ["/api/v1/images/b.png"]
        assert body["seed"] is None

    def test_timeout_devuelve_504(self, client: TestClient, agent_token, monkeypatch):
        _mock_generate_sync(
            monkeypatch,
            side_effect=TimeoutError("timeout esperando el resultado de pid-1"),
        )
        response = client.post(
            "/api/v1/agent/generate",
            json={"prompt": "un lobo", "timeout": 5},
            headers=AUTH,
        )
        assert response.status_code == 504
        assert response.json()["detail"] == "timeout esperando la generación"

    def test_comfyui_no_disponible_devuelve_503(self, client: TestClient, agent_token, monkeypatch):
        _mock_generate_sync(monkeypatch, side_effect=ComfyUIUnavailable("caído"))
        response = client.post(
            "/api/v1/agent/generate",
            json={"prompt": "un lobo"},
            headers=AUTH,
        )
        assert response.status_code == 503
        assert response.json()["detail"] == "ComfyUI no disponible"

    def test_validation_error_devuelve_422(self, client: TestClient, agent_token, monkeypatch):
        _mock_generate_sync(
            monkeypatch,
            side_effect=ComfyUIValidationError("workflow inválido"),
        )
        response = client.post(
            "/api/v1/agent/generate",
            json={"prompt": "un lobo"},
            headers=AUTH,
        )
        assert response.status_code == 422
        assert response.json()["detail"] == "workflow inválido"

    def test_value_error_devuelve_422(self, client: TestClient, agent_token, monkeypatch):
        _mock_generate_sync(monkeypatch, side_effect=ValueError("demasiadas señales"))
        response = client.post(
            "/api/v1/agent/generate",
            json={"prompt": "un lobo"},
            headers=AUTH,
        )
        assert response.status_code == 422
        assert response.json()["detail"] == "demasiadas señales"


class TestAgentDesignBatch:
    def test_crea_lote_persistente_y_expone_estado(
        self, client: TestClient, agent_token, monkeypatch
    ):
        from app.routers import agent as agent_router

        submit = AsyncMock()
        monkeypatch.setattr(agent_router.runtime.scheduler, "submit", submit)
        response = client.post(
            "/api/v1/agent/design-batches",
            json={
                "brief": "an original frost wolf emblem",
                "count": 10,
                "product": "black t-shirt",
            },
            headers=AUTH,
        )
        assert response.status_code == 202
        created = response.json()
        assert created["status"] == "queued"
        assert created["recipe_id"] == "design-batch-v1"
        assert created["recipe_version"] == 8
        assert created["status_url"].endswith(created["run_id"])
        submit.assert_awaited_once()

        status = client.get(created["status_url"], headers=AUTH)
        assert status.status_code == 200
        body = status.json()
        assert body["brief"] == "an original frost wolf emblem"
        assert body["recipe_id"] == "design-batch-v1"
        assert body["recipe_version"] == 8
        assert body["requested"] == 10
        assert body["completed"] == 0
        assert body["candidates"] == []

    def test_lote_exige_token(self, client: TestClient, agent_token):
        response = client.post(
            "/api/v1/agent/design-batches",
            json={"brief": "an original frost wolf emblem"},
        )
        assert response.status_code == 401

    def test_estado_desconocido_devuelve_404(self, client: TestClient, agent_token):
        response = client.get("/api/v1/agent/design-batches/" + "f" * 32, headers=AUTH)
        assert response.status_code == 404


class TestAgentHealth:
    def test_health_200_con_token(self, client: TestClient, agent_token):
        response = client.get("/api/v1/agent/health", headers=AUTH)
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["agent_api"] is True
        assert "comfyui_url" in body


class TestAgentCapabilities:
    def test_capabilities_sin_token_declara_auth_no_requerida(
        self, client: TestClient, no_agent_token
    ):
        response = client.get("/api/v1/agent/capabilities")
        assert response.status_code == 200
        body = response.json()
        assert body["service"] == "forja-agent-api"
        assert body["version"] == "1"
        assert body["auth"]["required"] is False
        assert "Authorization: Bearer <token>" in body["auth"]["schemes"]
        assert "X-Forja-Token: <token>" in body["auth"]["schemes"]
        assert "POST /api/v1/agent/generate" in body["endpoints"]
        assert "POST /api/v1/agent/design-batches" in body["endpoints"]

    def test_capabilities_con_token_declara_auth_requerida(self, client: TestClient, agent_token):
        response = client.get("/api/v1/agent/capabilities")
        assert response.status_code == 200
        assert response.json()["auth"]["required"] is True
