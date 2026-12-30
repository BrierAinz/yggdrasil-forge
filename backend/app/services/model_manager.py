"""Gestor de descargas de modelos para Yggdrasil Forge."""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import yaml

from app.services.family_detect import detectar_familia
from app.services.model_registry import ModelEntry

_KNOWN_KINDS = {"checkpoint", "lora", "vae", "controlnet"}
_KIND_FOLDERS = {
    "checkpoint": "checkpoints",
    "lora": "loras",
    "vae": "vae",
    "controlnet": "controlnet",
}

_DOWNLOADS: dict[str, dict[str, Any]] = {}


def _models_dir() -> Path:
    return Path(os.getenv("FORJA_COMFYUI_MODELS_DIR", "models"))


def _models_yaml_path() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "models.yaml"


async def search_models(query: str, limit: int = 20) -> list[dict[str, Any]]:
    """Busca modelos en Hugging Face via su API pública."""
    url = f"https://huggingface.co/api/models?search={query}&limit={limit}"
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(url)
        response.raise_for_status()
        data = response.json()

    results: list[dict[str, Any]] = []
    for item in data if isinstance(data, list) else []:
        results.append({
            "id": item.get("id"),
            "downloads": item.get("downloads"),
            "likes": item.get("likes"),
            "tags": item.get("tags"),
        })
    return results


async def start_download(
    url: str,
    kind: str,
    filename: str | None = None,
) -> dict[str, Any]:
    """Inicia una descarga asíncrona de un modelo."""
    if kind not in _KNOWN_KINDS:
        raise ValueError(f"kind must be one of {_KNOWN_KINDS}")
    if not url.startswith("https://"):
        raise ValueError("url must use HTTPS")

    if not filename:
        filename = url.rstrip("/").split("/")[-1]
        if not filename:
            raise ValueError("could not derive filename from URL")

    # Sanitización: el filename debe ser un nombre simple. Sin esto, un valor
    # como "../../evil" o "a/b/c" hace que ``target_dir / filename`` resuelva
    # FUERA del directorio de modelos (path traversal: escritura de archivos
    # en una ubicación arbitraria del disco). ``Path(filename).name`` colapsa
    # los componentes de ruta del SO actual; PERO ``\`` no es separador en
    # Linux, así que "..\..\evil" pasaba ``Path().name`` allá (test rojo solo
    # en CI-Linux). Rechazamos ``/`` y ``\`` de forma explícita para que la
    # validación sea idéntica en Windows y Linux.
    if (
        filename in (".", "..")
        or "/" in filename
        or "\\" in filename
        or filename != Path(filename).name
    ):
        raise ValueError(
            "filename inválido: debe ser un nombre de archivo simple, sin rutas"
        )

    # Dedup de descargas concurrentes: si ya hay una en curso para el mismo
    # destino (kind + filename), devolvemos ESE record en vez de arrancar una
    # segunda tarea. Dos descargas del mismo modelo escribirían el mismo
    # ``.part`` en paralelo y lo corromperían. Idempotente: pedir dos veces la
    # misma descarga devuelve el mismo download_id.
    for existente in _DOWNLOADS.values():
        if (
            existente.get("status") == "downloading"
            and existente.get("kind") == kind
            and existente.get("filename") == filename
        ):
            return existente

    download_id = uuid.uuid4().hex[:8]
    record = {
        "download_id": download_id,
        "filename": filename,
        "kind": kind,
        "status": "downloading",
        "total_bytes": None,
        "downloaded_bytes": 0,
        "error": None,
    }
    _DOWNLOADS[download_id] = record

    asyncio.create_task(_run_download(download_id, url, kind, filename))
    return record


async def _run_download(
    download_id: str,
    url: str,
    kind: str,
    filename: str,
) -> None:
    """Ejecuta la descarga en segundo plano y registra el modelo."""
    record = _DOWNLOADS[download_id]
    base_dir = _models_dir()
    folder = _KIND_FOLDERS[kind]
    target_dir = base_dir / folder
    target_dir.mkdir(parents=True, exist_ok=True)

    part_path = target_dir / f"{filename}.part"
    final_path = target_dir / filename

    # Defensa en profundidad: start_download ya sanea el filename, pero
    # verificamos que el destino resuelto quede DENTRO de base_dir antes de
    # abrir el archivo, por si algún caller interno llega sin pasar por ahí.
    try:
        final_path.resolve().relative_to(base_dir.resolve())
    except ValueError:
        record["status"] = "error"
        record["error"] = "destino fuera del directorio de modelos"
        return

    try:
        async with httpx.AsyncClient(follow_redirects=True) as client:
            async with client.stream("GET", url, timeout=60.0) as response:
                response.raise_for_status()
                total = response.headers.get("content-length")
                if total is not None:
                    record["total_bytes"] = int(total)

                with open(part_path, "wb") as fh:
                    async for chunk in response.aiter_bytes(chunk_size=1024 * 1024):
                        if chunk:
                            fh.write(chunk)
                            record["downloaded_bytes"] += len(chunk)

        part_path.replace(final_path)
        record["status"] = "completed"
        size_bytes = final_path.stat().st_size
        _register_in_registry(filename, kind, size_bytes)
    except Exception as exc:  # noqa: BLE001
        record["status"] = "error"
        record["error"] = str(exc)
        if part_path.exists():
            part_path.unlink()


def _register_in_registry(filename: str, kind: str, size_bytes: int) -> None:
    """Agrega una entrada al YAML de modelos."""
    yaml_path = _models_yaml_path()
    yaml_path.parent.mkdir(parents=True, exist_ok=True)

    if yaml_path.exists():
        with yaml_path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    else:
        data = {}

    if "models" not in data or not isinstance(data["models"], list):
        data["models"] = []

    folder = _KIND_FOLDERS[kind]
    name = Path(filename).stem
    vram_min = max(4.0, round(size_bytes / 1e9, 1))
    final_path = _models_dir() / folder / filename

    entry = ModelEntry(
        name=name,
        kind=kind,
        path=f"{folder}/{filename}",
        family=detectar_familia(final_path),
        quantization="FP16",
        vram_min_gb=vram_min,
        tags=["descargado"],
        description="Descargado via Model Manager",
    )
    data["models"].append(entry.model_dump())

    with yaml_path.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True)


def list_downloads() -> list[dict[str, Any]]:
    """Devuelve el listado de descargas registradas."""
    return list(_DOWNLOADS.values())
