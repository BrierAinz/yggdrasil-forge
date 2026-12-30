from __future__ import annotations

import asyncio
import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from app.adapters.providers.comfyui import ComfyUIProvider
from app.adapters.providers.local_tools import (
    ManifestDeliveryProvider,
    OpenRasterProvider,
    PillowToolsProvider,
)
from app.adapters.providers.manual_import import ManualImportProvider
from app.application.providers.registry import ProviderRegistry
from app.application.providers.operator import ProviderPipelineOperator
from app.application.providers.resilience import CircuitBreaker, resilient_call
from app.application.providers.runtime import get_provider_runtime
from app.application.providers.safety import redact_sensitive
from app.application.providers.service import ProviderService
from app.domain.providers import (
    OperationCapability,
    ProviderArtifact,
    ProviderCapabilities,
    ProviderCategory,
    ProviderCircuitOpenError,
    ProviderHealth,
    ProviderRequestError,
    ProviderResult,
    ProviderTransientError,
    ProviderUnavailableError,
)
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.provider_repository import ProviderExecutionRepository
from app.application.pipelines.engine import PipelineEngine
from app.application.pipelines.operators import OperatorRegistry
from app.domain.pipelines import RecipeDefinition
from app.persistence.pipeline_repository import PipelineRepository


def _png(path: Path, color: tuple[int, int, int, int] = (20, 30, 40, 255)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGBA', (8, 6), color).save(path)


def _service(tmp_path: Path, *providers: Any) -> ProviderService:
    database = Database(tmp_path / 'forja.sqlite3')
    registry = ProviderRegistry()
    for provider in providers:
        registry.register(provider)
    return ProviderService(
        registry,
        ProviderExecutionRepository(database),
        ArtifactStore(database, tmp_path / 'store'),
        tmp_path / 'workspaces',
    )


def test_runtime_covers_every_provider_contract(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv('FORJA_IMPORT_ROOTS', str(tmp_path))
    categories = {
        category
        for provider in get_provider_runtime().registry.all()
        for category in provider.capabilities.categories
    }
    assert categories == set(ProviderCategory)


def test_sensitive_values_are_recursively_redacted() -> None:
    value = {
        'api_key': 'sk-secret',
        'nested': {'Authorization': 'Bearer abc123', 'prompt': 'safe'},
        'notes': ['use Bearer another-secret', {'password': 'hidden'}],
        'failure': 'api_key=sk-secret token:another-secret',
    }
    assert redact_sensitive(value) == {
        'api_key': '[REDACTED]',
        'nested': {'Authorization': '[REDACTED]', 'prompt': 'safe'},
        'notes': ['use Bearer [REDACTED]', {'password': '[REDACTED]'}],
        'failure': 'api_key=[REDACTED] token:[REDACTED]',
    }


def test_provider_repository_recovers_orphaned_execution(tmp_path: Path) -> None:
    repository = ProviderExecutionRepository(Database(tmp_path / 'forja.sqlite3'))
    repository.start(
        'orphan',
        provider_name='test',
        operation='work',
        request={},
        workspace_rel='runs/orphan',
    )

    assert repository.recover_orphans() == ['orphan']
    recovered = repository.get('orphan')
    assert recovered is not None
    assert recovered['status'] == 'failed'
    assert recovered['error']['code'] == 'orphaned'
    assert recovered['finished_iso'] is not None
    assert repository.recover_orphans() == []


def test_retries_only_idempotent_operations_and_opens_circuit() -> None:
    attempts = 0

    async def fail() -> str:
        nonlocal attempts
        attempts += 1
        raise ProviderTransientError('temporary')

    breaker = CircuitBreaker(failure_threshold=10)
    with pytest.raises(ProviderTransientError):
        asyncio.run(
            resilient_call(
                fail,
                breaker=breaker,
                timeout_seconds=1,
                attempts=3,
                safe_to_retry=False,
            )
        )
    assert attempts == 1

    attempts = 0
    with pytest.raises(ProviderTransientError):
        asyncio.run(
            resilient_call(
                fail,
                breaker=breaker,
                timeout_seconds=1,
                attempts=3,
                safe_to_retry=True,
            )
        )
    assert attempts == 3

    open_breaker = CircuitBreaker(failure_threshold=1, recovery_seconds=60)
    with pytest.raises(ProviderTransientError):
        asyncio.run(
            resilient_call(
                fail,
                breaker=open_breaker,
                timeout_seconds=1,
                attempts=1,
                safe_to_retry=True,
            )
        )
    with pytest.raises(ProviderCircuitOpenError):
        open_breaker.before_call()


def test_manual_import_is_allowlisted_audited_and_content_addressed(tmp_path: Path) -> None:
    allowed = tmp_path / 'allowed'
    source = allowed / 'source.png'
    _png(source)
    provider = ManualImportProvider((allowed.resolve(),))
    service = _service(tmp_path, provider)

    result = asyncio.run(
        service.execute(
            'manual-import',
            'import_image',
            {'source_path': str(source), 'token': 'do-not-store'},
            workspace_rel='project/design',
        )
    )

    assert result['status'] == 'completed'
    assert result['request']['token'] == '[REDACTED]'
    assert result['response']['source_name'] == 'source.png'
    assert len(result['artifacts']) == 1
    digest = result['artifacts'][0]['digest']
    assert digest == hashlib.sha256(source.read_bytes()).hexdigest()
    imported = tmp_path / 'workspaces' / 'project' / 'design'
    assert (imported / result['artifacts'][0]['workspace_relative_path']).is_file()
    repeated = asyncio.run(
        service.execute(
            'manual-import',
            'import_image',
            {'source_path': str(source)},
            workspace_rel='project/design',
        )
    )
    assert (
        repeated['artifacts'][0]['workspace_relative_path']
        == result['artifacts'][0]['workspace_relative_path']
    )

    outside = tmp_path / 'outside.png'
    _png(outside)
    with pytest.raises(ProviderRequestError, match='outside'):
        asyncio.run(
            service.execute(
                'manual-import',
                'import_image',
                {'source_path': str(outside)},
                workspace_rel='project/design',
            )
        )
    assert service.repository.list()[0]['status'] == 'failed'


def test_pillow_tools_are_idempotent_and_confined(tmp_path: Path) -> None:
    workspace = tmp_path / 'workspace'
    source = workspace / 'inputs' / 'source.png'
    _png(source)
    provider = PillowToolsProvider()
    payload = {'source_path': 'inputs/source.png', 'factor': 2}

    first = asyncio.run(provider.execute('upscale', payload, workspace))
    second = asyncio.run(provider.execute('upscale', payload, workspace))

    assert first.outputs == second.outputs == {'path': 'outputs/source_up2x.png'}
    with Image.open(first.artifacts[0].path) as image:
        assert image.size == (16, 12)
    with pytest.raises(ProviderRequestError, match='escapes'):
        asyncio.run(
            provider.execute('convert_png', {'source_path': '../source.png'}, workspace)
        )


def test_openraster_export_is_krita_compatible_archive(tmp_path: Path) -> None:
    workspace = tmp_path / 'workspace'
    _png(workspace / 'art.png')
    result = asyncio.run(
        OpenRasterProvider().execute(
            'export_editable', {'source_path': 'art.png'}, workspace
        )
    )

    target = result.artifacts[0].path
    first_bytes = target.read_bytes()
    asyncio.run(
        OpenRasterProvider().execute(
            'export_editable', {'source_path': 'art.png'}, workspace
        )
    )
    assert target.read_bytes() == first_bytes
    with zipfile.ZipFile(target) as archive:
        names = archive.namelist()
        assert names[0] == 'mimetype'
        assert archive.getinfo('mimetype').compress_type == zipfile.ZIP_STORED
        assert archive.read('mimetype') == b'image/openraster'
        assert {'stack.xml', 'mergedimage.png', 'data/layer000.png'} <= set(names)
    assert result.outputs['layers'] == 1


def test_delivery_manifest_hashes_files_and_removes_credentials(tmp_path: Path) -> None:
    workspace = tmp_path / 'workspace'
    source = workspace / 'masters' / 'art.png'
    _png(source)
    result = asyncio.run(
        ManifestDeliveryProvider().execute(
            'export_delivery',
            {
                'artifacts': ['masters/art.png'],
                'metadata': {'api_key': 'secret', 'design': 'SKY-004'},
            },
            workspace,
        )
    )
    manifest = json.loads(result.artifacts[0].path.read_text(encoding='utf-8'))
    assert manifest['metadata'] == {'api_key': '[REDACTED]', 'design': 'SKY-004'}
    assert manifest['files'][0]['sha256'] == hashlib.sha256(source.read_bytes()).hexdigest()


class _UnavailableProvider:
    capabilities = ProviderCapabilities(
        name='offline',
        display_name='Offline',
        adapter_version='1',
        categories=(ProviderCategory.IMAGE_PROVIDER,),
        operations=(OperationCapability('generate', False, 'Never runs.'),),
    )

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        return ProviderHealth('unavailable', True, False, reason='tool missing')

    async def execute(
        self, operation: str, payload: dict[str, Any], workspace: Path
    ) -> ProviderResult:
        raise AssertionError('health gate must stop execution')


class _ExplodingHealthProvider(_UnavailableProvider):
    capabilities = ProviderCapabilities(
        name='exploding-health',
        display_name='Exploding health',
        adapter_version='1',
        categories=(ProviderCategory.IMAGE_PROVIDER,),
        operations=(OperationCapability('generate', False, 'Never runs.'),),
    )

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        raise RuntimeError('api_key=must-not-leak')


def test_catalog_contains_unhealthy_provider_without_leaking_failure(tmp_path: Path) -> None:
    service = _service(tmp_path, _ExplodingHealthProvider())

    catalog = asyncio.run(service.catalog())

    assert catalog[0]['health']['status'] == 'unavailable'
    assert catalog[0]['health']['reason'] == 'unexpected provider health failure'


def test_open_circuit_skips_provider_health_probe(tmp_path: Path) -> None:
    provider = _UnavailableProvider()
    health_calls = 0

    async def counted_health(*, probe: bool = False) -> ProviderHealth:
        nonlocal health_calls
        health_calls += 1
        return ProviderHealth('ready', True, True)

    provider.health = counted_health  # type: ignore[method-assign]
    service = _service(tmp_path, provider)
    breaker = CircuitBreaker(failure_threshold=1, recovery_seconds=60)
    breaker.failure()
    service._breakers['offline'] = breaker

    with pytest.raises(ProviderCircuitOpenError):
        asyncio.run(service.execute('offline', 'generate', {}, workspace_rel='blocked'))
    assert health_calls == 0
    assert service.repository.list()[0]['error']['type'] == 'ProviderCircuitOpenError'


def test_unavailable_provider_fails_with_actionable_persisted_gate(tmp_path: Path) -> None:
    service = _service(tmp_path, _UnavailableProvider())
    with pytest.raises(ProviderUnavailableError, match='tool missing'):
        asyncio.run(
            service.execute('offline', 'generate', {}, workspace_rel='blocked')
        )
    failed = service.repository.list()[0]
    assert failed['status'] == 'failed'
    assert failed['error']['type'] == 'ProviderUnavailableError'
    assert failed['error']['message'] == 'tool missing'


class _OutsideArtifactProvider:
    capabilities = ProviderCapabilities(
        name='escape',
        display_name='Escape',
        adapter_version='1',
        categories=(ProviderCategory.RASTER_OPERATOR,),
        operations=(OperationCapability('write', True, 'Bad test provider.'),),
    )

    def __init__(self, path: Path) -> None:
        self.path = path

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        return ProviderHealth('ready', True, True)

    async def execute(
        self, operation: str, payload: dict[str, Any], workspace: Path
    ) -> ProviderResult:
        return ProviderResult(artifacts=(ProviderArtifact(self.path),))


def test_service_rejects_artifacts_outside_workspace(tmp_path: Path) -> None:
    outside = tmp_path / 'outside.bin'
    outside.write_bytes(b'x')
    service = _service(tmp_path, _OutsideArtifactProvider(outside))
    with pytest.raises(ProviderRequestError, match='outside'):
        asyncio.run(service.execute('escape', 'write', {}, workspace_rel='inside'))


class _ComfyClient:
    async def get_queue(self) -> dict[str, Any]:
        return {'queue_running': [], 'queue_pending': []}

    async def submit_workflow(self, workflow: dict[str, Any], front: bool = False) -> str:
        assert workflow == {'1': {'class_type': 'Test'}}
        assert front is True
        return 'prompt-123'


class _CompletedComfyBroker:
    async def submit(self, workflow: dict[str, Any], **kwargs: Any) -> str:
        return 'prompt-completed'

    async def wait_result(self, prompt_id: str, *, timeout: float | None = None) -> dict[str, Any]:
        assert prompt_id == 'prompt-completed'
        return {
            'prompt_id': prompt_id,
            'external_prompt_id': 'external-completed',
            'images': ['result.png'],
            'status': {'status_str': 'success'},
        }


class _CompletedComfyClient(_ComfyClient):
    async def download_image(self, filename: str) -> bytes:
        assert filename == 'result.png'
        return b'png-output'


def test_comfyui_adapter_returns_durable_broker_job_without_retrying_it() -> None:
    from app.application.generation import broker_runtime

    provider = ComfyUIProvider(_ComfyClient())  # type: ignore[arg-type]
    health = asyncio.run(provider.health(probe=True))
    result = asyncio.run(
        provider.execute(
            'submit_workflow',
            {'workflow': {'1': {'class_type': 'Test'}}, 'front': True},
            Path('.'),
        )
    )
    assert health.available is True
    assert result.external_id is not None and len(result.external_id) == 32
    assert result.outputs['state'] == 'queued'
    job = broker_runtime.runtime.repository.get_job(result.external_id)
    assert job['source'] == 'provider:comfyui'
    assert job['priority'] == 100
    assert job['metadata']['provider_operation'] == 'submit_workflow'


def test_comfyui_provider_waits_and_materializes_artifacts_for_audited_execution(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from types import SimpleNamespace
    from app.application.generation import broker_runtime

    monkeypatch.setattr(
        broker_runtime,
        'runtime',
        SimpleNamespace(broker=_CompletedComfyBroker()),
    )
    workspace = tmp_path / 'workspace'
    result = asyncio.run(
        ComfyUIProvider(_CompletedComfyClient()).execute(
            'submit_workflow',
            {
                'workflow': {'1': {'class_type': 'Test'}},
                'await_result': True,
            },
            workspace,
        )
    )

    assert result.outputs['state'] == 'completed'
    assert result.external_id == 'prompt-completed'
    assert len(result.artifacts) == 1
    assert result.artifacts[0].path == workspace / 'outputs' / '01_result.png'
    assert result.artifacts[0].path.read_bytes() == b'png-output'


def test_provider_service_forces_comfyui_artifact_close(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    class _AuditedComfyProvider:
        capabilities = ProviderCapabilities(
            name='comfyui',
            display_name='ComfyUI',
            adapter_version='1',
            categories=(ProviderCategory.IMAGE_PROVIDER,),
            operations=(
                OperationCapability('submit_workflow', False, 'test'),
            ),
        )

        async def health(self, *, probe: bool = False) -> ProviderHealth:
            return ProviderHealth('ready', True, True)

        async def execute(
            self, operation: str, payload: dict[str, Any], workspace: Path
        ) -> ProviderResult:
            captured.update(payload)
            output = workspace / 'outputs' / 'result.png'
            _png(output)
            return ProviderResult(
                outputs={'state': 'completed'},
                artifacts=(ProviderArtifact(output),),
                external_id='external-test',
            )

    service = _service(tmp_path, _AuditedComfyProvider())
    result = asyncio.run(
        service.execute(
            'comfyui',
            'submit_workflow',
            {'workflow': {'1': {'class_type': 'Test'}}},
            workspace_rel='audit',
        )
    )

    assert captured['await_result'] is True
    assert result['status'] == 'completed'
    assert len(result['artifacts']) == 1
    digest = result['artifacts'][0]['digest']
    assert service.artifacts.resolve(digest) is not None


def test_provider_api_catalog_import_and_execution_lookup(
    client: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv('FORJA_IMPORT_ROOTS', str(tmp_path))
    source = tmp_path / 'api-source.png'
    _png(source)

    catalog = client.get('/api/v1/providers')
    imported = client.post(
        '/api/v1/providers/imports',
        json={'source_path': str(source), 'workspace': 'api/design'},
    )

    assert catalog.status_code == 200
    assert {item['capabilities']['name'] for item in catalog.json()} == {
        'landscape',
        'comfyui',
        'manifest-delivery',
        'manual-import',
        'openraster',
        'pillow',
        'seedream',
    }
    assert imported.status_code == 201
    execution_id = imported.json()['execution_id']
    assert client.get(f'/api/v1/providers/executions/{execution_id}').status_code == 200
    assert client.get('/api/v1/providers/executions').json()[0]['execution_id'] == execution_id
    assert client.get('/api/v1/providers/missing/health').status_code == 404


class _EchoProvider:
    def __init__(self, name: str) -> None:
        self.capabilities = ProviderCapabilities(
            name=name,
            display_name=name,
            adapter_version='1',
            categories=(ProviderCategory.IMAGE_PROVIDER,),
            operations=(OperationCapability('generate', True, 'Echo selection.'),),
        )

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        return ProviderHealth('ready', True, True)

    async def execute(
        self, operation: str, payload: dict[str, Any], workspace: Path
    ) -> ProviderResult:
        return ProviderResult(outputs={'selected': self.capabilities.name})


def test_pipeline_recipe_selects_provider_from_inputs_without_recipe_change(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    provider_registry = ProviderRegistry()
    provider_registry.register(_EchoProvider('alpha'))
    provider_registry.register(_EchoProvider('beta'))
    service = ProviderService(
        provider_registry,
        ProviderExecutionRepository(database),
        ArtifactStore(database, tmp_path / 'store'),
        tmp_path / 'workspaces',
    )
    operators = OperatorRegistry()
    operators.register(ProviderPipelineOperator(service))
    engine = PipelineEngine(
        PipelineRepository(database),
        operators,
        ArtifactStore(database, tmp_path / 'store'),
        tmp_path / 'workspaces',
    )
    recipe = RecipeDefinition.from_dict(
        {
            'id': 'provider-neutral',
            'version': 1,
            'stages': [{'id': 'generate', 'operator': 'provider_execute'}],
        }
    )

    selected = []
    for provider in ('alpha', 'beta'):
        run, _ = engine.create_run(
            recipe,
            {'provider': provider, 'operation': 'generate', 'payload': {}},
            workspace=f'{provider}/run',
        )
        completed = asyncio.run(engine.execute_run(str(run['run_id'])))
        selected.append(completed['stages'][0]['outputs']['provider_outputs']['selected'])

    assert selected == ['alpha', 'beta']
    assert len(PipelineRepository(database).list_recipes()) == 1
