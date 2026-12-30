"""Servicio de galería de imágenes generadas."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.persistence.artifacts import ArtifactStore, ImageLineageRepository
from app.persistence.database import Database
from app.persistence.paths import artifact_root, database_path
from app.services import settings as settings_service

SUPPORTED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def _lineage_repository() -> ImageLineageRepository:
    from app.services import history

    database = Database(database_path(history._HISTORY_PATH))
    artifacts = ArtifactStore(database, artifact_root(database.path))
    return ImageLineageRepository(database, artifacts)


def register_image(path: Path) -> dict[str, Any]:
    """Register one gallery file as a run artifact or an honest legacy image."""
    return _lineage_repository().register(path)


def image_lineage(filename: str) -> dict[str, Any] | None:
    path = resolve_image(filename)
    if path is None:
        return _lineage_repository().get(filename)
    return register_image(path)


def mark_image_deleted(filename: str) -> None:
    _lineage_repository().mark_deleted(filename)


def get_output_dir() -> Path:
    """Resuelve el directorio de salida de imágenes generadas."""
    settings_dir = settings_service.get_settings().get("output_dir")
    if settings_dir:
        return Path(settings_dir)
    env_dir = os.getenv("FORJA_OUTPUT_DIR")
    if env_dir:
        return Path(env_dir)
    project_root = Path(__file__).resolve().parents[3]
    return project_root / "data" / "comfyui_output"


def list_images(limit: int = 50, offset: int = 0) -> list[dict[str, str | int | float]]:
    """Lista imágenes del directorio de salida ordenadas por más recientes."""
    output_dir = get_output_dir()
    if not output_dir.exists():
        return []

    images = [
        path
        for path in output_dir.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    images.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    _lineage_repository().reconcile(images)

    return [
        {
            "filename": path.name,
            "size_bytes": path.stat().st_size,
            "modified_iso": datetime.fromtimestamp(
                path.stat().st_mtime, tz=timezone.utc
            ).isoformat(),
        }
        for path in images[offset : offset + limit]
    ]


def resolve_image(filename: str) -> Path | None:
    """Valida y resuelve un archivo dentro del directorio de salida."""
    if not filename or filename in {"", ".", ".."}:
        return None

    if os.path.sep in filename:
        return None

    # NUL byte: ``Path.resolve()`` explota con ``ValueError: embedded null
    # character in path`` en Windows (y en POSIX el comportamiento es
    # silencioso pero igualmente patológico). Lo rechazamos acá para que el
    # endpoint devuelva 404 en vez de tirar un 500.
    if "\x00" in filename:
        return None

    output_dir = get_output_dir()

    # ``resolve()`` e ``is_file()`` tocan el filesystem, y ahí hay límites del
    # SO que NO llegan como valor de retorno sino como excepción. En Linux un
    # componente de más de 255 bytes levanta OSError (ENAMETOOLONG) en vez de
    # devolver False, y el endpoint respondía 500. En Windows el límite se
    # comporta distinto, así que la suite local nunca lo vio: lo encontró la
    # sonda de fuzzing la primera vez que CI corrió en Linux. Mismo espíritu
    # que el filtro del NUL byte de arriba, pero ese se puede chequear antes
    # de tocar el disco y este no.
    try:
        target = (output_dir / filename).resolve()
        dentro_de = output_dir.resolve()
        es_archivo = target.is_file()
    except OSError:
        return None

    try:
        target.relative_to(dentro_de)
    except ValueError:
        return None

    if not es_archivo or target.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return None

    return target


_META_CACHE: dict[str, tuple[float, dict[str, Any] | None]] = {}


def _metadata_cacheada(path: Path) -> dict[str, Any] | None:
    from app.services.image_metadata import extraer_metadata

    clave = str(path)
    mtime = path.stat().st_mtime
    hit = _META_CACHE.get(clave)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    meta = extraer_metadata(path)
    _META_CACHE[clave] = (mtime, meta)
    return meta


def search_images(
    query: str, limit: int = 50, offset: int = 0
) -> list[dict[str, str | int | float]]:
    """Filtra la galería por texto contra prompt, negative y modelo."""
    q = query.strip().lower()
    if not q:
        return list_images(limit=limit, offset=offset)
    out_dir = get_output_dir()
    resultado = []
    for info in list_images(limit=10000, offset=0):
        meta = _metadata_cacheada(out_dir / str(info["filename"]))
        if meta is None:
            continue
        blob = " ".join(
            str(meta.get(campo) or "")
            for campo in ("prompt", "negative_prompt", "model", "sampler_name")
        ).lower()
        if q in blob:
            resultado.append(info)
    return resultado[offset : offset + limit]


def list_images_by_character(
    character_id: str, limit: int = 50, offset: int = 0
) -> list[dict[str, str | int | float]]:
    """Filtra la galería por el personaje con el que se generó cada imagen.

    El personaje NO vive en la metadata del PNG (los PNG locales embeben el
    workflow de ComfyUI, no un chunk de la Forja), así que lo cruzamos con el
    historial: cada entry registró el ``character`` y, al terminar, sus
    imágenes (``attach_images``). Juntamos los nombres de archivo de ese
    personaje y filtramos la galería preservando el orden por más recientes
    de ``list_images``. Una imagen borrada del disco desaparece sola porque
    ``list_images`` solo lista lo que existe.
    """
    if not character_id:
        return []
    from app.services import history

    nombres: set[str] = set()
    # limit alto a propósito: queremos TODO el historial del personaje, no la
    # primera página. El historial local es de un usuario, no crece sin freno.
    for entry in history.list_entries(limit=1_000_000):
        if (entry.get("params") or {}).get("character") != character_id:
            continue
        for img in entry.get("images") or []:
            nombres.add(str(img))
    if not nombres:
        return []
    resultado = [
        info for info in list_images(limit=10000, offset=0)
        if info["filename"] in nombres
    ]
    return resultado[offset : offset + limit]


def list_images_by_project(
    project_id: str, limit: int = 50, offset: int = 0
) -> list[dict[str, str | int | float]]:
    """Filtra imágenes por el contexto de proyecto persistido en historial."""
    if not project_id:
        return []
    from app.services import history

    names: set[str] = set()
    for entry in history.list_by_project(project_id, limit=1_000_000):
        for image in entry.get('images') or []:
            names.add(str(image))
    if not names:
        return []
    result = [
        info
        for info in list_images(limit=10000, offset=0)
        if info['filename'] in names
    ]
    return result[offset : offset + limit]
