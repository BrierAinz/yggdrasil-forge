"""Durable generation-job and fenced GPU lease contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class GenerationJobStatus(str, Enum):
    QUEUED = 'queued'
    CLAIMED = 'claimed'
    SUBMITTED = 'submitted'
    COMPLETED = 'completed'
    FAILED = 'failed'
    CANCELLED = 'cancelled'


TERMINAL_GENERATION_JOB_STATUSES = frozenset(
    {
        GenerationJobStatus.COMPLETED.value,
        GenerationJobStatus.FAILED.value,
        GenerationJobStatus.CANCELLED.value,
    }
)
ACTIVE_GENERATION_JOB_STATUSES = frozenset(
    {
        GenerationJobStatus.CLAIMED.value,
        GenerationJobStatus.SUBMITTED.value,
    }
)


class GenerationBrokerError(Exception):
    """Base error for durable generation orchestration."""


class GenerationJobNotFoundError(GenerationBrokerError):
    """The requested broker job does not exist."""


class GenerationJobStateError(GenerationBrokerError):
    """A requested state transition is invalid."""


class GenerationClaimLostError(GenerationBrokerError):
    """A worker attempted to mutate a job with a stale claim fence."""


class GpuLeaseUnavailableError(GenerationBrokerError):
    """The configured GPU resource is currently owned by another worker."""


class GpuLeaseLostError(GenerationBrokerError):
    """A stale GPU owner attempted to renew, assert, or release a lease."""


@dataclass(frozen=True)
class GenerationClaim:
    job_id: str
    owner: str
    token: str
    fencing_token: int
    expires_iso: str


@dataclass(frozen=True)
class GpuLease:
    resource_name: str
    owner_kind: str
    owner_id: str
    token: str
    fencing_token: int
    acquired_iso: str
    expires_iso: str
