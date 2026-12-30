"""Seedream compatibility adapter over the proven cloud service."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from app.domain.cloud import SEEDREAM_SIZES
from app.domain.providers import (
    OperationCapability,
    ProviderArtifact,
    ProviderCapabilities,
    ProviderCategory,
    ProviderHealth,
    ProviderRequestError,
    ProviderResult,
    ProviderTransientError,
    ProviderUnavailableError,
)
from app.services import gallery
from app.services.seedream import SeedreamError, SeedreamUnavailable, generate_cloud
from app.persistence.atomic import atomic_write_bytes


class SeedreamProvider:
    capabilities = ProviderCapabilities(
        name='seedream',
        display_name='Seedream 5.0 / BytePlus ModelArk',
        adapter_version='1',
        categories=(ProviderCategory.IMAGE_PROVIDER,),
        operations=(
            OperationCapability(
                'generate',
                False,
                'Generate and download one raster image.',
            ),
        ),
        input_formats=('text/plain',),
        output_formats=('image/png',),
        sizes=tuple(sorted(SEEDREAM_SIZES)),
        supports_seed=False,
        supports_references=False,
        cost_known=False,
        limits={'request_timeout_seconds': 120},
    )

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        configured = bool(os.getenv('ARK_API_KEY'))
        return ProviderHealth(
            'configured' if configured else 'unconfigured',
            configured,
            configured,
            version='seedream-5.0',
            reason=None if configured else 'ARK_API_KEY is not configured',
        )

    async def execute(
        self,
        operation: str,
        payload: dict[str, Any],
        workspace: Path,
    ) -> ProviderResult:
        self.capabilities.operation(operation)
        prompt = payload.get('prompt')
        size = str(payload.get('size', '2k'))
        if not isinstance(prompt, str) or not prompt.strip():
            raise ProviderRequestError('prompt must be a non-empty string')
        if size not in SEEDREAM_SIZES:
            raise ProviderRequestError(f'size must be one of {sorted(SEEDREAM_SIZES)}')
        try:
            filename = await generate_cloud(prompt.strip(), size=size)
        except SeedreamUnavailable as exc:
            raise ProviderUnavailableError(str(exc)) from exc
        except SeedreamError as exc:
            raise ProviderTransientError(str(exc)) from exc
        path = gallery.resolve_image(filename)
        if path is None:
            raise ProviderTransientError('Seedream output was not found in the gallery')
        output_dir = workspace / 'outputs'
        output_dir.mkdir(parents=True, exist_ok=True)
        workspace_path = output_dir / filename
        atomic_write_bytes(workspace_path, path.read_bytes())
        return ProviderResult(
            outputs={'filename': filename, 'model': 'seedream-5.0', 'size': size},
            artifacts=(ProviderArtifact(workspace_path, metadata={'provider': 'seedream'}),),
        )
