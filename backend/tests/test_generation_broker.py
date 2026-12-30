from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.domain.generation_broker import GenerationClaimLostError, GpuLeaseLostError
from app.persistence.database import Database
from app.persistence.generation_broker_repository import GenerationBrokerRepository


def _repository(tmp_path: Path) -> GenerationBrokerRepository:
    return GenerationBrokerRepository(Database(tmp_path / 'forja.sqlite3'))


def _workflow(label: str) -> dict[str, object]:
    return {'1': {'class_type': 'TestNode', 'inputs': {'label': label}}}


def test_generation_jobs_are_priority_ordered_and_append_only(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    low = repository.create_job(
        workflow=_workflow('low'), source='api', priority=0, timeout_seconds=60
    )
    high = repository.create_job(
        workflow=_workflow('high'), source='agent', priority=10, timeout_seconds=60
    )

    claimed = repository.claim_next('worker-a', ttl_seconds=30)

    assert claimed is not None
    assert claimed['job_id'] == high['job_id']
    assert claimed['status'] == 'claimed'
    assert claimed['claim_fence'] == 1
    assert claimed['attempt'] == 1
    renewed = repository.renew_claim(
        high['job_id'], claimed['claim_token'], claimed['claim_fence'], ttl_seconds=45
    )
    assert renewed['heartbeat_iso'] is not None
    submitted = repository.mark_submitted(
        high['job_id'],
        claimed['claim_token'],
        claimed['claim_fence'],
        'comfy-prompt-1',
    )
    assert submitted['status'] == 'submitted'
    completed = repository.complete_job(
        high['job_id'],
        claimed['claim_token'],
        claimed['claim_fence'],
        {'images': ['result.png'], 'status': {'completed': True}},
    )

    assert completed['status'] == 'completed'
    assert completed['result']['images'] == ['result.png']
    assert repository.get_job(low['job_id'])['status'] == 'queued'
    assert [event['event_type'] for event in repository.events(high['job_id'])] == [
        'job_queued',
        'job_claimed',
        'job_submitted',
        'job_completed',
    ]


def test_expired_claim_recovery_preserves_external_id_and_fences_stale_worker(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    job = repository.create_job(workflow=_workflow('recover'), source='api')
    first = repository.claim_next('worker-a', ttl_seconds=30)
    assert first is not None
    repository.mark_submitted(
        job['job_id'], first['claim_token'], first['claim_fence'], 'external-still-running'
    )
    expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with repository.database.transaction() as connection:
        connection.execute(
            'UPDATE generation_jobs SET claim_expires_iso = ? WHERE job_id = ?',
            (expired, job['job_id']),
        )

    assert repository.recover_expired_jobs() == [job['job_id']]
    recovered = repository.get_job(job['job_id'])
    assert recovered['status'] == 'queued'
    assert recovered['external_prompt_id'] == 'external-still-running'

    second = repository.claim_next('worker-b', ttl_seconds=30)
    assert second is not None
    assert second['job_id'] == job['job_id']
    assert second['claim_fence'] == first['claim_fence'] + 1
    with pytest.raises(GenerationClaimLostError, match='stale'):
        repository.complete_job(
            job['job_id'], first['claim_token'], first['claim_fence'], {'images': []}
        )

    repository.complete_job(
        job['job_id'], second['claim_token'], second['claim_fence'], {'images': ['done.png']}
    )
    assert repository.get_job(job['job_id'])['status'] == 'completed'


def test_cancel_is_immediate_while_queued_and_cooperative_after_claim(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    queued = repository.create_job(workflow=_workflow('queued'), source='api')
    cancelled = repository.request_cancel(queued['job_id'])
    assert cancelled['status'] == 'cancelled'
    assert cancelled['cancel_requested'] is True
    cancelled_again = repository.request_cancel(queued['job_id'])
    assert cancelled_again['status'] == 'cancelled'
    assert [event['event_type'] for event in repository.events(queued['job_id'])] == [
        'job_queued',
        'job_cancelled',
    ]

    active = repository.create_job(workflow=_workflow('active'), source='api')
    claim = repository.claim_next('worker-a')
    assert claim is not None and claim['job_id'] == active['job_id']
    requested = repository.request_cancel(active['job_id'])
    assert requested['status'] == 'claimed'
    assert requested['cancel_requested'] is True
    terminal = repository.cancel_claimed_job(
        active['job_id'],
        claim['claim_token'],
        claim['claim_fence'],
        external_cancelled=True,
    )
    assert terminal['status'] == 'cancelled'
    assert terminal['result'] == {'external_cancelled': True}


def test_recovered_cancel_request_remains_claimable_for_external_cleanup(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    job = repository.create_job(workflow=_workflow('cancel-recovery'), source='api')
    first = repository.claim_next('dead-worker', ttl_seconds=30)
    assert first is not None
    repository.mark_submitted(
        job['job_id'],
        first['claim_token'],
        first['claim_fence'],
        'external-cancel-recovery',
    )
    requested = repository.request_cancel(job['job_id'])
    assert requested['cancel_requested'] is True
    expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with repository.database.transaction() as connection:
        connection.execute(
            'UPDATE generation_jobs SET claim_expires_iso = ? WHERE job_id = ?',
            (expired, job['job_id']),
        )

    assert repository.recover_expired_jobs() == [job['job_id']]
    recovered = repository.get_job(job['job_id'])
    assert recovered['status'] == 'queued'
    assert recovered['cancel_requested'] is True
    assert recovered['external_prompt_id'] == 'external-cancel-recovery'

    cleanup_claim = repository.claim_next('cleanup-worker', ttl_seconds=30)
    assert cleanup_claim is not None
    assert cleanup_claim['job_id'] == job['job_id']
    assert cleanup_claim['cancel_requested'] is True
    assert cleanup_claim['claim_fence'] == first['claim_fence'] + 1


def test_gpu_lease_is_exclusive_and_fencing_token_is_monotonic(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    first = repository.acquire_gpu_lease(
        resource_name='gpu:0', owner_kind='generation_job', owner_id='job-a', ttl_seconds=30
    )
    assert first is not None
    assert first.fencing_token == 1
    assert repository.acquire_gpu_lease(
        resource_name='gpu:0', owner_kind='pipeline_stage', owner_id='run/stage', ttl_seconds=30
    ) is None

    expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with repository.database.transaction() as connection:
        connection.execute(
            'UPDATE gpu_resource_leases SET expires_iso = ? WHERE resource_name = ?',
            (expired, 'gpu:0'),
        )
    second = repository.acquire_gpu_lease(
        resource_name='gpu:0', owner_kind='pipeline_stage', owner_id='run/stage', ttl_seconds=30
    )
    assert second is not None
    assert second.fencing_token == 2
    with pytest.raises(GpuLeaseLostError, match='stale'):
        repository.assert_gpu_lease(first)
    with pytest.raises(GpuLeaseLostError, match='stale'):
        repository.release_gpu_lease(first)

    renewed = repository.renew_gpu_lease(second, ttl_seconds=45)
    assert renewed.fencing_token == second.fencing_token
    assert repository.assert_gpu_lease(renewed)['owner_id'] == 'run/stage'
    repository.release_gpu_lease(renewed)
    assert repository.gpu_lease_state('gpu:0')['active'] is False

    third = repository.acquire_gpu_lease(
        resource_name='gpu:0', owner_kind='generation_job', owner_id='job-c', ttl_seconds=30
    )
    assert third is not None
    assert third.fencing_token == 3


def test_external_prompt_lookup_is_unique_and_stable(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    job = repository.create_job(workflow=_workflow('lookup'), source='workflow')
    claim = repository.claim_next('worker-a')
    assert claim is not None
    repository.mark_submitted(
        job['job_id'], claim['claim_token'], claim['claim_fence'], 'external-lookup'
    )

    found = repository.find_by_external_prompt('external-lookup')
    assert found is not None
    assert found['job_id'] == job['job_id']
    assert repository.find_by_external_prompt('missing') is None
