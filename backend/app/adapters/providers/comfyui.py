"""ComfyUI as an asynchronous image workflow provider."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from app.application.generation import broker_runtime
from app.domain.providers import (
    OperationCapability,
    ProviderCapabilities,
    ProviderCategory,
    ProviderHealth,
    ProviderRequestError,
    ProviderResult,
    ProviderTransientError,
    ProviderArtifact,
)
from app.persistence.atomic import atomic_write_bytes
from app.services.comfyui_client import ComfyUIClient, ComfyUIUnavailable


class ComfyUIProvider:
    capabilities = ProviderCapabilities(
        name='comfyui',
        display_name='ComfyUI',
        adapter_version='1',
        categories=(ProviderCategory.IMAGE_PROVIDER,),
        operations=(
            OperationCapability(
                'submit_workflow',
                False,
                'Queue a validated workflow and return its durable Forja broker job id.',
            ),
        ),
        input_formats=('comfyui-workflow/json', 'image/png'),
        output_formats=('image/png', 'image/jpeg', 'image/webp'),
        sizes=('workflow_defined',),
        supports_transparency=True,
        supports_seed=True,
        supports_references=True,
        limits={'submit_timeout_seconds': 30},
    )

    def __init__(self, client: ComfyUIClient | None = None) -> None:
        self.client = client or ComfyUIClient()

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        if not probe:
            return ProviderHealth('unknown', True, False, reason='probe not requested')
        started = time.perf_counter()
        try:
            await self.client.get_queue()
        except ComfyUIUnavailable as exc:
            return ProviderHealth(
                'unavailable',
                True,
                False,
                latency_ms=(time.perf_counter() - started) * 1000,
                reason=str(exc),
            )
        return ProviderHealth(
            'ready',
            True,
            True,
            latency_ms=(time.perf_counter() - started) * 1000,
        )

    async def execute(
        self,
        operation: str,
        payload: dict[str, Any],
        workspace: Path,
    ) -> ProviderResult:
        self.capabilities.operation(operation)
        workflow = payload.get('workflow')
        if not isinstance(workflow, dict) or not workflow:
            raise ProviderRequestError('workflow must be a non-empty JSON object')
        prompt_id = await broker_runtime.runtime.broker.submit(
            workflow,
            source='provider:comfyui',
            priority=100 if bool(payload.get('front', False)) else 0,
            front=bool(payload.get('front', False)),
            timeout_seconds=float(payload.get('timeout_seconds', 600.0)),
            metadata={'provider_operation': operation},
        )
        if not bool(payload.get('await_result', False)):
            return ProviderResult(
                outputs={'prompt_id': prompt_id, 'state': 'queued'},
                external_id=prompt_id,
            )
        try:
            result = await broker_runtime.runtime.broker.wait_result(
                prompt_id,
                timeout=float(payload.get('timeout_seconds', 600.0)),
            )
        except Exception:
            # ProviderService records this execution as failed.  In particular,
            # a ComfyUI acceptance is never mistaken for a durable provider
            # success when the broker cannot produce a terminal result.
            raise

        filenames = result.get('images')
        if not isinstance(filenames, list) or not filenames:
            raise ProviderTransientError(
                'ComfyUI completed without a durable image output'
            )

        artifacts: list[ProviderArtifact] = []
        output_dir = workspace / 'outputs'
        for index, raw_filename in enumerate(filenames, start=1):
            if not isinstance(raw_filename, str) or not raw_filename.strip():
                raise ProviderTransientError('ComfyUI returned an invalid output filename')
            filename = Path(raw_filename).name
            if filename != raw_filename or filename in {'.', '..'}:
                raise ProviderRequestError('ComfyUI returned an unsafe output filename')
            target = output_dir / f'{index:02d}_{filename}'
            atomic_write_bytes(target, await self.client.download_image(filename))
            artifacts.append(
                ProviderArtifact(
                    target,
                    role='output',
                    metadata={
                        'external_prompt_id': prompt_id,
                        'source_filename': filename,
                    },
                )
            )

        return ProviderResult(
            outputs={
                'prompt_id': prompt_id,
                'state': 'completed',
                'images': [item.path.name for item in artifacts],
            },
            artifacts=tuple(artifacts),
            external_id=prompt_id,
        )
