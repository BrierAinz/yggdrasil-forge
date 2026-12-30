"""Endpoints de generación cloud (Seedream 5.0 vía BytePlus ModelArk)."""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, HTTPException
from starlette import status

from app.api.schemas.cloud import CloudGenerationRequest, CloudGenerationResponse
from app.services import history
from app.services.seedream import (
    SeedreamError,
    SeedreamUnavailable,
    generate_cloud,
)

router = APIRouter(prefix="/generate", tags=["cloud"])


@router.post(
    "/cloud",
    response_model=CloudGenerationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def generate_cloud_endpoint(
    request: CloudGenerationRequest,
) -> CloudGenerationResponse:
    "Generate an image with Seedream and record it in local history."
    try:
        filename = await generate_cloud(prompt=request.prompt, size=request.size)
    except SeedreamUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except SeedreamError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    prompt_id = f"seedream-{uuid4()}"
    history.append_entry(
        prompt_id,
        {
            "prompt": request.prompt,
            "size": request.size,
            "mode": "cloud-seedream",
            "model": "seedream-5.0",
        },
    )
    history.attach_images(prompt_id, [filename])

    return CloudGenerationResponse(filename=filename, prompt_id=prompt_id)
