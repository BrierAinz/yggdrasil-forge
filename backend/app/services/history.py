"""Historial local de generaciones enviadas a ComfyUI."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

from app.persistence.database import Database
from app.persistence.history_repository import HistoryRepository
from app.persistence.legacy import JsonValue, import_json_if_changed, write_json_mirror
from app.persistence.paths import database_path


_HISTORY_PATH = Path(__file__).resolve().parents[3] / 'data' / 'history.json'


def _sanear_no_finitos(obj: Any) -> Any:
    """Reemplaza floats no-finitos (inf/-inf/NaN) por None, recursivamente.

    ``json.loads`` acepta ``Infinity``/``NaN`` al leer, pero el JSONResponse
    de FastAPI los rechaza al serializar → una sola entrada vieja del
    historial (un ``cfg`` inf guardado antes de la validación de floats)
    tumbaba el endpoint /history ENTERO con 500. Se detectó mirando la app.
    """
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _sanear_no_finitos(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanear_no_finitos(v) for v in obj]
    return obj


def _ensure_data_dir() -> None:
    _HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)


def _repository() -> tuple[Database, HistoryRepository]:
    database = Database(database_path(_HISTORY_PATH))
    return database, HistoryRepository(database)


def _accept_history(raw: Any) -> JsonValue | None:
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        return None
    return raw


def _sync_history() -> HistoryRepository:
    database, repository = _repository()

    def persist(value: JsonValue) -> None:
        if not isinstance(value, list):
            raise TypeError('expected a JSON list')
        repository.replace_all(value)

    import_json_if_changed(
        database,
        _HISTORY_PATH,
        'history',
        _accept_history,
        persist,
    )
    return repository


def _mirror_history(database: Database, repository: HistoryRepository) -> None:
    entries = cast(list[dict[str, Any]], _sanear_no_finitos(repository.all()))
    write_json_mirror(database, _HISTORY_PATH, 'history', entries)


def _load_entries() -> list[dict[str, Any]]:
    return _sync_history().all()


def _save_entries(entries: list[dict[str, Any]]) -> None:
    _ensure_data_dir()
    database, repository = _repository()
    repository.replace_all(entries)
    _mirror_history(database, repository)


def append_entry(prompt_id: str, params: dict[str, Any], group_id: str | None = None) -> None:
    """Agrega una entrada al historial de generaciones.

    ``group_id`` vincula las variaciones de un mismo lote (grilla comparativa);
    solo se persiste cuando viene informado.
    """
    entry: dict[str, Any] = {
        'prompt_id': prompt_id,
        'params': params,
        'created_iso': datetime.now(timezone.utc).isoformat(),
    }
    if group_id is not None:
        entry['group_id'] = group_id
    repository = _sync_history()
    repository.append(entry)
    _mirror_history(repository.database, repository)


def get_entry(prompt_id: str) -> dict[str, Any] | None:
    """Devuelve la entrada del historial para un prompt_id, o None si no existe."""
    return _sync_history().get(prompt_id)


def get_entry_by_image(filename: str) -> dict[str, Any] | None:
    """Devuelve la generación más reciente vinculada a ``filename``."""

    if not filename:
        return None
    entry = _sync_history().get_by_image(filename)
    return None if entry is None else cast(dict[str, Any], _sanear_no_finitos(entry))


def attach_images(prompt_id: str, images: list[str]) -> bool:
    """Vincula las imágenes generadas a la entrada del historial y persiste.

    Devuelve False si el prompt_id no existe en el historial.
    """
    repository = _sync_history()
    attached = repository.attach_images(prompt_id, images)
    if attached:
        _mirror_history(repository.database, repository)
        from app.services import gallery

        for filename in images:
            path = gallery.resolve_image(filename)
            if path is not None:
                gallery.register_image(path)
    return attached


def list_entries(limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
    """Devuelve las entradas más recientes primero (saneadas para JSON)."""
    entries = _sync_history().recent(limit, offset)
    return [_sanear_no_finitos(entry) for entry in entries]


def list_by_group(group_id: str) -> list[dict[str, Any]]:
    """Devuelve las entradas de un ``group_id`` en orden de creación.

    Las variaciones de un mismo lote comparten ``group_id``; la grilla
    comparativa las muestra en el orden en que fueron generadas.
    """
    return [_sanear_no_finitos(entry) for entry in _sync_history().by_group(group_id)]


def list_by_project(
    project_id: str, limit: int = 50, offset: int = 0
) -> list[dict[str, Any]]:
    """Devuelve generaciones de un proyecto, de más recientes a más viejas."""
    if not project_id:
        return []
    matches = _sync_history().by_project(project_id, limit, offset)
    return [_sanear_no_finitos(entry) for entry in matches]


def last_image_for_character(character_id: str) -> str | None:
    """Nombre de la última imagen generada con ``character_id``, o None.

    Recorre el historial de lo más reciente a lo más viejo (``list_entries``
    ya lo devuelve así) y toma la primera imagen de la primera entrada de ese
    personaje. Habilita usar esa imagen como thumbnail del personaje: solo es
    posible porque el ``character`` quedó registrado en el entry.
    """
    if not character_id:
        return None
    # Import local para evitar el ciclo con gallery (que ya importa history
    # local en list_images_by_character).
    from app.services import gallery

    # limit alto: queremos recorrer todo el historial, no solo la primera
    # página. El historial local es de un usuario, no crece sin límite.
    for entry in list_entries(limit=1_000_000):
        if (entry.get('params') or {}).get('character') != character_id:
            continue
        # Devolvemos la imagen más reciente que TODAVÍA exista en disco: si la
        # última registrada fue borrada de la galería, el thumbnail quedaba
        # apuntando a un archivo inexistente (/images/{name} → 404, miniatura
        # rota en el selector). Se cae a la siguiente imagen/entrada válida.
        for img in entry.get('images') or []:
            if gallery.resolve_image(str(img)) is not None:
                return str(img)
    return None
