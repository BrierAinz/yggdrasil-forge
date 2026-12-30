"""Endpoints de historial de generaciones."""

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from starlette import status

from app.application.generation import broker_runtime
from app.domain.generation_broker import GenerationJobNotFoundError
from app.services import history
from app.services.comfyui_client import ComfyUIClient, ComfyUIUnavailable


router = APIRouter(tags=["history"])


@router.get("/history")
async def get_history(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    group_id: str | None = Query(None),
    project: str | None = Query(None, max_length=64),
) -> list[dict[str, Any]]:
    "List recent generation records."
    if group_id is not None:
        return history.list_by_group(group_id)
    if project is not None:
        return history.list_by_project(project, limit=limit, offset=offset)
    return history.list_entries(limit=limit, offset=offset)


def _extract_output_filenames(comfy_history: dict[str, Any]) -> list[str]:
    """Extrae los filenames de salida (type == "output") del history crudo de ComfyUI.

    Ignora previews/temp y cualquier imagen con subfolder no vacío, ya que la
    galería solo sirve archivos del output dir raíz.
    """
    filenames: list[str] = []
    for prompt_data in comfy_history.values():
        if not isinstance(prompt_data, dict):
            continue
        outputs = prompt_data.get("outputs") or {}
        if not isinstance(outputs, dict):
            continue
        for node_output in outputs.values():
            if not isinstance(node_output, dict):
                continue
            for image in node_output.get("images") or []:
                if not isinstance(image, dict):
                    continue
                if image.get("type") != "output":
                    continue
                if image.get("subfolder"):
                    continue
                filename = image.get("filename")
                if filename:
                    filenames.append(str(filename))
    return filenames


@router.get("/history/{prompt_id}/images")
async def get_history_entry_images(prompt_id: str) -> dict[str, Any]:
    "List images linked to a history record."
    entry = history.get_entry(prompt_id)
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No existe una entrada de historial con prompt_id {prompt_id}",
        )

    cached = entry.get("images")
    if cached is not None:
        return {"images": cached, "cached": True}

    try:
        try:
            broker_runtime.runtime.repository.get_job(prompt_id)
        except GenerationJobNotFoundError:
            comfy_history = await ComfyUIClient().get_history(prompt_id)
        else:
            comfy_history = await broker_runtime.runtime.broker.history(prompt_id)
    except ComfyUIUnavailable:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ComfyUI no disponible",
        )

    if not comfy_history:
        # ComfyUI no conoce (todavía) este prompt: nada que cachear.
        return {"images": [], "cached": False}

    images = _extract_output_filenames(comfy_history)
    history.attach_images(prompt_id, images)
    return {"images": images, "cached": False}
