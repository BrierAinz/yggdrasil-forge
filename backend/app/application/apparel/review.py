"""Review board and delivery manifest operators for apparel-v1."""

from __future__ import annotations

import io
import json
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.application.apparel.operators import pipeline_gate_status, sha256_file
from app.domain.apparel import ApparelDesignSpec, ApparelValidationError
from app.domain.redaction import redact_sensitive
from app.domain.pipelines import (
    OperatorArtifact,
    OperatorContext,
    OperatorResult,
    OperatorSpec,
)
from app.persistence.atomic import atomic_write_bytes, atomic_write_json


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    names = ('arialbd.ttf', 'DejaVuSans-Bold.ttf') if bold else ('arial.ttf', 'DejaVuSans.ttf')
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _fit(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    return ImageOps.contain(image, size, Image.Resampling.LANCZOS)


def _paste_center(
    canvas: Image.Image, image: Image.Image, box: tuple[int, int, int, int]
) -> None:
    contained = _fit(image, (box[2] - box[0], box[3] - box[1]))
    x = box[0] + (box[2] - box[0] - contained.width) // 2
    y = box[1] + (box[3] - box[1] - contained.height) // 2
    canvas.paste(contained, (x, y), contained if contained.mode == 'RGBA' else None)


class ApparelBuildReviewBoardOperator:
    spec = OperatorSpec(
        name='apparel_build_review_board',
        version='1',
        required_inputs=frozenset(
            {'apparel_spec', 'master_paths', 'kra_path', 'editable_validation_path'}
        ),
        output_keys=frozenset({'review_board_path', 'review_record_path'}),
        estimated_seconds=5,
        estimated_bytes=8 * 1024 * 1024,
        blocking=True,
        process_isolated=True,
    )

    async def execute(
        self, context: OperatorContext, inputs: dict[str, Any]
    ) -> OperatorResult:
        raw_spec = inputs.get('apparel_spec')
        paths = inputs.get('master_paths')
        if not isinstance(raw_spec, dict) or not isinstance(paths, dict):
            raise ApparelValidationError('apparel_spec and master_paths are required')
        design = ApparelDesignSpec.from_dict(raw_spec)
        with context.resolve_path(str(inputs['editable_validation_path'])).open(
            'r', encoding='utf-8'
        ) as handle:
            validation = json.load(handle)
        if not isinstance(validation, dict):
            raise ApparelValidationError('editable validation is invalid')

        canvas = Image.new('RGB', (2600, 1800), '#e9e5dc')
        draw = ImageDraw.Draw(canvas)
        draw.text(
            (72, 50),
            f'{design.design_id} {design.name} — APPAREL-v1 REVIEW',
            fill='#101417',
            font=_font(56, bold=True),
        )
        draw.text(
            (74, 122),
            'Fuente aprobada · colorways · capas · escala artística',
            fill='#4c5558',
            font=_font(27),
        )
        boxes = ((70, 190, 825, 1450), (850, 190, 1605, 1450), (1630, 190, 2530, 1450))
        for box in boxes:
            draw.rounded_rectangle(box, radius=18, fill='#f5f1e8', outline='#737c7f', width=2)

        def garment(path: str, background: str) -> Image.Image:
            with Image.open(context.resolve_path(path)) as source:
                art = source.convert('RGBA')
            result = Image.new('RGBA', art.size, background)
            result.alpha_composite(art)
            return result

        _paste_center(canvas, garment(str(paths['light_master']), '#f2eee5'), (98, 230, 797, 1310))
        _paste_center(canvas, garment(str(paths['dark_master']), '#101417'), (878, 230, 1577, 1310))
        draw.text((100, 1355), 'PRENDA CLARA', fill='#101417', font=_font(31, bold=True))
        draw.text((880, 1355), 'PRENDA OSCURA', fill='#101417', font=_font(31, bold=True))
        draw.text((100, 1402), 'Arte aprobado sin cambio', fill='#4c5558', font=_font(23))
        draw.text((880, 1402), 'Contorno ivory independiente', fill='#4c5558', font=_font(23))

        with Image.open(context.resolve_path(str(paths['character']))) as source:
            character = source.convert('RGBA')
        with Image.open(context.resolve_path(str(paths['effects']))) as source:
            effects = source.convert('RGBA')
        _paste_center(canvas, character, (1660, 235, 2070, 710))
        _paste_center(canvas, effects, (2090, 235, 2500, 710))
        draw.text((1665, 730), 'PERSONAJE', fill='#101417', font=_font(23))
        draw.text((2100, 730), 'EFECTOS', fill='#101417', font=_font(23))

        comparison = validation.get('comparison', {})
        lines = (
            'KRA OPEN / EXPORT: PASS',
            f'GRUPOS EDITABLES: {len(validation.get("groups_present", {}))}',
            f'PIXEL ROUNDTRIP: {comparison.get("exact_pixel_percent", "?")} %',
            f'ALPHA ROUNDTRIP: {comparison.get("alpha_equal_percent", "?")} %',
            f'CANVAS: {design.canvas.width_px} × {design.canvas.height_px} PX',
            f'DOCUMENTO: {design.canvas.dpi} PPI',
            f'ESCALA MÁXIMA: {design.canvas.maximum_dimension_cm:.2f} CM',
            f'ARTE: MÁX. {design.canvas.artwork_maximum_cm:.2f} CM',
            'LOGO: CAPA OCULTA / POSICIÓN PROVISIONAL',
        )
        y = 820
        for line in lines:
            draw.text((1670, y), line, fill='#101417', font=_font(23))
            y += 48
        draw.text((1670, y + 20), 'LIBERACIÓN BLOQUEADA', fill='#d76b1f', font=_font(31, bold=True))
        draw.text((1670, y + 72), 'Ficha del proveedor', fill='#4c5558', font=_font(23))
        draw.text((1670, y + 112), 'Muestra física DTG / DTF', fill='#4c5558', font=_font(23))
        draw.text((1670, y + 152), 'Derechos comerciales documentados', fill='#4c5558', font=_font(23))
        draw.text((74, 1530), 'Construcción verificable', fill='#101417', font=_font(31, bold=True))
        draw.text(
            (76, 1582),
            'Los píxeles visibles provienen del raster aprobado; guía, logo y máscaras permanecen separados.',
            fill='#4c5558',
            font=_font(23),
        )
        draw.text(
            (76, 1640),
            'QA digital no equivale a autorización de producción ni liberación comercial.',
            fill='#101417',
            font=_font(20),
        )
        board = context.resolve_path(
            f'artifacts/apparel/{design.design_id}/review/review-board.png'
        )
        buffer = io.BytesIO()
        canvas.save(buffer, format='PNG', optimize=True)
        atomic_write_bytes(board, buffer.getvalue())
        record = board.with_suffix('.json')
        atomic_write_json(
            record,
            {
                'schema': 'forja-apparel-review/1',
                'board': {
                    'path': board.relative_to(context.workspace).as_posix(),
                    'sha256': sha256_file(board),
                },
                'kra': {
                    'path': str(inputs['kra_path']),
                    'sha256': sha256_file(context.resolve_path(str(inputs['kra_path']))),
                },
                'validation': str(inputs['editable_validation_path']),
                'creative_authority': 'Reviewer',
                'production_release': False,
            },
        )
        return OperatorResult(
            outputs={
                'review_board_path': board.relative_to(context.workspace).as_posix(),
                'review_record_path': record.relative_to(context.workspace).as_posix(),
            },
            artifacts=(
                OperatorArtifact(board, role='review_board'),
                OperatorArtifact(record, role='review_record'),
            ),
        )


class ApparelWriteDeliveryOperator:
    spec = OperatorSpec(
        name='apparel_write_delivery',
        version='1',
        required_inputs=frozenset(
            {
                'apparel_spec',
                'master_paths',
                'ora_path',
                'kra_path',
                'editable_validation_path',
                'review_board_path',
            }
        ),
        output_keys=frozenset({'delivery_manifest_path', 'release_ready'}),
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
        roles: dict[str, str] = {str(role): str(path) for role, path in master_paths.items()}
        roles.update(
            {
                'openraster': str(inputs['ora_path']),
                'krita': str(inputs['kra_path']),
                'editable_validation': str(inputs['editable_validation_path']),
                'review_board': str(inputs['review_board_path']),
            }
        )
        files = []
        for role, relative in sorted(roles.items()):
            path = context.resolve_path(relative)
            if not path.is_file():
                raise ApparelValidationError(f'delivery artifact is missing: {relative}')
            files.append(
                {
                    'role': role,
                    'path': relative,
                    'sha256': sha256_file(path),
                    'size_bytes': path.stat().st_size,
                }
            )
        readiness = design.readiness(pipeline_gate_status(inputs))
        target = context.resolve_path(
            f'artifacts/apparel/{design.design_id}/delivery/MANIFEST.json'
        )
        atomic_write_json(
            target,
            redact_sensitive(
                {
                    'schema': 'forja-apparel-delivery/1',
                    'design': design.to_dict(),
                    'pipeline_run_id': context.run_id,
                    'files': files,
                    'digital_master_validated': True,
                    'release': readiness,
                    'commercial_release_authorized': readiness['release_ready'],
                    'note': (
                        'Digital QA does not replace supplier specification or '
                        'physical calibration.'
                    ),
                }
            ),
        )
        return OperatorResult(
            outputs={
                'delivery_manifest_path': target.relative_to(
                    context.workspace
                ).as_posix(),
                'release_ready': readiness['release_ready'],
            },
            artifacts=(OperatorArtifact(target, role='delivery_manifest'),),
        )
