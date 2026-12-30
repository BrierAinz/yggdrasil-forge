from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.application.generation.broker import GenerationBroker
from app.domain.generation_broker import GenerationJobStateError
from app.persistence.database import Database
from app.persistence.generation_broker_repository import GenerationBrokerRepository
from app.services.comfyui_client import ComfyUIUnavailable


class FakeComfyUI:
    def __init__(self, *, complete_after: int | None = 1) -> None:
        self.complete_after = complete_after
        self.submit_calls: list[tuple[dict[str, Any], bool]] = []
        self.history_calls: dict[str, int] = {}
        self.histories: dict[str, dict[str, Any]] = {}
        self.running: set[str] = set()
        self.pending: set[str] = set()
        self.cancelled: list[str] = []
        self.interrupt_count = 0
        self.max_running = 0

    async def submit_workflow(self, workflow: dict[str, Any], front: bool = False) -> str:
        prompt_id = f'external-{len(self.submit_calls) + 1}'
        self.submit_calls.append((workflow, front))
        self.running.add(prompt_id)
        self.max_running = max(self.max_running, len(self.running))
        return prompt_id

    async def get_history(self, prompt_id: str) -> dict[str, Any]:
        if prompt_id in self.histories:
            return {prompt_id: self.histories[prompt_id]}
        calls = self.history_calls.get(prompt_id, 0) + 1
        self.history_calls[prompt_id] = calls
        if self.complete_after is not None and calls >= self.complete_after:
            entry = {
                'prompt': [1, prompt_id, {'secret_workflow': {'class_type': 'Hidden'}}],
                'outputs': {
                    '9': {
                        'images': [
                            {
                                'filename': f'{prompt_id}.png',
                                'type': 'output',
                                'subfolder': '',
                            }
                        ]
                    }
                },
                'status': {'status_str': 'success', 'completed': True},
            }
            self.histories[prompt_id] = entry
            self.running.discard(prompt_id)
            return {prompt_id: entry}
        return {}

    async def get_queue(self) -> dict[str, Any]:
        return {
            'queue_running': [[0, prompt_id, {}] for prompt_id in sorted(self.running)],
            'queue_pending': [[0, prompt_id, {}] for prompt_id in sorted(self.pending)],
        }

    async def cancel_pending(self, prompt_id: str) -> None:
        self.pending.discard(prompt_id)
        self.cancelled.append(prompt_id)

    async def interrupt(self) -> None:
        self.interrupt_count += 1
        self.running.clear()


def _repository(tmp_path: Path) -> GenerationBrokerRepository:
    return GenerationBrokerRepository(Database(tmp_path / 'forja.sqlite3'))


def _broker(repository: GenerationBrokerRepository, client: FakeComfyUI) -> GenerationBroker:
    return GenerationBroker(
        repository,
        client_factory=lambda: client,
        worker_id='test-worker',
        claim_ttl_seconds=5.0,
        gpu_ttl_seconds=5.0,
        heartbeat_interval=0.25,
        poll_interval=0.01,
        idle_interval=0.01,
        recovery_interval=0.02,
    )


def _workflow(label: str) -> dict[str, Any]:
    return {'1': {'class_type': 'TestNode', 'inputs': {'label': label}}}


async def _wait_status(
    repository: GenerationBrokerRepository,
    job_id: str,
    expected: str,
    *,
    timeout: float = 2.0,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        job = repository.get_job(job_id)
        if job['status'] == expected:
            return job
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f'{job_id} stayed in {job["status"]}, expected {expected}')
        await asyncio.sleep(0.01)


def test_broker_submits_and_returns_opaque_durable_id(tmp_path: Path) -> None:
    async def scenario() -> None:
        repository = _repository(tmp_path)
        client = FakeComfyUI(complete_after=2)
        broker = _broker(repository, client)
        await broker.start()
        try:
            job_id = await broker.submit(
                _workflow('one'), source='api', priority=5, timeout_seconds=5
            )
            result = await broker.wait_result(job_id, timeout=2)
            job = repository.get_job(job_id)

            assert len(job_id) == 32
            assert result['prompt_id'] == job_id
            assert result['external_prompt_id'] == 'external-1'
            assert result['images'] == ['external-1.png']
            assert job['status'] == 'completed'
            assert job['result']['gpu_fencing_token'] == 1
            assert 'prompt' not in job['result']['history_entry']
            assert 'secret_workflow' not in str(job['result'])
            assert await broker.history(job_id) == {
                job_id: job['result']['history_entry']
            }
        finally:
            await broker.stop()

    asyncio.run(scenario())


