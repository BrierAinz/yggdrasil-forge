"""Endpoint de sugerencias de tags."""

from fastapi import APIRouter, Query

from app.services.tag_suggest import sugerir

router = APIRouter()


@router.get("/tags/suggest")
async def suggest(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=12, ge=1, le=50),
) -> list[dict[str, str | int]]:
    return sugerir(query=q, limit=limit)
