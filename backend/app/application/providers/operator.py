"""Generic pipeline operator that selects a provider from run inputs."""

from __future__ import annotations

from typing import Any

from app.application.providers.service import ProviderService
from app.domain.pipelines import (
    OperatorArtifact,
    OperatorContext,
    OperatorResult,
    OperatorSpec,
)
from app.domain.providers import ProviderRequestError


class ProviderPipelineOperator:
    """Keep recipes provider-neutral; selection may come from run inputs."""

    spec = OperatorSpec(
        name='provider_execute',
        version='1',
        required_inputs=frozenset({'provider', 'operation', 'payload'}),
        output_keys=frozenset(
            {'provider_execution_id', 'provider', 'operation', 'provider_outputs'}
        ),
    )

    def __init__(self, service: ProviderService | None = None) -> None:
        self.service = service

    def _service(self) -> ProviderService:
        if self.service is not None:
            return self.service
        from app.application.providers.runtime import get_provider_runtime

        return get_provider_runtime().service

    async def execute(
        self,
        context: OperatorContext,
        inputs: dict[str, Any],
    ) -> OperatorResult:
        provider = inputs.get('provider')
        operation = inputs.get('operation')
        payload = inputs.get('payload')
        if not isinstance(provider, str) or not provider:
            raise ProviderRequestError('provider must be a non-empty string')
        if not isinstance(operation, str) or not operation:
            raise ProviderRequestError('operation must be a non-empty string')
        if not isinstance(payload, dict):
            raise ProviderRequestError('payload must be an object')
        service = self._service()
        try:
            workspace_rel = context.workspace.resolve().relative_to(
                service.workspace_root
            ).as_posix()
        except ValueError as exc:
            raise ProviderRequestError('pipeline workspace is outside provider root') from exc
        execution = await service.execute(
            provider,
            operation,
            payload,
            workspace_rel=workspace_rel,
        )
        artifacts = tuple(
            OperatorArtifact(
                context.resolve_path(str(item['workspace_relative_path'])),
                role=str(item['role']),
            )
            for item in execution['artifacts']
        )
        return OperatorResult(
            outputs={
                'provider_execution_id': execution['execution_id'],
                'provider': provider,
                'operation': operation,
                'provider_outputs': execution['response'],
            },
            artifacts=artifacts,
        )
