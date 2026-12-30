"""Versioned operator registry and deterministic built-in test operators."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from app.application.apparel.editable import (
    ApparelConvertKritaOperator,
    ApparelCreateOpenRasterOperator,
    ApparelValidateRoundtripOperator,
)
from app.application.apparel.master import ApparelBuildMasterOperator
from app.application.apparel.operators import (
    ApparelCheckpointOperator,
    ApparelFreezeSourceOperator,
    ApparelReleaseStatusOperator,
    ApparelValidateDesignOperator,
)
from app.application.apparel.review import (
    ApparelBuildReviewBoardOperator,
    ApparelWriteDeliveryOperator,
)
from app.application.design_batches import DesignBatchOperator, DesignCandidateOperator
from app.application.providers.operator import ProviderPipelineOperator
from app.domain.pipelines import (
    OperatorArtifact,
    OperatorContext,
    OperatorNotFoundError,
    OperatorResult,
    OperatorSpec,
    PipelineOperator,
    RecipeConflictError,
    RecipeDefinition,
)
from app.persistence.atomic import atomic_write_json


class OperatorRegistry:
    def __init__(self) -> None:
        self._operators: dict[tuple[str, str], PipelineOperator] = {}

    def register(self, operator: PipelineOperator) -> None:
        key = (operator.spec.name, operator.spec.version)
        existing = self._operators.get(key)
        if existing is not None and existing is not operator:
            raise RecipeConflictError(f'operator already registered: {key[0]}@{key[1]}')
        self._operators[key] = operator

    def get(self, name: str, version: str) -> PipelineOperator:
        try:
            return self._operators[(name, version)]
        except KeyError as exc:
            raise OperatorNotFoundError(f'operator not registered: {name}@{version}') from exc

    def list_specs(self) -> list[OperatorSpec]:
        return [operator.spec for _, operator in sorted(self._operators.items())]


class EchoOperator:
    spec = OperatorSpec(
        name='core_echo',
        version='1',
        output_keys=frozenset({'value'}),
    )

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        await context.emit('operator_echo', {'attempt': context.attempt})
        return OperatorResult(outputs={'value': inputs.get('value', inputs)})


class WriteJsonOperator:
    spec = OperatorSpec(
        name='core_write_json',
        version='1',
        required_inputs=frozenset({'value'}),
        output_keys=frozenset({'path'}),
        estimated_bytes=1024,
    )

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        relative = inputs.get('path', 'result.json')
        if not isinstance(relative, str) or not relative:
            raise ValueError('path must be a non-empty relative string')
        destination = context.resolve_path(relative)
        atomic_write_json(destination, {'value': inputs['value']})
        return OperatorResult(
            outputs={'path': relative},
            artifacts=(OperatorArtifact(destination),),
        )


class FailUntilAttemptOperator:
    spec = OperatorSpec(
        name='test_fail_until',
        version='1',
        output_keys=frozenset({'recovered_at'}),
    )

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        failures = inputs.get('failures', 1)
        if isinstance(failures, bool) or not isinstance(failures, int) or failures < 0:
            raise ValueError('failures must be a non-negative integer')
        if context.attempt <= failures:
            raise RuntimeError(f'intentional failure at attempt {context.attempt}')
        return OperatorResult(outputs={'recovered_at': context.attempt})


class CooperativeSleepOperator:
    spec = OperatorSpec(
        name='test_sleep',
        version='1',
        output_keys=frozenset({'slept'}),
        estimated_seconds=0.1,
    )

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        seconds = float(inputs.get('seconds', 0.1))
        elapsed = 0.0
        while elapsed < seconds:
            if await context.is_cancelled():
                return OperatorResult(outputs={'slept': elapsed})
            interval = min(0.02, seconds - elapsed)
            await asyncio.sleep(interval)
            elapsed += interval
        return OperatorResult(outputs={'slept': seconds})


class ProcessSleepOperator:
    """Diagnostic operator proving timeout/cancel can terminate a process."""

    spec = OperatorSpec(
        name='test_process_sleep',
        version='1',
        output_keys=frozenset({'slept'}),
        timeout_seconds=0.2,
        blocking=True,
        process_isolated=True,
    )

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        seconds = float(inputs.get('seconds', 0.05))
        time.sleep(seconds)
        return OperatorResult(outputs={'slept': seconds})


class GpuProbeOperator:
    """Test operator whose resource declaration exercises GPU exclusion."""

    spec = OperatorSpec(
        name='test_gpu_probe',
        version='1',
        output_keys=frozenset({'gpu_probe'}),
        gpu=True,
        estimated_seconds=0.05,
    )

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        await asyncio.sleep(float(inputs.get('seconds', 0.05)))
        return OperatorResult(outputs={'gpu_probe': context.run_id})


def default_operator_registry(*, include_diagnostics: bool = False) -> OperatorRegistry:
    registry = OperatorRegistry()
    registry.register(EchoOperator())
    registry.register(WriteJsonOperator())
    registry.register(ProviderPipelineOperator())
    registry.register(ApparelValidateDesignOperator())
    registry.register(ApparelCheckpointOperator())
    registry.register(ApparelFreezeSourceOperator())
    registry.register(ApparelBuildMasterOperator())
    registry.register(ApparelCreateOpenRasterOperator())
    registry.register(ApparelConvertKritaOperator())
    registry.register(ApparelValidateRoundtripOperator())
    registry.register(ApparelBuildReviewBoardOperator())
    registry.register(ApparelWriteDeliveryOperator())
    registry.register(ApparelReleaseStatusOperator())
    registry.register(DesignCandidateOperator(operator_version="1"))
    registry.register(DesignCandidateOperator())
    registry.register(
        DesignBatchOperator(
            operator_version="7",
            recipe_version=7,
            candidate_recipe_version=1,
        )
    )
    registry.register(DesignBatchOperator())
    if include_diagnostics:
        registry.register(FailUntilAttemptOperator())
        registry.register(CooperativeSleepOperator())
        registry.register(ProcessSleepOperator())
        registry.register(GpuProbeOperator())
    return registry


def synthetic_recipe() -> RecipeDefinition:
    return RecipeDefinition.from_dict(
        {
            'id': 'synthetic',
            'version': 1,
            'description': 'Deterministic R3 acceptance recipe.',
            'stages': [
                {'id': 'echo', 'operator': 'core_echo'},
                {
                    'id': 'checkpoint',
                    'operator': 'core_write_json',
                    'needs': ['echo'],
                    'config': {'path': 'artifacts/result.json'},
                },
            ],
        }
    )
