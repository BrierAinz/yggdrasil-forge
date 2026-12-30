"""API de proyectos creativos y sus compuertas de producción."""

from typing import Any, Literal

from fastapi import APIRouter, Query

from app.api.errors import PROJECT_ERRORS, raise_project_http
from app.api.schemas.projects import PrepareProjectRequest
from app.services import creative_projects


router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("")
async def list_projects() -> dict[str, Any]:
    try:
        return {"projects": creative_projects.list_projects()}
    except PROJECT_ERRORS as exc:
        raise_project_http(exc)


@router.get("/{project_id}")
async def get_project(project_id: str) -> dict[str, Any]:
    try:
        return creative_projects.get_project(project_id)
    except PROJECT_ERRORS as exc:
        raise_project_http(exc)


@router.get("/{project_id}/readiness")
async def get_project_readiness(
    project_id: str,
    stage: Literal["concept", "production"] = Query("concept"),
    collection_id: str | None = Query(default=None, max_length=64),
    design_id: str | None = Query(default=None, max_length=64),
) -> dict[str, Any]:
    try:
        return creative_projects.readiness(
            project_id,
            stage=stage,
            collection_id=collection_id,
            design_id=design_id,
        )
    except PROJECT_ERRORS as exc:
        raise_project_http(exc)


@router.post("/{project_id}/prepare")
async def prepare_project_generation(
    project_id: str,
    body: PrepareProjectRequest,
) -> dict[str, Any]:
    try:
        return creative_projects.prepare_generation(
            project_id,
            prompt=body.prompt,
            negative_prompt=body.negative_prompt,
            stage=body.stage,
            collection_id=body.collection_id,
            design_id=body.design_id,
        )
    except PROJECT_ERRORS as exc:
        raise_project_http(exc)
