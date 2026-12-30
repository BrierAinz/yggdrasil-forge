from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.application.pipelines.engine import PipelineEngine
from app.application.pipelines.operators import (
    OperatorRegistry,
    default_operator_registry,
    synthetic_recipe,
)
from app.application.pipelines.runtime import PipelineRuntime
from app.application.pipelines.scheduler import PipelineScheduler
from app.domain.pipelines import (
    OperatorContext,
    OperatorResult,
    OperatorSpec,
    PipelineLeaseLostError,
    PipelineStateError,
    RecipeDefinition,
    RecipeConflictError,
    RecipeValidationError,
    WorkspaceViolationError,
)
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.generation_broker_repository import GenerationBrokerRepository
from app.persistence.pipeline_repository import PipelineRepository
from app.routers import pipelines as pipelines_router


@dataclass
class Harness:
    database: Database
    repository: PipelineRepository
    operators: OperatorRegistry
    engine: PipelineEngine
    workspace: Path


def harness(tmp_path: Path) -> Harness:
    database = Database(tmp_path / 'forja.sqlite3')
    repository = PipelineRepository(database)
    operators = default_operator_registry(include_diagnostics=True)
    workspace = tmp_path / 'workspaces'
    engine = PipelineEngine(
        repository,
        operators,
        ArtifactStore(database, tmp_path / 'artifacts'),
        workspace,
    )
    return Harness(database, repository, operators, engine, workspace)


@pytest.mark.asyncio
async def test_blocking_operator_runs_outside_event_loop_thread(tmp_path: Path) -> None:
    class BlockingOperator:
        spec = OperatorSpec(name='blocking_test', version='1', blocking=True)

        def __init__(self) -> None:
            self.thread_id: int | None = None

        async def execute(
            self, context: OperatorContext, inputs: dict[str, Any]
        ) -> OperatorResult:
            self.thread_id = threading.get_ident()
            return OperatorResult(outputs={'workspace': str(context.workspace)})

    async def emit(_event: str, _payload: dict[str, Any]) -> None:
        return None

    async def is_cancelled() -> bool:
        return False

    operator = BlockingOperator()
    context = OperatorContext('run', 'stage', 1, tmp_path, emit, is_cancelled)

    result = await PipelineEngine._execute_operator(operator, context, {})

    assert operator.thread_id is not None
    assert operator.thread_id != threading.get_ident()
    assert result.outputs == {'workspace': str(tmp_path)}


def recipe(raw_stages: list[dict[str, Any]], *, recipe_id: str = 'test') -> RecipeDefinition:
    return RecipeDefinition.from_dict(
        {'id': recipe_id, 'version': 1, 'description': '', 'stages': raw_stages}
    )


def test_recipe_validates_missing_dependencies_and_cycles() -> None:
    with pytest.raises(RecipeValidationError, match='missing dependencies'):
        recipe([{'id': 'one', 'operator': 'core_echo', 'needs': ['absent']}])
    with pytest.raises(RecipeValidationError, match='cycle'):
        recipe(
            [
                {'id': 'one', 'operator': 'core_echo', 'needs': ['two']},
                {'id': 'two', 'operator': 'core_echo', 'needs': ['one']},
            ]
        )


def test_recipe_fingerprint_is_stable_and_order_is_topological() -> None:
    definition = recipe(
        [
            {'id': 'final', 'operator': 'core_echo', 'needs': ['start']},
            {'id': 'start', 'operator': 'core_echo'},
        ]
    )
    restored = RecipeDefinition.from_dict(definition.as_dict())

    assert [stage.id for stage in definition.topological_stages()] == ['start', 'final']
    assert restored.fingerprint == definition.fingerprint


def test_plan_reports_gates_and_never_executes(tmp_path: Path) -> None:
    item = harness(tmp_path)
    gated = recipe(
        [{'id': 'approval', 'operator': 'core_echo', 'gates': ['reviewer_approved']}]
    )

    blocked = item.engine.plan(gated, {}, gate_status={})
    ready = item.engine.plan(gated, {}, gate_status={'reviewer_approved': True})

    assert blocked['ready'] is False
    assert blocked['missing_gates'] == ['reviewer_approved']
    assert ready['ready'] is True
    assert item.repository.list_runs() == []


