"""Rutas CRUD para workflows y ejecución directa."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, status

from app.api.schemas.workflows import (
    RunWorkflowResponse,
    WorkflowCreate,
    WorkflowListItem as WorkflowListItem,
    WorkflowOut,
    WorkflowsListResponse,
)
from app.application.generation import broker_runtime
from app.services import workflow_presets

router = APIRouter(prefix="/workflows", tags=["workflows"])


@router.get("", response_model=WorkflowsListResponse)
async def list_workflows() -> dict[str, Any]:
    "List available workflows."
    return {"workflows": workflow_presets.list_workflows()}


@router.get("/{name}", response_model=WorkflowOut)
async def get_workflow(name: str) -> dict[str, Any]:
    "Return a raw workflow graph."
    workflow = workflow_presets.get_workflow(name)
    if workflow is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"workflow '{name}' not found",
        )
    return workflow


@router.post("", response_model=WorkflowOut, status_code=status.HTTP_201_CREATED)
async def create_workflow(payload: WorkflowCreate) -> dict[str, Any]:
    "Save a custom workflow."
    try:
        new_workflow = workflow_presets.save_workflow(
            name=payload.name.strip(),
            graph=payload.graph,
        )
    except ValueError as exc:
        detail = str(exc)
        if "invalid workflow name" in detail:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=detail,
            ) from exc
        if "builtin" in detail:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=detail,
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        ) from exc
    return new_workflow


@router.delete("/{name}")
async def delete_workflow(name: str) -> dict[str, str]:
    "Delete a custom workflow."
    if name in workflow_presets.BUILTIN_NAMES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="builtin workflows cannot be deleted",
        )

    deleted = workflow_presets.delete_workflow(name)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"workflow '{name}' not found",
        )
    return {"deleted": name}


@router.post(
    "/{name}/run",
    response_model=RunWorkflowResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_workflow(name: str) -> dict[str, str]:
    "Execute a workflow with all placeholders resolved."
    workflow = workflow_presets.get_workflow(name)
    if workflow is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"workflow '{name}' not found",
        )

    content = workflow["content"]
    if workflow_presets._has_placeholders(content):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Este workflow tiene placeholders; ejecutalo desde el formulario",
        )

    try:
        graph = json.loads(content)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"workflow JSON is invalid: {exc}",
        ) from exc

    if not isinstance(graph, dict) or not graph:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="workflow JSON must be a non-empty object",
        )
    prompt_id = await broker_runtime.runtime.broker.submit(
        graph,
        source=f"workflow:{name}",
        timeout_seconds=600.0,
        metadata={"workflow_name": name},
    )
    return {"prompt_id": prompt_id}
