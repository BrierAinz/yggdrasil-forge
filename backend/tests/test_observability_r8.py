"""R8 acceptance tests for diagnostics, correlation, timeout, and recovery."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.application.pipelines.operators import synthetic_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.domain.pipelines import OperatorContext, OperatorResult, OperatorSpec, RecipeDefinition
from app.persistence.database import Database
from app.persistence.generation_broker_repository import GenerationBrokerRepository


class SlowOperator:
    spec = OperatorSpec(
        name='test_timeout_r8',
        version='1',
        output_keys=frozenset({'done'}),
        timeout_seconds=0.01,
    )

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        await asyncio.sleep(0.1)
        return OperatorResult(outputs={'done': True})


def _runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> PipelineRuntime:
    monkeypatch.setenv('FORJA_DB_PATH', str(tmp_path / 'forja.sqlite3'))
    monkeypatch.setenv('FORJA_ARTIFACTS_DIR', str(tmp_path / 'artifacts'))
    monkeypatch.setenv('FORJA_WORKSPACES_DIR', str(tmp_path / 'workspaces'))
    runtime = PipelineRuntime(Database(tmp_path / 'forja.sqlite3'))
    runtime.initialize()
    return runtime


def _wire_runtime(monkeypatch: pytest.MonkeyPatch, runtime: PipelineRuntime) -> None:
    import app.main as main_module
    import app.routers.diagnostics as diagnostics_router
    import app.routers.pipelines as pipelines_router

    monkeypatch.setattr(main_module, 'pipeline_runtime', runtime)
    monkeypatch.setattr(diagnostics_router, 'runtime', runtime)
    monkeypatch.setattr(pipelines_router, 'runtime', runtime)


def test_probes_metrics_support_bundle_and_request_correlation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import app.main as main_module

    runtime = _runtime(monkeypatch, tmp_path)
    _wire_runtime(monkeypatch, runtime)
    failed, _ = runtime.engine.create_run(
        synthetic_recipe(),
        {'api_token': 'supersecret-r8'},
        force=True,
    )
    runtime.repository.set_run_status(
        str(failed['run_id']),
        'failed',
        error={
            'authorization': 'Bearer supersecret-r8',
            'message': 'token=supersecret-r8',
        },
    )

    generation_repository = GenerationBrokerRepository(runtime.database)
    gpu_lease = generation_repository.acquire_gpu_lease(
        resource_name='gpu:0',
        owner_kind='generation_job',
        owner_id='diagnostics-safe-owner',
        ttl_seconds=30,
    )
    assert gpu_lease is not None

    caplog.set_level(logging.INFO, logger='forja.events')
    with TestClient(main_module.app) as client:
        health = client.get('/api/v1/health', headers={'X-Request-ID': 'r8-probe-1'})
        ready = client.get('/api/v1/readiness')
        caps = client.get('/api/v1/capabilities')
        metric_response = client.get('/api/v1/diagnostics/metrics')
        support = client.get('/api/v1/diagnostics/support-bundle')

    generation_repository.release_gpu_lease(gpu_lease)

    assert health.status_code == 200 and health.json() == {'status': 'ok'}
    assert ready.status_code == 200
    assert ready.json()['ready'] is True
    assert ready.json()['checks']['database']['detail'] == 'ok'
    assert caps.status_code == 200
    assert caps.json()['features']['startup_orphan_recovery'] is True
    assert caps.json()['features']['durable_generation_broker'] is True
    assert caps.json()['features']['gpu_fencing'] is True
    assert any(item['timeout_seconds'] > 0 for item in caps.json()['operators'])
    assert metric_response.status_code == 200
    body = metric_response.json()
    assert body['errors']['failed_runs'] == 1
    assert body['storage']['disk_total_bytes'] > 0
    assert body['queue']['generation']['active'] == 0
    assert body['queue']['generation']['events'] == 0
    assert body['capacity']['schema'] == 'forja-capacity-status/1'
    assert body['capacity']['admission_state'] == 'accepted'
    assert body['capacity']['possible_states'] == ['accepted', 'queued', 'backpressured', 'blocked']
    assert body['gpu']['scheduler_slots'] == 1
    assert body['gpu']['scheduler_slot_in_use'] is True
    assert body['gpu']['lease']['owner_id'] == 'diagnostics-safe-owner'
    assert body['gpu']['lease']['fencing_token'] == 1
    assert 'lease_token' not in json.dumps(body)
    assert support.status_code == 200
    assert support.headers['content-type'] == 'application/zip'
    assert b'supersecret-r8' not in support.content
    assert b'lease_token' not in support.content
    with zipfile.ZipFile(io.BytesIO(support.content)) as bundle:
        snapshot = json.loads(bundle.read('forja-support.json'))
        assert snapshot['schema'] == 'forja-support-v1'
        assert snapshot['recent_failures'][0]['error']['authorization'] == '[REDACTED]'
        assert 'inputs' not in snapshot['recent_failures'][0]

    events = [json.loads(record.message) for record in caplog.records]
    request_events = [item for item in events if item['event'] == 'http.request.completed']
    assert any(item['request_id'] == 'r8-probe-1' for item in request_events)


def test_archive_lineage_projection_is_read_only_and_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import app.main as main_module

    runtime = _runtime(monkeypatch, tmp_path)
    _wire_runtime(monkeypatch, runtime)
    with TestClient(main_module.app) as client:
        invalid = client.get('/api/v1/diagnostics/lineage/not-a-sha')
        missing = client.get('/api/v1/diagnostics/lineage/' + ('0' * 64))

    assert invalid.status_code == 422
    assert missing.status_code == 404


def test_startup_recovery_can_be_retried_safely(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import app.main as main_module

    runtime = _runtime(monkeypatch, tmp_path)
    _wire_runtime(monkeypatch, runtime)
    run, _ = runtime.engine.create_run(synthetic_recipe(), {'value': 'recover-me'}, force=True)
    run_id = str(run['run_id'])
    assert runtime.repository.claim_run(run_id, 'crashed-process') is True
    runtime.repository.start_stage(
        run_id,
        'echo',
        'core_echo',
        '1',
        {'value': 'recover-me'},
        lease_token='crashed-process',
    )
    with runtime.database.transaction() as connection:
        connection.execute(
            'UPDATE pipeline_runs SET lease_expires_iso = ? WHERE run_id = ?',
            ('1970-01-01T00:00:00+00:00', run_id),
        )

    with TestClient(main_module.app) as client:
        recovered = client.get(f'/api/v1/pipelines/runs/{run_id}')
        retried = client.post(f'/api/v1/pipelines/runs/{run_id}/retry-safe')
        events = client.get(f'/api/v1/pipelines/runs/{run_id}/events')

    assert recovered.json()['status'] == 'paused'
    assert recovered.json()['stages'][0]['error']['code'] == 'orphaned'
    assert retried.status_code == 200
    assert retried.json()['status'] in {'queued', 'running', 'completed'}
    assert any(item['type'] == 'safe_retry_requested' for item in events.json())


@pytest.mark.anyio
async def test_operator_timeout_is_persisted_and_correlated(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    runtime = _runtime(monkeypatch, tmp_path)
    runtime.operators.register(SlowOperator())
    recipe = RecipeDefinition.from_dict(
        {
            'id': 'timeout-r8',
            'version': 1,
            'stages': [{'id': 'slow', 'operator': 'test_timeout_r8'}],
        }
    )
    runtime.engine.register_recipe(recipe)
    run, _ = runtime.engine.create_run(recipe, {}, force=True)
    run_id = str(run['run_id'])
    caplog.set_level(logging.INFO, logger='forja.events')

    result = await runtime.engine.execute_run(run_id)

    assert result['status'] == 'failed'
    assert result['error']['code'] == 'operator_timeout'
    assert result['error']['safe_to_retry'] is True
    assert result['stages'][0]['error']['timeout_seconds'] == 0.01
    assert any(
        event['type'] == 'operator_timed_out'
        for event in runtime.repository.events(run_id)
    )
    log_events = [json.loads(record.message) for record in caplog.records]
    timeout_event = next(item for item in log_events if item['event'] == 'pipeline.stage.timed_out')
    assert timeout_event['run_id'] == run_id
    assert timeout_event['stage_id'] == 'slow'
