from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.application.pipelines.engine import PipelineEngine
from app.application.pipelines.operators import OperatorRegistry
from app.domain.pipelines import (
    OperatorContext,
    OperatorResult,
    OperatorSpec,
    PipelineLeaseLostError,
    RecipeDefinition,
)
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.pipeline_repository import PipelineRepository


_TEST_LEASE_TTL_SECONDS = 1.0
_TEST_LEASE_HEARTBEAT_SECONDS = 0.10


class _HoldOperator:
    spec = OperatorSpec(
        name='p1c_hold',
        version='1',
        output_keys=frozenset({'held'}),
        timeout_seconds=5.0,
    )

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        self.started.set()
        await self.release.wait()
        return OperatorResult(outputs={'held': context.run_id})


def _recipe() -> RecipeDefinition:
    return RecipeDefinition.from_dict(
        {
            'id': 'p1c-heartbeat',
            'version': 1,
            'stages': [{'id': 'hold', 'operator': 'p1c_hold'}],
        }
    )


def _engine(
    database: Database,
    operator: _HoldOperator,
    root: Path,
) -> PipelineEngine:
    registry = OperatorRegistry()
    registry.register(operator)
    return PipelineEngine(
        PipelineRepository(database),
        registry,
        ArtifactStore(database, root / 'artifacts'),
        root / 'workspaces',
        # Keep the test ratio representative while leaving enough wall-clock
        # margin for a loaded Windows CI host. Production remains 120s/30s.
        run_lease_ttl_seconds=_TEST_LEASE_TTL_SECONDS,
        run_lease_heartbeat_seconds=_TEST_LEASE_HEARTBEAT_SECONDS,
    )


@pytest.mark.asyncio
async def test_live_heartbeat_prevents_cross_engine_orphan_recovery(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    operator = _HoldOperator()
    first = _engine(database, operator, tmp_path)
    second = _engine(database, operator, tmp_path)
    run, _ = first.create_run(_recipe(), {}, force=True)
    run_id = str(run['run_id'])

    execution = asyncio.create_task(first.execute_run(run_id))
    started_wait = asyncio.create_task(operator.started.wait())
    done, _pending = await asyncio.wait(
        {execution, started_wait},
        timeout=5.0,
        return_when=asyncio.FIRST_COMPLETED,
    )
    if started_wait not in done:
        early = execution.result() if execution.done() else None
        started_wait.cancel()
        await asyncio.gather(started_wait, return_exceptions=True)
        pytest.fail(f'operator did not start; execution={early}')
    assert started_wait.result() is True
    initial = first.repository.get_run(run_id, include_stages=False)
    initial_heartbeat = str(initial['lease_heartbeat_iso'])
    initial_expiry = str(initial['lease_expires_iso'])

    # Wait past the original TTL; only heartbeat renewal can keep this lease
    # active. The wider absolute margin avoids conflating CI jitter with loss.
    await asyncio.sleep(_TEST_LEASE_TTL_SECONDS + 0.20)

    assert second.repository.recover_orphans() == []
    live = second.repository.get_run(run_id, include_stages=False)
    assert live['status'] == 'running'
    assert live['lease_active'] is True
    assert str(live['lease_heartbeat_iso']) > initial_heartbeat
    assert str(live['lease_expires_iso']) > initial_expiry

    operator.release.set()
    completed = await asyncio.wait_for(execution, timeout=1.0)
    assert completed['status'] == 'completed'
    terminal = first.repository.get_run(run_id, include_stages=False)
    assert terminal['lease_active'] is False
    assert terminal['lease_heartbeat_iso'] is None
    assert terminal['lease_expires_iso'] is None


def test_expired_owner_cannot_renew_or_write_before_recovery(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    repository = PipelineRepository(database)
    operator = _HoldOperator()
    engine = _engine(database, operator, tmp_path)
    run, _ = engine.create_run(_recipe(), {}, force=True)
    run_id = str(run['run_id'])

    assert repository.claim_run(run_id, 'expired-owner', ttl_seconds=30.0) is True
    stage_run_id, _ = repository.start_stage(
        run_id,
        'hold',
        'p1c_hold',
        '1',
        {},
        lease_token='expired-owner',
    )
    with database.transaction() as connection:
        connection.execute(
            'UPDATE pipeline_runs SET lease_expires_iso = ? WHERE run_id = ?',
            ('1970-01-01T00:00:00+00:00', run_id),
        )

    with pytest.raises(PipelineLeaseLostError, match='lease lost'):
        repository.assert_lease(run_id, 'expired-owner')
    with pytest.raises(PipelineLeaseLostError, match='lease lost'):
        repository.renew_run_lease(run_id, 'expired-owner', ttl_seconds=30.0)
    with pytest.raises(PipelineLeaseLostError, match='lease lost'):
        repository.complete_stage(
            stage_run_id,
            {'held': run_id},
            (),
            lease_token='expired-owner',
        )

    assert repository.recover_orphans() == [run_id]
    recovered = repository.get_run(run_id)
    assert recovered['status'] == 'paused'
    assert recovered['stages'][0]['status'] == 'failed'
    assert recovered['stages'][0]['error']['code'] == 'orphaned'
    assert recovered['lease_active'] is False


def test_retry_transition_is_atomic_and_not_visible_as_orphan(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    operator = _HoldOperator()
    first = _engine(database, operator, tmp_path)
    second_repository = PipelineRepository(database)
    run, _ = first.create_run(_recipe(), {}, force=True)
    run_id = str(run['run_id'])
    first.repository.set_run_status(
        run_id,
        'failed',
        error={'safe_to_retry': True, 'retry_class': 'timeout'},
    )

    retried = first.retry(run_id)

    assert retried['status'] == 'queued'
    assert retried['error'] is None
    assert second_repository.recover_orphans() == []
    assert second_repository.get_run(run_id, include_stages=False)['status'] == 'queued'
    retry_events = [
        event
        for event in second_repository.events(run_id)
        if event['type'] == 'run_retrying'
    ]
    assert len(retry_events) == 1
    assert retry_events[0]['payload']['status'] == 'queued'


def test_pipeline_repository_facades_preserve_legacy_recipe_access(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    repository = PipelineRepository(database)
    recipe = _recipe()

    assert repository.facade.recipes.save(recipe) is True
    assert repository.facade.recipes.get(recipe.id, recipe.version).fingerprint == recipe.fingerprint
    assert repository.facade.recipes.list()[0]['id'] == recipe.id
