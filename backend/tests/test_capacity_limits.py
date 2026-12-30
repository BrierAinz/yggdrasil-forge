from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.application.apparel.recipe import apparel_v1_recipe
from app.application.design_batches import design_batch_recipe
from app.application.pipelines.engine import PipelineEngine
from app.application.pipelines.operators import default_operator_registry, synthetic_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.domain.pipelines import PipelineBackpressureError, PipelineCapacityError
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.pipeline_repository import PipelineRepository
from app.routers import pipelines as pipelines_router
from app.services.capacity import capacity_status, get_capacity_limits


def _engine(tmp_path: Path, **overrides: int) -> PipelineEngine:
    database = Database(tmp_path / 'forja.sqlite3')
    limits = replace(get_capacity_limits({}), **overrides)
    return PipelineEngine(
        PipelineRepository(database),
        default_operator_registry(),
        ArtifactStore(database, tmp_path / 'artifacts'),
        tmp_path / 'workspaces',
        capacity_limits=limits,
    )


def test_capacity_defaults_are_bounded_and_invalid_values_fail_closed() -> None:
    defaults = get_capacity_limits({})
    invalid = get_capacity_limits(
        {
            'FORJA_MAX_GPU_JOBS': 'many',
            'FORJA_MAX_CANDIDATES_PER_DESIGN': '21',
        }
    )

    assert defaults.valid is True
    assert defaults.max_active_design_batches == 3
    assert defaults.max_gpu_jobs == 1
    assert defaults.max_pending_review == 50
    assert defaults.max_provider_retries == 5
    assert defaults.max_artifact_bytes_per_run == 4 * 1024**3
    assert defaults.max_candidates_per_design == 20
    assert invalid.valid is False
    assert invalid.errors == (
        'FORJA_MAX_GPU_JOBS must be an integer',
        'FORJA_MAX_CANDIDATES_PER_DESIGN must be between 1 and 20',
    )
    assert get_capacity_limits({'FORJA_MAX_GPU_JOBS': '2'}).valid is False


@pytest.mark.parametrize(
    ('overrides', 'inputs', 'resource', 'limit', 'observed'),
    [
        (
            {'max_candidates_per_design': 2},
            {'count': 3, 'retries': 1},
            'candidates_per_design',
            2,
            3,
        ),
        (
            {'max_provider_retries': 1},
            {'count': 1, 'retries': 2},
            'provider_retries',
            1,
            2,
        ),
    ],
)
def test_design_batch_capacity_blocks_before_run_persistence(
    tmp_path: Path,
    overrides: dict[str, int],
    inputs: dict[str, int],
    resource: str,
    limit: int,
    observed: int,
) -> None:
    engine = _engine(tmp_path, **overrides)

    with pytest.raises(PipelineCapacityError) as captured:
        engine.create_run(design_batch_recipe(), inputs, force=True)

    assert captured.value.as_error() == {
        'code': 'capacity_blocked',
        'state': 'blocked',
        'resource': resource,
        'limit': limit,
        'observed': observed,
        'message': str(captured.value),
        'retryable': False,
        'safe_to_retry': False,
    }
    assert engine.repository.list_runs() == []


