"""Small JSON logging boundary with correlation identifiers.

The application keeps normal Python logging so uvicorn and test capture continue
to work.  Each Forja event is nevertheless a self-contained JSON object, which
makes it useful both in a terminal and in a support bundle collector.
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from typing import Any, Iterator

from app.domain.redaction import redact_sensitive

_logger = logging.getLogger('forja.events')
_request_id: ContextVar[str | None] = ContextVar('forja_request_id', default=None)
_run_id: ContextVar[str | None] = ContextVar('forja_run_id', default=None)
_stage_id: ContextVar[str | None] = ContextVar('forja_stage_id', default=None)
_prompt_id: ContextVar[str | None] = ContextVar('forja_prompt_id', default=None)

_CONTEXT = {
    'request_id': _request_id,
    'run_id': _run_id,
    'stage_id': _stage_id,
    'prompt_id': _prompt_id,
}


@contextmanager
def bind_observability(**values: str | None) -> Iterator[None]:
    """Temporarily bind supported correlation fields to the current task."""
    tokens: list[tuple[ContextVar[str | None], Token[str | None]]] = []
    try:
        for name, value in values.items():
            variable = _CONTEXT.get(name)
            if variable is not None:
                tokens.append((variable, variable.set(value)))
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)


def structured_event(event: str, *, level: int = logging.INFO, **fields: Any) -> None:
    """Emit one redacted, portable JSON event through the standard logger."""
    payload: dict[str, Any] = {
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'event': event,
        **{name: variable.get() for name, variable in _CONTEXT.items()},
        **fields,
    }
    safe = redact_sensitive(payload)
    _logger.log(
        level,
        json.dumps(safe, ensure_ascii=False, sort_keys=True, allow_nan=False),
    )
