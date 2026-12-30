"""Tests de búsqueda por metadata en la galería."""

from pathlib import Path

import pytest
from PIL import Image

from app.services import gallery, settings as settings_service
from tests.test_image_metadata import _png_con_workflow


@pytest.fixture(autouse=True)
def _limpiar_cache():
    gallery._META_CACHE.clear()
    yield
    gallery._META_CACHE.clear()


@pytest.fixture
def output_dir(tmp_path, monkeypatch):
    d = tmp_path / "output"
    d.mkdir()
    # Forzamos get_output_dir() a usar este directorio
    monkeypatch.setattr(settings_service, "get_settings", lambda: {"output_dir": str(d)})
    return d


def _png_plano(path: Path) -> None:
    Image.new("RGB", (8, 8), "blue").save(path)


def _wf_con_prompt(texto: str) -> dict:
    return {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "SOL-ILv1.safetensors"},
        },
        "2": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": texto},
            "_meta": {"title": "Positive Prompt"},
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": "borroso"},
            "_meta": {"title": "Negative Prompt"},
        },
        "4": {
            "class_type": "KSampler",
            "inputs": {
                "seed": 7,
                "steps": 20,
                "cfg": 6.0,
                "sampler_name": "dpmpp_2m",
                "scheduler": "karras",
            },
        },
    }


def test_busca_por_palabra_del_prompt(output_dir):
    wf1 = _wf_con_prompt("un lobo en el bosque")
    wf2 = _wf_con_prompt("un dragón en el cielo")
    _png_con_workflow(output_dir / "lobo.png", wf1)
    _png_con_workflow(output_dir / "dragon.png", wf2)

    resultados = gallery.search_images("lobo")
    assert len(resultados) == 1
    assert resultados[0]["filename"] == "lobo.png"


def test_busqueda_sin_match_devuelve_vacio(output_dir):
    wf = _wf_con_prompt("un lobo en el bosque")
    _png_con_workflow(output_dir / "lobo.png", wf)

    assert gallery.search_images("astronauta") == []


def test_query_vacia_devuelve_todo(output_dir):
    wf1 = _wf_con_prompt("un lobo en el bosque")
    wf2 = _wf_con_prompt("un dragón en el cielo")
    _png_con_workflow(output_dir / "lobo.png", wf1)
    _png_con_workflow(output_dir / "dragon.png", wf2)

    resultados = gallery.search_images("")
    assert len(resultados) == 2


def test_png_sin_metadata_no_revienta_busqueda(output_dir):
    wf = _wf_con_prompt("un lobo en el bosque")
    _png_con_workflow(output_dir / "lobo.png", wf)
    _png_plano(output_dir / "plano.png")

    resultados = gallery.search_images("lobo")
    assert len(resultados) == 1
    assert resultados[0]["filename"] == "lobo.png"
