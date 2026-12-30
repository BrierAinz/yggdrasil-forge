"""Single durable ComfyUI broker backed by SQLite and a fenced GPU lease."""

from __future__ import annotations

import asyncio
import os
import socket
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from uuid import uuid4

from app.domain.generation_broker import (
    GenerationClaimLostError,
    GenerationJobNotFoundError,
    GenerationJobStateError,
    GenerationJobStatus,
    GpuLease,
    GpuLeaseLostError,
    TERMINAL_GENERATION_JOB_STATUSES,
)
from app.persistence.generation_broker_repository import GenerationBrokerRepository
from app.services.comfyui_client import (
    ComfyUIClient,
    ComfyUIUnavailable,
    ComfyUIValidationError,
)
from app.services.structured_logging import structured_event


class ComfyUIBrokerClient(Protocol):
    async def submit_workflow(self, workflow: dict[str, Any], front: bool = False) -> str: ...

    async def get_history(self, prompt_id: str) -> dict[str, Any]: ...

    async def get_queue(self) -> dict[str, Any]: ...

    async def cancel_pending(self, prompt_id: str) -> None: ...

    async def interrupt(self) -> None: ...


ClientFactory = Callable[[], ComfyUIBrokerClient]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: object) -> datetime:
    if not isinstance(value, str) or not value:
        return _utc_now()
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _queue_prompt_ids(value: object) -> set[str]:
    if not isinstance(value, list):
        return set()
    result: set[str] = set()
    for item in value:
        if isinstance(item, (list, tuple)) and len(item) > 1:
            result.add(str(item[1]))
    return result


def _extract_filenames(status_entry: dict[str, Any]) -> list[str]:
    filenames: list[str] = []
    outputs = status_entry.get('outputs', {})
    if not isinstance(outputs, dict):
        return filenames
    for node in outputs.values():
        if not isinstance(node, dict):
            continue
        images = node.get('images')
        if not isinstance(images, list):
            continue
        for image in images:
            if not isinstance(image, dict):
                continue
            filename = image.get('filename')
            if isinstance(filename, str) and filename and filename not in filenames:
                filenames.append(filename)
    return filenames


def _sanitized_history_entry(status_entry: dict[str, Any]) -> dict[str, Any]:
    """Keep compatible output/status fields without exposing the submitted workflow."""
    outputs = status_entry.get('outputs')
    status = status_entry.get('status')
    return {
        'outputs': outputs if isinstance(outputs, dict) else {},
        'status': status if isinstance(status, dict) else {},
    }


def _history_terminal_state(
    status_entry: dict[str, Any],
) -> tuple[bool, dict[str, Any] | None]:
    """Classify a ComfyUI history entry without treating execution errors as success."""
    raw_status = status_entry.get('status')
    status = raw_status if isinstance(raw_status, dict) else {}
    status_str = str(status.get('status_str') or '').strip().lower()
    completed = status.get('completed')
    if status_str in {'error', 'failed', 'failure'}:
        message = 'ComfyUI reported an execution failure'
        messages = status.get('messages')
        if isinstance(messages, list):
            for raw_message in reversed(messages):
                payload: object = raw_message
                if isinstance(raw_message, (list, tuple)) and len(raw_message) > 1:
                    payload = raw_message[1]
                if not isinstance(payload, dict):
                    continue
                for key in ('exception_message', 'message', 'error'):
                    value = payload.get(key)
                    if isinstance(value, str) and value.strip():
                        message = value.strip()
                        break
                if message != 'ComfyUI reported an execution failure':
                    break
        return True, {
            'code': 'execution',
            'type': 'ComfyUIExecutionError',
            'message': message,
            'status_str': status_str,
            'completed': completed is True,
        }
    if completed is True or status_str in {'success', 'completed'}:
        return True, None
    outputs = status_entry.get('outputs')
    if isinstance(outputs, dict) and outputs and completed is not False:
        return True, None
    return False, None


def _public_history_entry(job: dict[str, Any]) -> dict[str, Any]:
    """Represent durable broker state without exposing workflows or claim tokens."""
    status = str(job['status'])
    error = job.get('error')
    public_status: dict[str, Any] = {
        'status_str': status,
        'completed': status == GenerationJobStatus.COMPLETED.value,
        'broker_status': status,
    }
    if isinstance(error, dict):
        public_status['error'] = error
    return {'outputs': {}, 'status': public_status}


