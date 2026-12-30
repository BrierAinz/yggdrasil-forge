"""Rutas de la biblioteca de estilos de prompt."""

from typing import Any

from fastapi import APIRouter, HTTPException, status

from app.api.schemas.styles import DeleteResponse, StyleCreate, StyleOut, StylesListResponse
from app.services import styles

router = APIRouter(prefix="/styles", tags=["styles"])


@router.get("", response_model=StylesListResponse)
async def list_styles() -> dict[str, Any]:
    "List available styles."
    return {"styles": styles.list_styles()}


@router.post("", response_model=StyleOut, status_code=status.HTTP_201_CREATED)
async def create_style(payload: StyleCreate) -> dict[str, Any]:
    "Create a custom style."
    if not payload.name.strip() or not payload.positive_suffix.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="name and positive_suffix cannot be empty",
        )
    try:
        new_style = styles.save_style(
            name=payload.name.strip(),
            positive_suffix=payload.positive_suffix.strip(),
            negative=payload.negative.strip(),
            description=payload.description.strip(),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return new_style


@router.delete("/{style_id}", response_model=DeleteResponse)
async def delete_style(style_id: str) -> dict[str, str]:
    "Remove a custom style."
    deleted = styles.delete_style(style_id)
    if deleted is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="builtin styles cannot be deleted",
        )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"style '{style_id}' not found",
        )
    return {"deleted": style_id}
