"""CLI para exportar la galería de la Forja como sitio estático compartible.

Llama al endpoint ``POST /api/v1/images/export-static`` de la Forja y reporta
el resultado (ruta exportada, nº de imágenes, peso total).

Uso::

    python scripts/export_gallery.py --help
    python scripts/export_gallery.py --dest ./public/galeria
    python scripts/export_gallery.py --title "Mi galería" --thumb-width 600 --quality 90
    FORJA_API_URL=http://127.0.0.1:8000 python scripts/export_gallery.py

Sin flags, exporta al destino por defecto del backend (``exports/gallery``
del proyecto, ruta resuelta en el server).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_API_URL = "http://127.0.0.1:8000"
ENDPOINT_PATH = "/api/v1/images/export-static"


def _post_export(base_url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    """POST al endpoint de export y devuelve el JSON de respuesta.

    Lanza ``SystemExit`` con código != 0 ante cualquier fallo de red o HTTP
    para que el script sea usable en pipelines (CI, cron, etc.).
    """
    url = base_url.rstrip("/") + ENDPOINT_PATH
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as exc:
        # 4xx/5xx del backend: mostramos el detail cuando lo hay.
        detail = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        print(f"ERROR HTTP {exc.code} en {url}: {detail or exc.reason}", file=sys.stderr)
        raise SystemExit(2)
    except urllib.error.URLError as exc:
        print(f"ERROR de red contacting {url}: {exc.reason}", file=sys.stderr)
        raise SystemExit(3)

    if status < 200 or status >= 300:
        print(f"ERROR HTTP {status} inesperado en {url}", file=sys.stderr)
        raise SystemExit(2)

    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"ERROR parseando respuesta JSON: {exc}\nRespuesta cruda: {raw!r}", file=sys.stderr)
        raise SystemExit(4)


def _format_size(num_bytes: int) -> str:
    """Bytes a string legible (KB/MB/GB) sin dependencias externas."""
    units = ("B", "KB", "MB", "GB", "TB")
    size = float(num_bytes)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} TB"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="export_gallery",
        description="Exporta la galería de la Forja como sitio estático autocontenido.",
    )
    parser.add_argument(
        "--api-url",
        default=os.getenv("FORJA_API_URL", DEFAULT_API_URL),
        help=(
            "Base URL de la API de la Forja "
            f"(default: $FORJA_API_URL o {DEFAULT_API_URL!r})."
        ),
    )
    parser.add_argument(
        "--dest",
        default=None,
        help=(
            "Carpeta de destino del export (ruta del servidor). "
            "Si se omite, el backend usa su default ``exports/gallery``."
        ),
    )
    parser.add_argument(
        "--title",
        default="Yggdrasil Forge — Galería",
        help="Título visible en el ``index.html`` exportado (máx 200 chars).",
    )
    parser.add_argument(
        "--thumb-width",
        type=int,
        default=400,
        help="Ancho (px) de los thumbnails JPEG (100-1200, default 400).",
    )
    parser.add_argument(
        "--quality",
        type=int,
        default=80,
        help="Calidad JPEG de los thumbnails (1-100, default 80).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=300.0,
        help="Timeout HTTP en segundos (default 300).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Imprime la respuesta del backend como JSON en stdout (útil para pipelines).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if not (100 <= args.thumb_width <= 1200):
        parser.error(f"--thumb-width fuera de rango: {args.thumb_width} (esperado 100-1200)")
    if not (1 <= args.quality <= 100):
        parser.error(f"--quality fuera de rango: {args.quality} (esperado 1-100)")
    if len(args.title) > 200:
        parser.error(f"--title demasiado largo ({len(args.title)} chars, máx 200)")

    payload: dict[str, Any] = {
        "title": args.title,
        "thumb_width": args.thumb_width,
        "quality": args.quality,
    }
    if args.dest is not None:
        payload["dest"] = args.dest

    result = _post_export(args.api_url, payload, timeout=args.timeout)

    if args.json_output:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    # Salida legible para humanos.
    dest = result.get("dest", "?")
    title = result.get("title", "?")
    images = result.get("images", 0)
    skipped = result.get("skipped", 0)
    size_bytes = result.get("size_bytes", 0)
    print(f"Galería exportada OK")
    print(f"  destino  : {dest}")
    print(f"  título   : {title}")
    print(f"  imágenes : {images} exportadas, {skipped} omitidas")
    print(f"  tamaño   : {_format_size(int(size_bytes))} ({size_bytes} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
