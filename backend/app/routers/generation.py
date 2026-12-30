import asyncio
import json
import re
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, UploadFile, File, Form

from app.api.errors import PROJECT_ERRORS, raise_project_http
from app.api.schemas.generation import (
    ControlSpec as ControlSpec,
    GenerationRequest,
    GenerationResponse,
    LoraSpec as LoraSpec,
)
from app.application.generation import broker_runtime
from app.domain.generation_broker import GenerationJobNotFoundError
from app.services import characters as characters_service, creative_projects
from app.services.comfyui_client import ComfyUIClient, ComfyUIUnavailable, ComfyUIValidationError
from app.services.generation_engine import GenerationEngine
from app.services.progress import ComfyUIProgressClient
from app.services.security import get_security_config, host_allowed, origin_allowed
from app.services.structured_logging import structured_event

router = APIRouter(prefix="/generate", tags=["generation"])

engine = GenerationEngine()
_PROMPT_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _websocket_boundary_allowed(websocket: WebSocket) -> bool:
    """Apply a fail-closed Host/Origin check before accepting a progress socket."""
    host = websocket.headers.get("host", "").split(",", 1)[0].strip()
    origin = websocket.headers.get("origin")
    config = get_security_config()
    if not host_allowed(host, config):
        return False
    if origin is None:
        return True
    return origin_allowed(origin, config)


def _prepare_project(request: GenerationRequest) -> dict[str, Any] | None:
    if request.project_id is None:
        if request.collection_id is not None or request.design_id is not None:
            raise HTTPException(
                status_code=422,
                detail="collection_id/design_id requieren project_id",
            )
        return None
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
    return project_context


