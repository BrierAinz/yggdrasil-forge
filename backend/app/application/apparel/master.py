"""Deterministic high-resolution apparel master construction."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import cv2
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
from app.persistence.atomic import atomic_write_bytes, atomic_write_json


def _png(image: Image.Image, path: Path, *, dpi: int, mode: str = 'RGBA') -> None:
    buffer = io.BytesIO()
    image.convert(mode).save(buffer, format='PNG', dpi=(dpi, dpi), compress_level=6)
    atomic_write_bytes(path, buffer.getvalue())


def _premultiplied_resize(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    return image.convert('RGBa').resize(size, Image.Resampling.LANCZOS).convert('RGBA')


def _gray_for_registration(image: Image.Image) -> Any:
    rgba = np.asarray(image.convert('RGBA'), dtype=np.float32)
    alpha = rgba[:, :, 3:4] / 255.0
    rgb = rgba[:, :, :3] * alpha + 228.0 * (1.0 - alpha)
    return cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2GRAY)


def _register_guide(
    source: Image.Image, guide: Image.Image
) -> tuple[Any, Image.Image, dict[str, Any]]:
    sift = getattr(cv2, 'SIFT_create')(nfeatures=7000)
    key_guide, descriptor_guide = sift.detectAndCompute(_gray_for_registration(guide), None)
    key_source, descriptor_source = sift.detectAndCompute(_gray_for_registration(source), None)
    if descriptor_guide is None or descriptor_source is None:
        raise ApparelValidationError('SIFT descriptors were unavailable')
    pairs = cv2.BFMatcher(cv2.NORM_L2).knnMatch(
        descriptor_guide, descriptor_source, k=2
    )
    good = [first for first, second in pairs if first.distance < 0.74 * second.distance]
    if len(good) < 12:
        raise ApparelValidationError(f'insufficient SIFT matches: {len(good)}')
    guide_points = np.asarray(
        [key_guide[item.queryIdx].pt for item in good], dtype=np.float32
    )
    source_points = np.asarray(
        [key_source[item.trainIdx].pt for item in good], dtype=np.float32
    )
    affine, inliers = cv2.estimateAffinePartial2D(
        guide_points,
        source_points,
        method=cv2.RANSAC,
        ransacReprojThreshold=3.0,
        maxIters=5000,
        confidence=0.995,
    )
    if affine is None or inliers is None:
        raise ApparelValidationError('could not register the semantic guide')
    width, height = source.size
    guide_rgba = np.asarray(guide.convert('RGBA'), dtype=np.uint8)
    warped = cv2.warpAffine(
        guide_rgba,
        affine,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )
    alpha = cv2.dilate(warped[:, :, 3], np.ones((7, 7), np.uint8), iterations=1)
    mask = np.where(alpha > 8, 255, 0).astype(np.uint8)
    return (
        mask,
        Image.fromarray(warped, 'RGBA'),
        {
            'matches': len(good),
            'inliers': int(inliers.sum()),
            'inlier_ratio': round(float(inliers.mean()), 6),
            'affine_guide_to_source': affine.tolist(),
            'semantic_pixels_lowres': int((mask > 0).sum()),
        },
    )


def _place(
    image: Image.Image,
    crop: tuple[int, int, int, int],
    size: tuple[int, int],
    offset: tuple[int, int],
    canvas_size: tuple[int, int],
) -> Image.Image:
    resized = _premultiplied_resize(image.crop(crop), size)
    canvas = Image.new('RGBA', canvas_size, (0, 0, 0, 0))
    canvas.alpha_composite(resized, offset)
    return canvas


def _place_mask(
    mask: Image.Image,
    crop: tuple[int, int, int, int],
    size: tuple[int, int],
    offset: tuple[int, int],
    canvas_size: tuple[int, int],
) -> Image.Image:
    resized = mask.crop(crop).resize(size, Image.Resampling.NEAREST)
    canvas = Image.new('L', canvas_size, 0)
    canvas.paste(resized, offset)
    return canvas


def _alpha_metrics(image: Image.Image, dpi: int) -> dict[str, Any]:
    alpha = np.asarray(image.getchannel('A'), dtype=np.uint8)
    return {
        'size': list(image.size),
        'dpi': [dpi, dpi],
        'bbox': list(image.getchannel('A').getbbox() or (0, 0, 0, 0)),
        'transparent': int((alpha == 0).sum()),
        'partial': int(((alpha > 0) & (alpha < 255)).sum()),
        'opaque': int((alpha == 255).sum()),
        'corner_alpha': [
            int(alpha[0, 0]),
            int(alpha[0, -1]),
            int(alpha[-1, 0]),
            int(alpha[-1, -1]),
        ],
    }


def _bounded_int(
    inputs: dict[str, Any], key: str, default: int, *, minimum: int, maximum: int
) -> int:
    raw = inputs.get(key, default)
    if isinstance(raw, bool) or not isinstance(raw, int) or not minimum <= raw <= maximum:
        raise ApparelValidationError(
            f'{key} must be an integer between {minimum} and {maximum}'
        )
    return raw


class ApparelBuildMasterOperator:
    spec = OperatorSpec(
        name='apparel_build_master',
        version='1',
        required_inputs=frozenset(
            {'apparel_spec', 'frozen_source_path', 'restored_source_path', 'semantic_guide_path'}
        ),
        output_keys=frozenset({'master_manifest_path', 'master_paths'}),
        estimated_seconds=30,
        estimated_bytes=256 * 1024 * 1024,
        blocking=True,
        process_isolated=True,
    )

    async def execute(
        self, context: OperatorContext, inputs: dict[str, Any]
    ) -> OperatorResult:
        raw_spec = inputs.get('apparel_spec')
        if not isinstance(raw_spec, dict):
            raise ApparelValidationError('apparel_spec must be an object')
        design = ApparelDesignSpec.from_dict(raw_spec)
        source_low = context.resolve_path(str(inputs['frozen_source_path']))
        source_high = context.resolve_path(str(inputs['restored_source_path']))
        guide_path = context.resolve_path(str(inputs['semantic_guide_path']))
        for path in (source_low, source_high, guide_path):
            if not path.is_file():
                raise ApparelValidationError(f'master input is missing: {path.name}')

        with Image.open(source_low) as source_file:
            source = source_file.convert('RGBA')
        with Image.open(source_high) as restored_file:
            restored = restored_file.convert('RGBA')
        with Image.open(guide_path) as guide_file:
            guide = guide_file.convert('RGBA')
        semantic_low, aligned_guide, registration = _register_guide(source, guide)

        pad = _bounded_int(inputs, 'source_crop_pad', 64, minimum=0, maximum=2048)
        bbox = restored.getchannel('A').getbbox()
        if bbox is None:
            raise ApparelValidationError('restored source has no visible alpha')
        crop = (
            max(0, bbox[0] - pad),
            max(0, bbox[1] - pad),
            min(restored.width, bbox[2] + pad),
            min(restored.height, bbox[3] + pad),
        )
        canvas_size = (design.canvas.width_px, design.canvas.height_px)
        art_height = round(design.canvas.artwork_maximum_cm / 2.54 * design.canvas.dpi)
        art_width = _bounded_int(
            inputs,
            'art_box_width_px',
            min(canvas_size[0], 4800),
            minimum=1,
            maximum=canvas_size[0],
        )
        crop_width, crop_height = crop[2] - crop[0], crop[3] - crop[1]
        scale = min(art_width / crop_width, art_height / crop_height)
        placed_size = (round(crop_width * scale), round(crop_height * scale))
        offset = (
            (canvas_size[0] - placed_size[0]) // 2,
            (canvas_size[1] - placed_size[1]) // 2,
        )
        light = _place(restored, crop, placed_size, offset, canvas_size)
        semantic_high = Image.fromarray(semantic_low, 'L').resize(
            restored.size, Image.Resampling.NEAREST
        )
        semantic = _place_mask(semantic_high, crop, placed_size, offset, canvas_size)
        guide_high = _premultiplied_resize(aligned_guide, restored.size)
        underpaint = _place(guide_high, crop, placed_size, offset, canvas_size)

        source_array = np.asarray(light, dtype=np.uint8)
        alpha = source_array[:, :, 3]
        semantic_array = np.asarray(semantic, dtype=np.uint8) > 0
        character_array = source_array.copy()
        effects_array = source_array.copy()
        character_array[:, :, 3] = np.where(semantic_array, alpha, 0)
        effects_array[:, :, 3] = np.where(semantic_array, 0, alpha)
        character = Image.fromarray(character_array, 'RGBA')
        effects = Image.fromarray(effects_array, 'RGBA')
        reconstruction = effects.copy()
        reconstruction.alpha_composite(character)
        reconstruction_array = np.asarray(reconstruction, dtype=np.uint8)
        exact = float(np.all(reconstruction_array == source_array, axis=2).mean() * 100)
        alpha_equal = float((reconstruction_array[:, :, 3] == alpha).mean() * 100)
        if exact != 100.0 or alpha_equal != 100.0:
            raise ApparelValidationError('component partition changed approved source pixels')

        radius = _bounded_int(
            inputs, 'dark_outline_radius_px', 18, minimum=0, maximum=256
        )
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1)
        )
        dilated = cv2.dilate(alpha, kernel, iterations=1)
        outline_alpha = np.clip(
            dilated.astype(np.int16) - alpha.astype(np.int16), 0, 255
        ).astype(np.uint8)
        outline = Image.new('RGBA', canvas_size, (241, 235, 221, 0))
        outline.putalpha(Image.fromarray(outline_alpha, 'L'))
        dark = outline.copy()
        dark.alpha_composite(light)

        black = np.where(
            (alpha > 8)
            & (source_array[:, :, 0] < 24)
            & (source_array[:, :, 1] < 24)
            & (source_array[:, :, 2] < 24),
            255,
            0,
        ).astype(np.uint8)
        orange = np.where(
            (alpha > 8)
            & (source_array[:, :, 0] > 125)
            & (source_array[:, :, 1] > 45)
            & (source_array[:, :, 1] < 175)
            & (source_array[:, :, 2] < 95),
            255,
            0,
        ).astype(np.uint8)
        ivory = np.where(
            (alpha > 8)
            & (source_array[:, :, 0] > 175)
            & (source_array[:, :, 1] > 150)
            & (source_array[:, :, 2] > 125),
            255,
            0,
        ).astype(np.uint8)

        root = context.resolve_path(f'artifacts/apparel/{design.design_id}/master')
        paths = {
            'light_master': root / 'light-master.png',
            'dark_master': root / 'dark-master.png',
            'character': root / 'character.png',
            'effects': root / 'effects.png',
            'character_underpaint': root / 'character-underpaint.png',
            'ivory_outline': root / 'ivory-outline.png',
            'print_mask': root / 'print-mask.png',
            'dark_print_mask': root / 'dark-print-mask.png',
            'character_mask': root / 'character-mask.png',
            'black_mask': root / 'internal-black-mask.png',
            'orange_mask': root / 'orange-mask.png',
            'ivory_mask': root / 'ivory-mask.png',
        }
        dpi = design.canvas.dpi
        for role, image in {
            'light_master': light,
            'dark_master': dark,
            'character': character,
            'effects': effects,
            'character_underpaint': underpaint,
            'ivory_outline': outline,
        }.items():
            _png(image, paths[role], dpi=dpi)
        for role, image in {
            'print_mask': Image.fromarray(alpha, 'L'),
            'dark_print_mask': dark.getchannel('A'),
            'character_mask': semantic,
            'black_mask': Image.fromarray(black, 'L'),
            'orange_mask': Image.fromarray(orange, 'L'),
            'ivory_mask': Image.fromarray(ivory, 'L'),
        }.items():
            _png(image, paths[role], dpi=dpi, mode='L')

        relative_paths = {
            role: path.relative_to(context.workspace).as_posix() for role, path in paths.items()
        }
        manifest_path = root / 'master-build.json'
        record = {
            'schema': 'forja-apparel-master/1',
            'design': design.to_dict(),
            'source': {'path': str(inputs['frozen_source_path']), 'sha256': sha256_file(source_low)},
            'restored_source': {
                'path': str(inputs['restored_source_path']),
                'sha256': sha256_file(source_high),
                'checkpoint': True,
            },
            'semantic_guide': {
                'path': str(inputs['semantic_guide_path']),
                'sha256': sha256_file(guide_path),
                'visible_in_final': False,
            },
            'registration': registration,
            'placement': {
                'source_crop': list(crop),
                'placed_size': list(placed_size),
                'offset': list(offset),
            },
            'partition': {'exact_pixel_percent': exact, 'alpha_equal_percent': alpha_equal},
            'light_alpha': _alpha_metrics(light, dpi),
            'dark_alpha': _alpha_metrics(dark, dpi),
            'files': [
                {
                    'role': role,
                    'path': relative_paths[role],
                    'sha256': sha256_file(path),
                    'bytes': path.stat().st_size,
                }
                for role, path in paths.items()
            ],
        }
        atomic_write_json(manifest_path, record)
        artifacts = tuple(
            [OperatorArtifact(path, role=role) for role, path in paths.items()]
            + [OperatorArtifact(manifest_path, role='master_manifest')]
        )
        return OperatorResult(
            outputs={
                'master_manifest_path': manifest_path.relative_to(
                    context.workspace
                ).as_posix(),
                'master_paths': relative_paths,
            },
            artifacts=artifacts,
        )
