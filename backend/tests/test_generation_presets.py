import uuid

from fastapi.testclient import TestClient

from app.services import generation_presets as presets_service


def test_list_presets_initially_empty(client: TestClient, monkeypatch, tmp_path):
    presets_file = tmp_path / "generation_presets.json"
    monkeypatch.setattr(presets_service, "PRESETS_FILE", presets_file)
    presets_service._save_presets([])

    response = client.get("/api/v1/generation-presets")
    assert response.status_code == 200
    data = response.json()
    assert "presets" in data
    assert data["presets"] == []


def test_create_and_list_preset(client: TestClient, monkeypatch, tmp_path):
    presets_file = tmp_path / "generation_presets.json"
    monkeypatch.setattr(presets_service, "PRESETS_FILE", presets_file)
    presets_service._save_presets([])

    unique = f"test-preset-{uuid.uuid4().hex[:8]}"
    params = {
        "model": "SDXL",
        "loras": ["lora1"],
        "vae": "vae-ft-mse",
        "sampler": "euler_ancestral",
        "scheduler": "karras",
        "clip_skip": 2,
        "cfg": 7.5,
        "steps": 30,
        "width": 1024,
        "height": 1024,
        "negative_prompt": "low quality",
    }

    create_resp = client.post(
        "/api/v1/generation-presets",
        json={"name": unique, "params": params},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["name"] == unique
    assert created["params"] == params
    preset_id = created["id"]

    list_resp = client.get("/api/v1/generation-presets")
    assert list_resp.status_code == 200
    assert any(p["id"] == preset_id for p in list_resp.json()["presets"])


def test_overwrite_preset_same_name(client: TestClient, monkeypatch, tmp_path):
    presets_file = tmp_path / "generation_presets.json"
    monkeypatch.setattr(presets_service, "PRESETS_FILE", presets_file)
    presets_service._save_presets([])

    name = f"overwrite-preset-{uuid.uuid4().hex[:8]}"
    first_params = {"model": "A"}
    second_params = {"model": "B"}

    first_resp = client.post(
        "/api/v1/generation-presets",
        json={"name": name, "params": first_params},
    )
    assert first_resp.status_code == 201
    first_id = first_resp.json()["id"]

    second_resp = client.post(
        "/api/v1/generation-presets",
        json={"name": name, "params": second_params},
    )
    assert second_resp.status_code == 201
    assert second_resp.json()["id"] == first_id
    assert second_resp.json()["params"] == second_params

    list_resp = client.get("/api/v1/generation-presets")
    assert list_resp.status_code == 200
    assert len(list_resp.json()["presets"]) == 1


def test_delete_existing_and_nonexistent_preset(client: TestClient, monkeypatch, tmp_path):
    presets_file = tmp_path / "generation_presets.json"
    monkeypatch.setattr(presets_service, "PRESETS_FILE", presets_file)
    presets_service._save_presets([])

    unique = f"delete-preset-{uuid.uuid4().hex[:8]}"
    create_resp = client.post(
        "/api/v1/generation-presets",
        json={"name": unique, "params": {"model": "SD1.5"}},
    )
    assert create_resp.status_code == 201
    preset_id = create_resp.json()["id"]

    del_resp = client.delete(f"/api/v1/generation-presets/{preset_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] == preset_id

    missing_resp = client.delete(f"/api/v1/generation-presets/{preset_id}")
    assert missing_resp.status_code == 404


def test_create_preset_empty_name_returns_422(client: TestClient):
    response = client.post(
        "/api/v1/generation-presets",
        json={"name": "", "params": {"model": "x"}},
    )
    assert response.status_code == 422


def test_create_preset_empty_params_returns_422(client: TestClient):
    response = client.post(
        "/api/v1/generation-presets",
        json={"name": "valid-name", "params": {}},
    )
    assert response.status_code == 422
