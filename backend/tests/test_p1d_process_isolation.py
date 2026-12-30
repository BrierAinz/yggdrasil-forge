from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable

import pytest

from app.application.pipelines.engine import PipelineEngine
from app.application.pipelines.operators import default_operator_registry
from app.application.pipelines.process_worker import (
    IsolatedOperatorCancelled,
    IsolatedOperatorTimeout,
)
from app.domain.pipelines import OperatorContext, RecipeDefinition
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.pipeline_repository import PipelineRepository


def _context(tmp_path: Path, cancelled: Callable[[], bool]) -> OperatorContext:
    async def emit(_event: str, _payload: dict[str, Any]) -> None:
        return None

    async def is_cancelled() -> bool:
        return bool(cancelled())

    return OperatorContext('run', 'stage', 1, tmp_path, emit, is_cancelled)


@pytest.mark.asyncio
async def test_isolated_operator_timeout_terminates_process(tmp_path: Path) -> None:
    operator = default_operator_registry(include_diagnostics=True).get(
        'test_process_sleep', '1'
    )
    started = asyncio.get_running_loop().time()

    with pytest.raises(IsolatedOperatorTimeout):
        await PipelineEngine._execute_operator(
            operator,
            _context(tmp_path, lambda: False),
            {'seconds': 3.0},
        )

    assert asyncio.get_running_loop().time() - started < 3.0


@pytest.mark.asyncio
async def test_isolated_operator_cancel_terminates_process(tmp_path: Path) -> None:
    state = {'cancelled': False}
    operator = default_operator_registry(include_diagnostics=True).get(
        'test_process_sleep', '1'
    )
    task = asyncio.create_task(
        PipelineEngine._execute_operator(
            operator,
            _context(tmp_path, lambda: state['cancelled']),
            {'seconds': 3.0},
        )
    )
    await asyncio.sleep(0.1)
    state['cancelled'] = True

    with pytest.raises(IsolatedOperatorCancelled):
        await task


@pytest.mark.asyncio
async def test_pipeline_persists_hard_cancel_for_isolated_operator(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    repository = PipelineRepository(database)
    engine = PipelineEngine(
        repository,
        default_operator_registry(include_diagnostics=True),
        ArtifactStore(database, tmp_path / 'artifacts'),
        tmp_path / 'workspaces',
    )
    recipe = RecipeDefinition.from_dict(
        {
            'id': 'p1d-cancel',
            'version': 1,
            'stages': [{'id': 'sleep', 'operator': 'test_process_sleep'}],
        }
    )
    run, _ = engine.create_run(recipe, {'seconds': 3.0})
    task = asyncio.create_task(engine.execute_run(str(run['run_id'])))
    await asyncio.sleep(0.1)
    engine.cancel(str(run['run_id']))
    result = await task

    assert result['status'] == 'cancelled'
    assert result['error']['hard_cancel'] is True
    assert result['error']['retry_class'] == 'cancelled'
    assert result['stages'][0]['error']['hard_cancel'] is True
