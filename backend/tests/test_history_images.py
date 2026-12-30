"""Tests de vinculación de imágenes al historial de generaciones."""

import json
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.services import history
from app.services.comfyui_client import ComfyUIClient, ComfyUIUnavailable


@pytest.fixture
def history_file(monkeypatch, tmp_path):
    """Aísla data/history.json en un directorio temporal por test."""
    path = tmp_path / "data" / "history.json"
    monkeypatch.setattr(history, "_HISTORY_PATH", path)
    return path


def _sembrar_entrada(prompt_id: str = "pid-1") -> None:
    history.append_entry(prompt_id, {"prompt": "un lobo", "steps": 20})


def _comfy_history_con_salidas(*filenames: str) -> dict:
    """History crudo de ComfyUI con una imagen output por filename, más ruido a ignorar."""
    images = [{"filename": f, "subfolder": "", "type": "output"} for f in filenames]
    images.extend([
        {"filename": "preview.png", "subfolder": "", "type": "temp"},
        {"filename": "en_subfolder.png", "subfolder": "clipspace", "type": "output"},
    ])
    return {"pid-1": {"outputs": {"9": {"images": images}}}}


def test_attach_images_agrega_y_persiste(history_file):
    _sembrar_entrada()

    assert history.attach_images("pid-1", ["a.png", "b.png"]) is True

    # Persiste en disco y se refleja al releer.
    data = json.loads(history_file.read_text(encoding="utf-8"))
    assert data[0]["images"] == ["a.png", "b.png"]
    assert history.get_entry("pid-1")["images"] == ["a.png", "b.png"]


def test_attach_images_prompt_inexistente_devuelve_false(history_file):
    _sembrar_entrada()

    assert history.attach_images("no-existe", ["a.png"]) is False
    # No ensucia el archivo con entradas fantasmas.
    data = json.loads(history_file.read_text(encoding="utf-8"))
    assert len(data) == 1
    assert "images" not in data[0]


def test_endpoint_cachea_y_segundo_hit_no_consulta_comfyui(
    client: TestClient, history_file, monkeypatch
):
    _sembrar_entrada()
    mock_get_history = AsyncMock(
        return_value=_comfy_history_con_salidas("forja_00001_.png", "forja_00002_.png")
    )
    monkeypatch.setattr(ComfyUIClient, "get_history", mock_get_history)

    primer = client.get("/api/v1/history/pid-1/images")
    assert primer.status_code == 200
    assert primer.json() == {
        "images": ["forja_00001_.png", "forja_00002_.png"],
        "cached": False,
    }
    assert mock_get_history.await_count == 1

    segundo = client.get("/api/v1/history/pid-1/images")
    assert segundo.status_code == 200
    assert segundo.json() == {
        "images": ["forja_00001_.png", "forja_00002_.png"],
        "cached": True,
    }
    # La segunda llamada se sirvió del caché: ComfyUI se consultó UNA sola vez.
    assert mock_get_history.await_count == 1

    # El caché quedó persistido en el JSON.
    data = json.loads(history_file.read_text(encoding="utf-8"))
    assert data[0]["images"] == ["forja_00001_.png", "forja_00002_.png"]


def test_endpoint_prompt_inexistente_en_comfyui_no_cachea(
    client: TestClient, history_file, monkeypatch
):
    _sembrar_entrada()
    mock_get_history = AsyncMock(return_value={})
    monkeypatch.setattr(ComfyUIClient, "get_history", mock_get_history)

    response = client.get("/api/v1/history/pid-1/images")
    assert response.status_code == 200
    assert response.json() == {"images": [], "cached": False}

    # Sin cachear: la entrada sigue sin campo "images".
    assert history.get_entry("pid-1") is not None
    assert "images" not in history.get_entry("pid-1")


def test_endpoint_entrada_inexistente_devuelve_404(
    client: TestClient, history_file, monkeypatch
):
    mock_get_history = AsyncMock()
    monkeypatch.setattr(ComfyUIClient, "get_history", mock_get_history)

    response = client.get("/api/v1/history/no-existe/images")
    assert response.status_code == 404
    mock_get_history.assert_not_awaited()


def test_endpoint_comfyui_no_disponible_devuelve_503(
    client: TestClient, history_file, monkeypatch
):
    _sembrar_entrada()
    mock_get_history = AsyncMock(side_effect=ComfyUIUnavailable("caído"))
    monkeypatch.setattr(ComfyUIClient, "get_history", mock_get_history)

    response = client.get("/api/v1/history/pid-1/images")
    assert response.status_code == 503


def test_listado_incluye_images_cacheadas(client: TestClient, history_file):
    _sembrar_entrada("pid-1")
    _sembrar_entrada("pid-2")
    history.attach_images("pid-1", ["a.png"])

    response = client.get("/api/v1/history")
    assert response.status_code == 200
    entries = response.json()
    by_id = {e["prompt_id"]: e for e in entries}
    assert by_id["pid-1"]["images"] == ["a.png"]
    assert "images" not in by_id["pid-2"]
