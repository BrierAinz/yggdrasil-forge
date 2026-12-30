"""Timeout, safe retry, and circuit-breaker primitives for providers."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from app.domain.providers import (
    ProviderCircuitOpenError,
    ProviderTransientError,
    ProviderUnavailableError,
)

T = TypeVar('T')


@dataclass
class CircuitBreaker:
    failure_threshold: int = 3
    recovery_seconds: float = 30.0
    failures: int = 0
    opened_at: float | None = None

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return 'closed'
        if time.monotonic() - self.opened_at >= self.recovery_seconds:
            return 'half_open'
        return 'open'

    def before_call(self) -> None:
        if self.state == 'open':
            raise ProviderCircuitOpenError('provider circuit is open; retry after cooldown')

    def success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.opened_at = time.monotonic()


async def resilient_call(
    callback: Callable[[], Awaitable[T]],
    *,
    breaker: CircuitBreaker,
    timeout_seconds: float,
    attempts: int,
    safe_to_retry: bool,
) -> T:
    """Execute a provider call without retrying ambiguous non-idempotent work."""
    allowed_attempts = max(1, attempts if safe_to_retry else 1)
    for attempt in range(1, allowed_attempts + 1):
        breaker.before_call()
        try:
            result = await asyncio.wait_for(callback(), timeout=timeout_seconds)
        except TimeoutError as exc:
            breaker.failure()
            error = ProviderTransientError(
                f'provider timed out after {timeout_seconds:g}s'
            )
            if attempt >= allowed_attempts:
                raise error from exc
        except (ProviderTransientError, ProviderUnavailableError):
            breaker.failure()
            if attempt >= allowed_attempts:
                raise
        else:
            breaker.success()
            return result
        await asyncio.sleep(min(0.05 * (2 ** (attempt - 1)), 0.5))
    raise AssertionError('unreachable')
