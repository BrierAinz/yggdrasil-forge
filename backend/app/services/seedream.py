"""Generación cloud vía Seedream 5.0 (BytePlus ModelArk).

Servicio que llama a la API externa de generación de imágenes de BytePlus,
descarga el resultado y lo guarda en la galería local como PNG con un
text chunk "forja" que embebe los parámetros de generación.

La API key se lee SIEMPRE de la variable de entorno ``ARK_API_KEY``; nunca
se hardcodea en el código.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, UnidentifiedImageError
from PIL.PngImagePlugin import PngInfo

from app.domain.cloud import SEEDREAM_SIZES
from app.services import gallery

API_URL = "https://ark.ap-southeast.bytepluses.com/api/v3/images/generations"
MODEL = "seedream-5-0-260128"
SIZES = SEEDREAM_SIZES
_FILENAME_PREFIX = "Forja_seedream_"
_REQUEST_TIMEOUT = 120.0


class SeedreamUnavailable(Exception):
    """La generación cloud no está disponible (falta API key o servicio caído)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        return self.message


class SeedreamError(Exception):
    """La API de Seedream devolvió un error o una respuesta inesperada."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        return self.message


def _next_filename(output_dir: Path) -> str:
    """Devuelve el próximo filename incremental ``Forja_seedream_000NN_.png``."""
    max_num = 0
    if output_dir.exists():
        for path in output_dir.iterdir():
            name = path.name
            if not (name.startswith(_FILENAME_PREFIX) and name.endswith("_.png")):
                continue
            middle = name[len(_FILENAME_PREFIX) : -len("_.png")]
            if middle.isdigit():
                max_num = max(max_num, int(middle))
    return f"{_FILENAME_PREFIX}{max_num + 1:05d}_.png"


def _save_png(image_bytes: bytes, output_dir: Path, metadata: dict[str, Any]) -> str:
    """Guarda los bytes como PNG con el text chunk "forja" y devuelve el filename."""
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = _next_filename(output_dir)
    target = output_dir / filename

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB")
            info = PngInfo()
            info.add_text("forja", json.dumps(metadata, ensure_ascii=False))
            rgb.save(target, format="PNG", pnginfo=info)
    except (UnidentifiedImageError, OSError) as exc:
        # Los bytes recibidos NO son una imagen válida. El caller recibe un
        # SeedreamError claro en vez de un UnidentifiedImageError crudo.
        raise SeedreamError("La imagen descargada no es un formato válido") from exc

    return filename


async def generate_cloud(prompt: str, size: str = "2k") -> str:
    """Genera una imagen con Seedream 5.0 cloud y la guarda en la galería.

    Devuelve el filename del PNG guardado en el output dir.

    Raises:
        SeedreamUnavailable: si ``ARK_API_KEY`` no está configurada.
        SeedreamError: si la API rechaza la request o la respuesta es inválida.
        ValueError: si ``size`` no es uno de los tamaños soportados.
    """
    if size not in SIZES:
        raise ValueError(f"size debe ser uno de {sorted(SIZES)}, recibido: {size!r}")

    api_key = os.getenv("ARK_API_KEY")
    if not api_key:
        raise SeedreamUnavailable("ARK_API_KEY no configurada")

    payload = {
        "model": MODEL,
        "prompt": prompt,
        "sequential_image_generation": "disabled",
        "response_format": "url",
        "size": size,
        "stream": False,
        "watermark": False,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
        try:
            response = await client.post(API_URL, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise SeedreamError("Timeout llamando a la API de Seedream") from exc
        except httpx.RequestError as exc:
            raise SeedreamError(f"No se pudo conectar con la API de Seedream: {exc}") from exc

        try:
            data = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            # httpx usa ``ValueError`` (que es alias de JSONDecodeError en
            # Python 3.x) cuando el body no es JSON válido.
            raise SeedreamError(
                f"Respuesta no-JSON de la API de Seedream (HTTP {response.status_code})"
            ) from exc
        if not isinstance(data, dict):
            raise SeedreamError(
                f"Respuesta con forma inesperada de la API de Seedream "
                f"(HTTP {response.status_code})"
            )
        if "error" in data:
            err = data["error"]
            # ``err`` puede venir como dict ({"message": ...}) o como string
            # suelto ({"error": "Internal server error"}, típico de un 500 con
            # cuerpo malformado). Antes ``err.get(...)`` sobre un string
            # reventaba con AttributeError en vez de dar un SeedreamError.
            if isinstance(err, dict):
                message = err.get("message") or "Error desconocido de la API de Seedream"
            else:
                message = str(err) if err else "Error desconocido de la API de Seedream"
            raise SeedreamError(str(message))
        if response.status_code != 200:
            raise SeedreamError(f"Seedream respondió {response.status_code}")

        try:
            image_url = data["data"][0]["url"]
        except (KeyError, IndexError, TypeError) as exc:
            raise SeedreamError("Seedream no devolvió una URL de imagen válida") from exc

        # Validación defensiva: la URL debe ser string no-vacío. Si la API
        # devuelve ``{"data": [{"url": null}]}`` o un int, ``str(...)`` lo
        # convierte en una "URL" patológica (``"None"``, ``"12345"``) que
        # httpx acepta como path relativo vacío → download vacío → crash
        # de PIL no-SeedreamError.
        if not isinstance(image_url, str) or not image_url:
            raise SeedreamError("Seedream no devolvió una URL de imagen válida")

        try:
            image_response = await client.get(str(image_url))
        except httpx.TimeoutException as exc:
            raise SeedreamError("Timeout descargando la imagen generada") from exc
        except httpx.RequestError as exc:
            raise SeedreamError(f"No se pudo descargar la imagen generada: {exc}") from exc

        if image_response.status_code != 200:
            raise SeedreamError(f"La descarga de la imagen respondió {image_response.status_code}")

    metadata = {
        "source": "seedream-5.0",
        "prompt": prompt,
        "size": size,
        "model": MODEL,
    }
    return _save_png(image_response.content, gallery.get_output_dir(), metadata)
