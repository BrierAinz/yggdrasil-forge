"""Async coordination over the canonical fenced GPU lease."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import AsyncIterator

from app.domain.generation_broker import GpuLease, GpuLeaseLostError
from app.persistence.generation_broker_repository import GenerationBrokerRepository


@dataclass
class GpuLeaseGuard:
    """Mutable lease view shared with the heartbeat task."""

    repository: GenerationBrokerRepository
    lease: GpuLease
    heartbeat_error: BaseException | None = None

    @property
    def fencing_token(self) -> int:
        return self.lease.fencing_token

    def assert_owned(self) -> dict[str, object]:
        if self.heartbeat_error is not None:
            raise GpuLeaseLostError(
                f'GPU lease heartbeat failed for {self.lease.owner_id}'
            ) from self.heartbeat_error
        return self.repository.assert_gpu_lease(self.lease)


class FencedGpuCoordinator:
    """Acquire, heartbeat, fence, and release the shared ``gpu:0`` resource."""

    def __init__(
        self,
        repository: GenerationBrokerRepository,
        *,
        resource_name: str = 'gpu:0',
        lease_ttl_seconds: float = 90.0,
        heartbeat_interval: float = 10.0,
        poll_interval: float = 0.1,
    ) -> None:
        if heartbeat_interval <= 0 or poll_interval <= 0:
            raise ValueError('GPU coordination intervals must be positive')
        if lease_ttl_seconds <= heartbeat_interval * 2:
            raise ValueError('GPU lease TTL must exceed two heartbeat intervals')
        self.repository = repository
        self.resource_name = resource_name
        self.lease_ttl_seconds = lease_ttl_seconds
        self.heartbeat_interval = heartbeat_interval
        self.poll_interval = poll_interval

    def in_use(self) -> bool:
        state = self.repository.gpu_lease_state(self.resource_name)
        return bool(state and state['active'])

    async def _heartbeat(self, guard: GpuLeaseGuard, stop: asyncio.Event) -> None:
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.heartbeat_interval)
                return
            except TimeoutError:
                try:
                    guard.lease = self.repository.renew_gpu_lease(
                        guard.lease,
                        ttl_seconds=self.lease_ttl_seconds,
                    )
                except BaseException as exc:  # noqa: BLE001
                    guard.heartbeat_error = exc
                    return

    @asynccontextmanager
    async def hold(
        self,
        *,
        owner_kind: str,
        owner_id: str,
        timeout_seconds: float,
    ) -> AsyncIterator[GpuLeaseGuard]:
        """Wait for the GPU within a bounded deadline and keep it fenced."""
        if timeout_seconds <= 0:
            raise TimeoutError('GPU lease wait timeout must be positive')
        deadline = time.monotonic() + timeout_seconds
        lease: GpuLease | None = None
        while lease is None:
            lease = self.repository.acquire_gpu_lease(
                resource_name=self.resource_name,
                owner_kind=owner_kind,
                owner_id=owner_id,
                ttl_seconds=self.lease_ttl_seconds,
            )
            if lease is not None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f'timeout waiting for fenced GPU resource {self.resource_name}'
                )
            await asyncio.sleep(min(self.poll_interval, remaining))

        guard = GpuLeaseGuard(self.repository, lease)
        stop = asyncio.Event()
        heartbeat = asyncio.create_task(
            self._heartbeat(guard, stop),
            name=f'forja-gpu-heartbeat-{owner_id}',
        )
        body_error: BaseException | None = None
        try:
            guard.assert_owned()
            yield guard
            guard.assert_owned()
        except BaseException as exc:
            body_error = exc
            raise
        finally:
            stop.set()
            await asyncio.gather(heartbeat, return_exceptions=True)
            release_error: BaseException | None = None
            try:
                self.repository.release_gpu_lease(guard.lease)
            except GpuLeaseLostError as exc:
                release_error = exc
            if body_error is None:
                if guard.heartbeat_error is not None:
                    raise GpuLeaseLostError(
                        f'GPU lease heartbeat failed for {owner_id}'
                    ) from guard.heartbeat_error
                if release_error is not None:
                    raise release_error