@pytest.mark.asyncio
async def test_gate_decisions_unblock_resume_without_rewriting_submission(
    tmp_path: Path,
) -> None:
    item = harness(tmp_path)
    gated = recipe(
        [
            {'id': 'prepare', 'operator': 'core_echo', 'config': {'value': 'prepared'}},
            {
                'id': 'approval',
                'operator': 'core_echo',
                'needs': ['prepare'],
                'gates': ['reviewer_approved'],
                'config': {'value': 'approved'},
            },
        ],
        recipe_id='revisable-gates',
    )
    created, _ = item.engine.create_run(gated, {'brief': 'A3'})
    run_id = str(created['run_id'])

    blocked = await item.engine.execute_run(run_id)
    original_inputs = blocked['inputs']
    assert blocked['status'] == 'blocked'

    with pytest.raises(PipelineStateError, match='not declared'):
        item.engine.update_gates(run_id, {'invented': True}, authority='Reviewer')

    update = item.engine.update_gates(
        run_id,
        {'reviewer_approved': True},
        authority='Reviewer',
        evidence={'record': 'approval.md', 'api_token': 'must-not-persist'},
    )
    item.engine.resume(run_id)
    completed = await item.engine.execute_run(run_id)

    assert update['gate_status'] == {'reviewer_approved': True}
    assert completed['status'] == 'completed'
    assert completed['inputs'] == original_inputs
    assert completed['stages'][-1]['inputs']['pipeline_gate_status'] == {
        'reviewer_approved': True
    }
    assert item.repository.gate_decisions(run_id)[0]['evidence'] == {
        'record': 'approval.md',
        'api_token': '[REDACTED]',
    }


def test_recipe_version_is_immutable(tmp_path: Path) -> None:
    item = harness(tmp_path)
    original = recipe([{'id': 'one', 'operator': 'core_echo'}], recipe_id='immutable')
    changed = recipe(
        [{'id': 'one', 'operator': 'core_echo', 'config': {'changed': True}}],
        recipe_id='immutable',
    )

    assert item.engine.register_recipe(original) is True
    assert item.engine.register_recipe(original) is False
    with pytest.raises(RecipeConflictError, match='another definition'):
        item.engine.register_recipe(changed)


@pytest.mark.asyncio
async def test_synthetic_recipe_checkpoints_artifact_and_events(tmp_path: Path) -> None:
    item = harness(tmp_path)
    definition = synthetic_recipe()
    run, deduplicated = item.engine.create_run(definition, {'value': {'brief': 'A3'}})

    result = await item.engine.execute_run(str(run['run_id']))

    assert deduplicated is False
    assert result['status'] == 'completed'
    assert [stage['status'] for stage in result['stages']] == ['completed', 'completed']
    checkpoint = item.workspace / result['workspace'] / 'artifacts' / 'result.json'
    assert checkpoint.is_file()
    assert result['stages'][1]['artifacts'][0]['digest']
    event_types = [event['type'] for event in item.repository.events(result['run_id'])]
    assert event_types == [
        'run_created',
        'run_running',
        'stage_started',
        'operator_echo',
        'stage_completed',
        'stage_started',
        'stage_completed',
        'run_completed',
    ]
    last_sequence = item.repository.events(result['run_id'])[3]['sequence']
    replay = item.repository.events(result['run_id'], after=last_sequence)
    assert replay[0]['type'] == 'stage_completed'


def test_run_creation_deduplicates_unless_forced(tmp_path: Path) -> None:
    item = harness(tmp_path)
    definition = synthetic_recipe()

    first, first_deduplicated = item.engine.create_run(definition, {'value': 1})
    second, second_deduplicated = item.engine.create_run(definition, {'value': 1})
    forced, forced_deduplicated = item.engine.create_run(
        definition, {'value': 1}, force=True
    )

    assert first_deduplicated is False
    assert second_deduplicated is True
    assert second['run_id'] == first['run_id']
    assert forced_deduplicated is False
    assert forced['run_id'] != first['run_id']


