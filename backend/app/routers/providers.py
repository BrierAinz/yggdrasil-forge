"""Provider capabilities, health, and audited manual-import API."""

from __future__ import annotations

from typing import Any, NoReturn

from fastapi import APIRouter, HTTPException, Query

from app.api.schemas.providers import (
    ManualImportRequest,
    ProviderCatalogEntry,
    ProviderExecutionDetail,
    ProviderExecutionSummary,
)
from app.application.providers.runtime import get_provider_runtime
from app.domain.providers import (
    ProviderCircuitOpenError,
    ProviderNotFoundError,
    ProviderRequestError,
    ProviderTransientError,
    ProviderUnavailableError,
)

router = APIRouter(prefix='/providers', tags=['providers'])


def _raise_provider_http(exc: Exception) -> NoReturn:
    if isinstance(exc, ProviderNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, ProviderRequestError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, (ProviderUnavailableError, ProviderCircuitOpenError)):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if isinstance(exc, ProviderTransientError):
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    raise HTTPException(status_code=500, detail='provider operation failed') from exc


@router.get('', response_model=list[ProviderCatalogEntry])
async def list_providers() -> list[dict[str, Any]]:
    return await get_provider_runtime().service.catalog()


@router.get('/executions', response_model=list[ProviderExecutionSummary])
async def list_provider_executions(
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return get_provider_runtime().repository.list(limit=limit)


@router.get('/executions/{execution_id}', response_model=ProviderExecutionDetail)
async def get_provider_execution(execution_id: str) -> dict[str, Any]:
    item = get_provider_runtime().repository.get(execution_id)
    if item is None:
        raise HTTPException(status_code=404, detail='provider execution not found')
    return item


@router.get('/{provider_name}/health')
async def provider_health(
    provider_name: str,
    probe: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        return await get_provider_runtime().service.health(provider_name, probe=probe)
    except ProviderNotFoundError as exc:
        _raise_provider_http(exc)


@router.post('/imports', response_model=ProviderExecutionDetail, status_code=201)
async def import_image(request: ManualImportRequest) -> dict[str, Any]:
    try:
        return await get_provider_runtime().service.execute(
            'manual-import',
            'import_image',
            {'source_path': request.source_path},
            workspace_rel=request.workspace,
            timeout_seconds=60.0,
        )
    except (
        ProviderNotFoundError,
        ProviderRequestError,
        ProviderUnavailableError,
        ProviderCircuitOpenError,
        ProviderTransientError,
    ) as exc:
        _raise_provider_http(exc)
