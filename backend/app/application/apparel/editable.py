"""Layered OpenRaster/Krita export and roundtrip validation."""

from __future__ import annotations

import asyncio
import io
import math
import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import numpy as np
from PIL import Image

from app.application.apparel.operators import sha256_file
from app.domain.apparel import ApparelDesignSpec, ApparelValidationError
from app.domain.pipelines import (
    OperatorArtifact,
    OperatorContext,
    OperatorResult,
    OperatorSpec,
)
from app.persistence.atomic import atomic_write_json

EXPECTED_GROUPS = (
    '00_INFO_NONPRINT',
    '10_SOURCE_LOCKED',
    '20_EFFECTS',
    '30_CHARACTER',
    '50_ACCENT_MASKS',
    '70_TYPOGRAPHY_OPTIONAL',
    '80_LOGO_COLLAB_OFFICIAL',
    '90_COLORWAY_ADJUSTMENTS',
    '98_PRINT_MASKS',
    '99_PREVIEW_BACKGROUND_NONPRINT',
)


def _image_bytes(image: Image.Image, dpi: int) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', dpi=(dpi, dpi), compress_level=6)
    return buffer.getvalue()


def _read_image(context: OperatorContext, relative: str, size: tuple[int, int]) -> Image.Image:
    path = context.resolve_path(relative)
    if not path.is_file():
        raise ApparelValidationError(f'editable input is missing: {relative}')
    with Image.open(path) as source:
        image = source.convert('RGBA')
    if image.size != size:
        raise ApparelValidationError(
            f'{relative} has dimensions {image.size}; expected {size}'
        )
    return image