@pytest.mark.asyncio
async def test_retry_does_not_repeat_completed_stages(tmp_path: Path) -> None:
    item = harness(tmp_path)
    definition = recipe(
        [
            {'id': 'stable', 'operator': 'core_echo'},
            {'id': 'unstable', 'operator': 'test_fail_until', 'needs': ['stable']},
        ],
        recipe_id='retryable',
    )
    run, _ = item.engine.create_run(definition, {'value': 'kept', 'failures': 1})
    run_id = str(run['run_id'])

    failed = await item.engine.execute_run(run_id)
    item.engine.retry(run_id)
    completed = await item.engine.execute_run(run_id)

    assert failed['status'] == 'failed'
    assert completed['status'] == 'completed'
    stable = [stage for stage in completed['stages'] if stage['stage_id'] == 'stable']
    unstable = [stage for stage in completed['stages'] if stage['stage_id'] == 'unstable']
    assert len(stable) == 1
    assert [(stage['attempt'], stage['status']) for stage in unstable] == [
        (1, 'failed'),
        (2, 'completed'),
    ]


@pytest.mark.asyncio
async def test_pause_and_resume_continue_after_checkpoint(tmp_path: Path) -> None:
    item = harness(tmp_path)
    definition = recipe(
        [
            {'id': 'slow', 'operator': 'test_sleep'},
            {'id': 'after', 'operator': 'core_echo', 'needs': ['slow']},
        ],
        recipe_id='pausable',
    )
    run, _ = item.engine.create_run(definition, {'seconds': 0.08, 'value': 'next'})
    run_id = str(run['run_id'])

    task = asyncio.create_task(item.engine.execute_run(run_id))
    await asyncio.sleep(0.02)
    item.engine.pause(run_id)
    paused = await task
    item.engine.resume(run_id)
    completed = await item.engine.execute_run(run_id)

    assert paused['status'] == 'paused'
    assert completed['status'] == 'completed'
    slow = [stage for stage in completed['stages'] if stage['stage_id'] == 'slow']
    assert len(slow) == 1


@pytest.mark.asyncio
async def test_running_cancel_is_cooperative_and_persisted(tmp_path: Path) -> None:
    item = harness(tmp_path)
    definition = recipe(
        [{'id': 'slow', 'operator': 'test_sleep'}], recipe_id='cancellable'
    )
    run, _ = item.engine.create_run(definition, {'seconds': 0.2})
    run_id = str(run['run_id'])

    task = asyncio.create_task(item.engine.execute_run(run_id))
    await asyncio.sleep(0.03)
    item.engine.cancel(run_id)
    cancelled = await task

    assert cancelled['status'] == 'cancelled'
    assert cancelled['cancel_requested'] is True
    assert any(event['type'] == 'cancel_requested' for event in item.repository.events(run_id))


@pytest.mark.asyncio
async def test_workspace_escape_fails_closed_without_writing(tmp_path: Path) -> None:
    item = harness(tmp_path)
    definition = recipe(
        [
            {
                'id': 'write',
                'operator': 'core_write_json',
                'config': {'path': '../escape.json'},
            }
        ],
        recipe_id='safe-paths',
    )
    run, _ = item.engine.create_run(definition, {'value': 'secret'})

    result = await item.engine.execute_run(str(run['run_id']))

    assert result['status'] == 'failed'
    assert result['error']['type'] == 'WorkspaceViolationError'
    assert not (item.workspace / 'runs' / 'escape.json').exists()
    with pytest.raises(WorkspaceViolationError):
        item.engine.create_run(definition, {}, workspace='../outside')


