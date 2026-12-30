"""Dedup de descargas concurrentes del mismo modelo.

Dos ``start_download`` del mismo destino (kind + filename) mientras una está en
curso escribirían el mismo ``.part`` en paralelo y lo corromperían. Ahora la
segunda devuelve el record de la primera (idempotente).
"""

from __future__ import annotations

import pytest

from app.services import model_manager


@pytest.fixture(autouse=True)
def _limpiar_downloads(monkeypatch):
    model_manager._DOWNLOADS.clear()
    # Evita la descarga real: _run_download no hace nada (deja status
    # 'downloading', que es justo lo que simula "en curso").
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(model_manager, "_run_download", _noop)
    yield
    model_manager._DOWNLOADS.clear()


@pytest.mark.asyncio
async def test_misma_descarga_en_curso_devuelve_el_mismo_record():
    r1 = await model_manager.start_download("https://x/m.safetensors", "lora")
    r2 = await model_manager.start_download("https://x/m.safetensors", "lora")

    assert r1["download_id"] == r2["download_id"]  # idempotente
    assert len(model_manager._DOWNLOADS) == 1  # no se creó una segunda tarea


@pytest.mark.asyncio
async def test_destinos_distintos_son_descargas_separadas():
    r1 = await model_manager.start_download("https://x/a.safetensors", "lora")
    r2 = await model_manager.start_download("https://x/b.safetensors", "lora")
    # Mismo filename pero distinto kind también es otro destino.
    r3 = await model_manager.start_download("https://x/a.safetensors", "vae")

    ids = {r1["download_id"], r2["download_id"], r3["download_id"]}
    assert len(ids) == 3


@pytest.mark.asyncio
async def test_tras_completar_una_nueva_arranca_fresca():
    r1 = await model_manager.start_download("https://x/m.safetensors", "lora")
    # Simula que terminó.
    r1["status"] = "completed"

    r2 = await model_manager.start_download("https://x/m.safetensors", "lora")

    assert r2["download_id"] != r1["download_id"]
    assert len(model_manager._DOWNLOADS) == 2
