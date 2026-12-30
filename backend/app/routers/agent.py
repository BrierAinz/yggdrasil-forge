"""API de agentes: generación síncrona (bloqueante) con token local.

Pensada para pipelines (Shorts Forge, Mist) y agentes (Client/SDK) que
esperan HTTP bloqueante en vez del flujo fire-and-forget + WebSocket de
``/api/v1/generate``. Solo-LAN: autenticación por token local (ver
``app.services.agent_auth``).
"""

import time
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.errors import PROJECT_ERRORS, raise_project_http
from app.api.schemas.agent import (
    AgentDesignBatchCreatedResponse,
    AgentDesignBatchRequest,
    AgentDesignBatchStatusResponse,
    AgentGenerateRequest,
    AgentGenerateResponse,
    AgentSequenceRequest,
    AgentSequenceResponse,
)
from app.application.design_batches import design_batch_recipe
from app.application.design_batch_status import design_batch_status
from app.application.pipelines.runtime import runtime
from app.domain.pipelines import (
    PipelineBackpressureError,
    PipelineCapacityError,
    PipelineNotFoundError,
)
from app.persistence.paths import workspace_root
from app.services import (
    characters as characters_service,
    creative_projects,
    history,
    sequences,
)
from app.services.agent_auth import is_enabled, require_agent_token
from app.services.comfyui_client import ComfyUIClient, ComfyUIUnavailable, ComfyUIValidationError
from app.services.generation_engine import GenerationEngine

router = APIRouter(prefix="/agent", tags=["agent"])

engine = GenerationEngine()


@router.post(
    "/design-batches",
    response_model=AgentDesignBatchCreatedResponse,
    status_code=202,
    dependencies=[Depends(require_agent_token)],
)
async def agent_design_batch(
    request: AgentDesignBatchRequest,
) -> AgentDesignBatchCreatedResponse:
    """Create a durable unattended apparel candidate batch with technical QA."""
    runtime.initialize()
    inputs = request.model_dump(exclude={"priority", "force"})
    try:
        run, deduplicated = runtime.engine.create_run(
            design_batch_recipe(),
            inputs,
            priority=request.priority,
            force=request.force,
        )
    except PipelineBackpressureError as exc:
        raise HTTPException(
            status_code=429,
            detail=exc.as_error(),
            headers={'Retry-After': '30'},
        ) from exc
    except PipelineCapacityError as exc:
        raise HTTPException(status_code=422, detail=exc.as_error()) from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not deduplicated or run["status"] == "queued":
        await runtime.scheduler.submit(str(run["run_id"]), int(run["priority"]))
    run_id = str(run["run_id"])
    return AgentDesignBatchCreatedResponse(
        run_id=run_id,
        recipe_id=str(run["recipe_id"]),
        recipe_version=int(run["recipe_version"]),
        status=str(run["status"]),
        deduplicated=deduplicated,
        status_url=f"/api/v1/agent/design-batches/{run_id}",
    )


@router.get(
    "/design-batches/{run_id}",
    response_model=AgentDesignBatchStatusResponse,
    dependencies=[Depends(require_agent_token)],
)
async def get_agent_design_batch(run_id: str) -> AgentDesignBatchStatusResponse:
    runtime.initialize()
    try:
        payload = design_batch_status(runtime.repository, workspace_root(), run_id)
        return AgentDesignBatchStatusResponse.model_validate(payload)
    except PipelineNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/generate",
    response_model=AgentGenerateResponse,
    dependencies=[Depends(require_agent_token)],
)
async def agent_generate(request: AgentGenerateRequest) -> AgentGenerateResponse:
    "Wait for generation and return the resulting images. This endpoint requires the configured agent token."
    # Resolucion del personaje: igual que en /generate, si el cliente paso
    # ``character`` la Forja rellena los campos del personaje respetando lo
    # explicito del cliente. Un id desconocido -> 422 con la lista.
    if request.character is not None:
        try:
            resueltos = characters_service.aplicar_personaje(
                request.model_dump(),
                request.model_fields_set,
                request.character,
            )
            request = AgentGenerateRequest(**resueltos)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    project_context: dict[str, Any] | None = None
    if request.project_id is None:
        if request.collection_id is not None or request.design_id is not None:
            raise HTTPException(
                status_code=422,
                detail="collection_id/design_id requieren project_id",
            )
    else:
        input_prompt = request.prompt
        input_negative_prompt = request.negative_prompt
        try:
            prepared = creative_projects.prepare_generation(
                request.project_id,
                prompt=request.prompt,
                negative_prompt=request.negative_prompt,
                stage=request.project_stage,
                collection_id=request.collection_id,
                design_id=request.design_id,
            )
        except PROJECT_ERRORS as exc:
            raise_project_http(exc)
        request.prompt = prepared["prompt"]
        request.negative_prompt = prepared["negative_prompt"]
        project_context = cast(dict[str, Any], prepared["project"])
        project_context["_input_prompt"] = input_prompt
        project_context["_input_negative_prompt"] = input_negative_prompt

    started = time.monotonic()
    try:
        all_controls = request.all_controls()
        result = await engine.generate_sync(
            prompt=request.prompt,
            negative_prompt=request.negative_prompt,
            model=request.model,
            width=request.width,
            height=request.height,
            steps=request.steps,
            cfg=request.cfg,
            seed=request.seed,
            sampler=request.sampler,
            scheduler=request.scheduler,
            clip_skip=request.clip_skip,
            vae=request.vae,
            loras=[lora.model_dump() for lora in request.loras] or None,
            controls=[c.model_dump() for c in all_controls] or None,
            group_id=request.group_id,
            timeout=request.timeout,
            project=project_context,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ComfyUIValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ComfyUIUnavailable as exc:
        raise HTTPException(status_code=503, detail="ComfyUI no disponible") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="timeout esperando la generación") from exc

    entry = history.get_entry(result["prompt_id"])
    seed_value = (entry or {}).get("params", {}).get("seed")
    seed = seed_value if isinstance(seed_value, int) else None
    images = [str(name) for name in result["images"]]
    return AgentGenerateResponse(
        prompt_id=str(result["prompt_id"]),
        images=images,
        image_urls=[f"/api/v1/images/{name}" for name in images],
        seed=seed,
        elapsed_s=time.monotonic() - started,
    )


