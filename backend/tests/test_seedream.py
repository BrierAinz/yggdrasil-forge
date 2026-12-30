"""Tests de la generación cloud Seedream (sin red real)."""

import asyncio
import json

import pytest
from PIL import Image

from app.services import seedream
from app.services.image_metadata import extraer_metadata


def _png_bytes() -> bytes:
    import io

    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "purple").save(buf, format="PNG")
    return buf.getvalue()


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, content=b""):
        self.status_code = status_code
        self._payload = payload or {}
        self.content = content

    def json(self):
        return self._payload


class _FakeClient:
    """Simula httpx.AsyncClient: post → API, get → descarga de la imagen."""

    def __init__(self, post_response, get_response):
        self._post = post_response
        self._get = get_response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, *a, **kw):
        return self._post

    async def get(self, *a, **kw):
        return self._get


@pytest.fixture()
def salida(tmp_path, monkeypatch):
    monkeypatch.setattr(seedream.gallery, "get_output_dir", lambda: tmp_path)
    monkeypatch.setenv("ARK_API_KEY", "clave-de-prueba")
    return tmp_path


def _con_api_ok(monkeypatch):
    post = _FakeResponse(200, {"data": [{"url": "https://fake/img.png"}]})
    get = _FakeResponse(200, content=_png_bytes())
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, get)
    )


def test_genera_guarda_con_chunk_forja_y_numera(salida, monkeypatch):
    _con_api_ok(monkeypatch)
    f1 = asyncio.run(seedream.generate_cloud("un dragón", size="2k"))
    f2 = asyncio.run(seedream.generate_cloud("otro dragón", size="2k"))

    assert f1 == "Forja_seedream_00001_.png"
    assert f2 == "Forja_seedream_00002_.png"
    with Image.open(salida / f1) as img:
        data = json.loads(img.text["forja"])
    assert data["prompt"] == "un dragón"
    assert data["source"] == "seedream-5.0"


def test_extraer_metadata_lee_chunk_forja(salida, monkeypatch):
    _con_api_ok(monkeypatch)
    f1 = asyncio.run(seedream.generate_cloud("paisaje nevado", size="2k"))
    meta = extraer_metadata(salida / f1)
    assert meta is not None
    assert meta["prompt"] == "paisaje nevado"
    assert meta["source"] == "seedream"
    assert meta["model"] == "seedream-5.0 (cloud)"
    assert meta["width"] == 16


def test_size_invalido(salida):
    with pytest.raises(ValueError):
        asyncio.run(seedream.generate_cloud("x", size="1k"))


def test_sin_api_key(monkeypatch, tmp_path):
    monkeypatch.setattr(seedream.gallery, "get_output_dir", lambda: tmp_path)
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    with pytest.raises(seedream.SeedreamUnavailable):
        asyncio.run(seedream.generate_cloud("x"))


def test_error_de_api_se_propaga(salida, monkeypatch):
    post = _FakeResponse(200, {"error": {"code": "X", "message": "sin crédito"}})
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, _FakeResponse())
    )
    with pytest.raises(seedream.SeedreamError, match="sin crédito"):
        asyncio.run(seedream.generate_cloud("x"))


def test_endpoint_registra_historial(salida, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.services import history as history_service

    _con_api_ok(monkeypatch)
    monkeypatch.setattr(
        history_service, "_HISTORY_PATH", tmp_path / "history.json", raising=False
    )

    client = TestClient(app)
    res = client.post(
        "/api/v1/generate/cloud", json={"prompt": "castillo flotante", "size": "2k"}
    )
    assert res.status_code == 201
    body = res.json()
    assert body["filename"].startswith("Forja_seedream_")
    assert body["prompt_id"].startswith("seedream-")

    entrada = history_service.get_entry(body["prompt_id"])
    assert entrada is not None
    assert entrada["params"]["mode"] == "cloud-seedream"
    assert entrada["images"] == [body["filename"]]
