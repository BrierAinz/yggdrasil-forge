"""Tests del endpoint POST /images/{filename}/upscale."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from app.services import gallery, settings as settings_service


@pytest.fixture(autouse=True)
def _limpiar_cache():
    gallery._META_CACHE.clear()
    yield
    gallery._META_CACHE.clear()


@pytest.fixture
def output_dir(tmp_path, monkeypatch):
    d = tmp_path / "output"
    d.mkdir()
    # Aisla get_output_dir() — sin esto tocaríamos data/comfyui_output real.
    monkeypatch.setattr(settings_service, "get_settings", lambda: {"output_dir": str(d)})
    return d


def _png_con_text_chunks(path: Path, size=(16, 12), prompt="a dragon at dawn") -> None:
    """PNG 16x12 con text chunks "prompt" y "extra" para validar preservación."""
    img = Image.new("RGB", size, "red")
    info = PngInfo()
    info.add_text("prompt", prompt)
    info.add_text("extra", "forja")
    img.save(path, pnginfo=info)


def test_upscale_2x_duplica_dimensiones_y_guarda_en_output_dir(
    client: TestClient, output_dir: Path
):
    _png_con_text_chunks(output_dir / "lobo.png", size=(16, 12))

    res = client.post(
        "/api/v1/images/lobo.png/upscale", json={"factor": 2}
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["filename"] == "lobo_up2x.png"
    assert body["width"] == 32
    assert body["height"] == 24

    dest = output_dir / "lobo_up2x.png"
    assert dest.is_file(), f"El upscale debería existir en {dest}"

    with Image.open(dest) as up_img:
        assert up_img.size == (32, 24)


def test_upscale_preserva_text_chunk_prompt(
    client: TestClient, output_dir: Path
):
    _png_con_text_chunks(output_dir / "gato.png", size=(10, 8), prompt="a fluffy cat")

    res = client.post("/api/v1/images/gato.png/upscale", json={"factor": 2})
    assert res.status_code == 200, res.text

    with Image.open(output_dir / "gato_up2x.png") as up_img:
        chunks = dict(up_img.text or {})
    assert chunks.get("prompt") == "a fluffy cat"
    assert chunks.get("extra") == "forja"


def test_upscale_factor_invalido_devuelve_422(client: TestClient, output_dir: Path):
    _png_con_text_chunks(output_dir / "oso.png")
    res = client.post("/api/v1/images/oso.png/upscale", json={"factor": 5})
    assert res.status_code == 422


def test_upscale_repetido_mismo_factor_devuelve_409(
    client: TestClient, output_dir: Path
):
    _png_con_text_chunks(output_dir / "pajaro.png")

    primer = client.post("/api/v1/images/pajaro.png/upscale", json={"factor": 2})
    assert primer.status_code == 200

    segundo = client.post("/api/v1/images/pajaro.png/upscale", json={"factor": 2})
    assert segundo.status_code == 409
    assert "pajaro_up2x.png" in segundo.json()["detail"]


def test_upscale_traversal_devuelve_404(client: TestClient, output_dir: Path):
    """Anti-traversal: ``..%2F..%2Fapp.png`` no debe apuntar fuera del dir."""
    res = client.post(
        "/api/v1/images/..%2F..%2Fapp.py/upscale", json={"factor": 2}
    )
    # _validate_filename devuelve 400 o resolve_image devuelve None → 404.
    # Lo importante: nunca debe salir 200 ni tocar nada.
    assert res.status_code in (400, 404)
    assert res.status_code != 200


def test_upscale_archivo_inexistente_devuelve_404(client: TestClient, output_dir: Path):
    res = client.post(
        "/api/v1/images/noexiste.png/upscale", json={"factor": 2}
    )
    assert res.status_code == 404


def test_upscale_factor_default_es_2(client: TestClient, output_dir: Path):
    """Sin body o con body vacío, ``factor`` debe caer al default 2."""
    _png_con_text_chunks(output_dir / "zorro.png", size=(20, 10))

    res = client.post("/api/v1/images/zorro.png/upscale", json={})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["filename"] == "zorro_up2x.png"
    assert body["width"] == 40
    assert body["height"] == 20
