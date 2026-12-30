"""Fail-closed production capacity limits for the local Forja runtime."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.persistence.pipeline_repository import PipelineRepository


@dataclass(frozen=True)
class CapacityLimits:
    max_active_design_batches: int
    max_gpu_jobs: int
    max_pending_review: int
    max_provider_retries: int
    max_artifact_bytes_per_run: int
    max_candidates_per_design: int
    valid: bool = True
    errors: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        values = asdict(self)
        values.pop('valid')
        values.pop('errors')
        return values


_LIMITS = {
    'FORJA_MAX_ACTIVE_DESIGN_BATCHES': (3, 1, 64),
    'FORJA_MAX_GPU_JOBS': (1, 1, 1),
    'FORJA_MAX_PENDING_REVIEW': (50, 1, 10_000),
    'FORJA_MAX_PROVIDER_RETRIES': (5, 0, 20),
    'FORJA_MAX_ARTIFACT_BYTES_PER_RUN': (4 * 1024**3, 1, 1024**4),
    'FORJA_MAX_CANDIDATES_PER_DESIGN': (20, 1, 20),
}


def _read_limit(
    environment: Mapping[str, str],
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> tuple[int, str | None]:
    raw = environment.get(name)
    if raw is None:
        return default, None
    try:
        value = int(raw)
    except ValueError:
        return default, f'{name} must be an integer'
    if not minimum <= value <= maximum:
        return default, f'{name} must be between {minimum} and {maximum}'
    return value, None


def get_capacity_limits(
    environment: Mapping[str, str] | None = None,
) -> CapacityLimits:
    source = os.environ if environment is None else environment
    values: dict[str, int] = {}
    errors: list[str] = []
    for name, (default, minimum, maximum) in _LIMITS.items():
        value, error = _read_limit(source, name, default, minimum, maximum)
        values[name] = value
        if error is not None:
            errors.append(error)
    return CapacityLimits(
        max_active_design_batches=values['FORJA_MAX_ACTIVE_DESIGN_BATCHES'],
        max_gpu_jobs=values['FORJA_MAX_GPU_JOBS'],
        max_pending_review=values['FORJA_MAX_PENDING_REVIEW'],
        max_provider_retries=values['FORJA_MAX_PROVIDER_RETRIES'],
        max_artifact_bytes_per_run=values['FORJA_MAX_ARTIFACT_BYTES_PER_RUN'],
        max_candidates_per_design=values['FORJA_MAX_CANDIDATES_PER_DESIGN'],
        valid=not errors,
        errors=tuple(errors),
    )


def capacity_status(
    repository: PipelineRepository,
    limits: CapacityLimits,
) -> dict[str, Any]:
    usage = repository.capacity_usage()
    if not limits.valid:
        admission_state = 'blocked'
    elif (
        usage['design_batches']['active'] >= limits.max_active_design_batches
        or usage['pending_review'] >= limits.max_pending_review
    ):
        admission_state = 'backpressured'
    else:
        admission_state = 'accepted'

    design_state = (
        'backpressured'
        if usage['design_batches']['active'] >= limits.max_active_design_batches
        else 'accepted'
    )
    review_state = (
        'backpressured'
        if usage['pending_review'] >= limits.max_pending_review
        else 'accepted'
    )
    gpu_state = (
        'queued' if usage['gpu_jobs']['running'] >= limits.max_gpu_jobs else 'accepted'
    )
    artifact_state = (
        'blocked'
        if usage['max_artifact_bytes_observed'] > limits.max_artifact_bytes_per_run
        else 'accepted'
    )
    return {
        'schema': 'forja-capacity-status/1',
        'admission_state': admission_state,
        'possible_states': ['accepted', 'queued', 'backpressured', 'blocked'],
        'config_valid': limits.valid,
        'config_errors': list(limits.errors),
        'limits': limits.as_dict(),
        'resources': {
            'design_batches': {
                **usage['design_batches'],
                'limit': limits.max_active_design_batches,
                'state': design_state,
            },
            'gpu_jobs': {
                **usage['gpu_jobs'],
                'limit': limits.max_gpu_jobs,
                'state': gpu_state,
            },
            'review_inbox': {
                'pending': usage['pending_review'],
                'limit': limits.max_pending_review,
                'state': review_state,
            },
            'artifact_bytes_per_run': {
                'maximum_observed': usage['max_artifact_bytes_observed'],
                'limit': limits.max_artifact_bytes_per_run,
                'state': artifact_state,
            },
        },
    }
