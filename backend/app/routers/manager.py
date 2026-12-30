"""Router del Model Manager."""

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.api.schemas.manager import DownloadRequest
from app.services import model_manager

router = APIRouter()


@router.get("/manager/search")
async def search(
    q: str = Query("", description="Search term"),
    limit: int = Query(20, ge=1, le=100),
) -> dict[str, Any]:
    if not q.strip():
        raise HTTPException(status_code=422, detail="Query parameter 'q' is required")
    try:
        results = await model_manager.search_models(q, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Hugging Face request failed: {exc}")
    return {"results": results}


@router.post("/manager/download", status_code=202)
async def download(payload: DownloadRequest) -> dict[str, Any]:
    try:
        record = await model_manager.start_download(
            str(payload.url),
            payload.kind,
            payload.filename,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return record


@router.get("/manager/downloads")
async def downloads() -> dict[str, Any]:
    return {"downloads": model_manager.list_downloads()}
