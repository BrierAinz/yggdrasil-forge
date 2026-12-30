"""Rutas de presets de configuración de generación."""

from typing import Any

from fastapi import APIRouter, HTTPException, status

from app.api.schemas.generation_presets import (
    DeleteResponse,
    PresetCreate,
    PresetOut,
    PresetParams as PresetParams,
    PresetsListResponse,
)
from app.services import generation_presets as presets_service

router = APIRouter(prefix="/generation-presets", tags=["generation-presets"])


@router.get("", response_model=PresetsListResponse)
async def list_presets() -> dict[str, Any]:
    "List generation presets."
    return {"presets": presets_service.list_presets()}


@router.post("", response_model=PresetOut, status_code=status.HTTP_201_CREATED)
async def create_preset(payload: PresetCreate) -> dict[str, Any]:
    "Create or replace a generation preset."
    if not payload.name.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="name cannot be empty",
        )
    if not isinstance(payload.params, dict) or not payload.params:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="params must be a non-empty dict",
        )
    try:
        new_preset = presets_service.save_preset(
            name=payload.name.strip(),
            params=payload.params,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return new_preset


@router.delete("/{preset_id}", response_model=DeleteResponse)
async def delete_preset(preset_id: str) -> dict[str, str]:
    "Remove a generation preset."
    deleted = presets_service.delete_preset(preset_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"preset '{preset_id}' not found",
        )
    return {"deleted": preset_id}
