"""Sanitized security posture and authenticated audit reads."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request

from app.persistence.audit_repository import AuditRepository
from app.persistence.database import Database
from app.persistence.paths import database_path
from app.services import agent_auth
from app.services.security import get_security_config, is_loopback_client, public_status

router = APIRouter(prefix='/security', tags=['security'])


def _repository() -> AuditRepository:
    return AuditRepository(Database(database_path()))


def _require_audit_access(
    request: Request,
    authorization: str | None = Header(default=None),
    x_forja_token: str | None = Header(default=None),
) -> None:
    config = get_security_config()
    client_host = request.client.host if request.client else None
    if config.mode == 'local' and is_loopback_client(client_host):
        return
    if config.mode != 'lan' or not config.token_configured:
        raise HTTPException(status_code=503, detail='El journal no está disponible en este modo.')
    presented: str | None = None
    if authorization:
        parts = authorization.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == 'bearer':
            presented = parts[1].strip()
    if presented is None and x_forja_token:
        presented = x_forja_token.strip()
    if not agent_auth.verify_token(presented):
        raise HTTPException(
            status_code=401,
            detail='Token LAN inválido o ausente.',
            headers={'WWW-Authenticate': 'Bearer'},
        )


@router.get('/status')
async def security_status() -> dict[str, Any]:
    status = public_status()
    try:
        status['audit'] = _repository().summary()
    except Exception:
        status['audit'] = {'events': 0, 'denied': 0, 'latest_event_iso': None}
        raw_recommendations = status.get('recommendations')
        recommendations = list(raw_recommendations) if isinstance(raw_recommendations, list) else []
        recommendations.append('El journal de auditoría no está disponible.')
        status['recommendations'] = recommendations
    return status


@router.get('/audit')
async def security_audit(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    event_type: str | None = Query(default=None, max_length=100),
    outcome: Literal['succeeded', 'failed', 'denied'] | None = Query(default=None),
    authorization: str | None = Header(default=None),
    x_forja_token: str | None = Header(default=None),
) -> list[dict[str, Any]]:
    _require_audit_access(request, authorization, x_forja_token)
    return _repository().list_events(limit=limit, event_type=event_type, outcome=outcome)
