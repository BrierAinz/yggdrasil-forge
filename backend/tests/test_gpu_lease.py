from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.application.generation.gpu_lease import FencedGpuCoordinator
from app.domain.generation_broker import GpuLeaseLostError
from app.persistence.database import Database
from app.persistence.generation_broker_repository import GenerationBrokerRepository


def _coordinator(
    repository: GenerationBrokerRepository,
    *,
    ttl: float = 30.0,
    heartbeat: float = 5.0,
) -> FencedGpuCoordinator:
    return FencedGpuCoordinator(
        repository,
        lease_ttl_seconds=ttl,
        heartbeat_interval=heartbeat,
        poll_interval=0.01,
    )


def test_two_coordinators_share_one_persistent_gpu_slot(tmp_path: Path) -> None:
    async def scenario() -> None:
        database = Database(tmp_path / 'forja.sqlite3')
        first = _coordinator(GenerationBrokerRepository(database))
        second = _coordinator(GenerationBrokerRepository(database))
        active = 0
        maximum = 0
        fences: list[int] = []

        async def use_gpu(coordinator: FencedGpuCoordinator, owner: str) -> None:
            nonlocal active, maximum
            async with coordinator.hold(
                owner_kind='test', owner_id=owner, timeout_seconds=10
            ) as guard:
                active += 1
                maximum = max(maximum, active)
                fences.append(guard.fencing_token)
                await asyncio.sleep(0.08)
                guard.assert_owned()
                active -= 1

        await asyncio.gather(use_gpu(first, 'one'), use_gpu(second, 'two'))

        assert maximum == 1
        assert sorted(fences) == [1, 2]
        state = first.repository.gpu_lease_state('gpu:0')
        assert state is not None and state['active'] is False

    asyncio.run(scenario())


def test_gpu_heartbeat_renews_lease_and_prevents_takeover(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        database = Database(tmp_path / 'forja.sqlite3')
        owner = _coordinator(
            GenerationBrokerRepository(database), ttl=30.0, heartbeat=0.50
        )
        contender = GenerationBrokerRepository(database)

        async with owner.hold(
            owner_kind='test', owner_id='long-owner', timeout_seconds=10
        ) as guard:
            initial = owner.repository.gpu_lease_state('gpu:0')
            assert initial is not None
            initial_heartbeat = str(initial['heartbeat_iso'])
            initial_expiry = str(initial['expires_iso'])
            deadline = asyncio.get_running_loop().time() + 10.0
            renewed = None
            while asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.05)
                candidate = owner.repository.gpu_lease_state('gpu:0')
                if (
                    candidate is not None
                    and str(candidate['heartbeat_iso']) > initial_heartbeat
                    and str(candidate['expires_iso']) > initial_expiry
                ):
                    renewed = candidate
                    break
            assert renewed is not None
            guard.assert_owned()
            assert contender.acquire_gpu_lease(
                resource_name='gpu:0',
                owner_kind='test',
                owner_id='contender',
                ttl_seconds=30.0,
            ) is None

        acquired = contender.acquire_gpu_lease(
            resource_name='gpu:0',
            owner_kind='test',
            owner_id='contender',
            ttl_seconds=30.0,
        )
        assert acquired is not None
        assert acquired.fencing_token == 2
        contender.release_gpu_lease(acquired)

    asyncio.run(scenario())


def test_coordinator_rejects_owner_after_forced_fence_takeover(tmp_path: Path) -> None:
    async def scenario() -> None:
        database = Database(tmp_path / 'forja.sqlite3')
        first_repo = GenerationBrokerRepository(database)
        second_repo = GenerationBrokerRepository(database)
        first = FencedGpuCoordinator(
            first_repo,
            # This case forces expiry explicitly; short real-time deadlines add
            # only CI jitter and can expire before the context body is entered.
            lease_ttl_seconds=30,
            heartbeat_interval=5,
            poll_interval=0.01,
        )
        replacement = None

        with pytest.raises(GpuLeaseLostError, match='stale'):
            async with first.hold(
                owner_kind='test', owner_id='stale-owner', timeout_seconds=10
            ):
                expired = (
                    datetime.now(timezone.utc) - timedelta(seconds=1)
                ).isoformat()
                with database.transaction() as connection:
                    connection.execute(
                        'UPDATE gpu_resource_leases SET expires_iso = ? '
                        'WHERE resource_name = ?',
                        (expired, 'gpu:0'),
                    )
                replacement = second_repo.acquire_gpu_lease(
                    resource_name='gpu:0',
                    owner_kind='test',
                    owner_id='replacement',
                    ttl_seconds=30,
                )
                assert replacement is not None
                assert replacement.fencing_token == 2

        assert replacement is not None
        second_repo.release_gpu_lease(replacement)

    asyncio.run(scenario())
