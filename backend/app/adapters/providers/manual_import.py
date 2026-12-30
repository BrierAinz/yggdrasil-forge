"""Audited image import from explicitly allowlisted local roots."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from app.domain.providers import (
    OperationCapability,
    ProviderArtifact,
    ProviderCapabilities,
    ProviderCategory,
    ProviderHealth,
    ProviderRequestError,
    ProviderResult,
)

_FORMATS = ('.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff')
_SHA256_LENGTH = 64


def _allowed_roots(configured: tuple[Path, ...] | None = None) -> tuple[Path, ...]:
    if configured is not None:
        return tuple(root.expanduser().resolve() for root in configured)
    raw = os.getenv('FORJA_IMPORT_ROOTS', '')
    return tuple(
        Path(item).expanduser().resolve()
        for item in raw.split(os.pathsep)
        if item.strip()
    )


def copy_imported_image(
    raw_path: Any,
    workspace: Path,
    *,
    expected_sha256: str | None = None,
    allowed_roots: tuple[Path, ...] | None = None,
) -> tuple[Path, str, int, str]:
    """Validate and atomically freeze one allowlisted image in a workspace."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ProviderRequestError('source_path must be a non-empty string')
    source = Path(raw_path).expanduser().resolve()
    root_index: int | None = None
    for index, root in enumerate(_allowed_roots(allowed_roots)):
        try:
            source.relative_to(root)
        except ValueError:
            continue
        root_index = index
        break
    if root_index is None:
        raise ProviderRequestError('source_path is outside FORJA_IMPORT_ROOTS')
    if not source.is_file():
        raise ProviderRequestError(f'import source does not exist: {source.name}')
    if source.suffix.lower() not in _FORMATS:
        raise ProviderRequestError(f'unsupported image extension: {source.suffix}')
    try:
        with Image.open(source) as image:
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ProviderRequestError('source is not a valid supported image') from exc

    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if expected_sha256 is not None:
        expected = expected_sha256.strip().lower()
        if len(expected) != _SHA256_LENGTH or any(
            character not in '0123456789abcdef' for character in expected
        ):
            raise ProviderRequestError('expected_sha256 must be a lowercase SHA-256 digest')
        if digest != expected:
            raise ProviderRequestError(
                f'import source hash mismatch: expected {expected}, got {digest}'
            )

    target_dir = workspace.resolve() / 'imports'
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f'{digest}{source.suffix.lower()}'
    descriptor, temp_name = tempfile.mkstemp(dir=target_dir, suffix='.importing')
    os.close(descriptor)
    temp_path = Path(temp_name)
    try:
        shutil.copy2(source, temp_path)
        copied_digest = hashlib.sha256(temp_path.read_bytes()).hexdigest()
        if copied_digest != digest:
            raise ProviderRequestError('import source changed while it was being copied')
        os.replace(temp_path, target)
    finally:
        temp_path.unlink(missing_ok=True)
    return target, digest, root_index, source.name


class ManualImportProvider:
    capabilities = ProviderCapabilities(
        name='manual-import',
        display_name='Audited local import',
        adapter_version='2',
        categories=(ProviderCategory.IMAGE_PROVIDER,),
        operations=(
            OperationCapability('import_image', True, 'Import an image from an allowed root.'),
        ),
        input_formats=tuple(f'image/{item.lstrip(".")}' for item in _FORMATS),
        output_formats=tuple(f'image/{item.lstrip(".")}' for item in _FORMATS),
        supports_transparency=True,
        supports_references=True,
    )

    def __init__(self, allowed_roots: tuple[Path, ...] | None = None) -> None:
        self.allowed_roots = _allowed_roots(allowed_roots)

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        accessible = tuple(root for root in self.allowed_roots if root.is_dir())
        configured = bool(self.allowed_roots)
        available = bool(accessible)
        return ProviderHealth(
            'ready' if available else ('unavailable' if configured else 'unconfigured'),
            configured,
            available,
            reason=None if available else 'FORJA_IMPORT_ROOTS has no accessible directory',
        )

    def _source(self, raw_path: Any) -> tuple[Path, int]:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ProviderRequestError('source_path must be a non-empty string')
        source = Path(raw_path).expanduser().resolve()
        for index, root in enumerate(self.allowed_roots):
            try:
                source.relative_to(root)
            except ValueError:
                continue
            if not source.is_file():
                raise ProviderRequestError(f'import source does not exist: {source.name}')
            if source.suffix.lower() not in _FORMATS:
                raise ProviderRequestError(f'unsupported image extension: {source.suffix}')
            return source, index
        raise ProviderRequestError('source_path is outside FORJA_IMPORT_ROOTS')

    async def execute(
        self,
        operation: str,
        payload: dict[str, Any],
        workspace: Path,
    ) -> ProviderResult:
        self.capabilities.operation(operation)
        target, digest, root_index, source_name = copy_imported_image(
            payload.get('source_path'),
            workspace,
            expected_sha256=payload.get('expected_sha256'),
            allowed_roots=self.allowed_roots,
        )
        return ProviderResult(
            outputs={
                'filename': target.name,
                'source_name': source_name,
                'source_root_index': root_index,
                'sha256': digest,
            },
            artifacts=(
                ProviderArtifact(
                    target,
                    metadata={
                        'provider': 'manual-import',
                        'source_name': source_name,
                        'source_root_index': root_index,
                    },
                ),
            ),
        )