@router.post(
    "/sequence",
    response_model=AgentSequenceResponse,
    dependencies=[Depends(require_agent_token)],
)
async def agent_sequence(
    request: AgentSequenceRequest,
    http: Request,
) -> AgentSequenceResponse:
    "Render a shot sequence as a video. Frames are reusable unless regeneration is requested."
    started = time.monotonic()
    scene = request.scene
    model = request.model
    steps = request.steps
    loras: list[dict[str, Any]] | None = None
    negative_extra = ""
    if request.character is not None:
        # `steps` entra al dict porque es el unico campo de `defaults` que la
        # secuencia sabe usar: width/height aca son el FORMATO del clip
        # (vertical 768x1344), no una preferencia del personaje, asi que dejar
        # que un personaje de 1024x1024 los pise romperia el formato.
        valores: dict[str, Any] = {
            "prompt": request.scene,
            "negative_prompt": "",
            "model": request.model,
            "loras": [],
            "steps": request.steps,
        }
        provistos: set[str] = set()
        for campo in ("model", "steps"):
            if campo in request.model_fields_set:
                provistos.add(campo)
        try:
            resueltos = characters_service.aplicar_personaje(valores, provistos, request.character)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        scene = str(resueltos["prompt"])
        resolved_model = resueltos["model"]
        model = str(resolved_model) if resolved_model is not None else None
        loras = cast(list[dict[str, Any]], resueltos["loras"])
        negative_extra = str(resueltos["negative_prompt"])
        steps = int(resueltos["steps"])

    try:
        result = await sequences.build_sequence(
            engine,
            scene=scene,
            beats=request.beats,
            duration_s=request.duration_s,
            seconds_per_image=request.seconds_per_image,
            crossfade_s=request.crossfade_s,
            dim=request.dim,
            width=request.width,
            height=request.height,
            out_width=request.out_width,
            out_height=request.out_height,
            steps=steps,
            model=model,
            loras=loras,
            negative_extra=negative_extra,
            seed=request.seed,
            cache_key=request.cache_key,
            timeout=request.timeout,
            force=request.force,
            is_aborted=http.is_disconnected,
        )
    except sequences.SequenceAborted as exc:
        # 499: el cliente se fue. No es un error del servidor y no debe
        # quedar trabajo huérfano ocupando la GPU.
        raise HTTPException(status_code=499, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ComfyUIValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ComfyUIUnavailable as exc:
        raise HTTPException(status_code=503, detail="ComfyUI no disponible") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc

    return AgentSequenceResponse.model_validate({**result, "elapsed_s": time.monotonic() - started})


@router.get("/health", dependencies=[Depends(require_agent_token)])
async def agent_health() -> dict[str, Any]:
    "Check authenticated agent access and engine health."
    return {
        "ok": True,
        "agent_api": True,
        "comfyui_url": ComfyUIClient().base_url,
    }


@router.get("/capabilities")
async def agent_capabilities() -> dict[str, Any]:
    "Discover the agent contract without credentials."
    return {
        "service": "forja-agent-api",
        "version": "1",
        "auth": {
            "required": is_enabled(),
            "schemes": [
                "Authorization: Bearer <token>",
                "X-Forja-Token: <token>",
            ],
        },
        "endpoints": {
            "POST /api/v1/agent/generate": "generación txt2img síncrona (bloqueante)",
            "POST /api/v1/agent/design-batches": (
                "lote persistente de arte apparel: brief -> candidatos técnicos"
            ),
            "GET /api/v1/agent/design-batches/{run_id}": "estado y entregables del lote",
            "POST /api/v1/agent/sequence": "secuencia visual: escena + duración -> clip Ken Burns",
            "GET /api/v1/agent/health": "salud autenticada",
            "GET /api/v1/agent/capabilities": "este documento",
            "GET /api/v1/characters": "lista los personajes usables en el campo `character`",
        },
        # Se anuncia la CAPACIDAD y dónde consultar la lista, no la lista en sí:
        # este documento es público (sin auth) y los nombres de los personajes
        # son del operador.
        "features": {
            "character": (
                "generate y sequence aceptan `character` (id de la biblioteca): "
                "la Forja resuelve trigger, checkpoint, LoRAs y negativo. Lo que "
                "mande el cliente explícitamente siempre gana. Ver Docs/CHARACTERS.md"
            ),
        },
    }