def test_comfyui_execution_error_is_persisted_as_failed(tmp_path: Path) -> None:
    class FailingComfyUI(FakeComfyUI):
        async def get_history(self, prompt_id: str) -> dict[str, Any]:
            self.running.discard(prompt_id)
            return {
                prompt_id: {
                    'outputs': {},
                    'status': {
                        'status_str': 'error',
                        'completed': False,
                        'messages': [
                            [
                                'execution_error',
                                {'exception_message': 'CUDA out of memory'},
                            ]
                        ],
                    },
                }
            }

    async def scenario() -> None:
        repository = _repository(tmp_path)
        broker = _broker(repository, FailingComfyUI())
        await broker.start()
        try:
            job_id = await broker.submit(
                _workflow('execution-error'), source='api', timeout_seconds=5
            )
            failed = await _wait_status(repository, job_id, 'failed')

            assert failed['result'] is None
            assert failed['error']['code'] == 'execution'
            assert failed['error']['type'] == 'ComfyUIExecutionError'
            assert failed['error']['message'] == 'CUDA out of memory'
            assert failed['error']['external_prompt_id'] == 'external-1'
            assert [event['event_type'] for event in repository.events(job_id)] == [
                'job_queued',
                'job_claimed',
                'job_submitted',
                'job_failed',
            ]
            with pytest.raises(GenerationJobStateError, match='CUDA out of memory'):
                await broker.wait_result(job_id, timeout=0.1)
        finally:
            await broker.stop()

    asyncio.run(scenario())


