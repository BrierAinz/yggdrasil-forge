from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from fastapi import WebSocket

from app.routers.generation import _websocket_boundary_allowed


def _socket(*, host: str, origin: str | None) -> WebSocket:
    headers = {'host': host}
    if origin is not None:
        headers['origin'] = origin
    return cast(WebSocket, SimpleNamespace(headers=headers))


def test_progress_websocket_requires_allowed_host_and_browser_origin() -> None:
    assert _websocket_boundary_allowed(
        _socket(host='localhost:8000', origin='http://localhost:5173')
    )
    assert _websocket_boundary_allowed(
        _socket(host='127.0.0.1:8000', origin=None)
    )
    assert not _websocket_boundary_allowed(
        _socket(host='attacker.invalid', origin='http://attacker.invalid')
    )
    assert not _websocket_boundary_allowed(
        _socket(host='localhost:8000', origin='https://attacker.invalid')
    )
