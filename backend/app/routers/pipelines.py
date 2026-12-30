"""Persistent pipeline planning, execution, control, and event API."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse

from app.api.schemas.pipelines import (
    PipelineEventResponse,
    PipelineGateDecisionRequest,
    PipelinePlanRequest,
    PipelineRecipePayload,
    PipelineRunCreatedResponse,
    PipelineRunRequest,
    PipelineRunResponse,
)
from app.application.pipelines.runtime import runtime
from app.domain.pipelines import (
    OperatorNotFoundError,
    PipelineBackpressureError,
    PipelineCapacityError,
    PipelineNotFoundError,
    PipelineStateError,
    RecipeConflictError,
    RecipeDefinition,
    RecipeValidationError,
    TERMINAL_RUN_STATUSES,
    WorkspaceViolationError,
)
from app.services.capacity import capacity_status
from app.services.structured_logging import structured_event

router = APIRouter(prefix='/pipelines', tags=['pipelines'])


def _raise_pipeline_http(exc: Exception) -> None:
    if isinstance(exc, PipelineBackpressureError):
        raise HTTPException(
            status_code=429,
            detail=exc.as_error(),
            headers={'Retry-After': '30'},
        ) from exc
    if isinstance(exc, PipelineCapacityError):
        raise HTTPException(status_code=422, detail=exc.as_error()) from exc
    if isinstance(exc, PipelineNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, (RecipeConflictError, PipelineStateError)):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    raise HTTPException(status_code=422, detail=str(exc)) from exc


def _call(action: Callable[[], Any]) -> Any:
    try:
        return action()
    except (
        OperatorNotFoundError,
        PipelineNotFoundError,
        PipelineStateError,
        RecipeConflictError,
        RecipeValidationError,
        WorkspaceViolationError,
        TypeError,
        ValueError,
    ) as exc:
        _raise_pipeline_http(exc)


def _recipe(payload: PipelineRecipePayload) -> RecipeDefinition:
    return RecipeDefinition.from_dict(payload.model_dump())


def _request_actor(request: Request) -> str:
    actor = getattr(request.state, 'security_actor', None)
    if not isinstance(actor, str) or not actor:
        raise HTTPException(status_code=500, detail='authenticated request actor is unavailable')
    return actor


def _reject_human_gate_input(gate_status: dict[str, bool]) -> None:
    reserved = sorted(gate for gate in gate_status if gate.startswith('reviewer_'))
    if reserved:
        raise HTTPException(
            status_code=422,
            detail={
                'code': 'human_approval_required',
                'gates': reserved,
                'message': 'Use the explicit Atelier human approval endpoint.',
            },
        )


@router.get('/operators')
async def list_operators() -> dict[str, Any]:
    runtime.initialize()
    return {'operators': [spec.__dict__ for spec in runtime.operators.list_specs()]}


@router.get('/capacity')
async def get_capacity_status() -> dict[str, Any]:
    runtime.initialize()
    return capacity_status(runtime.repository, runtime.engine.capacity_limits)


@router.post('/recipes', status_code=201)
async def create_recipe(payload: PipelineRecipePayload) -> dict[str, Any]:
    runtime.initialize()
    recipe = _call(lambda: _recipe(payload))
    created = _call(lambda: runtime.engine.register_recipe(recipe))
    return {'created': bool(created), 'recipe': recipe.as_dict(), 'fingerprint': recipe.fingerprint}


@router.get('/recipes')
async def list_recipes() -> dict[str, Any]:
    runtime.initialize()
    return {'recipes': runtime.repository.list_recipes()}


@router.get('/recipes/{recipe_id}/{version}')
async def get_recipe(recipe_id: str, version: int) -> dict[str, Any]:
    runtime.initialize()
    recipe = _call(lambda: runtime.repository.get_recipe(recipe_id, version))
    return {'recipe': recipe.as_dict(), 'fingerprint': recipe.fingerprint}


@router.post('/plan')
async def plan_pipeline(payload: PipelinePlanRequest) -> dict[str, Any]:
    runtime.initialize()
    _reject_human_gate_input(payload.gate_status)
    recipe = _call(
        lambda: runtime.repository.get_recipe(payload.recipe_id, payload.recipe_version)
    )
    return cast(
        dict[str, Any],
        _call(
            lambda: runtime.engine.plan(
                recipe,
                payload.inputs,
                gate_status=payload.gate_status,
                workspace=payload.workspace or 'planned',
            )
        ),
    )


@router.post('/runs', response_model=PipelineRunCreatedResponse, status_code=202)
async def create_run(payload: PipelineRunRequest) -> PipelineRunCreatedResponse:
    runtime.initialize()
    _reject_human_gate_input(payload.gate_status)
    recipe = _call(
        lambda: runtime.repository.get_recipe(payload.recipe_id, payload.recipe_version)
    )
    run, deduplicated = _call(
        lambda: runtime.engine.create_run(
            recipe,
            payload.inputs,
            workspace=payload.workspace,
            gate_status=payload.gate_status,
            priority=payload.priority,
            force=payload.force,
        )
    )
    if not deduplicated or run['status'] == 'queued':
        await runtime.scheduler.submit(str(run['run_id']), int(run['priority']))
    structured_event(
        'pipeline.run.created',
        run_id=str(run['run_id']),
        recipe_id=str(run['recipe_id']),
        deduplicated=deduplicated,
    )
    return PipelineRunCreatedResponse(deduplicated=deduplicated, run=run)


@router.get('/runs', response_model=list[PipelineRunResponse])
async def list_runs(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[dict[str, Any]]:
    runtime.initialize()
    return runtime.repository.list_runs(limit=limit, offset=offset)


@router.get('/runs/{run_id}/events', response_model=list[PipelineEventResponse])
async def get_events(
    run_id: str,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
) -> list[dict[str, Any]]:
    runtime.initialize()
    return cast(
        list[dict[str, Any]],
        _call(lambda: runtime.repository.events(run_id, after=after, limit=limit)),
    )


async def _event_stream(run_id: str, after: int) -> AsyncIterator[str]:
    cursor = after
    terminal = {status.value for status in TERMINAL_RUN_STATUSES}
    while True:
        events = runtime.repository.events(run_id, after=cursor, limit=500)
        for event in events:
            cursor = int(event['sequence'])
            payload = json.dumps(event, ensure_ascii=False)
            yield f"id: {cursor}\nevent: {event['type']}\ndata: {payload}\n\n"
        run = runtime.repository.get_run(run_id, include_stages=False)
        if run['status'] in terminal and not events:
            break
        if not events:
            yield ': keep-alive\n\n'
        await asyncio.sleep(0.25)


@router.get('/runs/{run_id}/stream')
async def stream_events(
    run_id: str,
    after: int = Query(default=0, ge=0),
) -> StreamingResponse:
    runtime.initialize()
    _call(lambda: runtime.repository.get_run(run_id, include_stages=False))
    return StreamingResponse(
        _event_stream(run_id, after),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache'},
    )


@router.get('/runs/{run_id}', response_model=PipelineRunResponse)
async def get_run(run_id: str) -> dict[str, Any]:
    runtime.initialize()
    return cast(dict[str, Any], _call(lambda: runtime.repository.get_run(run_id)))


@router.get('/runs/{run_id}/artifacts/{digest}')
async def download_run_artifact(run_id: str, digest: str) -> FileResponse:
    if len(digest) != 64 or any(character not in '0123456789abcdefABCDEF' for character in digest):
        raise HTTPException(status_code=422, detail='artifact digest must be SHA-256')
    runtime.initialize()
    run = cast(dict[str, Any], _call(lambda: runtime.repository.get_run(run_id)))
    linked = next(
        (
            artifact
            for stage in run.get('stages', [])
            for artifact in stage.get('artifacts', [])
            if artifact.get('digest') == digest.lower()
        ),
        None,
    )
    if linked is None:
        raise HTTPException(status_code=404, detail='artifact is not linked to this run')
    stored = runtime.artifacts.resolve(digest.lower())
    if stored is None:
        raise HTTPException(status_code=404, detail='artifact content is unavailable')
    filename = Path(str(linked.get('path') or digest)).name
    return FileResponse(stored, filename=filename)


@router.get('/runs/{run_id}/gates')
async def get_run_gates(run_id: str) -> dict[str, Any]:
    runtime.initialize()
    status = _call(lambda: runtime.repository.gate_status(run_id))
    decisions = _call(lambda: runtime.repository.gate_decisions(run_id))
    return {'run_id': run_id, 'gate_status': status, 'decisions': decisions}


@router.post('/runs/{run_id}/gates', status_code=201)
async def update_run_gates(
    run_id: str, payload: PipelineGateDecisionRequest, request: Request
) -> dict[str, Any]:
    runtime.initialize()
    _reject_human_gate_input(payload.gate_status)
    actor_id = _request_actor(request)
    return cast(
        dict[str, Any],
        _call(
            lambda: runtime.engine.update_gates(
                run_id,
                payload.gate_status,
                authority=actor_id,
                evidence={
                    **payload.evidence,
                    'request_id': getattr(request.state, 'request_id', ''),
                    'actor_id': actor_id,
                },
            )
        ),
    )


async def _control(run_id: str, action: str) -> dict[str, Any]:
    runtime.initialize()
    method = getattr(runtime.engine, action)
    run = _call(lambda: method(run_id))
    if action in {'resume', 'retry'}:
        await runtime.scheduler.submit(run_id, int(run['priority']))
    return cast(dict[str, Any], run)


@router.post('/runs/{run_id}/pause', response_model=PipelineRunResponse)
async def pause_run(run_id: str) -> dict[str, Any]:
    return await _control(run_id, 'pause')


@router.post('/runs/{run_id}/resume', response_model=PipelineRunResponse)
async def resume_run(run_id: str) -> dict[str, Any]:
    return await _control(run_id, 'resume')


@router.post('/runs/{run_id}/retry', response_model=PipelineRunResponse)
async def retry_run(run_id: str) -> dict[str, Any]:
    return await _control(run_id, 'retry')


@router.post('/runs/{run_id}/retry-safe', response_model=PipelineRunResponse)
async def safe_retry_run(run_id: str) -> dict[str, Any]:
    return await _control(run_id, 'safe_retry')


@router.post('/runs/{run_id}/cancel', response_model=PipelineRunResponse)
async def cancel_run(run_id: str) -> dict[str, Any]:
    return await _control(run_id, 'cancel')


@router.post('/runs/{run_id}/rollback', response_model=PipelineRunResponse)
async def rollback_run(run_id: str) -> dict[str, Any]:
    return await _control(run_id, 'rollback')