def test_history_exposes_safe_durable_status_without_workflow_or_claim_tokens(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        repository = _repository(tmp_path)
        client = FakeComfyUI(complete_after=None)
        broker = _broker(repository, client)
        job = repository.create_job(
            workflow=_workflow('status'), source='api', timeout_seconds=5
        )

        history = await broker.history(job['job_id'])

        entry = history[job['job_id']]
        assert entry['status'] == {
            'status_str': 'queued',
            'completed': False,
            'broker_status': 'queued',
        }
        assert 'workflow' not in entry
        assert 'claim_token' not in entry

    asyncio.run(scenario())


def test_durable_status_survives_comfyui_unavailability_after_submission(
    tmp_path: Path,
) -> None:
    class OfflineComfyUI(FakeComfyUI):
        async def get_history(self, prompt_id: str) -> dict[str, Any]:
            raise ComfyUIUnavailable('offline')

    async def scenario() -> None:
        repository = _repository(tmp_path)
        job = repository.create_job(
            workflow=_workflow('offline-status'), source='api', timeout_seconds=5
        )
        claim = repository.claim_next('status-worker', ttl_seconds=30)
        assert claim is not None
        repository.mark_submitted(
            job['job_id'],
            claim['claim_token'],
            claim['claim_fence'],
            'external-offline',
        )
        broker = _broker(repository, OfflineComfyUI(complete_after=None))

        history = await broker.history(job['job_id'])

        assert history[job['job_id']]['status'] == {
            'status_str': 'submitted',
            'completed': False,
            'broker_status': 'submitted',
        }

    asyncio.run(scenario())


def test_worker_serializes_jobs_and_priority_before_start(tmp_path: Path) -> None:
    async def scenario() -> None:
        repository = _repository(tmp_path)
        low = repository.create_job(
            workflow=_workflow('low'), source='api', priority=0, timeout_seconds=5
        )
        high = repository.create_job(
            workflow=_workflow('high'), source='agent', priority=100, timeout_seconds=5
        )
        client = FakeComfyUI(complete_after=1)
        broker = _broker(repository, client)
        await broker.start()
        try:
            await broker.wait_result(high['job_id'], timeout=2)
            await broker.wait_result(low['job_id'], timeout=2)
            assert [call[0]['1']['inputs']['label'] for call in client.submit_calls] == [
                'high',
                'low',
            ]
            assert client.max_running == 1
            assert repository.get_job(high['job_id'])['result']['gpu_fencing_token'] == 1
            assert repository.get_job(low['job_id'])['result']['gpu_fencing_token'] == 2
        finally:
            await broker.stop()

    asyncio.run(scenario())


def test_cancel_interrupts_only_the_running_owned_prompt(tmp_path: Path) -> None:
    async def scenario() -> None:
        repository = _repository(tmp_path)
        client = FakeComfyUI(complete_after=None)
        broker = _broker(repository, client)
        await broker.start()
        try:
            job_id = await broker.submit(
                _workflow('cancel'), source='api', timeout_seconds=5
            )
            external = await broker.wait_external_prompt(job_id, timeout=2)
            assert external == 'external-1'
            await broker.cancel(job_id)
            cancelled = await _wait_status(repository, job_id, 'cancelled')
            assert cancelled['result'] == {'external_cancelled': True}
            assert client.interrupt_count == 1
            assert client.cancelled == []
        finally:
            await broker.stop()

    asyncio.run(scenario())


def test_recovered_cancel_never_interrupts_foreign_running_prompt(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        repository = _repository(tmp_path)
        job = repository.create_job(
            workflow=_workflow('safe-cancel'), source='api', timeout_seconds=30
        )
        claim = repository.claim_next('dead-worker', ttl_seconds=30)
        assert claim is not None
        repository.mark_submitted(
            job['job_id'],
            claim['claim_token'],
            claim['claim_fence'],
            'external-owned',
        )
        repository.request_cancel(job['job_id'])
        expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with repository.database.transaction() as connection:
            connection.execute(
                'UPDATE generation_jobs SET claim_expires_iso = ? WHERE job_id = ?',
                (expired, job['job_id']),
            )

        client = FakeComfyUI(complete_after=None)
        client.running.update({'external-owned', 'foreign-running'})
        broker = _broker(repository, client)
        recovered = await broker.start()
        try:
            cancelled = await _wait_status(repository, job['job_id'], 'cancelled')

            assert recovered == [job['job_id']]
            assert cancelled['result'] == {'external_cancelled': False}
            assert client.interrupt_count == 0
            assert client.running == {'external-owned', 'foreign-running'}
        finally:
            await broker.stop()

    asyncio.run(scenario())


def test_recovery_monitors_existing_external_prompt_without_resubmitting(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        repository = _repository(tmp_path)
        job = repository.create_job(
            workflow=_workflow('recover'), source='api', timeout_seconds=30
        )
        claim = repository.claim_next('dead-worker', ttl_seconds=30)
        assert claim is not None
        repository.mark_submitted(
            job['job_id'],
            claim['claim_token'],
            claim['claim_fence'],
            'external-recovered',
        )
        expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with repository.database.transaction() as connection:
            connection.execute(
                'UPDATE generation_jobs SET claim_expires_iso = ? WHERE job_id = ?',
                (expired, job['job_id']),
            )
            connection.execute(
                'UPDATE gpu_resource_leases SET expires_iso = ? WHERE resource_name = ?',
                (expired, 'gpu:0'),
            )

        client = FakeComfyUI(complete_after=None)
        client.histories['external-recovered'] = {
            'outputs': {'9': {'images': [{'filename': 'recovered.png'}]}},
            'status': {'completed': True},
        }
        broker = _broker(repository, client)
        recovered = await broker.start()
        try:
            result = await broker.wait_result(job['job_id'], timeout=2)
            assert recovered == [job['job_id']]
            assert client.submit_calls == []
            assert result['images'] == ['recovered.png']
            assert repository.get_job(job['job_id'])['claim_fence'] == 2
        finally:
            await broker.stop()

    asyncio.run(scenario())


def test_live_worker_recovers_an_expired_foreign_claim_without_restart(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        repository = _repository(tmp_path)
        client = FakeComfyUI(complete_after=None)
        client.histories['external-live-recovery'] = {
            'outputs': {'9': {'images': [{'filename': 'live-recovered.png'}]}},
            'status': {'completed': True},
        }
        broker = GenerationBroker(
            repository,
            client_factory=lambda: client,
            worker_id='live-recovery-worker',
            claim_ttl_seconds=5.0,
            gpu_ttl_seconds=5.0,
            heartbeat_interval=0.25,
            poll_interval=0.01,
            idle_interval=0.1,
            recovery_interval=0.02,
        )
        await broker.start()
        try:
            await asyncio.sleep(0.02)
            job = repository.create_job(
                # The test forces claim expiry directly. Leave enough time for a
                # loaded Windows runner to exercise recovery rather than job TTL.
                workflow=_workflow('live-recovery'), source='api', timeout_seconds=30
            )
            claim = repository.claim_next('dead-worker', ttl_seconds=30)
            assert claim is not None and claim['job_id'] == job['job_id']
            repository.mark_submitted(
                job['job_id'],
                claim['claim_token'],
                claim['claim_fence'],
                'external-live-recovery',
            )
            expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            with repository.database.transaction() as connection:
                connection.execute(
                    'UPDATE generation_jobs SET claim_expires_iso = ? WHERE job_id = ?',
                    (expired, job['job_id']),
                )

            result = await broker.wait_result(job['job_id'], timeout=10)

            assert client.submit_calls == []
            assert result['images'] == ['live-recovered.png']
            assert job['job_id'] in broker.state()['recovered_job_ids']
        finally:
            await broker.stop()

    asyncio.run(scenario())


def test_foreign_comfyui_work_keeps_broker_job_queued_behind_gpu_fence(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        repository = _repository(tmp_path)
        client = FakeComfyUI(complete_after=1)
        client.running.add('foreign-prompt')
        broker = _broker(repository, client)
        await broker.start()
        try:
            job_id = await broker.submit(
                _workflow('wait'), source='api', timeout_seconds=5
            )
            await asyncio.sleep(0.08)
            assert client.submit_calls == []
            lease = repository.gpu_lease_state('gpu:0')
            assert lease is not None and lease['active'] is True
            client.running.clear()
            result = await broker.wait_result(job_id, timeout=2)
            assert result['images'] == ['external-1.png']
        finally:
            await broker.stop()

    asyncio.run(scenario())
