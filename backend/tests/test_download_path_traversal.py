"""Regresión: path traversal en el filename de descarga de modelos.

`start_download` usaba el `filename` (del cliente o derivado de la URL) directo
en `target_dir / filename`. Un valor como "../../evil" resolvía FUERA del
directorio de modelos → escritura de archivos en una ubicación arbitraria del
disco. Ahora se rechaza con ValueError (el router lo convierte en 400).
"""

from __future__ import annotations

import pytest

from app.services import model_manager


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "filename",
    ["../../evil.txt", "..\\..\\evil", "a/b/c.txt", "sub/dir/x.safetensors", "..", "."],
)
async def test_filename_con_ruta_se_rechaza(filename):
    with pytest.raises(ValueError, match="filename"):
        await model_manager.start_download(
            "https://example.com/x", "lora", filename=filename
        )


@pytest.mark.asyncio
async def test_filename_simple_se_acepta(monkeypatch):
    # Evitamos la descarga real: _run_download se reemplaza por un no-op.
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(model_manager, "_run_download", _noop)

    rec = await model_manager.start_download(
        "https://example.com/modelo.safetensors", "lora"
    )

    assert rec["filename"] == "modelo.safetensors"
    assert rec["status"] == "downloading"
