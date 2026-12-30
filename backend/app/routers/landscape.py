"""Checkpointed CPU jobs under the same security boundary as the other providers."""

import asyncio
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Event, Thread
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from PIL import Image
from pydantic import BaseModel, ConfigDict

from app.adapters.providers.landscape import ENGINES, STEPS
from app.application.landscape_queue import Conflict, Queue
from app.application.providers.runtime import get_provider_runtime
from app.persistence.paths import database_path

router = APIRouter(prefix="/landscapes")


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    engine: str = "twilight"
    seed: int = 42
    budget: int = STEPS


def render_strip(key: str, engine: str, seed: int, index: int) -> Image.Image:
    service = get_provider_runtime().service
    folder = f"landscapes/{key}"
    asyncio.run(
        service.execute(
            "landscape",
            "strip",
            {"engine": engine, "seed": seed, "index": index},
            workspace_rel=folder,
        )
    )
    with Image.open(service.resolve_workspace(folder) / f"{index}.png") as image:
        return image.copy()


@contextmanager
def worker(app: FastAPI) -> Iterator[None]:
    if os.getenv("FORJA_CPU_DEMO") != "1":
        yield
        return
    path = database_path().with_name("landscapes.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(str(path) + ".lock", timeout=0)
    try:
        lock.execute("BEGIN EXCLUSIVE")
        queue = app.state.landscapes = Queue(path, render_strip)
        queue.recover()
        stop = Event()
        thread = Thread(target=queue.work, args=(stop, 0.35))
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
            del app.state.landscapes
    finally:
        lock.close()


def current(request: Request) -> Queue:
    queue = getattr(request.app.state, "landscapes", None)
    if not isinstance(queue, Queue):
        raise HTTPException(503, "Start the server with FORJA_CPU_DEMO=1")
    return queue


@router.get("")
def jobs(request: Request) -> dict[str, Any]:
    """List saved landscapes and the available palettes."""
    return {"jobs": current(request).list(), "steps": STEPS, "engines": list(ENGINES)}


@router.post("", status_code=201)
def submit(request: Request, job: Job) -> dict[str, str]:
    """Reserve a per-job credit limit before starting CPU work."""
    try:
        return {"id": current(request).create(**job.model_dump())}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/{key}/{action}")
def change(request: Request, key: str, action: str) -> dict[str, str]:
    """Cancel or resume an existing landscape without resetting progress."""
    try:
        current(request).change(key, action)
    except KeyError:
        raise HTTPException(404, "Unknown job or action") from None
    except Conflict as error:
        raise HTTPException(409, str(error)) from error
    return {"id": key}


@router.get("/{key}/image")
def download(request: Request, key: str, preview: bool = False) -> Response:
    """Download the final PNG or preview committed strips."""
    try:
        data = current(request).image(key, preview)
    except KeyError:
        raise HTTPException(404, "Unknown job") from None
    except Conflict as error:
        raise HTTPException(409, str(error)) from error
    headers = {"Cache-Control": "no-store"}
    if not preview:
        headers["Content-Disposition"] = f'attachment; filename="{key}.png"'
    return Response(data, media_type="image/png", headers=headers)