def test_recovery_marks_orphan_honestly_and_keeps_it_resumable(tmp_path: Path) -> None:
    item = harness(tmp_path)
    definition = recipe([{'id': 'stage', 'operator': 'core_echo'}], recipe_id='orphan')
    run, _ = item.engine.create_run(definition, {'value': 1})
    run_id = str(run['run_id'])
    assert item.repository.claim_run(run_id, 'orphan-lease') is True
    item.repository.start_stage(
        run_id,
        'stage',
        'core_echo',
        '1',
        {'value': 1},
        lease_token='orphan-lease',
    )
    assert item.repository.recover_orphans() == []
    with item.database.transaction() as connection:
        connection.execute(
            'UPDATE pipeline_runs SET lease_expires_iso = ? WHERE run_id = ?',
            ('1970-01-01T00:00:00+00:00', run_id),
        )

    recovered = item.repository.recover_orphans()
    state = item.repository.get_run(run_id)

    assert recovered == [run_id]
    assert state['status'] == 'paused'
    assert state['pause_requested'] is True
    assert state['stages'][0]['status'] == 'failed'
    assert state['stages'][0]['error']['code'] == 'orphaned'


def test_durable_lease_rejects_a_stale_process_after_recovery(tmp_path: Path) -> None:
    item = harness(tmp_path)
    definition = recipe([{'id': 'stage', 'operator': 'core_echo'}], recipe_id='lease')
    run, _ = item.engine.create_run(definition, {'value': 1})
    run_id = str(run['run_id'])

    assert item.repository.claim_run(run_id, 'old-process') is True
    assert item.repository.claim_run(run_id, 'competing-process') is False
    stage_run_id, _ = item.repository.start_stage(
        run_id,
        'stage',
        'core_echo',
        '1',
        {'value': 1},
        lease_token='old-process',
    )
    with item.database.transaction() as connection:
        connection.execute(
            'UPDATE pipeline_runs SET lease_expires_iso = ? WHERE run_id = ?',
            ('1970-01-01T00:00:00+00:00', run_id),
        )
    assert item.repository.recover_orphans() == [run_id]
    item.engine.resume(run_id)
    assert item.repository.claim_run(run_id, 'new-process') is True

    with pytest.raises(PipelineLeaseLostError, match='lease lost'):
        item.repository.complete_stage(
            stage_run_id, {'value': 1}, (), lease_token='old-process'
        )
    assert item.repository.get_run(run_id)['stages'][0]['status'] == 'failed'


class TrackingGpuOperator:
    spec = OperatorSpec(
        name='tracking_gpu',
        version='1',
        output_keys=frozenset({'done'}),
        gpu=True,
    )

    def __init__(self) -> None:
        self.active = 0
        self.maximum = 0

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        self.active += 1
        self.maximum = max(self.maximum, self.active)
        await asyncio.sleep(0.05)
        self.active -= 1
        return OperatorResult(outputs={'done': context.run_id})


@pytest.mark.asyncio
async def test_gpu_stages_are_mutually_exclusive(tmp_path: Path) -> None:
    item = harness(tmp_path)
    operator = TrackingGpuOperator()
    item.operators.register(operator)
    definition = recipe(
        [{'id': 'gpu', 'operator': 'tracking_gpu'}], recipe_id='gpu-exclusive'
    )
    first, _ = item.engine.create_run(definition, {'job': 1}, force=True)
    second, _ = item.engine.create_run(definition, {'job': 2}, force=True)

    await asyncio.gather(
        item.engine.execute_run(str(first['run_id'])),
        item.engine.execute_run(str(second['run_id'])),
    )

    assert operator.maximum == 1


