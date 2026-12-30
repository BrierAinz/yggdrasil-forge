"""Durable generation queue status and cancellation endpoints."""

from fastapi import APIRouter, HTTPException
from starlette import status

from app.application.generation import broker_runtime
from app.domain.generation_broker import GenerationJobNotFoundError


router = APIRouter(tags=["queue"])


def _active_jobs() -> list[dict[str, object]]:
    return broker_runtime.runtime.repository.list_jobs(
        statuses=("queued", "claimed", "submitted"),
        limit=500,
    )


@router.get("/queue")
async def get_queue() -> dict[str, list[str]]:
    """Return public broker IDs; foreign ComfyUI prompts are never adopted."""
    jobs = _active_jobs()
    return {
        "running": [
            str(job["job_id"])
            for job in jobs
            if job["status"] in {"claimed", "submitted"}
        ],
        "pending": [str(job["job_id"]) for job in jobs if job["status"] == "queued"],
    }


@router.post("/queue/cancel-all")
async def cancel_all_prompts() -> dict[str, list[str] | bool]:
    """Request cancellation for every Forja-owned job, never foreign work."""
    jobs = _active_jobs()
    interrupted = any(job["status"] == "submitted" for job in jobs)
    cancelled = await broker_runtime.runtime.broker.cancel_all()
    return {"cancelled": cancelled, "interrupted": interrupted}


@router.post("/queue/{prompt_id}/cancel")
async def cancel_prompt(prompt_id: str) -> dict[str, str]:
    """Cancel one durable Forja job by its public broker identifier."""
    try:
        await broker_runtime.runtime.broker.cancel(prompt_id)
    except GenerationJobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return {"cancelled": prompt_id}
