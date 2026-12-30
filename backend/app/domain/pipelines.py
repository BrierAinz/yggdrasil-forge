"""Pipeline recipe, state, and operator contracts independent of infrastructure."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

_IDENTIFIER = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')


class PipelineError(RuntimeError):
    """Base error for pipeline domain and orchestration failures."""


class RecipeValidationError(PipelineError, ValueError):
    pass


class RecipeConflictError(PipelineError):
    pass


class PipelineNotFoundError(PipelineError):
    pass


class PipelineStateError(PipelineError):
    pass


class PipelineCapacityError(PipelineStateError, ValueError):
    """Work is explicitly blocked by a configured production capacity limit."""

    def __init__(
        self,
        resource: str,
        *,
        limit: int | None,
        observed: int | None,
        detail: str,
    ) -> None:
        super().__init__(detail)
        self.resource = resource
        self.limit = limit
        self.observed = observed
        self.detail = detail

    def as_error(self) -> dict[str, Any]:
        return {
            'code': 'capacity_blocked',
            'state': 'blocked',
            'resource': self.resource,
            'limit': self.limit,
            'observed': self.observed,
            'message': self.detail,
            'retryable': False,
            'safe_to_retry': False,
        }


class PipelineBackpressureError(PipelineStateError):
    """Temporary saturation rejected work before durable acceptance."""

    def __init__(self, resource: str, *, limit: int, observed: int) -> None:
        self.resource = resource
        self.limit = limit
        self.observed = observed
        super().__init__(f'{resource} is at capacity ({observed}/{limit})')

    def as_error(self) -> dict[str, Any]:
        return {
            'code': 'capacity_backpressured',
            'state': 'backpressured',
            'resource': self.resource,
            'limit': self.limit,
            'observed': self.observed,
            'message': str(self),
            'retryable': True,
            'safe_to_retry': True,
        }


class PipelineLeaseLostError(PipelineStateError):
    """The process no longer owns the durable execution lease for a run."""


class OperatorNotFoundError(PipelineError):
    pass


class OperatorExecutionError(PipelineError):
    pass


class WorkspaceViolationError(PipelineError):
    pass


class RunStatus(str, Enum):
    DRAFT = 'draft'
    READY = 'ready'
    QUEUED = 'queued'
    RUNNING = 'running'
    AWAITING_APPROVAL = 'awaiting_approval'
    PAUSED = 'paused'
    COMPLETED = 'completed'
    FAILED = 'failed'
    RETRYING = 'retrying'
    CANCELLED = 'cancelled'
    BLOCKED = 'blocked'


class StageStatus(str, Enum):
    PENDING = 'pending'
    RUNNING = 'running'
    COMPLETED = 'completed'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    BLOCKED = 'blocked'


TERMINAL_RUN_STATUSES = frozenset(
    {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.BLOCKED}
)


@dataclass(frozen=True)
class StageDefinition:
    id: str
    operator: str
    operator_version: str = '1'
    needs: tuple[str, ...] = ()
    config: dict[str, Any] = field(default_factory=dict)
    gates: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> StageDefinition:
        stage_id = raw.get('id')
        operator = raw.get('operator')
        version = raw.get('operator_version', '1')
        needs = raw.get('needs', [])
        config = raw.get('config', {})
        gates = raw.get('gates', [])
        if not isinstance(stage_id, str) or _IDENTIFIER.fullmatch(stage_id) is None:
            raise RecipeValidationError(f'invalid stage id: {stage_id!r}')
        if not isinstance(operator, str) or _IDENTIFIER.fullmatch(operator) is None:
            raise RecipeValidationError(f'invalid operator for stage {stage_id}: {operator!r}')
        if not isinstance(version, str) or not version.strip():
            raise RecipeValidationError(f'operator_version is required for stage {stage_id}')
        if not isinstance(needs, list) or not all(isinstance(item, str) for item in needs):
            raise RecipeValidationError(f'needs must be a list of stage ids for {stage_id}')
        if len(needs) != len(set(needs)) or stage_id in needs:
            raise RecipeValidationError(f'invalid dependencies for stage {stage_id}')
        if not isinstance(config, dict):
            raise RecipeValidationError(f'config must be an object for stage {stage_id}')
        if not isinstance(gates, list) or not all(
            isinstance(item, str) and bool(item.strip()) for item in gates
        ):
            raise RecipeValidationError(f'gates must be non-empty strings for {stage_id}')
        if len(gates) != len(set(gates)):
            raise RecipeValidationError(f'duplicate gates for stage {stage_id}')
        try:
            json.dumps(config, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise RecipeValidationError(f'config is not portable JSON for {stage_id}') from exc
        return cls(
            id=stage_id,
            operator=operator,
            operator_version=version,
            needs=tuple(needs),
            config=config,
            gates=tuple(gates),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'operator': self.operator,
            'operator_version': self.operator_version,
            'needs': list(self.needs),
            'config': self.config,
            'gates': list(self.gates),
        }


@dataclass(frozen=True)
class RecipeDefinition:
    id: str
    version: int
    stages: tuple[StageDefinition, ...]
    description: str = ''

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RecipeDefinition:
        recipe_id = raw.get('id')
        version = raw.get('version')
        description = raw.get('description', '')
        raw_stages = raw.get('stages')
        if not isinstance(recipe_id, str) or _IDENTIFIER.fullmatch(recipe_id) is None:
            raise RecipeValidationError(f'invalid recipe id: {recipe_id!r}')
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise RecipeValidationError('recipe version must be a positive integer')
        if not isinstance(description, str):
            raise RecipeValidationError('recipe description must be a string')
        if not isinstance(raw_stages, list) or not raw_stages:
            raise RecipeValidationError('recipe requires at least one stage')
        if not all(isinstance(stage, dict) for stage in raw_stages):
            raise RecipeValidationError('recipe stages must be objects')
        stages = tuple(StageDefinition.from_dict(stage) for stage in raw_stages)
        recipe = cls(recipe_id, version, stages, description)
        recipe.topological_stages()
        return recipe

    def as_dict(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'version': self.version,
            'description': self.description,
            'stages': [stage.as_dict() for stage in self.stages],
        }

    @property
    def fingerprint(self) -> str:
        encoded = json.dumps(
            self.as_dict(), ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
        ).encode('utf-8')
        return hashlib.sha256(encoded).hexdigest()

    def topological_stages(self) -> tuple[StageDefinition, ...]:
        by_id = {stage.id: stage for stage in self.stages}
        if len(by_id) != len(self.stages):
            raise RecipeValidationError('recipe contains duplicate stage ids')
        for stage in self.stages:
            missing = [dependency for dependency in stage.needs if dependency not in by_id]
            if missing:
                raise RecipeValidationError(
                    f'stage {stage.id} references missing dependencies: {missing}'
                )

        remaining = {stage.id: set(stage.needs) for stage in self.stages}
        ordered: list[StageDefinition] = []
        while remaining:
            ready = [stage.id for stage in self.stages if stage.id in remaining and not remaining[stage.id]]
            if not ready:
                raise RecipeValidationError('recipe dependency graph contains a cycle')
            for stage_id in ready:
                ordered.append(by_id[stage_id])
                remaining.pop(stage_id)
                for dependencies in remaining.values():
                    dependencies.discard(stage_id)
        return tuple(ordered)


@dataclass(frozen=True)
class OperatorSpec:
    name: str
    version: str
    required_inputs: frozenset[str] = frozenset()
    output_keys: frozenset[str] = frozenset()
    gpu: bool = False
    estimated_seconds: float = 0.0
    estimated_bytes: int = 0
    tools: tuple[str, ...] = ()
    timeout_seconds: float = 300.0
    blocking: bool = False
    process_isolated: bool = False


@dataclass(frozen=True)
class OperatorArtifact:
    path: Path
    role: str = 'output'
    kind: str = 'output'


@dataclass(frozen=True)
class OperatorResult:
    outputs: dict[str, Any] = field(default_factory=dict)
    artifacts: tuple[OperatorArtifact, ...] = ()


@dataclass(frozen=True)
class OperatorContext:
    run_id: str
    stage_id: str
    attempt: int
    workspace: Path
    emit: Callable[[str, dict[str, Any]], Awaitable[None]]
    is_cancelled: Callable[[], Awaitable[bool]]

    def resolve_path(self, relative: str | Path) -> Path:
        candidate = (self.workspace / relative).resolve()
        try:
            candidate.relative_to(self.workspace.resolve())
        except ValueError as exc:
            raise WorkspaceViolationError(f'path escapes workspace: {relative}') from exc
        return candidate


class PipelineOperator(Protocol):
    spec: OperatorSpec

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        ...
