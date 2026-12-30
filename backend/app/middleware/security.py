"""Request limits, host policy, LAN authentication, and mutation auditing."""

from __future__ import annotations

import json
import logging
from time import perf_counter
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.persistence.audit_repository import AuditRepository
from app.persistence.database import Database
from app.persistence.paths import database_path
from app.services.security import (
    SAFE_METHODS,
    authorize_mutation,
    get_security_config,
    host_allowed,
    origin_allowed,
    valid_request_id,
)
from app.services.structured_logging import bind_observability, structured_event

def _headers(scope: Scope) -> dict[str, str]:
    return {
        key.decode('latin-1').lower(): value.decode('latin-1')
        for key, value in scope.get('headers', [])
    }


async def _json_response(
    scope: Scope,
    receive: Receive,
    send: Send,
    status_code: int,
    detail: str,
    *,
    request_id: str | None = None,
    challenge: bool = False,
) -> None:
    body = json.dumps({'detail': detail}, ensure_ascii=False).encode('utf-8')
    headers = [
        (b'content-type', b'application/json; charset=utf-8'),
        (b'content-length', str(len(body)).encode('ascii')),
    ]
    if request_id:
        headers.append((b'x-request-id', request_id.encode('ascii')))
    if challenge:
        headers.append((b'www-authenticate', b'Bearer'))
    await send({'type': 'http.response.start', 'status': status_code, 'headers': headers})
    await send({'type': 'http.response.body', 'body': body})


class RequestBodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get('type') != 'http' or str(scope.get('method', '')).upper() in SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        content_encoding = headers.get('content-encoding', 'identity').lower()
        if content_encoding not in {'', 'identity'}:
            await _json_response(
                scope, receive, send, 415, 'Los cuerpos comprimidos no están permitidos.'
            )
            return
        config = get_security_config()
        content_type = headers.get('content-type', '').lower()
        limit = config.max_upload_bytes if content_type.startswith('multipart/form-data') else config.max_json_bytes
        raw_length = headers.get('content-length')
        if raw_length and raw_length.isdigit() and int(raw_length) > limit:
            await _json_response(
                scope,
                receive,
                send,
                413,
                f'El cuerpo excede el límite de {limit} bytes.',
            )
            return

        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message.get('type') == 'http.disconnect':
                await self.app(scope, receive, send)
                return
            chunk = bytes(message.get('body', b''))
            size += len(chunk)
            if size > limit:
                await _json_response(
                    scope,
                    receive,
                    send,
                    413,
                    f'El cuerpo excede el límite de {limit} bytes.',
                )
                return
            chunks.append(chunk)
            if not message.get('more_body', False):
                break

        body = b''.join(chunks)
        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if replayed:
                return {'type': 'http.disconnect'}
            replayed = True
            return {'type': 'http.request', 'body': body, 'more_body': False}

        await self.app(scope, replay, send)


class SecurityBoundaryMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _audit(
        *,
        actor: str,
        method: str,
        path: str,
        outcome: str,
        request_id: str,
        status_code: int,
        mode: str,
    ) -> None:
        try:
            AuditRepository(Database(database_path())).record(
                event_type='http.mutation',
                actor=actor,
                action=method,
                target=path,
                outcome=outcome,
                request_id=request_id,
                details={'status_code': status_code, 'security_mode': mode},
            )
        except Exception:
            # Auditing must never replace the original HTTP result.
            pass

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get('type') != 'http':
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        incoming_id = headers.get('x-request-id')
        request_id = (
            incoming_id
            if incoming_id is not None and valid_request_id(incoming_id)
            else uuid4().hex
        )
        method = str(scope.get('method', 'GET')).upper()
        path = str(scope.get('path', '/'))
        config = get_security_config()
        client = scope.get('client') or ('', 0)
        client_host = str(client[0])
        mutation = method not in SAFE_METHODS and path.startswith('/api/v1')

        if not host_allowed(headers.get('host'), config):
            if mutation:
                self._audit(
                    actor='host:denied', method=method, path=path, outcome='denied',
                    request_id=request_id, status_code=400, mode=config.mode,
                )
            await _json_response(
                scope, receive, send, 400, 'Host no permitido.', request_id=request_id
            )
            return

        origin = headers.get('origin')
        if mutation and origin is not None and not origin_allowed(origin, config):
            self._audit(
                actor='origin:denied',
                method=method,
                path=path,
                outcome='denied',
                request_id=request_id,
                status_code=403,
                mode=config.mode,
            )
            await _json_response(
                scope,
                receive,
                send,
                403,
                'Origin no permitido para una mutación.',
                request_id=request_id,
            )
            return

        decision = authorize_mutation(method, client_host, headers)
        if mutation and not decision.allowed:
            self._audit(
                actor=decision.actor, method=method, path=path, outcome='denied',
                request_id=request_id, status_code=decision.status_code, mode=config.mode,
            )
            await _json_response(
                scope,
                receive,
                send,
                decision.status_code,
                decision.detail,
                request_id=request_id,
                challenge=decision.challenge,
            )
            return

        status_code = 500
        started = perf_counter()
        scope.setdefault('state', {})['request_id'] = request_id
        scope['state']['security_actor'] = decision.actor
        scope['state']['security_principal'] = decision.principal
        scope['state']['security_mode'] = config.mode

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code
            if message.get('type') == 'http.response.start':
                status_code = int(message.get('status', 500))
                response_headers = list(message.get('headers', []))
                response_headers.extend(
                    [
                        (b'x-request-id', request_id.encode('ascii')),
                        (b'x-content-type-options', b'nosniff'),
                        (b'referrer-policy', b'no-referrer'),
                        (b'permissions-policy', b'camera=(), microphone=(), geolocation=()'),
                    ]
                )
                message = {**message, 'headers': response_headers}
            await send(message)

        try:
            with bind_observability(request_id=request_id):
                await self.app(scope, receive, send_with_headers)
        finally:
            structured_event(
                'http.request.completed',
                level=logging.ERROR if status_code >= 500 else logging.INFO,
                method=method,
                path=path,
                status_code=status_code,
                duration_ms=round((perf_counter() - started) * 1000, 3),
                request_id=request_id,
            )
            if mutation:
                outcome = 'succeeded' if status_code < 400 else 'failed'
                self._audit(
                    actor=decision.actor,
                    method=method,
                    path=path,
                    outcome=outcome,
                    request_id=request_id,
                    status_code=status_code,
                    mode=config.mode,
                )
