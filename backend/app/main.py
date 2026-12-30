"""Entry point de la API de Yggdrasil Forge."""

import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.application.generation import broker_runtime
from app.application.pipelines.runtime import runtime as pipeline_runtime
from app.middleware.security import RequestBodyLimitMiddleware, SecurityBoundaryMiddleware
from app.services.security import cors_origins
from app.routers import landscape
from app.routers import (
    agent,
    apparel,
    characters,
    cloud,
    diagnostics,
    generation,
    generation_presets,
    health,
    history,
    images,
    manager,
    models,
    pipelines,
    projects,
    providers,
    queue,
    security,
    settings,
    styles,
    tags,
    videos,
    workflows,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start the durable generation broker before any pipeline worker."""
    app.state.comfyui_base_url = "http://comfyui:8188"
    await broker_runtime.runtime.start()
    try:
        await pipeline_runtime.start()
        try:
            with landscape.worker(app):
                yield
        finally:
            await pipeline_runtime.stop()
    finally:
        await broker_runtime.runtime.stop()


app = FastAPI(
    title="Yggdrasil Forge API",
    description="Local image generation, resumable pipelines, providers and review workflows.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(RequestBodyLimitMiddleware)
app.add_middleware(SecurityBoundaryMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Forja-Token", "X-Request-ID"],
    expose_headers=["X-Request-ID"],
)

app.include_router(health.router, prefix="/api/v1", tags=["health"])
app.include_router(diagnostics.router, prefix="/api/v1", tags=["observability"])
app.include_router(models.router, prefix="/api/v1", tags=["models"])
app.include_router(generation.router, prefix="/api/v1", tags=["generation"])
app.include_router(cloud.router, prefix="/api/v1", tags=["cloud"])
app.include_router(images.router, prefix="/api/v1", tags=["images"])
app.include_router(queue.router, prefix="/api/v1", tags=["queue"])
app.include_router(history.router, prefix="/api/v1", tags=["history"])
app.include_router(manager.router, prefix="/api/v1", tags=["manager"])
app.include_router(styles.router, prefix="/api/v1", tags=["styles"])
app.include_router(characters.router, prefix="/api/v1", tags=["characters"])
app.include_router(generation_presets.router, prefix="/api/v1", tags=["generation-presets"])
app.include_router(security.router, prefix="/api/v1", tags=["security"])
app.include_router(settings.router, prefix="/api/v1", tags=["settings"])
app.include_router(tags.router, prefix="/api/v1", tags=["tags"])
app.include_router(workflows.router, prefix="/api/v1", tags=["workflows"])
app.include_router(videos.router, prefix="/api/v1", tags=["videos"])
app.include_router(agent.router, prefix="/api/v1", tags=["agent"])
app.include_router(projects.router, prefix="/api/v1", tags=["projects"])
app.include_router(pipelines.router, prefix="/api/v1", tags=["pipelines"])
app.include_router(landscape.router, prefix="/api/v1", tags=["CPU landscapes"])
app.include_router(providers.router, prefix="/api/v1", tags=["providers"])
app.include_router(apparel.router, prefix="/api/v1", tags=["atelier"])


def _json_safe(value: Any) -> Any:
    """Reemplaza floats no finitos por texto para poder serializar la respuesta.

    ``json.dumps`` de la respuesta usa ``allow_nan=False``, asi que un ``inf``
    o ``nan`` dentro del payload la rompe.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool, type(None))):
        return value
    return str(value)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """422 con el detalle saneado en vez de un 500 opaco.

    El detalle de una validacion fallida incluye el valor recibido, y
    ``json.loads`` acepta los literales no estandar ``NaN``/``Infinity`` (es el
    formato que produce ``json.dumps`` de Python por defecto, o sea justo lo
    que mandan los consumidores de este ecosistema). Al rechazar un ``inf`` en
    un campo entero, ese valor viajaba de vuelta dentro del cuerpo del 422 y la
    serializacion de la respuesta explotaba: el cliente recibia un 500 sin
    pistas en lugar del 422 que explica cual campo esta mal.
    """
    return JSONResponse(status_code=422, content={"detail": _json_safe(exc.errors())})


@app.get("/")
async def root() -> dict[str, str]:
    return {"name": "Yggdrasil Forge", "version": "1.0.0"}
