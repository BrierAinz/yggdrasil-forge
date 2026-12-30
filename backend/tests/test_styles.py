import uuid

from fastapi.testclient import TestClient


def test_list_styles_returns_eight_builtins(client: TestClient):
    response = client.get("/api/v1/styles")
    assert response.status_code == 200
    data = response.json()
    assert "styles" in data
    builtins = [s for s in data["styles"] if s.get("builtin")]
    assert len(builtins) == 8


def test_create_and_delete_custom_style(client: TestClient):
    unique = f"test-style-{uuid.uuid4().hex[:8]}"
    payload = {
        "name": unique,
        "positive_suffix": "test positive suffix",
        "negative": "test negative",
        "description": "Created during backend test",
    }

    create_resp = client.post("/api/v1/styles", json=payload)
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["name"] == unique
    assert created["builtin"] is False
    style_id = created["id"]

    dup_resp = client.post("/api/v1/styles", json=payload)
    assert dup_resp.status_code == 409

    del_resp = client.delete(f"/api/v1/styles/{style_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] == style_id


def test_delete_builtin_style_forbidden(client: TestClient):
    response = client.delete("/api/v1/styles/cinematic")
    assert response.status_code == 403


def test_create_style_empty_name_returns_422(client: TestClient):
    response = client.post(
        "/api/v1/styles",
        json={
            "name": "",
            "positive_suffix": "something",
        },
    )
    assert response.status_code == 422
