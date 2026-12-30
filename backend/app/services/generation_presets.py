"""Gestor de presets de configuración de generación."""

import re
from pathlib import Path
from typing import Any

from app.persistence.collections import load_collection, ordinal_key, save_collection

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
PRESETS_FILE = DATA_DIR / "generation_presets.json"


def _generate_id(name: str) -> str:
    """Genera un id kebab-case a partir del nombre."""
    base = re.sub(r"[^\w\s-]", "", name).strip().lower()
    base = re.sub(r"[-\s]+", "-", base)
    return base[:32]


def _load_presets() -> list[dict[str, Any]]:
    """Carga los presets desde disco. Re-seedea con lista vacía si el JSON está corrupto."""
    return load_collection(
        PRESETS_FILE,
        'generation_presets',
        default=[],
        key=ordinal_key,
        rewrite_invalid=True,
        write_default_if_absent=True,
    )


def _save_presets(presets: list[dict[str, Any]]) -> None:
    """Persiste la lista de presets en JSON."""
    save_collection(
        PRESETS_FILE,
        'generation_presets',
        presets,
        key=ordinal_key,
    )


def list_presets() -> list[dict[str, Any]]:
    """Devuelve todos los presets de generación guardados."""
    return _load_presets()


def save_preset(name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Guarda un preset de generación. Sobreescribe si el id generado ya existe.

    El parámetro `params` es un dict libre con la configuración completa de generación
    (model, loras, vae, sampler, scheduler, clip_skip, cfg, steps, width, height,
    negative_prompt, etc.).
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Preset name cannot be empty")
    if not isinstance(params, dict) or not params:
        raise ValueError("Preset params must be a non-empty dict")

    presets = _load_presets()
    preset_id = _generate_id(name)

    preset = {
        "id": preset_id,
        "name": name.strip(),
        "params": params,
    }

    # Sobreescribir si ya existe; de lo contrario, agregar al final.
    for idx, existing in enumerate(presets):
        if existing["id"] == preset_id:
            presets[idx] = preset
            break
    else:
        presets.append(preset)

    _save_presets(presets)
    return preset


def delete_preset(preset_id: str) -> bool:
    """Elimina un preset por id. Devuelve True si se eliminó."""
    presets = _load_presets()
    for idx, preset in enumerate(presets):
        if preset["id"] == preset_id:
            presets.pop(idx)
            _save_presets(presets)
            return True
    return False
