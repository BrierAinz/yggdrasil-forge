"""Persistencia y validación de settings de Yggdrasil Forge."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.persistence.database import Database
from app.persistence.documents import DocumentRepository
from app.persistence.legacy import JsonValue, import_json_if_changed, write_json_mirror
from app.persistence.paths import database_path


SETTINGS_FILENAME = "settings.json"

DEFAULTS: dict[str, Any] = {
    "comfyui_url": None,
    "output_dir": None,
    "vram_tier": "12gb",
}

KNOWN_KEYS = set(DEFAULTS.keys())
VRAM_TIERS = {"4gb", "8gb", "12gb", "24gb"}


def _settings_path() -> Path:
    project_root = Path(__file__).resolve().parents[3]
    return project_root / "data" / SETTINGS_FILENAME


def get_settings() -> dict[str, Any]:
    """Devuelve los settings mergeados con los defaults, tolerando archivo ausente/corrupto."""
    settings = dict(DEFAULTS)
    path = _settings_path()
    database = Database(database_path(path))
    repository = DocumentRepository(database, 'settings')

    def accept(raw: Any) -> JsonValue | None:
        return raw if isinstance(raw, dict) else None

    def persist(value: JsonValue) -> None:
        if not isinstance(value, dict):
            raise TypeError('expected a JSON object')
        repository.replace_all([value], lambda _item, _index: 'settings')

    import_json_if_changed(database, path, 'settings', accept, persist)
    stored = repository.get('settings')
    if stored is not None:
        for key in KNOWN_KEYS:
            if key in stored:
                settings[key] = stored[key]
    return settings


def update_settings(partial: dict[str, Any]) -> dict[str, Any]:
    """Actualiza solo claves conocidas, valida valores y guarda el archivo."""
    if not isinstance(partial, dict):
        raise ValueError("El body debe ser un objeto JSON")

    current = get_settings()
    updates = {}

    for key, value in partial.items():
        if key not in KNOWN_KEYS:
            continue
        if key == "comfyui_url":
            if value is not None:
                if not isinstance(value, str) or not value.startswith(("http://", "https://")):
                    raise ValueError(f"comfyui_url debe ser http:// o https:// o null, recibido: {value!r}")
        elif key == "output_dir":
            if value is not None and not isinstance(value, str):
                raise ValueError(f"output_dir debe ser string o null, recibido: {type(value).__name__}")
        elif key == "vram_tier":
            if value not in VRAM_TIERS:
                raise ValueError(f"vram_tier debe ser uno de {sorted(VRAM_TIERS)}, recibido: {value!r}")
        updates[key] = value

    current.update(updates)
    path = _settings_path()
    database = Database(database_path(path))
    DocumentRepository(database, 'settings').replace_all(
        [current], lambda _item, _index: 'settings'
    )
    write_json_mirror(database, path, 'settings', current)
    return current