@pytest.mark.asyncio
async def test_gpu_stages_are_mutually_exclusive_across_pipeline_engines(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    operator = TrackingGpuOperator()
    first_operators = OperatorRegistry()
    second_operators = OperatorRegistry()
    first_operators.register(operator)
    second_operators.register(operator)
    workspace = tmp_path / 'workspaces'
    artifacts = tmp_path / 'artifacts'
    first_engine = PipelineEngine(
        PipelineRepository(database),
        first_operators,
        ArtifactStore(database, artifacts),
        workspace,
    )
    second_engine = PipelineEngine(
        PipelineRepository(database),
        second_operators,
        ArtifactStore(database, artifacts),
        workspace,
    )
    definition = recipe(
        [{'id': 'gpu', 'operator': 'tracking_gpu'}],
        recipe_id='gpu-exclusive-cross-engine',
    )
    first, _ = first_engine.create_run(definition, {'job': 1}, force=True)
    second, _ = second_engine.create_run(definition, {'job': 2}, force=True)

    await asyncio.gather(
        first_engine.execute_run(str(first['run_id'])),
        second_engine.execute_run(str(second['run_id'])),
    )

    assert operator.maximum == 1
    lease = GenerationBrokerRepository(database).gpu_lease_state('gpu:0')
    assert lease is not None
    assert lease['active'] is False
    assert lease['fencing_token'] == 2


def test_pipeline_gpu_metric_reads_the_shared_durable_lease(tmp_path: Path) -> None:
    item = harness(tmp_path)
    repository = GenerationBrokerRepository(item.database)
    lease = repository.acquire_gpu_lease(
        resource_name='gpu:0',
        owner_kind='generation_job',
        owner_id='external-broker-job',
        ttl_seconds=30,
    )
    assert lease is not None
    assert item.engine.gpu_in_use() is True

    repository.release_gpu_lease(lease)

    assert item.engine.gpu_in_use() is False


class OrderedOperator:
    spec = OperatorSpec(
        name='ordered',
        version='1',
        output_keys=frozenset({'label'}),
    )

    def __init__(self) -> None:
        self.order: list[str] = []
        self.block_started = asyncio.Event()
        self.release = asyncio.Event()

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        label = str(inputs['label'])
        self.order.append(label)
        if label == 'block':
            self.block_started.set()
            await self.release.wait()
        return OperatorResult(outputs={'label': label})


@pytest.mark.asyncio
async def test_scheduler_honors_priority_for_pending_runs(tmp_path: Path) -> None:
    item = harness(tmp_path)
    operator = OrderedOperator()
    item.operators.register(operator)
    definition = recipe([{'id': 'work', 'operator': 'ordered'}], recipe_id='priority')
    block, _ = item.engine.create_run(definition, {'label': 'block'}, priority=0)
    scheduler = PipelineScheduler(item.engine, workers=1)

    await scheduler.start()
    await operator.block_started.wait()
    low, _ = item.engine.create_run(definition, {'label': 'low'}, priority=-10)
    high, _ = item.engine.create_run(definition, {'label': 'high'}, priority=10)
    await scheduler.submit(str(low['run_id']), -10)
    await scheduler.submit(str(high['run_id']), 10)
    operator.release.set()
    await scheduler.wait_idle()
    await scheduler.stop()

    assert operator.order == ['block', 'high', 'low']
    assert item.repository.get_run(str(high['run_id']))['status'] == 'completed'
    assert item.repository.get_run(str(low['run_id']))['status'] == 'completed'


@pytest.mark.asyncio
async def test_logical_rollback_preserves_artifact(tmp_path: Path) -> None:
    item = harness(tmp_path)
    run, _ = item.engine.create_run(synthetic_recipe(), {'value': 'approved'})
    completed = await item.engine.execute_run(str(run['run_id']))
    path = item.workspace / completed['workspace'] / 'artifacts' / 'result.json'

    rolled_back = item.engine.rollback(str(run['run_id']))

    assert rolled_back['status'] == 'cancelled'
    assert rolled_back['rolled_back_iso'] is not None
    assert path.is_file()
    assert item.engine.rollback(str(run['run_id']))['rolled_back_iso'] == rolled_back['rolled_back_iso']


def test_pipeline_api_plans_deduplicates_controls_and_replays_events(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv('FORJA_WORKSPACES_DIR', str(tmp_path / 'workspaces'))
    test_runtime = PipelineRuntime(Database(tmp_path / 'api.sqlite3'))

    async def do_not_execute(_run_id: str, _priority: int | None = None) -> None:
        return None

    monkeypatch.setattr(test_runtime.scheduler, 'submit', do_not_execute)
    monkeypatch.setattr(pipelines_router, 'runtime', test_runtime)

    plan = client.post(
        '/api/v1/pipelines/plan',
        json={
            'recipe_id': 'synthetic',
            'recipe_version': 1,
            'inputs': {'value': 'api'},
        },
    )
    first = client.post(
        '/api/v1/pipelines/runs',
        json={
            'recipe_id': 'synthetic',
            'recipe_version': 1,
            'inputs': {'value': 'api'},
        },
    )
    second = client.post(
        '/api/v1/pipelines/runs',
        json={
            'recipe_id': 'synthetic',
            'recipe_version': 1,
            'inputs': {'value': 'api'},
        },
    )
    run_id = first.json()['run']['run_id']
    cancelled = client.post(f'/api/v1/pipelines/runs/{run_id}/cancel')
    events = client.get(f'/api/v1/pipelines/runs/{run_id}/events')
    stream = client.get(f'/api/v1/pipelines/runs/{run_id}/stream')
    artifact_recipe = RecipeDefinition.from_dict(
        {
            'id': 'api-artifact',
            'version': 1,
            'stages': [{'id': 'write', 'operator': 'core_write_json'}],
        }
    )
    artifact_run, _ = test_runtime.engine.create_run(
        artifact_recipe, {'value': 'downloadable'}, force=True
    )
    artifact_result = asyncio.run(test_runtime.engine.execute_run(str(artifact_run['run_id'])))
    artifact = artifact_result['stages'][0]['artifacts'][0]
    download = client.get(
        f"/api/v1/pipelines/runs/{artifact_run['run_id']}/artifacts/{artifact['digest']}"
    )
    unrelated = client.get(
        f"/api/v1/pipelines/runs/{run_id}/artifacts/{artifact['digest']}"
    )

    assert plan.status_code == 200 and plan.json()['ready'] is True
    assert first.status_code == 202 and first.json()['deduplicated'] is False
    assert second.status_code == 202 and second.json()['deduplicated'] is True
    assert cancelled.status_code == 200 and cancelled.json()['status'] == 'cancelled'
    assert events.status_code == 200
    assert [event['type'] for event in events.json()] == [
        'run_created',
        'cancel_requested',
        'run_cancelled',
    ]
    assert stream.status_code == 200
    assert stream.headers['content-type'].startswith('text/event-stream')
    assert 'event: run_created' in stream.text
    assert download.status_code == 200
    assert download.content
    assert unrelated.status_code == 404


def test_application_lifespan_recovers_orphan_and_stops_scheduler(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import app.main as main_module

    monkeypatch.setenv('FORJA_WORKSPACES_DIR', str(tmp_path / 'workspaces'))
    test_runtime = PipelineRuntime(Database(tmp_path / 'lifespan.sqlite3'))
    test_runtime.initialize()
    run, _ = test_runtime.engine.create_run(synthetic_recipe(), {'value': 'orphan'})
    run_id = str(run['run_id'])
    assert test_runtime.repository.claim_run(run_id, 'lifespan-lease') is True
    test_runtime.repository.start_stage(
        run_id,
        'echo',
        'core_echo',
        '1',
        {'value': 'orphan'},
        lease_token='lifespan-lease',
    )
    with test_runtime.database.transaction() as connection:
        connection.execute(
            'UPDATE pipeline_runs SET lease_expires_iso = ? WHERE run_id = ?',
            ('1970-01-01T00:00:00+00:00', run_id),
        )
    monkeypatch.setattr(main_module, 'pipeline_runtime', test_runtime)
    monkeypatch.setattr(pipelines_router, 'runtime', test_runtime)

    with TestClient(main_module.app) as lifespan_client:
        response = lifespan_client.get(f'/api/v1/pipelines/runs/{run_id}')
        assert response.status_code == 200
        assert response.json()['status'] == 'paused'
        assert test_runtime.scheduler.state()['started'] is True

    assert test_runtime.scheduler.state()['started'] is False