@router.post("", response_model=GenerationResponse, status_code=202)
async def generate(request: GenerationRequest) -> dict[str, str]:
    # Resolucion del personaje: si el cliente paso ``character``, la Forja
    # rellena model/loras/trigger/negative/defaults con los del personaje,
    # siempre respetando lo que el cliente mando explicitamente
    # (model_fields_set). Un id desconocido -> 422 con la lista de ids.
    if request.character is not None:
        try:
            resueltos = characters_service.aplicar_personaje(
                request.model_dump(),
                request.model_fields_set,
                request.character,
                request.variant,
            )
            request = GenerationRequest(**resueltos)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    project_context = _prepare_project(request)

    try:
        # Retrocompat: control (singular) va primero; controls (plural) es la lista.
        # all_controls() valida que el total no supere 4 (ValueError -> 422).
        all_controls = request.all_controls()
        prompt_id = await engine.generate(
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
            steps_override=request.steps_override,
            cfg_override=request.cfg_override,
            sampler_override=request.sampler_override,
            scheduler_override=request.scheduler_override,
            clip_skip=request.clip_skip,
            vae=request.vae,
            loras=[lora.model_dump() for lora in request.loras] or None,
            controls=[c.model_dump() for c in all_controls] or None,
            group_id=request.group_id,
            front=(request.priority == "front"),
            character=request.character,
            project=project_context,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ComfyUIValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ComfyUIUnavailable as exc:
        raise HTTPException(status_code=503, detail="ComfyUI no disponible") from exc
    structured_event('generation.queued', prompt_id=prompt_id, mode='txt2img')
    return {"prompt_id": prompt_id}


@router.post("/upload-control", status_code=202)
async def upload_control(image: UploadFile = File(...)) -> dict[str, str]:
    "Upload a ControlNet input and return the filename for control.image_name."
    try:
        image_bytes = await image.read()
        ext = Path(image.filename).suffix if image.filename else ".png"
        if not ext or ext.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            ext = ".png"
        uploaded_name = await ComfyUIClient().upload_image(image_bytes, f"{uuid4().hex}{ext}")
    except ComfyUIUnavailable as exc:
        raise HTTPException(status_code=503, detail="ComfyUI no disponible") from exc
    return {"image_name": uploaded_name}


@router.get("/{prompt_id}")
async def get_status(prompt_id: str) -> dict[str, Any]:
    if _PROMPT_ID.fullmatch(prompt_id) is None:
        raise HTTPException(status_code=422, detail="prompt_id contains invalid characters")
    try:
        return await engine.status(prompt_id)
    except ComfyUIValidationError as exc:
        # prompt_id con caracteres que no pueden viajar en una URL: es input
        # invalido del cliente, no ComfyUI caido.
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ComfyUIUnavailable as exc:
        raise HTTPException(status_code=503, detail="ComfyUI no disponible") from exc


@router.post("/img2img", response_model=GenerationResponse, status_code=202)
async def generate_img2img(
    image: UploadFile = File(...),
    prompt: str = Form(...),
    negative_prompt: str = Form(""),
    model: str | None = Form(None),
    steps: int = Form(30),
    cfg: float = Form(7.0),
    seed: int | None = Form(None),
    denoise: float = Form(0.75),
    sampler: str | None = Form(None),
    scheduler: str | None = Form(None),
    clip_skip: int | None = Form(None),
    vae: str | None = Form(None),
    loras: str = Form(""),
    character: str | None = Form(None),
) -> dict[str, str]:
    if not (0.05 <= denoise <= 1.0):
        raise HTTPException(
            status_code=422,
            detail="denoise debe estar entre 0.05 y 1.0",
        )
    try:
        parsed_loras = _parse_loras_form(loras)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if clip_skip is not None and not (1 <= clip_skip <= 12):
        raise HTTPException(status_code=422, detail="clip_skip debe estar entre 1 y 12")

    # El personaje aporta checkpoint, LoRAs, trigger y negativo; los sliders
    # del Canvas (steps/cfg/denoise) quedan como están. Un id inexistente -> 422.
    try:
        prompt, negative_prompt, model, parsed_loras = _resolver_personaje_canvas(
            character=character,
            prompt=prompt,
            negative_prompt=negative_prompt,
            model=model,
            loras=parsed_loras,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        image_bytes = await image.read()
        ext = Path(image.filename).suffix if image.filename else ".png"
        if not ext or ext.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            ext = ".png"
        uploaded_name = await ComfyUIClient().upload_image(image_bytes, f"{uuid4().hex}{ext}")
        prompt_id = await engine.generate_img2img(
            image_name=uploaded_name,
            prompt=prompt,
            negative_prompt=negative_prompt,
            model=model,
            steps=steps,
            cfg=cfg,
            seed=seed,
            denoise=denoise,
            sampler=sampler,
            scheduler=scheduler,
            clip_skip=clip_skip,
            vae=vae,
            loras=parsed_loras or None,
            character=character,
        )
    except ComfyUIValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ComfyUIUnavailable as exc:
        raise HTTPException(status_code=503, detail="ComfyUI no disponible") from exc
    structured_event('generation.queued', prompt_id=prompt_id, mode='img2img')
    return {"prompt_id": prompt_id}


@router.post("/inpaint", response_model=GenerationResponse, status_code=202)
async def generate_inpaint(
    image: UploadFile = File(...),
    mask: UploadFile = File(...),
    prompt: str = Form(...),
    negative_prompt: str = Form(""),
    model: str | None = Form(None),
    steps: int = Form(30),
    cfg: float = Form(7.0),
    seed: int | None = Form(None),
    denoise: float = Form(1.0),
    sampler: str | None = Form(None),
    scheduler: str | None = Form(None),
    clip_skip: int | None = Form(None),
    vae: str | None = Form(None),
    loras: str = Form(""),
    character: str | None = Form(None),
) -> dict[str, str]:
    if not (0.05 <= denoise <= 1.0):
        raise HTTPException(
            status_code=422,
            detail="denoise debe estar entre 0.05 y 1.0",
        )
    try:
        parsed_loras = _parse_loras_form(loras)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if clip_skip is not None and not (1 <= clip_skip <= 12):
        raise HTTPException(status_code=422, detail="clip_skip debe estar entre 1 y 12")

    try:
        prompt, negative_prompt, model, parsed_loras = _resolver_personaje_canvas(
            character=character,
            prompt=prompt,
            negative_prompt=negative_prompt,
            model=model,
            loras=parsed_loras,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        image_bytes = await image.read()
        image_ext = Path(image.filename).suffix if image.filename else ".png"
        if not image_ext or image_ext.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            image_ext = ".png"
        uploaded_image_name = await ComfyUIClient().upload_image(
            image_bytes, f"{uuid4().hex}{image_ext}"
        )

        mask_bytes = await mask.read()
        mask_ext = Path(mask.filename).suffix if mask.filename else ".png"
        if not mask_ext or mask_ext.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            mask_ext = ".png"
        uploaded_mask_name = await ComfyUIClient().upload_image(
            mask_bytes, f"{uuid4().hex}{mask_ext}"
        )

        prompt_id = await engine.generate_inpaint(
            image_name=uploaded_image_name,
            mask_name=uploaded_mask_name,
            prompt=prompt,
            negative_prompt=negative_prompt,
            model=model,
            steps=steps,
            cfg=cfg,
            seed=seed,
            denoise=denoise,
            sampler=sampler,
            scheduler=scheduler,
            clip_skip=clip_skip,
            vae=vae,
            loras=parsed_loras or None,
            character=character,
        )
    except ComfyUIValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ComfyUIUnavailable as exc:
        raise HTTPException(status_code=503, detail="ComfyUI no disponible") from exc
    structured_event('generation.queued', prompt_id=prompt_id, mode='inpaint')
    return {"prompt_id": prompt_id}


def _resolver_personaje_canvas(
    *,
    character: str | None,
    prompt: str,
    negative_prompt: str,
    model: str | None,
    loras: list[dict[str, Any]],
) -> tuple[str, str, str | None, list[dict[str, Any]]]:
    """Aplica un personaje a una operación del Canvas (img2img / inpaint).

    Devuelve ``(prompt, negative_prompt, model, loras)`` resueltos. Si
    ``character`` es None, los devuelve tal cual.

    El personaje aporta IDENTIDAD —checkpoint, LoRAs, trigger, negativo—,
    no parámetros de la operación. steps/cfg/denoise/tamaño los maneja el
    Canvas con sus propios sliders, así que se marcan como "provistos" para
    que ``aplicar_personaje`` no los toque; es el mismo criterio que en las
    secuencias de video, donde width/height son el formato del clip y no una
    preferencia del personaje.

    Un ``character`` inexistente lo reporta ``aplicar_personaje`` con
    ValueError, que el endpoint convierte en 422 con la lista de ids.
    """
    if character is None:
        return prompt, negative_prompt, model, loras

    valores = {
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "model": model,
        "loras": loras,
    }
    # Lo que el cliente mandó explícito gana: si eligió checkpoint en el
    # Canvas, no lo pisa el del personaje. Los numéricos del Canvas ni entran
    # en el dict, así que no hay nada que proteger de los defaults.
    provistos: set[str] = set()
    if model is not None:
        provistos.add("model")
    if loras:
        provistos.add("loras")

    resueltos = characters_service.aplicar_personaje(valores, provistos, character)
    resolved_model = resueltos.get("model")
    resolved_loras = resueltos.get("loras") or []
    return (
        str(resueltos["prompt"]),
        str(resueltos["negative_prompt"]),
        str(resolved_model) if resolved_model is not None else None,
        cast(list[dict[str, Any]], resolved_loras),
    )


def _parse_loras_form(raw: str) -> list[dict[str, Any]]:
    """Acepta JSON (``[{"name": ..., "strength": ...}]``) o ``name:strength`` separados por coma.

    Strength debe ser un numero finito (``float`` valido y no ``inf``/``-inf``/``NaN``):
    valores no finitos rompen ``json.dumps(allow_nan=False)`` en httpx cuando el
    workflow llega a ComfyUI, asi que se rechazan aca con ``ValueError`` para que
    el router los convierta en 422 limpio. Strength no numerico se degrada a
    ``name-only`` (comportamiento historico).
    """
    import math

    raw = (raw or "").strip()
    if not raw:
        return []
    if raw.startswith("["):
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                json_out: list[dict[str, Any]] = []
                for item in data:
                    if isinstance(item, dict) and item.get("name"):
                        if "strength" in item:
                            try:
                                parsed_json_strength = float(item["strength"])
                            except (TypeError, ValueError):
                                # Strength no parseable como float: degradar a
                                # name-only, mismo fallback que el path CSV.
                                json_out.append({"name": str(item["name"])})
                                continue
                            if not math.isfinite(parsed_json_strength):
                                raise ValueError(
                                    f"loras: strength no finito ({item['strength']!r})"
                                )
                            entry: dict[str, Any] = {
                                "name": str(item["name"]),
                                "strength": parsed_json_strength,
                            }
                        else:
                            entry = {"name": str(item["name"])}
                        json_out.append(entry)
                return json_out
        except json.JSONDecodeError:
            pass
    out: list[dict[str, Any]] = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" in chunk:
            name, strength_text = chunk.split(":", 1)
            name = name.strip()
            # Un chunk como ":" o ":0.5" no trae nombre. Antes producía un lora
            # con name="" que el motor enchufaba y ComfyUI recibía como
            # lora_name="" (fallo silencioso: el cliente ya tiene el 202 y solo
            # se entera cuando la imagen no aparece). Lo ignoramos.
            if not name:
                continue
            try:
                parsed_strength = float(strength_text)
            except ValueError:
                # strength no era float (ej. "abc") -> degradar a name-only,
                # mismo comportamiento que antes para no romper callers.
                out.append({"name": name})
                continue
            if not math.isfinite(parsed_strength):
                raise ValueError(f"loras: strength no finito ({strength_text!r})")
            out.append({"name": name, "strength": parsed_strength})
        else:
            out.append({"name": chunk})
    return out


@router.websocket("/{prompt_id}/ws")
async def generate_websocket(websocket: WebSocket, prompt_id: str) -> None:
    """Relay ComfyUI progress while keeping the public durable broker id."""
    if not _PROMPT_ID.fullmatch(prompt_id) or not _websocket_boundary_allowed(websocket):
        await websocket.close(code=1008, reason="WebSocket origin or job identifier rejected")
        return
    await websocket.accept()
    progress_client = ComfyUIProgressClient()

    try:
        stream_prompt_id = prompt_id
        try:
            job = broker_runtime.runtime.broker.get_job(prompt_id)
        except GenerationJobNotFoundError:
            history = await ComfyUIClient().get_history(prompt_id)
            if prompt_id in history:
                await websocket.send_json(
                    {"type": "executed", "node": None, "value": None, "max": None}
                )
                await websocket.close()
                return
        else:
            last_status: str | None = None
            while True:
                status_value = str(job["status"])
                if status_value == "completed":
                    await websocket.send_json(
                        {"type": "executed", "node": None, "value": None, "max": None}
                    )
                    await websocket.close()
                    return
                if status_value in {"failed", "cancelled"}:
                    raw_error = job.get("error")
                    message = (
                        str(raw_error.get("message"))
                        if isinstance(raw_error, dict) and raw_error.get("message")
                        else (
                            "Generación cancelada"
                            if status_value == "cancelled"
                            else "La generación falló"
                        )
                    )
                    await websocket.send_json(
                        {
                            "type": "error",
                            "node": None,
                            "value": message,
                            "max": None,
                            "message": message,
                        }
                    )
                    await websocket.close()
                    return
                external = job.get("external_prompt_id")
                if isinstance(external, str) and external:
                    stream_prompt_id = external
                    break
                if status_value != last_status:
                    await websocket.send_json(
                        {
                            "type": "queued",
                            "node": None,
                            "value": None,
                            "max": None,
                            "message": "Esperando turno en el broker durable de Forja",
                        }
                    )
                    last_status = status_value
                await asyncio.sleep(0.25)
                job = broker_runtime.runtime.broker.get_job(prompt_id)

            history = await broker_runtime.runtime.broker.history(prompt_id)
            entry = history.get(prompt_id)
            entry_status = entry.get("status") if isinstance(entry, dict) else None
            if isinstance(entry_status, dict) and entry_status.get("completed") is True:
                await websocket.send_json(
                    {"type": "executed", "node": None, "value": None, "max": None}
                )
                await websocket.close()
                return

        async for event in progress_client.stream_progress(stream_prompt_id):
            await websocket.send_json(event)
    except TimeoutError:
        await websocket.close(code=1013, reason="La generación sigue esperando turno en Forja")
    except ComfyUIUnavailable as exc:
        await websocket.close(code=1011, reason=f"ComfyUI no disponible: {exc.message}")
    except WebSocketDisconnect:
        pass
