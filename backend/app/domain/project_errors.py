"""Errores de dominio de proyectos creativos.

No conocen FastAPI ni códigos HTTP. La capa API decide su representación.
"""

from __future__ import annotations

from typing import Any


class ProjectRegistryError(RuntimeError):
    """El registro existe, pero no se puede cargar de forma segura."""


class ProjectNotFoundError(LookupError):
    """No existe un proyecto con el id solicitado."""


class ProjectSelectionError(ValueError):
    """La colección o el diseño no pertenecen al proyecto."""


class ProjectBlockedError(RuntimeError):
    """La generación viola una compuerta declarada por el proyecto."""

    def __init__(self, message: str, readiness: dict[str, Any]) -> None:
        super().__init__(message)
        self.readiness = readiness