def test_invalid_capacity_configuration_blocks_all_new_runs(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    limits = get_capacity_limits({'FORJA_MAX_ACTIVE_DESIGN_BATCHES': '0'})
    engine = PipelineEngine(
        PipelineRepository(database),
        default_operator_registry(),
        ArtifactStore(database, tmp_path / 'artifacts'),
        tmp_path / 'workspaces',
        capacity_limits=limits,
    )

    with pytest.raises(PipelineCapacityError, match='must be between') as captured:
        engine.create_run(synthetic_recipe(), {'value': 'blocked'})

    assert captured.value.resource == 'capacity_configuration'
    assert engine.repository.list_runs() == []


@pytest.mark.asyncio
async def test_artifact_limit_blocks_before_artifact_registration(tmp_path: Path) -> None:
    engine = _engine(tmp_path, max_artifact_bytes_per_run=1)
    run, _deduplicated = engine.create_run(
        synthetic_recipe(), {'value': 'larger than one byte'}, force=True
    )

    result = await engine.execute_run(str(run['run_id']))

    assert result['status'] == 'blocked'
    assert result['error']['state'] == 'blocked'
    assert result['error']['resource'] == 'artifact_bytes_per_run'
    assert result['error']['limit'] == 1
    assert result['error']['observed'] > 1
    checkpoint = next(
        stage for stage in result['stages'] if stage['stage_id'] == 'checkpoint'
    )
    assert checkpoint['status'] == 'blocked'
    assert checkpoint['error']['code'] == 'capacity_blocked'
    assert engine.repository.artifact_usage(str(run['run_id'])) == 0
    assert [event['type'] for event in engine.repository.events(str(run['run_id']))][-2:] == [
        'stage_blocked',
        'run_capacity_blocked',
    ]


def test_active_batch_admission_is_atomic_and_idempotent_replay_bypasses_pressure(
    tmp_path: Path,
) -> None:
    engine = _engine(tmp_path, max_active_design_batches=1)
    inputs = {'count': 1, 'retries': 1, 'brief': 'atomic capacity'}
    first, first_deduplicated = engine.create_run(design_batch_recipe(), inputs)
    replay, replay_deduplicated = engine.create_run(design_batch_recipe(), inputs)

    with pytest.raises(PipelineBackpressureError) as captured:
        engine.create_run(design_batch_recipe(), inputs, force=True)

    assert first_deduplicated is False
    assert replay_deduplicated is True
    assert replay['run_id'] == first['run_id']
    assert captured.value.resource == 'active_design_batches'
    assert captured.value.as_error()['state'] == 'backpressured'
    assert len(engine.repository.list_runs()) == 1


def test_two_simultaneous_batch_admissions_cannot_exceed_the_limit(
    tmp_path: Path,
) -> None:
    engine = _engine(tmp_path, max_active_design_batches=1)
    barrier = Barrier(2)

    def admit(index: int) -> tuple[str, int]:
        barrier.wait()
        try:
            engine.create_run(
                design_batch_recipe(),
                {
                    'count': 1,
                    'retries': 1,
                    'brief': f'concurrent capacity {index}',
                },
                force=True,
            )
        except PipelineBackpressureError as exc:
            return 'backpressured', exc.observed
        return 'queued', 0

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(admit, (1, 2)))

    assert sorted(state for state, _observed in outcomes) == [
        'backpressured',
        'queued',
    ]
    assert next(observed for state, observed in outcomes if state == 'backpressured') == 1
    assert len(engine.repository.list_runs()) == 1


def test_pending_human_review_backpressures_new_design_batches(tmp_path: Path) -> None:
    engine = _engine(tmp_path, max_pending_review=1)
    review, _ = engine.create_run(apparel_v1_recipe(), {})
    engine.repository.set_run_status(
        str(review['run_id']),
        'blocked',
        error={'code': 'missing_gates', 'gates': ['reviewer_art_approved']},
    )

    with pytest.raises(PipelineBackpressureError) as captured:
        engine.create_run(
            design_batch_recipe(),
            {'count': 1, 'retries': 1, 'brief': 'review pressure'},
            force=True,
        )

    status = capacity_status(engine.repository, engine.capacity_limits)
    assert captured.value.resource == 'pending_review'
    assert status['admission_state'] == 'backpressured'
    assert status['resources']['review_inbox'] == {
        'pending': 1,
        'limit': 1,
        'state': 'backpressured',
    }
    assert len(engine.repository.list_runs()) == 1


def test_pipeline_api_reports_blocked_queued_and_backpressured_without_half_acceptance(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv('FORJA_WORKSPACES_DIR', str(tmp_path / 'workspaces'))
    test_runtime = PipelineRuntime(Database(tmp_path / 'api.sqlite3'))
    test_runtime.engine.capacity_limits = replace(
        get_capacity_limits({}),
        max_active_design_batches=1,
        max_candidates_per_design=2,
    )

    async def do_not_execute(_run_id: str, _priority: int | None = None) -> None:
        return None

    monkeypatch.setattr(test_runtime.scheduler, 'submit', do_not_execute)
    monkeypatch.setattr(pipelines_router, 'runtime', test_runtime)
    test_runtime.initialize()
    recipe = design_batch_recipe()
    base = {
        'recipe_id': recipe.id,
        'recipe_version': recipe.version,
        'inputs': {'brief': 'api capacity', 'count': 1, 'retries': 1},
        'force': True,
    }

    blocked = client.post(
        '/api/v1/pipelines/runs',
        json={**base, 'inputs': {**base['inputs'], 'count': 3}},
    )
    queued = client.post('/api/v1/pipelines/runs', json=base)
    backpressured = client.post('/api/v1/pipelines/runs', json=base)
    status = client.get('/api/v1/pipelines/capacity')

    assert blocked.status_code == 422
    assert blocked.json()['detail']['state'] == 'blocked'
    assert queued.status_code == 202
    assert queued.json()['admission_state'] == 'queued'
    assert backpressured.status_code == 429
    assert backpressured.headers['retry-after'] == '30'
    assert backpressured.json()['detail']['state'] == 'backpressured'
    assert status.status_code == 200
    assert status.json()['admission_state'] == 'backpressured'
    assert status.json()['possible_states'] == [
        'accepted',
        'queued',
        'backpressured',
        'blocked',
    ]
    assert len(test_runtime.repository.list_runs()) == 1
