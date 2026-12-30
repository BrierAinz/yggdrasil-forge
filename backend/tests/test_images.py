from pathlib import Path

from fastapi.testclient import TestClient


def test_list_images_empty(client: TestClient, tmp_path: Path):
    response = client.get("/api/v1/images")
    assert response.status_code == 200
    assert response.json() == []


def test_list_images_dummy_png(client: TestClient, tmp_path: Path):
    dummy = tmp_path / "dummy.png"
    dummy.write_bytes(b"\x89PNG\r\n\x1a\n")

    response = client.get("/api/v1/images")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["filename"] == "dummy.png"


def test_get_image_path_traversal_rejected(client: TestClient):
    response = client.get("/api/v1/images/..%2Fx")
    assert response.status_code in (400, 404)
    assert response.status_code != 200


def test_get_image_not_found(client: TestClient):
    response = client.get("/api/v1/images/noexiste.png")
    assert response.status_code == 404
