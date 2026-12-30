"""Traducción única entre errores de dominio y respuestas HTTP."""

from __future__ import annotations

from typing import NoReturn

from fastapi import HTTPException

from app.domain.project_errors import (
    ProjectBlockedError,
    ProjectNotFoundError,
    ProjectRegistryError,
    ProjectSelectionError,
)

ProjectError = (
    ProjectBlockedError | ProjectNotFoundError | ProjectRegistryError | ProjectSelectionError
)
PROJECT_ERRORS = (
    ProjectNotFoundError,
    ProjectSelectionError,
    ProjectBlockedError,
    ProjectRegistryError,
)


def raise_project_http(exc: ProjectError) -> NoReturn:
    """Conserva el contrato HTTP v1 para cualquier error de proyecto."""

    if isinstance(exc, ProjectNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, ProjectSelectionError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, ProjectBlockedError):
        raise HTTPException(
            status_code=409,
            detail={"message": str(exc), "readiness": exc.readiness},
        ) from exc
    raise HTTPException(status_code=500, detail=str(exc)) from exc