class GenerationBroker:
    """Serialize all ComfyUI workflows behind one durable GPU owner."""

    def __init__(
        self,
        repository: GenerationBrokerRepository,
        *,
        client_factory: ClientFactory = ComfyUIClient,
        worker_id: str | None = None,
        resource_name: str = 'gpu:0',
        claim_ttl_seconds: float = 90.0,
        gpu_ttl_seconds: float = 90.0,
        heartbeat_interval: float = 10.0,
        poll_interval: float = 1.0,
        idle_interval: float = 0.5,
        recovery_interval: float = 5.0,
    ) -> None:
        if (
            heartbeat_interval <= 0
            or poll_interval <= 0
            or idle_interval <= 0
            or recovery_interval <= 0
        ):
            raise ValueError('broker intervals must be positive')
        if claim_ttl_seconds <= heartbeat_interval * 2:
            raise ValueError('claim TTL must exceed two heartbeat intervals')
        if gpu_ttl_seconds <= heartbeat_interval * 2:
            raise ValueError('GPU TTL must exceed two heartbeat intervals')
        self.repository = repository
        self.client_factory = client_factory
        self.worker_id = worker_id or (
            f'{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}'
        )
        self.resource_name = resource_name
        self.claim_ttl_seconds = claim_ttl_seconds
        self.gpu_ttl_seconds = gpu_ttl_seconds
        self.heartbeat_interval = heartbeat_interval
        self.poll_interval = poll_interval
        self.idle_interval = idle_interval
        self.recovery_interval = recovery_interval
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake = asyncio.Event()
        self._started = False
        self._recovered_job_ids: list[str] = []

    def _notify_worker(self) -> None:
        """Wake the owning event loop safely from API or blocking worker threads."""
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._wake.set)

    async def start(self) -> list[str]:
        if self._started:
            return []
        self._loop = asyncio.get_running_loop()
        self._recovered_job_ids = self.repository.recover_expired_jobs()
        self._started = True
        self._task = asyncio.create_task(
            self._worker(), name=f'forja-generation-broker-{self.worker_id}'
        )
        self._notify_worker()
        return list(self._recovered_job_ids)

    async def stop(self) -> None:
        task = self._task
        self._task = None
        self._started = False
        if task is None:
            self._loop = None
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self._loop = None

    async def submit(
        self,
        workflow: dict[str, Any],
        *,
        source: str,
        priority: int = 0,
        timeout_seconds: float = 600.0,
        front: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        if not self._started:
            await self.start()
        job = self.repository.create_job(
            workflow=workflow,
            source=source,
            priority=priority,
            timeout_seconds=timeout_seconds,
            metadata={**(metadata or {}), 'front': bool(front)},
        )
        self._notify_worker()
        return str(job['job_id'])

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self.repository.get_job(job_id)

    async def wait_external_prompt(self, job_id: str, *, timeout: float = 30.0) -> str:
        deadline = time.monotonic() + timeout
        while True:
            job = self.repository.get_job(job_id)
            external = job.get('external_prompt_id')
            if isinstance(external, str) and external:
                return external
            status = str(job['status'])
            if status in TERMINAL_GENERATION_JOB_STATUSES:
                self._raise_terminal(job)
            if time.monotonic() >= deadline:
                raise TimeoutError(f'timeout waiting for broker submission: {job_id}')
            await asyncio.sleep(min(self.poll_interval, 0.25))

    async def history(self, job_or_prompt_id: str) -> dict[str, Any]:
        """Return a ComfyUI-compatible history map keyed by the public broker id."""
        try:
            job = self.repository.get_job(job_or_prompt_id)
        except GenerationJobNotFoundError:
            return await self.client_factory().get_history(job_or_prompt_id)
        result = job.get('result')
        if isinstance(result, dict):
            entry = result.get('history_entry')
            if isinstance(entry, dict):
                return {job_or_prompt_id: _sanitized_history_entry(entry)}
        external = job.get('external_prompt_id')
        if not isinstance(external, str) or not external:
            return {job_or_prompt_id: _public_history_entry(job)}
        try:
            raw = await self.client_factory().get_history(external)
        except ComfyUIUnavailable:
            return {job_or_prompt_id: _public_history_entry(job)}
        entry = raw.get(external)
        return {
            job_or_prompt_id: (
                _sanitized_history_entry(entry)
                if isinstance(entry, dict)
                else _public_history_entry(job)
            )
        }

    async def wait_result(self, job_id: str, *, timeout: float | None = None) -> dict[str, Any]:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            job = self.repository.get_job(job_id)
            status = str(job['status'])
            if status == GenerationJobStatus.COMPLETED.value:
                result = job.get('result')
                if not isinstance(result, dict):
                    raise GenerationJobStateError(
                        f'generation job {job_id} completed without a result'
                    )
                return {
                    'prompt_id': job_id,
                    'images': list(result.get('images') or []),
                    'status': result.get('status') or {},
                    'external_prompt_id': job.get('external_prompt_id'),
                }
            if status in {
                GenerationJobStatus.FAILED.value,
                GenerationJobStatus.CANCELLED.value,
            }:
                self._raise_terminal(job)
            if deadline is not None and time.monotonic() >= deadline:
                self.repository.request_cancel(job_id)
                self._notify_worker()
                raise TimeoutError(f'timeout waiting for generation broker job {job_id}')
            await asyncio.sleep(min(self.poll_interval, 0.25))

    @staticmethod
    def _raise_terminal(job: dict[str, Any]) -> None:
        status = str(job['status'])
        error = job.get('error')
        payload = error if isinstance(error, dict) else {}
        message = str(payload.get('message') or f'generation job {job["job_id"]} is {status}')
        code = str(payload.get('code') or '')
        if status == GenerationJobStatus.CANCELLED.value:
            raise GenerationJobStateError(message)
        if code == 'validation':
            raise ComfyUIValidationError(message)
        if code == 'unavailable':
            raise ComfyUIUnavailable(message, status_code=payload.get('status_code'))
        if code == 'timeout':
            raise TimeoutError(message)
        raise GenerationJobStateError(message)

    async def cancel(self, job_id: str) -> dict[str, Any]:
        job = self.repository.request_cancel(job_id)
        self._notify_worker()
        return job

    async def cancel_all(self) -> list[str]:
        active = self.repository.list_jobs(
            statuses=(
                GenerationJobStatus.QUEUED.value,
                GenerationJobStatus.CLAIMED.value,
                GenerationJobStatus.SUBMITTED.value,
            ),
            limit=500,
        )
        cancelled: list[str] = []
        for job in active:
            job_id = str(job['job_id'])
            self.repository.request_cancel(job_id)
            cancelled.append(job_id)
        self._notify_worker()
        return cancelled

    def state(self) -> dict[str, Any]:
        active = self.repository.list_jobs(
            statuses=(
                GenerationJobStatus.QUEUED.value,
                GenerationJobStatus.CLAIMED.value,
                GenerationJobStatus.SUBMITTED.value,
            ),
            limit=500,
        )
        return {
            'started': self._started,
            'worker_id': self.worker_id,
            'pending': sum(job['status'] == GenerationJobStatus.QUEUED.value for job in active),
            'running': sum(
                job['status'] in {
                    GenerationJobStatus.CLAIMED.value,
                    GenerationJobStatus.SUBMITTED.value,
                }
                for job in active
            ),
            'active_job_ids': [str(job['job_id']) for job in active],
            'gpu_lease': self.repository.public_gpu_lease_state(self.resource_name),
            'recovered_job_ids': list(self._recovered_job_ids),
        }

    async def _worker(self) -> None:
        last_recovery = 0.0
        while True:
            try:
                now = time.monotonic()
                if now - last_recovery >= self.recovery_interval:
                    recovered = self.repository.recover_expired_jobs()
                    for job_id in recovered:
                        if job_id not in self._recovered_job_ids:
                            self._recovered_job_ids.append(job_id)
                    last_recovery = now
                self._wake.clear()
                job = self.repository.claim_next(
                    self.worker_id, ttl_seconds=self.claim_ttl_seconds
                )
                if job is None:
                    try:
                        await asyncio.wait_for(self._wake.wait(), timeout=self.idle_interval)
                    except TimeoutError:
                        pass
                    continue
                await self._process(job)
                await asyncio.sleep(0)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                structured_event(
                    'generation.broker.worker_error',
                    level=40,
                    worker_id=self.worker_id,
                    error_type=type(exc).__name__,
                    message=str(exc),
                )
                await asyncio.sleep(self.idle_interval)

    def _deadline(self, job: dict[str, Any]) -> datetime:
        base = _parse_iso(job.get('submitted_iso') or job.get('started_iso') or job['created_iso'])
        return base + timedelta(seconds=float(job['timeout_seconds']))

    async def _renew_claim_if_due(
        self,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        last_heartbeat: float,
    ) -> float:
        if time.monotonic() - last_heartbeat < self.heartbeat_interval:
            return last_heartbeat
        self.repository.renew_claim(
            job_id,
            claim_token,
            fencing_token,
            ttl_seconds=self.claim_ttl_seconds,
        )
        return time.monotonic()

    async def _renew_all_if_due(
        self,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        lease: GpuLease,
        last_heartbeat: float,
    ) -> tuple[GpuLease, float]:
        if time.monotonic() - last_heartbeat < self.heartbeat_interval:
            return lease, last_heartbeat
        self.repository.renew_claim(
            job_id,
            claim_token,
            fencing_token,
            ttl_seconds=self.claim_ttl_seconds,
        )
        renewed = self.repository.renew_gpu_lease(
            lease, ttl_seconds=self.gpu_ttl_seconds
        )
        return renewed, time.monotonic()

    async def _acquire_gpu(
        self,
        job: dict[str, Any],
        claim_token: str,
        fencing_token: int,
        deadline: datetime,
    ) -> GpuLease | None:
        last_heartbeat = time.monotonic()
        while True:
            latest = self.repository.get_job(str(job['job_id']))
            external = latest.get('external_prompt_id')
            has_external_prompt = isinstance(external, str) and bool(external)
            if latest['cancel_requested'] and not has_external_prompt:
                self.repository.cancel_claimed_job(
                    str(job['job_id']),
                    claim_token,
                    fencing_token,
                    external_cancelled=False,
                )
                return None
            if _utc_now() >= deadline:
                self.repository.fail_job(
                    str(job['job_id']),
                    claim_token,
                    fencing_token,
                    {
                        'code': 'timeout',
                        'type': 'TimeoutError',
                        'message': 'generation timed out while waiting for the GPU lease',
                    },
                )
                return None
            lease = self.repository.acquire_gpu_lease(
                resource_name=self.resource_name,
                owner_kind='generation_job',
                owner_id=str(job['job_id']),
                ttl_seconds=self.gpu_ttl_seconds,
            )
            if lease is not None:
                return lease
            last_heartbeat = await self._renew_claim_if_due(
                str(job['job_id']),
                claim_token,
                fencing_token,
                last_heartbeat,
            )
            await asyncio.sleep(self.poll_interval)

    async def _wait_comfy_idle(
        self,
        client: ComfyUIBrokerClient,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        lease: GpuLease,
        deadline: datetime,
        last_heartbeat: float,
    ) -> tuple[GpuLease, float]:
        while True:
            queue = await client.get_queue()
            running = _queue_prompt_ids(queue.get('queue_running'))
            pending = _queue_prompt_ids(queue.get('queue_pending'))
            if not running and not pending:
                return lease, last_heartbeat
            latest = self.repository.get_job(job_id)
            if latest['cancel_requested']:
                raise GenerationJobStateError('generation cancelled before ComfyUI submission')
            if _utc_now() >= deadline:
                raise TimeoutError('generation timed out waiting for the ComfyUI queue to become idle')
            lease, last_heartbeat = await self._renew_all_if_due(
                job_id,
                claim_token,
                fencing_token,
                lease,
                last_heartbeat,
            )
            await asyncio.sleep(self.poll_interval)

    async def _cancel_external_if_owned(
        self,
        client: ComfyUIBrokerClient,
        external_prompt_id: str,
        lease: GpuLease,
    ) -> bool:
        self.repository.assert_gpu_lease(lease)
        queue = await client.get_queue()
        running = _queue_prompt_ids(queue.get('queue_running'))
        pending = _queue_prompt_ids(queue.get('queue_pending'))
        if external_prompt_id in pending:
            await client.cancel_pending(external_prompt_id)
            return True
        if running == {external_prompt_id}:
            self.repository.assert_gpu_lease(lease)
            await client.interrupt()
            return True
        return False

    async def _process(self, job: dict[str, Any]) -> None:
        job_id = str(job['job_id'])
        claim_token = str(job['claim_token'])
        fencing_token = int(job['claim_fence'])
        deadline = self._deadline(job)
        lease: GpuLease | None = None
        last_heartbeat = time.monotonic()
        client = self.client_factory()
        try:
            lease = await self._acquire_gpu(job, claim_token, fencing_token, deadline)
            if lease is None:
                return
            external = job.get('external_prompt_id')
            if not isinstance(external, str) or not external:
                lease, last_heartbeat = await self._wait_comfy_idle(
                    client,
                    job_id,
                    claim_token,
                    fencing_token,
                    lease,
                    deadline,
                    last_heartbeat,
                )
                self.repository.assert_claim(job_id, claim_token, fencing_token)
                self.repository.assert_gpu_lease(lease)
                external = await client.submit_workflow(
                    job['workflow'], front=bool(job['metadata'].get('front', False))
                )
            self.repository.assert_gpu_lease(lease)
            self.repository.mark_submitted(
                job_id, claim_token, fencing_token, external
            )
            structured_event(
                'generation.broker.submitted',
                prompt_id=job_id,
                external_prompt_id=external,
                fencing_token=lease.fencing_token,
            )

            while True:
                latest = self.repository.get_job(job_id)
                if latest['cancel_requested']:
                    external_cancelled = await self._cancel_external_if_owned(
                        client, external, lease
                    )
                    self.repository.cancel_claimed_job(
                        job_id,
                        claim_token,
                        fencing_token,
                        external_cancelled=external_cancelled,
                    )
                    return
                if _utc_now() >= deadline:
                    external_cancelled = await self._cancel_external_if_owned(
                        client, external, lease
                    )
                    self.repository.fail_job(
                        job_id,
                        claim_token,
                        fencing_token,
                        {
                            'code': 'timeout',
                            'type': 'TimeoutError',
                            'message': f'timeout waiting for ComfyUI prompt {external}',
                            'external_cancelled': external_cancelled,
                        },
                    )
                    return
                history = await client.get_history(external)
                entry = history.get(external)
                if isinstance(entry, dict):
                    terminal, execution_error = _history_terminal_state(entry)
                    if execution_error is not None:
                        self.repository.assert_gpu_lease(lease)
                        self.repository.fail_job(
                            job_id,
                            claim_token,
                            fencing_token,
                            {
                                **execution_error,
                                'external_prompt_id': external,
                                'gpu_fencing_token': lease.fencing_token,
                            },
                        )
                        structured_event(
                            'generation.broker.execution_failed',
                            level=40,
                            prompt_id=job_id,
                            external_prompt_id=external,
                        )
                        return
                    if not terminal:
                        lease, last_heartbeat = await self._renew_all_if_due(
                            job_id,
                            claim_token,
                            fencing_token,
                            lease,
                            last_heartbeat,
                        )
                        await asyncio.sleep(self.poll_interval)
                        continue
                    self.repository.assert_gpu_lease(lease)
                    self.repository.complete_job(
                        job_id,
                        claim_token,
                        fencing_token,
                        {
                            'external_prompt_id': external,
                            'images': _extract_filenames(entry),
                            'status': entry.get('status') if isinstance(entry.get('status'), dict) else {},
                            'history_entry': _sanitized_history_entry(entry),
                            'gpu_fencing_token': lease.fencing_token,
                        },
                    )
                    structured_event(
                        'generation.broker.completed',
                        prompt_id=job_id,
                        external_prompt_id=external,
                        fencing_token=lease.fencing_token,
                    )
                    return
                lease, last_heartbeat = await self._renew_all_if_due(
                    job_id,
                    claim_token,
                    fencing_token,
                    lease,
                    last_heartbeat,
                )
                await asyncio.sleep(self.poll_interval)
        except asyncio.CancelledError:
            try:
                self.repository.abandon_claim(
                    job_id,
                    claim_token,
                    fencing_token,
                    reason='broker_shutdown',
                )
            except (GenerationClaimLostError, GenerationJobStateError):
                pass
            raise
        except (GenerationClaimLostError, GpuLeaseLostError):
            structured_event(
                'generation.broker.fence_lost',
                level=40,
                prompt_id=job_id,
                fencing_token=fencing_token,
            )
        except GenerationJobStateError as exc:
            latest = self.repository.get_job(job_id)
            if latest.get('cancel_requested'):
                self.repository.cancel_claimed_job(
                    job_id,
                    claim_token,
                    fencing_token,
                    external_cancelled=False,
                )
            else:
                self.repository.fail_job(
                    job_id,
                    claim_token,
                    fencing_token,
                    {'code': 'state', 'type': type(exc).__name__, 'message': str(exc)},
                )
        except TimeoutError as exc:
            self.repository.fail_job(
                job_id,
                claim_token,
                fencing_token,
                {'code': 'timeout', 'type': 'TimeoutError', 'message': str(exc)},
            )
        except ComfyUIValidationError as exc:
            self.repository.fail_job(
                job_id,
                claim_token,
                fencing_token,
                {'code': 'validation', 'type': type(exc).__name__, 'message': str(exc)},
            )
        except ComfyUIUnavailable as exc:
            self.repository.fail_job(
                job_id,
                claim_token,
                fencing_token,
                {
                    'code': 'unavailable',
                    'type': type(exc).__name__,
                    'message': str(exc),
                    'status_code': exc.status_code,
                },
            )
        except Exception as exc:  # noqa: BLE001
            self.repository.fail_job(
                job_id,
                claim_token,
                fencing_token,
                {'code': 'unexpected', 'type': type(exc).__name__, 'message': str(exc)},
            )
        finally:
            if lease is not None:
                try:
                    self.repository.release_gpu_lease(lease)
                except GpuLeaseLostError:
                    pass


__all__ = ['GenerationBroker', 'ComfyUIBrokerClient']
