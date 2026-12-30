"""Audited execution service shared by pipelines and HTTP facades."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.application.providers.registry import ProviderRegistry
from app.application.providers.resilience import CircuitBreaker, resilient_call
from app.application.providers.safety import redact_sensitive
from app.domain.providers import (
    ProviderError,
    ProviderRequestError,
    ProviderTransientError,
    ProviderUnavailableError,
)
from app.persistence.artifacts import ArtifactStore
from app.persistence.provider_repository import ProviderExecutionRepository


class ProviderService:
    def __init__(
        self,
        registry: ProviderRegistry,
        repository: ProviderExecutionRepository,
        artifacts: ArtifactStore,
        workspace_root: Path,
    ) -> None:
        self.registry = registry
        self.repository = repository
        self.artifacts = artifacts
        self.workspace_root = workspace_root.resolve()
        self._breakers: dict[str, CircuitBreaker] = {}

    def resolve_workspace(self, workspace_rel: str) -> Path:
        relative = Path(workspace_rel)
        if relative.is_absolute() or not workspace_rel.strip():
            raise ProviderRequestError('workspace must be a non-empty relative path')
        workspace = (self.workspace_root / relative).resolve()
        try:
            workspace.relative_to(self.workspace_root)
        except ValueError as exc:
            raise ProviderRequestError('workspace escapes FORJA_WORKSPACES_DIR') from exc
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    async def catalog(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for provider in self.registry.all():
            name = provider.capabilities.name
            health = await self.health(name, probe=False)
            items.append(
                {
                    'capabilities': provider.capabilities.to_dict(),
                    'health': health,
                    'circuit': self._breakers.get(
                        name, CircuitBreaker()
                    ).state,
                }
            )
        return items

    async def health(self, name: str, *, probe: bool = False) -> dict[str, Any]:
        provider = self.registry.get(name)
        try:
            health = await asyncio.wait_for(provider.health(probe=probe), timeout=10.0)
        except TimeoutError:
            return {
                'status': 'unavailable',
                'configured': True,
                'available': False,
                'version': None,
                'latency_ms': None,
                'reason': 'health probe timed out after 10s',
            }
        except ProviderError as exc:
            return {
                'status': 'unavailable',
                'configured': True,
                'available': False,
                'version': None,
                'latency_ms': None,
                'reason': redact_sensitive(str(exc)),
            }
        except Exception:
            return {
                'status': 'unavailable',
                'configured': True,
                'available': False,
                'version': None,
                'latency_ms': None,
                'reason': 'unexpected provider health failure',
            }
        return health.to_dict()

    async def execute(
        self,
        provider_name: str,
        operation: str,
        payload: dict[str, Any],
        *,
        workspace_rel: str,
        timeout_seconds: float = 130.0,
    ) -> dict[str, Any]:
        provider = self.registry.get(provider_name)
        operation_capability = provider.capabilities.operation(operation)
        execution_payload = dict(payload)
        if provider_name == 'comfyui' and operation == 'submit_workflow':
            # The audited provider path owns the durable close: ComfyUI must
            # finish, produce an output, and let this service bind it before
            # the provider execution can become completed.
            execution_payload['await_result'] = True
        workspace = self.resolve_workspace(workspace_rel)
        execution_id = uuid4().hex
        self.repository.start(
            execution_id,
            provider_name=provider_name,
            operation=operation,
            request=redact_sensitive(execution_payload),
            workspace_rel=workspace_rel,
        )
        breaker = self._breakers.setdefault(provider_name, CircuitBreaker())
        try:
            # An open circuit must prevent the health probe too; otherwise a
            # supposedly blocked provider would still receive network traffic.
            breaker.before_call()
            health = await self.health(provider_name, probe=True)
            if not health['available']:
                breaker.failure()
                raise ProviderUnavailableError(
                    str(health.get('reason') or f'provider {provider_name} is unavailable')
                )
            result = await resilient_call(
                lambda: provider.execute(operation, execution_payload, workspace),
                breaker=breaker,
                timeout_seconds=timeout_seconds,
                attempts=3,
                safe_to_retry=operation_capability.idempotent,
            )
            registered = []
            for output in result.artifacts:
                artifact_path = output.path.resolve()
                try:
                    relative_path = artifact_path.relative_to(workspace).as_posix()
                except ValueError as exc:
                    raise ProviderRequestError(
                        'provider returned an artifact outside its workspace'
                    ) from exc
                artifact = self.artifacts.put_file(
                    artifact_path,
                    kind='output',
                    metadata=redact_sensitive(
                        {
                            **output.metadata,
                            'provider_execution_id': execution_id,
                            'role': output.role,
                        }
                    ),
                )
                registered.append(
                    (artifact, output.role, relative_path, redact_sensitive(output.metadata))
                )
            self.repository.complete(
                execution_id,
                response=redact_sensitive(result.outputs),
                external_id=result.external_id,
                artifacts=registered,
            )
        except ProviderError as exc:
            self.repository.fail(
                execution_id,
                redact_sensitive({'type': type(exc).__name__, 'message': str(exc)}),
            )
            raise
        except Exception as exc:
            self.repository.fail(
                execution_id,
                {'type': type(exc).__name__, 'message': 'unexpected provider failure'},
            )
            raise ProviderTransientError('unexpected provider failure') from exc
        item = self.repository.get(execution_id)
        if item is None:
            raise ProviderTransientError('provider execution was not persisted')
        return item
