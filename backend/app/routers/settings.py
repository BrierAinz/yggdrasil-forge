"""Router de settings de Yggdrasil Forge."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status

from app.services import settings as settings_service


router = APIRouter(tags=["settings"])


@router.get("/settings")
async def get_settings() -> dict[str, Any]:
    "Read persistent application settings."
    return settings_service.get_settings()


@router.put("/settings")
async def update_settings(body: dict[str, Any]) -> dict[str, Any]:
    "Update persistent application settings."
    try:
        return settings_service.update_settings(body)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
