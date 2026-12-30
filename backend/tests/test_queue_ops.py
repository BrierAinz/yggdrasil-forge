"""Durable queue priority and ownership tests."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import app.routers.queue as queue_router
from app.application.generation import broker_runtime
from app.services import history


@pytest.fixture
def history_file(monkeypatch, tmp_path):
    path = tmp_path / "data" / "history.json"
    monkeypatch.setattr(history, "_HISTORY_PATH", path)
    return path


def test_generate_priority_front_is_persisted_as_high_priority(
    client: TestClient, history_file
) -> None:
    response = client.post(
        "/api/v1/generate", json={"prompt": "urgente", "priority": "front"}
    )
    assert response.status_code == 202, response.text
    job = broker_runtime.runtime.repository.get_job(response.json()["prompt_id"])
    assert job["priority"] == 100
    assert job["metadata"]["front"] is True


def test_generate_without_priority_uses_normal_broker_priority(
    client: TestClient, history_file
) -> None:
    response = client.post("/api/v1/generate", json={"prompt": "normal"})
    assert response.status_code == 202, response.text
    job = broker_runtime.runtime.repository.get_job(response.json()["prompt_id"])
    assert job["priority"] == 0
    assert job["metadata"]["front"] is False


def test_generate_priority_invalida_es_422(client: TestClient, history_file) -> None:
    before = len(broker_runtime.runtime.repository.list_jobs(limit=500))
    response = client.post(
        "/api/v1/generate", json={"prompt": "x", "priority": "urgente"}
    )
    assert response.status_code == 422
    assert len(broker_runtime.runtime.repository.list_jobs(limit=500)) == before


def test_queue_status_exposes_only_public_broker_ids(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        queue_router,
        "_active_jobs",
        lambda: [
            {"job_id": "queued-id", "status": "queued"},
            {"job_id": "claimed-id", "status": "claimed"},
            {"job_id": "submitted-id", "status": "submitted"},
        ],
    )

    response = client.get("/api/v1/queue")

    assert response.status_code == 200
    assert response.json() == {
        "running": ["claimed-id", "submitted-id"],
        "pending": ["queued-id"],
    }


def test_cancel_all_requests_only_forja_owned_jobs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = [
        {"job_id": "run1", "status": "submitted"},
        {"job_id": "a", "status": "queued"},
        {"job_id": "b", "status": "claimed"},
    ]
    monkeypatch.setattr(queue_router, "_active_jobs", lambda: jobs)
    cancel_all = AsyncMock(return_value=["run1", "a", "b"])
    monkeypatch.setattr(broker_runtime.runtime.broker, "cancel_all", cancel_all)

    response = client.post("/api/v1/queue/cancel-all")

    assert response.status_code == 200
    assert response.json() == {
        "cancelled": ["run1", "a", "b"],
        "interrupted": True,
    }
    cancel_all.assert_awaited_once_with()


def test_cancel_all_without_submitted_job_does_not_report_interrupt(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        queue_router,
        "_active_jobs",
        lambda: [{"job_id": "a", "status": "queued"}],
    )
    cancel_all = AsyncMock(return_value=["a"])
    monkeypatch.setattr(broker_runtime.runtime.broker, "cancel_all", cancel_all)

    response = client.post("/api/v1/queue/cancel-all")

    assert response.json() == {"cancelled": ["a"], "interrupted": False}


def test_cancel_all_empty_queue_is_noop(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue_router, "_active_jobs", lambda: [])
    cancel_all = AsyncMock(return_value=[])
    monkeypatch.setattr(broker_runtime.runtime.broker, "cancel_all", cancel_all)

    response = client.post("/api/v1/queue/cancel-all")

    assert response.json() == {"cancelled": [], "interrupted": False}


def test_cancel_all_not_captured_by_prompt_id_route(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue_router, "_active_jobs", lambda: [])
    monkeypatch.setattr(
        broker_runtime.runtime.broker, "cancel_all", AsyncMock(return_value=[])
    )

    response = client.post("/api/v1/queue/cancel-all")

    assert response.status_code == 200
    assert isinstance(response.json().get("cancelled"), list)


def test_cancel_unknown_broker_job_is_404(client: TestClient) -> None:
    response = client.post("/api/v1/queue/does-not-exist/cancel")
    assert response.status_code == 404