class ApparelCreateOpenRasterOperator:
    spec = OperatorSpec(
        name='apparel_create_openraster',
        version='1',
        required_inputs=frozenset({'apparel_spec', 'frozen_source_path', 'master_paths'}),
        output_keys=frozenset({'ora_path', 'ora_build_path'}),
        estimated_seconds=30,
        estimated_bytes=128 * 1024 * 1024,
        blocking=True,
        process_isolated=True,
    )

    async def execute(
        self, context: OperatorContext, inputs: dict[str, Any]
    ) -> OperatorResult:
        raw_spec = inputs.get('apparel_spec')
        raw_paths = inputs.get('master_paths')
        if not isinstance(raw_spec, dict) or not isinstance(raw_paths, dict):
            raise ApparelValidationError('apparel_spec and master_paths are required')
        design = ApparelDesignSpec.from_dict(raw_spec)
        size = (design.canvas.width_px, design.canvas.height_px)
        required = {
            'light_master',
            'dark_master',
            'character',
            'effects',
            'character_underpaint',
            'ivory_outline',
            'print_mask',
            'dark_print_mask',
            'character_mask',
            'black_mask',
            'orange_mask',
            'ivory_mask',
        }
        if not required <= set(raw_paths):
            raise ApparelValidationError(
                f'master_paths is missing roles: {sorted(required - set(raw_paths))}'
            )
        for role in sorted(required):
            image = _read_image(context, str(raw_paths[role]), size)
            image.close()
        frozen_path = context.resolve_path(str(inputs['frozen_source_path']))
        logo_rel = inputs.get('collaboration_logo_path')
        logo_path = None
        if isinstance(logo_rel, str) and logo_rel:
            logo_path = context.resolve_path(logo_rel)
            if not logo_path.is_file():
                raise ApparelValidationError(f'collaboration logo is missing: {logo_rel}')

        master_layers = {
            '20_effects.png': 'effects',
            '30_character.png': 'character',
            '30_character_underpaint.png': 'character_underpaint',
            '50_orange_mask.png': 'orange_mask',
            '50_ivory_mask.png': 'ivory_mask',
            '90_dark_outline.png': 'ivory_outline',
            '90_dark_master.png': 'dark_master',
            '90_light_master.png': 'light_master',
            '98_print_mask.png': 'print_mask',
            '98_dark_print_mask.png': 'dark_print_mask',
            '98_internal_black_mask.png': 'black_mask',
            '98_character_mask.png': 'character_mask',
        }

        def render_layer(name: str) -> Image.Image:
            role = master_layers.get(name)
            if role is not None:
                return _read_image(context, str(raw_paths[role]), size)
            if name in {'00_info.png', '70_typography.png'}:
                return Image.new('RGBA', size, (0, 0, 0, 0))
            if name == '10_source_locked.png':
                with Image.open(frozen_path) as frozen_image:
                    return frozen_image.convert('RGBA').resize(
                        size, Image.Resampling.LANCZOS
                    )
            if name == '80_logo.png':
                canvas = Image.new('RGBA', size, (0, 0, 0, 0))
                if logo_path is None:
                    return canvas
                with Image.open(logo_path) as logo_source:
                    logo = logo_source.convert('RGBA')
                width = round(
                    size[0] * (10.0 / design.canvas.maximum_dimension_cm)
                )
                height = round(logo.height * width / logo.width)
                resized = logo.convert('RGBa').resize(
                    (width, height), Image.Resampling.LANCZOS
                ).convert('RGBA')
                canvas.alpha_composite(resized, ((size[0] - width) // 2, 96))
                return canvas
            if name == '99_preview.png':
                return Image.new('RGBA', size, (242, 238, 229, 255))
            raise ApparelValidationError(f'unknown OpenRaster layer: {name}')

        image_node = ElementTree.Element(
            'image',
            {
                'version': '0.0.5',
                'w': str(size[0]),
                'h': str(size[1]),
                'name': f'{design.design_id} {design.name} apparel-v1',
                'xres': str(design.canvas.dpi),
                'yres': str(design.canvas.dpi),
                'x-res': str(design.canvas.dpi),
                'y-res': str(design.canvas.dpi),
            },
        )
        root_stack = ElementTree.SubElement(image_node, 'stack', {'name': 'root'})

        def group(name: str, visible: bool) -> ElementTree.Element:
            return ElementTree.SubElement(
                root_stack,
                'stack',
                {'name': name, 'visibility': 'visible' if visible else 'hidden'},
            )

        def layer(
            parent: ElementTree.Element, name: str, source: str, visible: bool
        ) -> None:
            ElementTree.SubElement(
                parent,
                'layer',
                {
                    'name': name,
                    'src': f'data/{source}',
                    'visibility': 'visible' if visible else 'hidden',
                    'composite-op': 'svg:src-over',
                    'opacity': '1.0',
                },
            )

        definitions = (
            ('00_INFO_NONPRINT', False, [('README', '00_info.png', False)]),
            ('10_SOURCE_LOCKED', False, [('APPROVED_SOURCE', '10_source_locked.png', False)]),
            ('20_EFFECTS', True, [('EFFECTS', '20_effects.png', True)]),
            (
                '30_CHARACTER',
                True,
                [
                    ('CHARACTER_VISIBLE', '30_character.png', True),
                    ('CHARACTER_UNDERPAINT', '30_character_underpaint.png', False),
                ],
            ),
            (
                '50_ACCENT_MASKS',
                False,
                [('ORANGE', '50_orange_mask.png', False), ('IVORY', '50_ivory_mask.png', False)],
            ),
            ('70_TYPOGRAPHY_OPTIONAL', False, [('NONE', '70_typography.png', False)]),
            ('80_LOGO_COLLAB_OFFICIAL', False, [('LOGO', '80_logo.png', False)]),
            (
                '90_COLORWAY_ADJUSTMENTS',
                False,
                [
                    ('DARK_OUTLINE', '90_dark_outline.png', False),
                    ('DARK_MASTER', '90_dark_master.png', False),
                    ('LIGHT_MASTER', '90_light_master.png', False),
                ],
            ),
            (
                '98_PRINT_MASKS',
                False,
                [
                    ('PRINT', '98_print_mask.png', False),
                    ('DARK_PRINT', '98_dark_print_mask.png', False),
                    ('INTERNAL_BLACK', '98_internal_black_mask.png', False),
                    ('CHARACTER', '98_character_mask.png', False),
                ],
            ),
            ('99_PREVIEW_BACKGROUND_NONPRINT', False, [('PREVIEW', '99_preview.png', False)]),
        )
        for group_name, group_visible, group_layers in definitions:
            parent = group(group_name, group_visible)
            for layer_name, source_name, visible in group_layers:
                layer(parent, layer_name, source_name, visible)

        stack_xml = ElementTree.tostring(
            image_node, encoding='utf-8', xml_declaration=True
        )
        target = context.resolve_path(
            f'artifacts/apparel/{design.design_id}/editable/{design.design_id}.ora'
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.ora.tmp')
        try:
            with zipfile.ZipFile(temporary, 'w', allowZip64=True) as archive:
                def write_entry(name: str, content: bytes, compression: int) -> None:
                    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    info.compress_type = compression
                    archive.writestr(info, content)

                write_entry('mimetype', b'image/openraster', zipfile.ZIP_STORED)
                write_entry('stack.xml', stack_xml, zipfile.ZIP_DEFLATED)
                light = render_layer('90_light_master.png')
                try:
                    write_entry(
                        'mergedimage.png',
                        _image_bytes(light, design.canvas.dpi),
                        zipfile.ZIP_DEFLATED,
                    )
                    thumb = light.copy()
                    try:
                        thumb.thumbnail((512, 512), Image.Resampling.LANCZOS)
                        write_entry(
                            'Thumbnails/thumbnail.png',
                            _image_bytes(thumb, 72),
                            zipfile.ZIP_DEFLATED,
                        )
                    finally:
                        thumb.close()
                finally:
                    light.close()
                layer_names = sorted(
                    {
                        '00_info.png',
                        '10_source_locked.png',
                        '70_typography.png',
                        '80_logo.png',
                        '99_preview.png',
                        *master_layers,
                    }
                )
                for layer_name in layer_names:
                    layer_image = render_layer(layer_name)
                    try:
                        content = _image_bytes(layer_image, design.canvas.dpi)
                    finally:
                        layer_image.close()
                    write_entry(
                        f'data/{layer_name}', content, zipfile.ZIP_DEFLATED
                    )
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        build_path = target.with_suffix('.ora.json')
        atomic_write_json(
            build_path,
            {
                'schema': 'forja-openraster/1',
                'path': target.relative_to(context.workspace).as_posix(),
                'sha256': sha256_file(target),
                'canvas': design.canvas.to_dict(),
                'groups': list(EXPECTED_GROUPS),
                'visible_groups': ['20_EFFECTS', '30_CHARACTER'],
                'source_visible': False,
                'logo_visible': False,
            },
        )
        return OperatorResult(
            outputs={
                'ora_path': target.relative_to(context.workspace).as_posix(),
                'ora_build_path': build_path.relative_to(context.workspace).as_posix(),
            },
            artifacts=(
                OperatorArtifact(target, role='editable_openraster'),
                OperatorArtifact(build_path, role='openraster_build'),
            ),
        )


class ApparelConvertKritaOperator:
    spec = OperatorSpec(
        name='apparel_convert_krita',
        version='1',
        required_inputs=frozenset({'apparel_spec', 'ora_path'}),
        output_keys=frozenset({'kra_path', 'krita_export_path'}),
        estimated_seconds=90,
        estimated_bytes=192 * 1024 * 1024,
        tools=('krita',),
        # The operator performs two sequential Krita exports. Each export accepts
        # up to 3,600 seconds, so the outer R8 guard must leave both inner guards
        # enough room to terminate and clean up their subprocesses first.
        timeout_seconds=7_260.0,
    )

    @staticmethod
    async def _run(command: list[str], timeout: float) -> None:
        flags = (
            getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
        )
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=flags,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise ApparelValidationError(f'Krita timed out after {timeout:g}s') from None
        if process.returncode != 0:
            detail = (stderr or stdout).decode('utf-8', errors='replace')[-1000:]
            raise ApparelValidationError(
                f'Krita export failed with code {process.returncode}: {detail}'
            )

    async def execute(
        self, context: OperatorContext, inputs: dict[str, Any]
    ) -> OperatorResult:
        raw_spec = inputs.get('apparel_spec')
        if not isinstance(raw_spec, dict):
            raise ApparelValidationError('apparel_spec must be an object')
        design = ApparelDesignSpec.from_dict(raw_spec)
        ora = context.resolve_path(str(inputs['ora_path']))
        if not ora.is_file():
            raise ApparelValidationError(f'OpenRaster input is missing: {inputs["ora_path"]}')
        configured = os.getenv('FORJA_KRITA_EXECUTABLE')
        if configured:
            candidate = Path(configured).expanduser().resolve()
            executable = str(candidate) if candidate.is_file() else None
            if executable is None:
                raise ApparelValidationError(
                    f'FORJA_KRITA_EXECUTABLE does not point to a file: {candidate}'
                )
        else:
            executable = shutil.which('krita.com') or shutil.which('krita')
        if executable is None:
            raise ApparelValidationError(
                'Krita CLI is unavailable; add its bin directory to PATH'
            )
        directory = context.resolve_path(f'artifacts/apparel/{design.design_id}/editable')
        directory.mkdir(parents=True, exist_ok=True)
        kra = directory / f'{design.design_id}.kra'
        exported = directory / f'{design.design_id}-krita-export.png'
        try:
            timeout = float(inputs.get('krita_timeout_seconds', 300))
        except (TypeError, ValueError) as exc:
            raise ApparelValidationError('krita_timeout_seconds must be numeric') from exc
        if not math.isfinite(timeout) or not 1 <= timeout <= 3600:
            raise ApparelValidationError(
                'krita_timeout_seconds must be between 1 and 3600 seconds'
            )
        await self._run(
            [executable, '--export', '--export-filename', str(kra), str(ora)], timeout
        )
        await self._run(
            [executable, '--export', '--export-filename', str(exported), str(kra)], timeout
        )
        if not kra.is_file() or not exported.is_file():
            raise ApparelValidationError('Krita did not create the requested outputs')
        return OperatorResult(
            outputs={
                'kra_path': kra.relative_to(context.workspace).as_posix(),
                'krita_export_path': exported.relative_to(context.workspace).as_posix(),
            },
            artifacts=(
                OperatorArtifact(kra, role='editable_krita'),
                OperatorArtifact(exported, role='krita_roundtrip_export'),
            ),
        )


class ApparelValidateRoundtripOperator:
    spec = OperatorSpec(
        name='apparel_validate_roundtrip',
        version='1',
        required_inputs=frozenset(
            {'apparel_spec', 'master_paths', 'kra_path', 'krita_export_path'}
        ),
        output_keys=frozenset({'editable_validation_path', 'editable_status'}),
        estimated_seconds=10,
        blocking=True,
        process_isolated=True,
    )

    async def execute(
        self, context: OperatorContext, inputs: dict[str, Any]
    ) -> OperatorResult:
        raw_spec = inputs.get('apparel_spec')
        master_paths = inputs.get('master_paths')
        if not isinstance(raw_spec, dict) or not isinstance(master_paths, dict):
            raise ApparelValidationError('apparel_spec and master_paths are required')
        design = ApparelDesignSpec.from_dict(raw_spec)
        expected_path = context.resolve_path(str(master_paths['light_master']))
        exported_path = context.resolve_path(str(inputs['krita_export_path']))
        kra_path = context.resolve_path(str(inputs['kra_path']))
        with Image.open(expected_path) as expected_source:
            expected = np.array(expected_source.convert('RGBA'), dtype=np.uint8)
        with Image.open(exported_path) as exported_source:
            exported = np.array(exported_source.convert('RGBA'), dtype=np.uint8)
            exported_dpi = list(exported_source.info.get('dpi', ()))
        if expected.shape != exported.shape:
            raise ApparelValidationError(
                f'Krita roundtrip shape changed: {expected.shape} vs {exported.shape}'
            )
        exact = float(np.all(expected == exported, axis=2).mean() * 100)
        alpha_equal = float((expected[:, :, 3] == exported[:, :, 3]).mean() * 100)
        mean_delta = float(
            np.abs(expected.astype(np.int16) - exported.astype(np.int16)).mean()
        )
        with zipfile.ZipFile(kra_path) as archive:
            entries = archive.namelist()
            missing_entries = sorted({'maindoc.xml', 'mergedimage.png', 'preview.png'} - set(entries))
            if missing_entries:
                raise ApparelValidationError(f'KRA entries are missing: {missing_entries}')
            document = ElementTree.fromstring(archive.read('maindoc.xml'))
            names = {
                str(node.attrib['name'])
                for node in document.iter()
                if node.attrib.get('name')
            }
        groups = {name: name in names for name in EXPECTED_GROUPS}
        valid = exact == 100.0 and alpha_equal == 100.0 and all(groups.values())
        status = 'validated_layered_master' if valid else 'invalid_roundtrip'
        output = context.resolve_path(
            f'artifacts/apparel/{design.design_id}/qa/editable-validation.json'
        )
        atomic_write_json(
            output,
            {
                'schema': 'forja-krita-roundtrip/1',
                'kra': {'path': str(inputs['kra_path']), 'sha256': sha256_file(kra_path)},
                'expected': {
                    'path': str(master_paths['light_master']),
                    'sha256': sha256_file(expected_path),
                },
                'exported': {
                    'path': str(inputs['krita_export_path']),
                    'sha256': sha256_file(exported_path),
                    'dpi': exported_dpi,
                },
                'comparison': {
                    'exact_pixel_percent': exact,
                    'alpha_equal_percent': alpha_equal,
                    'mean_absolute_delta': mean_delta,
                },
                'groups_present': groups,
                'status': status,
            },
        )
        if not valid:
            raise ApparelValidationError(
                f'Krita roundtrip failed: pixels={exact}, alpha={alpha_equal}, groups={groups}'
            )
        return OperatorResult(
            outputs={
                'editable_validation_path': output.relative_to(
                    context.workspace
                ).as_posix(),
                'editable_status': status,
            },
            artifacts=(OperatorArtifact(output, role='editable_validation'),),
        )
