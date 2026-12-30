"""Spawned execution for operators that need hard cancellation semantics."""

from __future__ import annotations

import asyncio
from importlib import import_module
from multiprocessing.queues import Queue
from pathlib import Path
from typing import Any

from app.domain.pipelines import OperatorContext, OperatorExecutionError, OperatorResult


class IsolatedOperatorCancelled(OperatorExecutionError):
    """The parent cancelled and terminated an isolated operator process."""


class IsolatedOperatorTimeout(TimeoutError):
    """The parent timeout terminated an isolated operator process."""


async def _noop_emit(_event_type: str, _payload: dict[str, Any]) -> None:
    return None


async def _never_cancelled() -> bool:
    return False


def _operator_type(module_name: str, qualname: str) -> type[Any]:
    target: Any = import_module(module_name)
    for part in qualname.split('.'):
        target = getattr(target, part)
    if not isinstance(target, type):
        raise TypeError(f'isolated operator is not a class: {module_name}.{qualname}')
    return target


def run_operator_process(
    module_name: str,
    qualname: str,
    run_id: str,
    stage_id: str,
    attempt: int,
    workspace: str,
    inputs: dict[str, Any],
    result_queue: Queue[dict[str, Any]],
) -> None:
    """Execute one registered operator and return only portable result data."""
    try:
        operator = _operator_type(module_name, qualname)()
        context = OperatorContext(
            run_id=run_id,
            stage_id=stage_id,
            attempt=attempt,
            workspace=Path(workspace),
            emit=_noop_emit,
            is_cancelled=_never_cancelled,
        )
        result = asyncio.run(operator.execute(context, inputs))
        if not isinstance(result, OperatorResult):
            raise TypeError('isolated operator returned an invalid result')
        result_queue.put(
            {
                'ok': True,
                'outputs': result.outputs,
                'artifacts': [
                    {
                        'path': str(artifact.path),
                        'role': artifact.role,
                        'kind': artifact.kind,
                    }
                    for artifact in result.artifacts
                ],
            }
        )
    except BaseException as exc:  # pragma: no cover - exercised through the parent
        result_queue.put(
            {
                'ok': False,
                'error_type': type(exc).__name__,
                'error_message': str(exc),
            }
        )
