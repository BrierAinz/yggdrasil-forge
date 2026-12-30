"""Local Pillow, OpenRaster, and delivery-manifest adapters."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from PIL import Image, UnidentifiedImageError, __version__ as pillow_version

from app.application.providers.safety import redact_sensitive
from app.domain.providers import (
    OperationCapability,
    ProviderArtifact,
    ProviderCapabilities,
    ProviderCategory,
    ProviderHealth,
    ProviderRequestError,
    ProviderResult,
)
from app.persistence.atomic import atomic_write_bytes, atomic_write_json


def _inside(workspace: Path, raw_path: Any) -> Path:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ProviderRequestError('path must be a non-empty workspace-relative string')
    relative = Path(raw_path)
    if relative.is_absolute():
        raise ProviderRequestError('absolute paths are not allowed inside a provider workspace')
    candidate = (workspace / relative).resolve()
    try:
        candidate.relative_to(workspace.resolve())
    except ValueError as exc:
        raise ProviderRequestError('path escapes the provider workspace') from exc
    return candidate


def _workspace_relative(workspace: Path, path: Path) -> str:
    """Return a stable relative path even when Windows expands an 8.3 alias."""
    return path.resolve().relative_to(workspace.resolve()).as_posix()


class PillowToolsProvider:
    capabilities = ProviderCapabilities(
        name='pillow',
        display_name='Pillow raster tools',
        adapter_version='1',
        categories=(ProviderCategory.UPSCALER, ProviderCategory.RASTER_OPERATOR),
        operations=(
            OperationCapability('upscale', True, 'Resize an image with LANCZOS.'),
            OperationCapability('convert_png', True, 'Normalize an image as RGBA PNG.'),
        ),
        input_formats=('image/png', 'image/jpeg', 'image/webp', 'image/tiff'),
        output_formats=('image/png',),
        supports_transparency=True,
        limits={'upscale_factors': '2,4'},
    )

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        return ProviderHealth('ready', True, True, version=pillow_version)

    async def execute(
        self,
        operation: str,
        payload: dict[str, Any],
        workspace: Path,
    ) -> ProviderResult:
        self.capabilities.operation(operation)
        source = _inside(workspace, payload.get('source_path'))
        if not source.is_file():
            raise ProviderRequestError(f'source does not exist: {source.name}')
        suffix = 'normalized' if operation == 'convert_png' else f"up{payload.get('factor', 2)}x"
        target = _inside(
            workspace,
            payload.get('output_path', f'outputs/{source.stem}_{suffix}.png'),
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with Image.open(source) as image:
                if operation == 'upscale':
                    factor = payload.get('factor', 2)
                    if factor not in (2, 4):
                        raise ProviderRequestError('factor must be 2 or 4')
                    result = image.resize(
                        (image.width * factor, image.height * factor),
                        Image.Resampling.LANCZOS,
                    )
                else:
                    result = image.convert('RGBA')
                buffer = io.BytesIO()
                result.save(buffer, format='PNG')
        except (UnidentifiedImageError, OSError) as exc:
            raise ProviderRequestError('source is not a readable image') from exc
        atomic_write_bytes(target, buffer.getvalue())
        return ProviderResult(
            outputs={'path': _workspace_relative(workspace, target)},
            artifacts=(ProviderArtifact(target, metadata={'operation': operation}),),
        )


class OpenRasterProvider:
    capabilities = ProviderCapabilities(
        name='openraster',
        display_name='OpenRaster / Krita-compatible exporter',
        adapter_version='1',
        categories=(ProviderCategory.EDITABLE_EXPORTER,),
        operations=(
            OperationCapability(
                'export_editable',
                True,
                'Wrap a validated source in a one-layer ORA editable master.',
            ),
        ),
        input_formats=('image/png', 'image/jpeg', 'image/webp'),
        output_formats=('image/openraster',),
        supports_transparency=True,
    )

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        return ProviderHealth('ready', True, True, version='OpenRaster 0.0.5')

    async def execute(
        self,
        operation: str,
        payload: dict[str, Any],
        workspace: Path,
    ) -> ProviderResult:
        self.capabilities.operation(operation)
        source = _inside(workspace, payload.get('source_path'))
        if not source.is_file():
            raise ProviderRequestError(f'source does not exist: {source.name}')
        target = _inside(
            workspace,
            payload.get('output_path', f'exports/{source.stem}.ora'),
        )
        try:
            with Image.open(source) as image:
                rgba = image.convert('RGBA')
                width, height = rgba.size
                merged = io.BytesIO()
                rgba.save(merged, format='PNG')
                thumbnail = rgba.copy()
                thumbnail.thumbnail((256, 256), Image.Resampling.LANCZOS)
                thumb = io.BytesIO()
                thumbnail.save(thumb, format='PNG')
        except (UnidentifiedImageError, OSError) as exc:
            raise ProviderRequestError('source is not a readable image') from exc

        image_node = ElementTree.Element(
            'image',
            {'version': '0.0.5', 'w': str(width), 'h': str(height), 'name': source.stem},
        )
        stack = ElementTree.SubElement(image_node, 'stack', {'name': 'root'})
        ElementTree.SubElement(
            stack,
            'layer',
            {'name': 'Artwork', 'src': 'data/layer000.png', 'visibility': 'visible'},
        )
        stack_xml = ElementTree.tostring(image_node, encoding='utf-8', xml_declaration=True)
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as output:
            entries = (
                ('mimetype', b'image/openraster', zipfile.ZIP_STORED),
                ('stack.xml', stack_xml, zipfile.ZIP_DEFLATED),
                ('mergedimage.png', merged.getvalue(), zipfile.ZIP_DEFLATED),
                ('data/layer000.png', merged.getvalue(), zipfile.ZIP_DEFLATED),
                ('Thumbnails/thumbnail.png', thumb.getvalue(), zipfile.ZIP_DEFLATED),
            )
            for name, content, compression in entries:
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.compress_type = compression
                output.writestr(entry, content)
        atomic_write_bytes(target, archive.getvalue())
        return ProviderResult(
            outputs={
                'path': _workspace_relative(workspace, target),
                'layers': 1,
                'width': width,
                'height': height,
            },
            artifacts=(ProviderArtifact(target, role='editable_master'),),
        )


class ManifestDeliveryProvider:
    capabilities = ProviderCapabilities(
        name='manifest-delivery',
        display_name='Forja delivery manifest',
        adapter_version='1',
        categories=(ProviderCategory.DELIVERY_EXPORTER,),
        operations=(
            OperationCapability(
                'export_delivery',
                True,
                'Write a portable manifest with hashes and redacted metadata.',
            ),
        ),
        output_formats=('application/json',),
        cost_known=True,
    )

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        return ProviderHealth('ready', True, True, version='forja-manifest/1')

    async def execute(
        self,
        operation: str,
        payload: dict[str, Any],
        workspace: Path,
    ) -> ProviderResult:
        self.capabilities.operation(operation)
        raw_files = payload.get('artifacts')
        if not isinstance(raw_files, list) or not raw_files:
            raise ProviderRequestError('artifacts must be a non-empty list of workspace paths')
        files: list[dict[str, Any]] = []
        for raw_path in raw_files:
            source = _inside(workspace, raw_path)
            if not source.is_file():
                raise ProviderRequestError(f'artifact does not exist: {source.name}')
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            files.append(
                {
                    'path': _workspace_relative(workspace, source),
                    'sha256': digest,
                    'size_bytes': source.stat().st_size,
                }
            )
        target = _inside(
            workspace,
            payload.get('output_path', 'exports/MANIFEST.json'),
        )
        manifest = {
            'schema': 'forja-delivery/1',
            'files': files,
            'metadata': redact_sensitive(payload.get('metadata', {})),
        }
        atomic_write_json(target, manifest)
        return ProviderResult(
            outputs={'path': _workspace_relative(workspace, target), 'files': len(files)},
            artifacts=(ProviderArtifact(target, role='delivery_manifest'),),
        )
