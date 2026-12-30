"""Gestión de presets y workflows personalizados."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.persistence.atomic import FileLock, atomic_write_json

NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,50}$")

BUILTIN_DIR = Path(__file__).resolve().parents[1] / "workflows"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
CUSTOM_DIR = PROJECT_ROOT / "data" / "workflows"

BUILTIN_NAMES = {"txt2img_base", "img2img_base", "inpaint_base"}


def _custom_path(name: str) -> Path:
    """Devuelve la ruta del archivo JSON de un workflow custom."""
    return CUSTOM_DIR / f"{name}.json"


def _builtin_path(name: str) -> Path:
    """Devuelve la ruta del archivo JSON de un workflow builtin."""
    return BUILTIN_DIR / f"{name}.json"


def _has_placeholders(text: str) -> bool:
    """True si el texto contiene placeholders mustache '{{'."""
    return "{{" in text


def list_workflows() -> list[dict[str, Any]]:
    """Devuelve todos los workflows (builtins y custom) ordenados."""
    workflows: list[dict[str, Any]] = []

    for name in sorted(BUILTIN_NAMES):
        path = _builtin_path(name)
        if path.exists():
            content = path.read_text(encoding="utf-8")
            workflows.append(
                {
                    "name": name,
                    "builtin": True,
                    "has_placeholders": _has_placeholders(content),
                }
            )

    CUSTOM_DIR.mkdir(parents=True, exist_ok=True)
    for path in sorted(CUSTOM_DIR.glob("*.json")):
        name = path.stem
        content = path.read_text(encoding="utf-8")
        workflows.append(
            {
                "name": name,
                "builtin": False,
                "has_placeholders": _has_placeholders(content),
            }
        )

    return workflows


def get_workflow(name: str) -> dict[str, Any] | None:
    """Devuelve el workflow con su contenido crudo, o None si no existe.

    ``exists()`` y ``read_text()`` tocan el filesystem, y sus límites llegan
    como EXCEPCIÓN, no como valor de retorno: en Linux un nombre de más de
    255 bytes levanta OSError (ENAMETOOLONG) y el endpoint devolvía 500 en vez
    de 404. En Windows el límite se comporta distinto, así que la suite local
    nunca lo vio — lo encontró la sonda de fuzzing la primera vez que CI corrió
    en Linux. Un nombre que el SO no puede representar es, para este endpoint,
    un workflow que no existe.
    """
    try:
        builtin_path = _builtin_path(name)
        if builtin_path.exists():
            return {
                "name": name,
                "builtin": True,
                "content": builtin_path.read_text(encoding="utf-8"),
            }

        custom_path = _custom_path(name)
        if custom_path.exists():
            return {
                "name": name,
                "builtin": False,
                "content": custom_path.read_text(encoding="utf-8"),
            }
    except OSError:
        return None

    return None


def save_workflow(name: str, graph: dict[str, Any]) -> dict[str, Any]:
    """Guarda un workflow custom validado como JSON."""
    if not NAME_RE.match(name):
        raise ValueError(
            "invalid workflow name: must match ^[a-zA-Z0-9_-]{1,50}$"
        )

    if name in BUILTIN_NAMES:
        raise ValueError(f"cannot overwrite builtin workflow '{name}'")

    CUSTOM_DIR.mkdir(parents=True, exist_ok=True)
    path = _custom_path(name)
    atomic_write_json(path, graph)

    return {
        "name": name,
        "builtin": False,
        "content": path.read_text(encoding="utf-8"),
    }


def delete_workflow(name: str) -> bool:
    """Elimina un workflow custom. Devuelve True si existía, False si no."""
    if name in BUILTIN_NAMES:
        return False

    path = _custom_path(name)
    if not path.exists():
        return False

    lock_path = path.with_name(f'.{path.name}.lock')
    with FileLock(lock_path):
        path.unlink(missing_ok=True)
    return True
