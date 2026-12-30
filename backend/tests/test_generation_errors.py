import time

import pytest
from fastapi.testclient import TestClient

from app.application.generation import broker_runtime
from app.services.comfyui_client import ComfyUIUnavailable, ComfyUIValidationError


@pytest.mark.parametrize(
    "exception_cls,expected_code",
    [
        (ComfyUIUnavailable, "unavailable"),
        (ComfyUIValidationError, "validation"),
    ],
)
def test_generate_accepts_durable_job_and_persists_submit_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    exception_cls,
    expected_code: str,
) -> None:
    class FakeClient:
        async def get_queue(self):
            return {"queue_running": [], "queue_pending": []}

        async def submit_workflow(self, *_args, **_kwargs):
            if exception_cls is ComfyUIValidationError:
                raise ComfyUIValidationError("workflow inválido")
            raise ComfyUIUnavailable("ComfyUI no responde")

        async def get_history(self, _prompt_id):
            return {}

        async def cancel_pending(self, _prompt_id):
            return None

        async def interrupt(self):
            return None

    monkeypatch.setattr(
        broker_runtime.runtime.broker,
        "client_factory",
        FakeClient,
    )

    response = client.post(
        "/api/v1/generate",
        json={
            "prompt": "a test prompt",
            "negative_prompt": "",
            "width": 512,
            "height": 512,
            "steps": 10,
            "cfg": 7.0,
        },
    )

    assert response.status_code == 202
    prompt_id = response.json()["prompt_id"]
    deadline = time.monotonic() + 2.0
    while True:
        job = broker_runtime.runtime.repository.get_job(prompt_id)
        if job["status"] == "failed":
            break
        if time.monotonic() >= deadline:
            raise AssertionError(f"broker job stayed in {job['status']}")
        time.sleep(0.01)
    assert job["error"]["code"] == expected_code


def test_progress_websocket_reports_durable_queue_then_terminal_cancel(
    client: TestClient,
) -> None:
    repository = broker_runtime.runtime.repository
    lease = repository.acquire_gpu_lease(
        resource_name="gpu:0",
        owner_kind="test",
        owner_id="hold-websocket-queue",
        ttl_seconds=30,
    )
    assert lease is not None
    job = repository.create_job(
        workflow={"1": {"class_type": "TestNode", "inputs": {}}},
        source="test:websocket",
        timeout_seconds=30,
    )
    try:
        with client.websocket_connect(f"/api/v1/generate/{job['job_id']}/ws") as socket:
            queued = socket.receive_json()
            assert queued["type"] == "queued"
            assert "broker durable" in queued["message"]

            repository.request_cancel(job["job_id"])
            terminal = socket.receive_json()
            assert terminal["type"] == "error"
            assert terminal["message"] == "Generación cancelada"
    finally:
        state = repository.gpu_lease_state("gpu:0")
        if state is not None and state["active"]:
            repository.release_gpu_lease(lease)


def test_get_status_con_prompt_id_no_url_safe_da_422(client: TestClient):
    response = client.get("/api/v1/generate/%00")

    assert response.status_code == 422, response.text
    assert "prompt_id" in response.text


def test_get_status_con_prompt_id_normal_no_cambia(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeClient:
        async def get_history(self, _prompt_id):
            raise ComfyUIUnavailable("ComfyUI no responde")

    monkeypatch.setattr(
        broker_runtime.runtime.broker,
        "client_factory",
        FakeClient,
    )

    assert client.get("/api/v1/generate/abc-123").status_code == 503
