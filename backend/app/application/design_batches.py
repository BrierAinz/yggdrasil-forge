"""Persistent generation and technical QA of apparel design candidates."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import math
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

from app.adapters.providers.manual_import import copy_imported_image
from app.application.retry_policy import (
    ClassifiedOperationError,
    RetryClass,
    RetryDecision,
    classified_error,
    generation_error_decision,
)
from app.domain.pipelines import (
    OperatorArtifact,
    OperatorContext,
    OperatorResult,
    OperatorSpec,
    RecipeDefinition,
)
from app.persistence.atomic import atomic_write_bytes, atomic_write_json
from app.services import gallery, history
from app.services.comfyui_client import ComfyUIClient
from app.services.generation_engine import GenerationEngine
from app.services.model_registry import ModelRegistry

if TYPE_CHECKING:
    from app.application.pipelines.engine import PipelineEngine


DEFAULT_DIRECTIONS = (
    "bold simplified interpretation of the requested subject with a strong silhouette",
    "vintage ink interpretation of the requested subject with distressed texture",
    "minimal geometric interpretation of the requested subject with premium negative space",
    "detailed interpretation of the requested subject with controlled linework",
    "ornamental abstract linework with one dominant focal shape",
    "woodcut engraving with dramatic carved shadows",
    "frosted cyber sigil with sharp ornamental geometry",
    "asymmetric Japanese-inspired graphic composition",
    "tattoo flash composition with a compact iconic silhouette",
    "retro-futurist abstract symbol with limited-color ink shapes",
    "brutalist graphic with oversized abstract forms",
    "dark folklore insignia with botanical ornament",
    "clean monoline icon system with a central hero mark",
    "comic ink illustration with halftone accents",
    "luxury fashion mark with restrained ornamental detail",
    "dynamic sports mascot illustration reinterpreted as original artwork",
    "surreal symbolic collage with a single readable focal point",
    "technical blueprint illustration with precise line hierarchy",
    "psychedelic seventies graphic with controlled color separation",
    "Nordic rune-inspired emblem using original fictional symbols",
)

DEFAULT_NEGATIVE = (
    "photo, photorealistic, mockup, product presentation, picture frame, framed art, "
    "poster, wall, gallery, interior, room, floor, shadow, human, person, mannequin, "
    "hanger, clothing, garment, shirt, fabric folds, text, typography, letters, words, "
    "banner, ribbon, crown, badge, crest, watermark, signature, stock logo, "
    "copyrighted character, border touching canvas, pendant, medallion, hanging ornament, "
    "detached circle, floating orb, stray geometric shape"
)

DESIGN_BATCH_RECIPE_ID = "design-batch-v1"
DESIGN_BATCH_RECIPE_VERSION = 8
DESIGN_BATCH_OPERATOR_VERSION = "8"
DESIGN_BATCH_MANIFEST_SCHEMA = "forja-design-batch/8"
LEGACY_DESIGN_BATCH_RECIPE_VERSION = 7
LEGACY_DESIGN_BATCH_OPERATOR_VERSION = "7"
LEGACY_DESIGN_BATCH_MANIFEST_SCHEMA = "forja-design-batch/7"
DESIGN_CANDIDATE_RECIPE_ID = "design-candidate-v1"
DESIGN_CANDIDATE_RECIPE_VERSION = 2
DESIGN_CANDIDATE_OPERATOR_VERSION = "2"
LEGACY_DESIGN_CANDIDATE_RECIPE_VERSION = 1
LEGACY_DESIGN_CANDIDATE_OPERATOR_VERSION = "1"


def design_batch_recipe(version: int = DESIGN_BATCH_RECIPE_VERSION) -> RecipeDefinition:
    if version == DESIGN_BATCH_RECIPE_VERSION:
        operator_version = DESIGN_BATCH_OPERATOR_VERSION
        description = (
            "Unattended apparel candidate execution with native generation or explicit "
            "hash-locked imports, one durable child run per candidate, classified retries, "
            "technical QA, and review board assembly."
        )
    elif version == LEGACY_DESIGN_BATCH_RECIPE_VERSION:
        operator_version = LEGACY_DESIGN_BATCH_OPERATOR_VERSION
        description = (
            "Unattended apparel candidate generation with one durable child run per "
            "candidate, classified retries, technical QA, and review board assembly."
        )
    else:
        raise ValueError(f"unsupported design batch recipe version: {version}")
    return RecipeDefinition.from_dict(
        {
            "id": DESIGN_BATCH_RECIPE_ID,
            "version": version,
            "description": description,
            "stages": [
                {
                    "id": "produce",
                    "operator": "design_batch_produce",
                    "operator_version": operator_version,
                }
            ],
        }
    )


def design_candidate_recipe(
    version: int = DESIGN_CANDIDATE_RECIPE_VERSION,
) -> RecipeDefinition:
    if version == DESIGN_CANDIDATE_RECIPE_VERSION:
        operator_version = DESIGN_CANDIDATE_OPERATOR_VERSION
        description = "One durable native or hash-locked imported candidate lineage."
    elif version == LEGACY_DESIGN_CANDIDATE_RECIPE_VERSION:
        operator_version = LEGACY_DESIGN_CANDIDATE_OPERATOR_VERSION
        description = "One durable design candidate attempt lineage."
    else:
        raise ValueError(f"unsupported design candidate recipe version: {version}")
    return RecipeDefinition.from_dict(
        {
            "id": DESIGN_CANDIDATE_RECIPE_ID,
            "version": version,
            "description": description,
            "stages": [
                {
                    "id": "candidate",
                    "operator": "design_candidate_produce",
                    "operator_version": operator_version,
                }
            ],
        }
    )


def _png_bytes(image: Image.Image, *, dpi: int) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", dpi=(dpi, dpi), compress_level=6)
    return buffer.getvalue()


def _meaningful_alpha(rgba: np.ndarray) -> bool:
    alpha = rgba[:, :, 3]
    transparent = float((alpha < 250).mean())
    corners = np.asarray(
        [alpha[0, 0], alpha[0, -1], alpha[-1, 0], alpha[-1, -1]],
        dtype=np.uint8,
    )
    return transparent >= 0.01 and bool(np.all(corners <= 16))


def remove_edge_background(image: Image.Image, tolerance: int) -> Image.Image:
    """Remove only background-colored regions connected to the canvas edge.

    Diffusion output is requested on a plain background. Restricting removal to
    edge-connected components prevents similarly colored details enclosed by the
    artwork from disappearing.
    """

    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8).copy()
    if _meaningful_alpha(rgba):
        return Image.fromarray(rgba, "RGBA")

    rgb = rgba[:, :, :3].astype(np.int16)
    border = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]), axis=0)
    background = np.median(border, axis=0)
    distance = np.sqrt(np.square(rgb - background).sum(axis=2))
    similar = (distance <= float(tolerance)).astype(np.uint8)

    count, labels = cv2.connectedComponents(similar, connectivity=8)
    if count <= 1:
        raise ValueError("no se pudo aislar un fondo conectado al borde")
    edge_labels = np.unique(np.concatenate((labels[0], labels[-1], labels[:, 0], labels[:, -1])))
    edge_labels = edge_labels[edge_labels != 0]
    background_mask = np.isin(labels, edge_labels)
    if float(background_mask.mean()) < 0.02:
        raise ValueError("el fondo conectado ocupa menos del 2% del lienzo")

    alpha = rgba[:, :, 3].astype(np.float32)
    alpha[background_mask] = 0
    fringe = cv2.dilate(background_mask.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    soft = np.clip(
        (distance - tolerance * 0.55) / max(tolerance * 0.45, 1.0) * 255.0,
        0,
        255,
    )
    alpha[fringe] = np.minimum(alpha[fringe], soft[fringe])
    rgba[:, :, 3] = alpha.astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


def trim_uniform_outer_frame(image: Image.Image) -> tuple[Image.Image, dict[str, int]]:
    """Crop a dark outer frame only when it immediately encloses a light field."""
    current = image.convert("RGBA")
    totals = {"left": 0, "top": 0, "right": 0, "bottom": 0}

    def scan(source: Image.Image, threshold: float) -> tuple[int, int, int, int] | None:
        rgb = np.asarray(source.convert("RGB"), dtype=np.float32)
        luma = rgb[:, :, 0] * 0.2126 + rgb[:, :, 1] * 0.7152 + rgb[:, :, 2] * 0.0722
        light = luma >= 220
        rows = light.mean(axis=1)
        columns = light.mean(axis=0)
        max_y = max(1, round(source.height * 0.12))
        max_x = max(1, round(source.width * 0.12))

        def first(values: np.ndarray, limit: int) -> int | None:
            matches = np.flatnonzero(values[:limit] >= threshold)
            return int(matches[0]) if matches.size else None

        top = first(rows, max_y)
        bottom = first(rows[::-1], max_y)
        left = first(columns, max_x)
        right = first(columns[::-1], max_x)
        if None in {top, bottom, left, right}:
            return None
        assert top is not None and bottom is not None and left is not None and right is not None
        if max(top, bottom, left, right) <= 2:
            return None
        if source.width - left - right < source.width * 0.75:
            return None
        if source.height - top - bottom < source.height * 0.75:
            return None
        return left, top, right, bottom

    for threshold in (0.82, 0.96):
        crop = scan(current, threshold)
        if crop is None:
            continue
        left, top, right, bottom = crop
        totals["left"] += left
        totals["top"] += top
        totals["right"] += right
        totals["bottom"] += bottom
        current = current.crop((left, top, current.width - right, current.height - bottom)).convert(
            "RGBA"
        )
    return current, totals


def clear_edge_foreground_components(image: Image.Image) -> tuple[Image.Image, dict[str, int]]:
    """Remove frame/noise components that remain connected to the outer edge."""
    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8).copy()
    visible = (rgba[:, :, 3] > 8).astype(np.uint8)
    count, labels = cv2.connectedComponents(visible, connectivity=8)
    if count <= 1:
        return Image.fromarray(rgba, "RGBA"), {"components": 0, "pixels": 0}
    edge_labels = np.unique(np.concatenate((labels[0], labels[-1], labels[:, 0], labels[:, -1])))
    edge_labels = edge_labels[edge_labels != 0]
    if edge_labels.size == 0:
        return Image.fromarray(rgba, "RGBA"), {"components": 0, "pixels": 0}
    remove = np.isin(labels, edge_labels)
    removed_pixels = int(remove.sum())
    rgba[remove, 3] = 0
    return Image.fromarray(rgba, "RGBA"), {
        "components": int(edge_labels.size),
        "pixels": removed_pixels,
    }


def clear_foreground_specks(image: Image.Image) -> tuple[Image.Image, dict[str, int]]:
    """Remove microscopic detached diffusion debris while preserving real sub-elements."""
    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8).copy()
    visible = (rgba[:, :, 3] > 8).astype(np.uint8)
    count, labels, stats, _centroids = cv2.connectedComponentsWithStats(visible, connectivity=8)
    if count <= 2:
        return Image.fromarray(rgba, "RGBA"), {"components": 0, "pixels": 0}
    areas = stats[1:, cv2.CC_STAT_AREA]
    largest = int(areas.max(initial=0))
    threshold = max(8, math.ceil(largest * 0.0001))
    remove_labels = np.flatnonzero(areas < threshold) + 1
    if remove_labels.size == 0:
        return Image.fromarray(rgba, "RGBA"), {"components": 0, "pixels": 0}
    remove = np.isin(labels, remove_labels)
    removed_pixels = int(remove.sum())
    rgba[remove, 3] = 0
    return Image.fromarray(rgba, "RGBA"), {
        "components": int(remove_labels.size),
        "pixels": removed_pixels,
    }


def normalize_print_canvas(
    image: Image.Image,
    *,
    width: int,
    height: int,
    dpi: int,
    artwork_maximum_cm: float,
) -> tuple[Image.Image, dict[str, Any]]:
    rgba = image.convert("RGBA")
    bbox = rgba.getchannel("A").getbbox()
    if bbox is None:
        raise ValueError("el arte quedo completamente transparente")
    crop = rgba.crop(bbox)
    visible_ratio = (crop.width * crop.height) / max(rgba.width * rgba.height, 1)
    if visible_ratio < 0.01:
        raise ValueError("el arte visible ocupa menos del 1% de la fuente")

    maximum_art_px = max(1, round(artwork_maximum_cm / 2.54 * dpi))
    box_width = min(width, round(width * 0.90))
    box_height = min(height, maximum_art_px)
    scale = min(box_width / crop.width, box_height / crop.height)
    placed_size = (max(1, round(crop.width * scale)), max(1, round(crop.height * scale)))
    resized = crop.convert("RGBa").resize(placed_size, Image.Resampling.LANCZOS).convert("RGBA")
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    offset = ((width - placed_size[0]) // 2, (height - placed_size[1]) // 2)
    canvas.alpha_composite(resized, offset)
    alpha = np.asarray(canvas.getchannel("A"), dtype=np.uint8)
    corners = [
        int(alpha[0, 0]),
        int(alpha[0, -1]),
        int(alpha[-1, 0]),
        int(alpha[-1, -1]),
    ]
    metrics = {
        "canvas": [width, height],
        "dpi": dpi,
        "source_bbox": list(bbox),
        "placed_size": list(placed_size),
        "offset": list(offset),
        "visible_pixels": int((alpha > 8).sum()),
        "transparent_pixels": int((alpha == 0).sum()),
        "corner_alpha": corners,
    }
    if any(corners):
        raise ValueError("el candidato normalizado toca una esquina del lienzo")
    return canvas, metrics


def _forbids_surrounding_shapes(text: str) -> bool:
    normalized = " ".join(text.casefold().replace("í", "i").split())
    return any(
        phrase in normalized
        for phrase in (
            "no surrounding",
            "without surrounding",
            "no frame",
            "without frame",
            "no circle",
            "without circle",
            "sin formas alrededor",
            "sin elementos alrededor",
            "sin marco",
            "sin circulo",
        )
    )


def validate_isolated_artwork(
    image: Image.Image, *, forbid_surrounding_shapes: bool = False
) -> dict[str, Any]:
    """Reject mockup-like rectangular scenes that survived background cleanup."""
    alpha = np.asarray(image.convert("RGBA").getchannel("A"), dtype=np.uint8)
    transparent_ratio = float((alpha <= 8).mean())
    visible_ratio = float((alpha > 8).mean())
    opaque_ratio = float((alpha >= 250).mean())
    bbox = image.convert("RGBA").getchannel("A").getbbox()
    if bbox is None:
        raise ValueError("el arte aislado no contiene pixeles visibles")
    margins = {
        "left": bbox[0] / image.width,
        "top": bbox[1] / image.height,
        "right": (image.width - bbox[2]) / image.width,
        "bottom": (image.height - bbox[3]) / image.height,
    }
    if transparent_ratio < 0.12:
        raise ValueError(
            "la limpieza dejo un rectangulo casi opaco; probable mockup o escena de producto"
        )
    if visible_ratio < 0.05:
        raise ValueError("la limpieza dejo menos del 5% de arte visible")
    crop = alpha[bbox[1] : bbox[3], bbox[0] : bbox[2]] > 8
    component_count, _component_labels, component_stats, _component_centroids = (
        cv2.connectedComponentsWithStats((alpha > 8).astype(np.uint8), connectivity=8)
    )
    component_areas = sorted(
        (int(component_stats[index, cv2.CC_STAT_AREA]) for index in range(1, component_count)),
        reverse=True,
    )
    visible_total = max(int((alpha > 8).sum()), 1)
    major_component_ratios = [
        area / visible_total for area in component_areas if area >= visible_total * 0.12
    ]
    if len(major_component_ratios) > 1:
        raise ValueError(
            "el arte contiene multiples motivos grandes desconectados; probable escena compuesta"
        )
    row_widths = crop.sum(axis=1)
    crop_height, crop_width = crop.shape
    column_heights = crop.sum(axis=0)
    dense_row_ratio = float((row_widths >= crop_width * 0.95).mean())
    dense_column_ratio = float((column_heights >= crop_height * 0.95).mean())
    padded = cv2.copyMakeBorder(
        crop.astype(np.uint8) * 255,
        2,
        2,
        2,
        2,
        cv2.BORDER_CONSTANT,
        value=0,
    )
    edges = cv2.Canny(padded, 50, 150)
    lines = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 180,
        threshold=max(12, min(crop_width, crop_height) // 10),
        minLineLength=max(8, round(min(crop_width, crop_height) * 0.25)),
        maxLineGap=max(2, round(min(crop_width, crop_height) * 0.04)),
    )
    horizontal_edge = False
    vertical_edge = False
    if lines is not None:
        for raw_line in lines[:, 0]:
            x1, y1, x2, y2 = (int(value) for value in raw_line)
            delta_x = abs(x2 - x1)
            delta_y = abs(y2 - y1)
            horizontal_edge |= delta_y <= crop_height * 0.02 and delta_x >= crop_width * 0.25
            vertical_edge |= delta_x <= crop_width * 0.02 and delta_y >= crop_height * 0.25
    if dense_row_ratio >= 0.05 and dense_column_ratio >= 0.05 and horizontal_edge and vertical_edge:
        raise ValueError(
            "la limpieza dejo una composicion rectangular densa; "
            "probable mockup, escena, badge o marco"
        )
    bridge_limit = max(2, round(crop_width * 0.012))
    lower_start = round(crop_height * 0.65)
    lower_end = round(crop_height * 0.92)
    narrow = (row_widths > 0) & (row_widths <= bridge_limit)
    dangling: dict[str, Any] | None = None
    run_start: int | None = None
    for row in range(lower_start, lower_end):
        if narrow[row] and run_start is None:
            run_start = row
        if run_start is not None and (not narrow[row] or row == lower_end - 1):
            run_end = row if narrow[row] and row == lower_end - 1 else row - 1
            run_height = run_end - run_start + 1
            lower_visible = int(crop[run_end + 1 :].sum())
            total_visible = max(int(crop.sum()), 1)
            lower_ratio = lower_visible / total_visible
            if run_height >= max(2, round(crop_height * 0.005)) and lower_ratio >= 0.015:
                dangling = {
                    "bridge_rows": [run_start, run_end],
                    "bridge_limit": bridge_limit,
                    "lower_visible_ratio": round(lower_ratio, 6),
                }
                break
            run_start = None
    if dangling is not None:
        raise ValueError(
            "el arte contiene un adorno inferior unido por un puente estrecho; "
            "probable medallon o forma colgante no solicitada"
        )
    if forbid_surrounding_shapes:
        high_confidence = (alpha >= 250).astype(np.uint8)
        confident_crop = high_confidence[bbox[1] : bbox[3], bbox[0] : bbox[2]].astype(bool)
        edge_height = max(1, round(crop_height * 0.08))
        edge_width = max(1, round(crop_width * 0.08))
        edge_coverage = {
            "top": float(confident_crop[:edge_height].any(axis=0).mean()),
            "bottom": float(confident_crop[-edge_height:].any(axis=0).mean()),
            "left": float(confident_crop[:, :edge_width].any(axis=1).mean()),
            "right": float(confident_crop[:, -edge_width:].any(axis=1).mean()),
        }
        if min(edge_coverage.values()) >= 0.40:
            raise ValueError(
                "el arte contiene un marco o forma envolvente alrededor del motivo central"
            )
        component_count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
            high_confidence, connectivity=8
        )
        components = sorted(
            (
                {
                    "x": int(stats[index, cv2.CC_STAT_LEFT]),
                    "y": int(stats[index, cv2.CC_STAT_TOP]),
                    "width": int(stats[index, cv2.CC_STAT_WIDTH]),
                    "height": int(stats[index, cv2.CC_STAT_HEIGHT]),
                    "area": int(stats[index, cv2.CC_STAT_AREA]),
                }
                for index in range(1, component_count)
            ),
            key=lambda item: item["area"],
            reverse=True,
        )
        confident_total = sum(item["area"] for item in components)
        major = [item for item in components if item["area"] >= max(64, confident_total * 0.08)]
        for outer in major:
            for subject in major:
                if outer is subject:
                    continue
                subject_center = (
                    subject["x"] + subject["width"] / 2,
                    subject["y"] + subject["height"] / 2,
                )
                encloses_center = (
                    outer["x"] <= subject_center[0] <= outer["x"] + outer["width"]
                    and outer["y"] <= subject_center[1] <= outer["y"] + outer["height"]
                )
                oversized = (
                    outer["width"] >= crop_width * 0.80
                    and outer["height"] >= crop_height * 0.70
                    and outer["width"] >= subject["width"] * 1.35
                )
                if encloses_center and oversized:
                    raise ValueError(
                        "el arte contiene un marco o forma grande alrededor del motivo central"
                    )
    minimum_margin = min(margins.values())
    required_margin = 0.06 if forbid_surrounding_shapes else 0.04
    if minimum_margin < required_margin:
        raise ValueError(
            f"el arte aislado no conserva al menos {required_margin:.0%} de margen "
            "en la fuente; "
            "probable marco, recorte o composicion envolvente"
        )
    return {
        "transparent_ratio": round(transparent_ratio, 6),
        "visible_ratio": round(visible_ratio, 6),
        "opaque_ratio": round(opaque_ratio, 6),
        "bbox": list(bbox),
        "margins": {key: round(value, 6) for key, value in margins.items()},
        "dense_row_ratio": round(dense_row_ratio, 6),
        "dense_column_ratio": round(dense_column_ratio, 6),
        "rectangular_edge_axes": {
            "horizontal": horizontal_edge,
            "vertical": vertical_edge,
        },
        "major_component_ratios": [round(value, 6) for value in major_component_ratios],
    }


def _review_board(candidates: list[dict[str, Any]], workspace: Path) -> Image.Image:
    tile = (520, 600)
    columns = min(5, max(1, len(candidates)))
    rows = math.ceil(len(candidates) / columns)
    board = Image.new("RGB", (columns * tile[0], rows * tile[1]), (17, 20, 25))
    draw = ImageDraw.Draw(board)
    for index, candidate in enumerate(candidates):
        path = workspace / str(candidate["technical_path"])
        with Image.open(path) as source:
            art = source.convert("RGBA")
        art.thumbnail((tile[0] - 48, tile[1] - 94), Image.Resampling.LANCZOS)
        backdrop = Image.new("RGBA", art.size, (232, 229, 220, 255))
        backdrop.alpha_composite(art)
        x = index % columns * tile[0] + (tile[0] - art.width) // 2
        y = index // columns * tile[1] + 46
        board.paste(backdrop.convert("RGB"), (x, y))
        label = f"{candidate['index']:02d}  {candidate['direction'][:50]}"
        draw.text(
            (index % columns * tile[0] + 24, index // columns * tile[1] + 18),
            label,
            fill=(235, 238, 242),
        )
    return board


class DesignCandidateOperator:
    """Produce exactly one candidate; pipeline attempts are the retry history."""

    spec = OperatorSpec(
        name="design_candidate_produce",
        version=DESIGN_CANDIDATE_OPERATOR_VERSION,
        required_inputs=frozenset({"brief", "product", "direction", "candidate_index", "count"}),
        output_keys=frozenset({"candidate"}),
        # Diffusion itself is owned by the durable generation broker.
        gpu=False,
        estimated_seconds=120,
        estimated_bytes=512 * 1024 * 1024,
        timeout_seconds=45 * 60,
    )

    def __init__(
        self,
        engine: GenerationEngine | None = None,
        *,
        operator_version: str = DESIGN_CANDIDATE_OPERATOR_VERSION,
    ) -> None:
        if operator_version not in {
            DESIGN_CANDIDATE_OPERATOR_VERSION,
            LEGACY_DESIGN_CANDIDATE_OPERATOR_VERSION,
        }:
            raise ValueError(f"unsupported design candidate operator version: {operator_version}")
        self.spec = OperatorSpec(
            name="design_candidate_produce",
            version=operator_version,
            required_inputs=self.spec.required_inputs,
            output_keys=self.spec.output_keys,
            gpu=self.spec.gpu,
            estimated_seconds=self.spec.estimated_seconds,
            estimated_bytes=self.spec.estimated_bytes,
            timeout_seconds=self.spec.timeout_seconds,
        )
        self.engine = engine or GenerationEngine()
        self._supports_imported = operator_version == DESIGN_CANDIDATE_OPERATOR_VERSION

    async def _wait_generation(
        self,
        context: OperatorContext,
        prompt_id: str,
        *,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        broker = self.engine._generation_broker()
        deadline = time.monotonic() + timeout_seconds
        while True:
            if await context.is_cancelled():
                await broker.cancel(prompt_id)
                await context.emit(
                    "design_candidate_hard_cancel_requested",
                    {
                        "provider": "comfyui",
                        "prompt_id": prompt_id,
                        "mode": "hard_if_owned",
                    },
                )
                raise ClassifiedOperationError(
                    "design candidate cancelled",
                    RetryDecision(
                        RetryClass.CANCELLED,
                        False,
                        "candidate run requested cancellation",
                        provider="comfyui",
                        hard_cancel=True,
                    ),
                    cause_type="CandidateCancelled",
                )
            job = broker.get_job(prompt_id)
            status = str(job["status"])
            if status == "completed":
                return await broker.wait_result(prompt_id)
            if status == "failed":
                raw_error = job.get("error")
                error = raw_error if isinstance(raw_error, dict) else {}
                decision = generation_error_decision(error)
                raise ClassifiedOperationError(
                    str(error.get("message") or "generation failed"),
                    decision,
                    cause_type=str(error.get("type") or "GenerationFailure"),
                )
            if status == "cancelled":
                raise ClassifiedOperationError(
                    "generation was cancelled",
                    RetryDecision(
                        RetryClass.CANCELLED,
                        False,
                        "generation broker job was cancelled",
                        provider="comfyui",
                        hard_cancel=True,
                    ),
                    cause_type="GenerationCancelled",
                )
            if time.monotonic() >= deadline:
                await broker.cancel(prompt_id)
                timeout = TimeoutError(
                    f"candidate generation exceeded {timeout_seconds:.1f} seconds"
                )
                raise classified_error(timeout, phase="generation", provider="comfyui") from timeout
            await asyncio.sleep(0.1)

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        index = int(inputs["candidate_index"])
        count = int(inputs["count"])
        attempt_index = max(0, context.attempt - 1)
        direction = str(inputs["direction"])
        brief = str(inputs["brief"])
        raw_models = inputs.get("models")
        models = (
            [item if isinstance(item, str) else None for item in raw_models]
            if isinstance(raw_models, list) and raw_models
            else [None]
        )
        selected_model: str | None = models[attempt_index % len(models)]
        requested_seed = inputs.get("seed")
        seed = (
            None
            if requested_seed is None
            else int(requested_seed) + index - 1 + attempt_index * count
        )
        prompt: str | None = DesignBatchOperator._prompt(
            brief, direction, attempt=attempt_index
        )
        timeout_seconds = float(inputs.get("timeout_per_design", 600.0))
        imported = inputs.get("imported_source")
        execution_mode = "imported" if imported is not None else "native"
        imported_sha256: str | None = None
        imported_root_index: int | None = None
        imported_source_name: str | None = None
        result: dict[str, Any] = {}
        images: list[str] = []
        if execution_mode == "imported":
            if not self._supports_imported:
                unsupported = ValueError(
                    "design candidate operator v1 does not accept imported sources"
                )
                raise classified_error(
                    unsupported, phase="import", provider="manual-import"
                ) from unsupported
            if not isinstance(imported, dict) or set(imported) != {
                "source_path",
                "sha256",
            }:
                invalid = ValueError(
                    "imported_source must contain exactly source_path and sha256"
                )
                raise classified_error(
                    invalid, phase="import", provider="manual-import"
                ) from invalid
            try:
                (
                    source_path,
                    imported_sha256,
                    imported_root_index,
                    imported_source_name,
                ) = copy_imported_image(
                    imported["source_path"],
                    context.workspace,
                    expected_sha256=imported["sha256"],
                )
            except Exception as exc:  # noqa: BLE001 - adapter errors are classified
                raise classified_error(
                    exc, phase="import", provider="manual-import"
                ) from exc
            prompt = None
            selected_model = None
            seed = None
        else:
            if prompt is None:
                raise RuntimeError("native candidate prompt was not prepared")
            try:
                prompt_id = await self.engine.generate(
                    prompt=prompt,
                    negative_prompt=DesignBatchOperator._negative(
                        str(inputs.get("negative_prompt", "")), brief
                    ),
                    model=selected_model,
                    width=int(inputs.get("width", 1024)),
                    height=int(inputs.get("height", 1024)),
                    steps=int(inputs.get("steps", 30)),
                    cfg=float(inputs.get("cfg", 7.0)),
                    seed=seed,
                    sampler=None,
                    scheduler=None,
                    clip_skip=None,
                    vae=None,
                    loras=None,
                    controls=None,
                    group_id=str(inputs.get("batch_run_id") or context.run_id),
                    timeout_seconds=timeout_seconds,
                    project=None,
                )
                result = await self._wait_generation(
                    context,
                    prompt_id,
                    timeout_seconds=timeout_seconds,
                )
            except ClassifiedOperationError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise classified_error(exc, phase="generation", provider="comfyui") from exc

            images = [str(item) for item in result.get("images", [])]
            if not images:
                missing_output = ValueError("la generacion no devolvio imagenes")
                raise classified_error(
                    missing_output, phase="output", provider="comfyui"
                ) from missing_output
            resolved_source = gallery.resolve_image(images[0])
            if resolved_source is None:
                try:
                    downloaded = context.resolve_path("comfy-output.png")
                    atomic_write_bytes(
                        downloaded,
                        await ComfyUIClient().download_image(images[0]),
                    )
                    resolved_source = downloaded
                except Exception as exc:  # noqa: BLE001
                    raise classified_error(exc, phase="output", provider="comfyui") from exc
            source_path = resolved_source
        try:
            with Image.open(source_path) as source_file:
                source = source_file.convert("RGBA")
        except (OSError, ValueError) as exc:
            raise classified_error(exc, phase="output", provider="comfyui") from exc

        try:
            trimmed, trim = trim_uniform_outer_frame(source)
            cleaned = remove_edge_background(
                trimmed, int(inputs.get("background_tolerance", 36))
            )
            cleaned, edge_cleanup = clear_edge_foreground_components(cleaned)
            cleaned, speck_cleanup = clear_foreground_specks(cleaned)
            isolation = validate_isolated_artwork(
                cleaned,
                forbid_surrounding_shapes=_forbids_surrounding_shapes(
                    f"{brief} {direction}"
                ),
            )
            normalized_candidate, qa = normalize_print_canvas(
                cleaned,
                width=int(inputs.get("target_width_px", 5316)),
                height=int(inputs.get("target_height_px", 5906)),
                dpi=int(inputs.get("dpi", 300)),
                artwork_maximum_cm=float(inputs.get("artwork_maximum_cm", 45.0)),
            )
        except Exception as exc:  # noqa: BLE001 - retry policy depends on provenance
            if execution_mode == "imported":
                raise ClassifiedOperationError(
                    str(exc) or type(exc).__name__,
                    RetryDecision(
                        RetryClass.QA_REJECTED,
                        False,
                        "hash-locked imported candidate failed deterministic technical QA",
                        provider="manual-import",
                    ),
                    cause_type=type(exc).__name__,
                ) from exc
            raise classified_error(exc, phase="qa", provider="comfyui") from exc

        qa["isolation"] = isolation
        qa["outer_frame_trim"] = trim
        qa["edge_cleanup"] = edge_cleanup
        qa["speck_cleanup"] = speck_cleanup
        source_target = (
            source_path if execution_mode == "imported" else context.resolve_path("source.png")
        )
        technical_target = context.resolve_path("candidate-normalized.png")
        dpi = int(inputs.get("dpi", 300))
        if execution_mode == "native":
            atomic_write_bytes(source_target, _png_bytes(source, dpi=dpi))
        atomic_write_bytes(technical_target, _png_bytes(normalized_candidate, dpi=dpi))
        entry = (
            history.get_entry(str(result.get("prompt_id"))) or {}
            if execution_mode == "native"
            else {}
        )
        actual_seed = (entry.get("params") or {}).get("seed", seed)
        source_sha256 = hashlib.sha256(source_target.read_bytes()).hexdigest()
        candidate = {
            "index": index,
            "direction": direction,
            "prompt": prompt,
            "prompt_id": str(result.get("prompt_id", "")),
            "model": selected_model,
            "seed": actual_seed if isinstance(actual_seed, int) else seed,
            "source_image": images[0] if images else "",
            "source_path": source_target.relative_to(context.workspace).as_posix(),
            "technical_path": technical_target.relative_to(context.workspace).as_posix(),
            "sha256": hashlib.sha256(technical_target.read_bytes()).hexdigest(),
            "qa": qa,
            "attempts": context.attempt,
        }
        if self._supports_imported:
            candidate.update(
                {
                    "execution_mode": execution_mode,
                    "prompt_id": (
                        str(result.get("prompt_id")) if result.get("prompt_id") else None
                    ),
                    "source_image": images[0] if images else None,
                    "source_sha256": source_sha256,
                    "imported_source_sha256": imported_sha256,
                    "imported_source_root_index": imported_root_index,
                    "imported_source_name": imported_source_name,
                }
            )
        if execution_mode == "imported":
            await context.emit(
                "design_candidate_imported",
                {
                    "index": index,
                    "source_sha256": imported_sha256,
                    "source_root_index": imported_root_index,
                },
            )
        completed_event = {
            "index": index,
            "sha256": candidate["sha256"],
            "attempt": context.attempt,
        }
        if self._supports_imported:
            completed_event["execution_mode"] = execution_mode
        await context.emit("design_candidate_completed", completed_event)
        return OperatorResult(
            outputs={"candidate": candidate},
            artifacts=(
                OperatorArtifact(source_target, role=f"design_source_{index:02d}"),
                OperatorArtifact(
                    technical_target,
                    role=f"candidate_technical_{index:02d}",
                ),
            ),
        )


class DesignBatchOperator:
    spec = OperatorSpec(
        name="design_batch_produce",
        version=DESIGN_BATCH_OPERATOR_VERSION,
        required_inputs=frozenset({"brief", "count", "product"}),
        output_keys=frozenset(
            {
                "manifest_path",
                "review_board_path",
                "candidate_count",
                "native_candidate_count",
                "imported_candidate_count",
                "failure_count",
                "candidates",
            }
        ),
        # Each diffusion request is a durable broker job that owns gpu:0.
        # Holding a pipeline GPU lease here would deadlock on the nested broker lease.
        gpu=False,
        estimated_seconds=600,
        estimated_bytes=2 * 1024 * 1024 * 1024,
        timeout_seconds=12 * 60 * 60,
    )

    def __init__(
        self,
        engine: GenerationEngine | None = None,
        *,
        pipeline_engine: PipelineEngine | None = None,
        operator_version: str = DESIGN_BATCH_OPERATOR_VERSION,
        recipe_version: int = DESIGN_BATCH_RECIPE_VERSION,
        candidate_recipe_version: int = DESIGN_CANDIDATE_RECIPE_VERSION,
    ) -> None:
        supported = {
            (
                DESIGN_BATCH_OPERATOR_VERSION,
                DESIGN_BATCH_RECIPE_VERSION,
                DESIGN_CANDIDATE_RECIPE_VERSION,
            ),
            (
                LEGACY_DESIGN_BATCH_OPERATOR_VERSION,
                LEGACY_DESIGN_BATCH_RECIPE_VERSION,
                LEGACY_DESIGN_CANDIDATE_RECIPE_VERSION,
            ),
        }
        if (operator_version, recipe_version, candidate_recipe_version) not in supported:
            raise ValueError("unsupported design batch operator/recipe version tuple")
        self.spec = OperatorSpec(
            name="design_batch_produce",
            version=operator_version,
            required_inputs=self.spec.required_inputs,
            output_keys=(
                self.spec.output_keys
                if operator_version == DESIGN_BATCH_OPERATOR_VERSION
                else self.spec.output_keys
                - {"native_candidate_count", "imported_candidate_count"}
            ),
            gpu=self.spec.gpu,
            estimated_seconds=self.spec.estimated_seconds,
            estimated_bytes=self.spec.estimated_bytes,
            timeout_seconds=self.spec.timeout_seconds,
        )
        self.engine = engine or GenerationEngine()
        self._pipeline_engine = pipeline_engine
        self._recipe_version = recipe_version
        self._candidate_recipe_version = candidate_recipe_version
        self._manifest_schema = (
            DESIGN_BATCH_MANIFEST_SCHEMA
            if recipe_version == DESIGN_BATCH_RECIPE_VERSION
            else LEGACY_DESIGN_BATCH_MANIFEST_SCHEMA
        )
        self._supports_imported = operator_version == DESIGN_BATCH_OPERATOR_VERSION

    def bind_pipeline_engine(self, engine: PipelineEngine) -> None:
        """Bind the owning runtime after PipelineEngine construction."""
        self._pipeline_engine = engine

    @staticmethod
    def _positive_direction(direction: str) -> str:
        positive = re.split(
            r"\b(?:with\s+no|without|no\s+other|sin)\b",
            direction.strip(),
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        return positive.strip(" ,.;") or "single standalone subject"

    @staticmethod
    def _brief_parts(brief: str) -> tuple[str, str]:
        """Keep exclusions out of the positive diffusion conditioning.

        Studio deliberately accepts natural-language briefs. Users commonly end
        them with "no text, no frame"; leaving those nouns in the positive CLIP
        stream makes several checkpoints draw exactly the forbidden objects.
        """
        marker = re.search(
            r"(?:[,.;]\s*|\s+)\b(?:with\s+no|without|no|not|avoid|exclude|"
            r"sin|evitar?|excluir)\b",
            brief.strip(),
            flags=re.IGNORECASE,
        )
        if marker is None:
            return brief.strip(), ""
        positive = brief[: marker.start()].strip(" ,.;")
        exclusions = brief[marker.start() :]
        exclusions = re.sub(
            r"\b(?:with|no|not|without|avoid|exclude|and|or|existing|"
            r"sin|evitar?|excluir|ni|y|o)\b",
            " ",
            exclusions,
            flags=re.IGNORECASE,
        )
        exclusions = re.sub(r"[^\wÀ-ÿ-]+", ", ", exclusions, flags=re.UNICODE)
        exclusions = re.sub(r"(?:,\s*)+", ", ", exclusions).strip(" ,")
        return positive or "single original apparel graphic", exclusions

    @staticmethod
    def _prompt(brief: str, direction: str, *, attempt: int = 0) -> str:
        retry_focus = (
            ", isolated organic silhouette, subject filling the central 65 percent, "
            "uninterrupted white space on every side, no backdrop"
        )
        if attempt:
            retry_focus += ", strict close-up single-subject crop, simpler outer contour"
        positive_brief, _exclusions = DesignBatchOperator._brief_parts(brief)
        positive_direction = DesignBatchOperator._positive_direction(direction)
        return (
            f"{positive_brief}, {positive_direction}, standalone flat 2D screen-print "
            "illustration, "
            "one self-contained subject only, bold clean ink outlines, limited color palette, "
            "high contrast, on a pure solid white background, generous empty margin, no words, "
            f"no other objects{retry_focus}"
        )

    @staticmethod
    def _negative(extra: str, brief: str = "") -> str:
        _positive, exclusions = DesignBatchOperator._brief_parts(brief)
        return ", ".join(
            item for item in (DEFAULT_NEGATIVE, exclusions, extra.strip()) if item
        )

    @staticmethod
    def _model(explicit: object) -> str | None:
        if isinstance(explicit, str) and explicit.strip():
            return explicit.strip()
        try:
            registry = ModelRegistry()
            for preferred in ("confoundAtelier_imperial", "SOL-ILv1"):
                if registry.get(preferred) is not None:
                    return preferred
        except Exception:  # noqa: BLE001 - default engine fallback remains valid
            pass
        return None

    @staticmethod
    def _models(explicit: object) -> list[str | None]:
        if isinstance(explicit, str) and explicit.strip():
            return [explicit.strip()]
        try:
            registry = ModelRegistry()
            if registry.get("confoundAtelier_imperial") is not None:
                return ["confoundAtelier_imperial"]
            if registry.get("SOL-ILv1") is not None:
                return ["SOL-ILv1"]
        except Exception:  # noqa: BLE001 - default engine fallback remains valid
            pass
        return [None]

    def _require_pipeline_engine(self) -> PipelineEngine:
        if self._pipeline_engine is None:
            raise RuntimeError("design batch child-run engine is not bound")
        return self._pipeline_engine

    @staticmethod
    def _child_attempts(run: dict[str, Any]) -> int:
        attempts = [
            int(stage.get("attempt", 0))
            for stage in run.get("stages", [])
            if isinstance(stage, dict)
        ]
        return max(attempts, default=0)

    def _find_child_run(self, parent_run_id: str, candidate_index: int) -> dict[str, Any] | None:
        engine = self._require_pipeline_engine()
        for run in engine.repository.list_child_runs(parent_run_id):
            if run.get("recipe_id") != DESIGN_CANDIDATE_RECIPE_ID:
                continue
            raw_inputs = run.get("inputs")
            child_inputs = raw_inputs if isinstance(raw_inputs, dict) else {}
            if child_inputs.get("candidate_index") == candidate_index:
                return engine.repository.get_run(str(run["run_id"]))
        return None

    async def _execute_child_with_parent_cancel(
        self,
        context: OperatorContext,
        child_run_id: str,
    ) -> dict[str, Any]:
        engine = self._require_pipeline_engine()
        task = asyncio.create_task(
            engine.execute_run(child_run_id),
            name=f"forja-design-candidate-{child_run_id[:8]}",
        )
        cancel_forwarded = False
        while not task.done():
            if await context.is_cancelled() and not cancel_forwarded:
                engine.cancel(child_run_id)
                cancel_forwarded = True
                await context.emit(
                    "design_candidate_cancel_forwarded",
                    {"child_run_id": child_run_id},
                )
            await asyncio.sleep(0.05)
        return await task

    def _candidate_from_child(
        self,
        context: OperatorContext,
        child: dict[str, Any],
    ) -> dict[str, Any]:
        engine = self._require_pipeline_engine()
        completed_stage = next(
            (
                stage
                for stage in reversed(child.get("stages", []))
                if isinstance(stage, dict)
                and stage.get("stage_id") == "candidate"
                and stage.get("status") == "completed"
            ),
            None,
        )
        if completed_stage is None:
            raise RuntimeError(f"child run {child['run_id']} completed without candidate output")
        outputs = completed_stage.get("outputs")
        raw_candidate = outputs.get("candidate") if isinstance(outputs, dict) else None
        if not isinstance(raw_candidate, dict):
            raise RuntimeError(f"child run {child['run_id']} has invalid candidate output")
        candidate = dict(raw_candidate)
        child_workspace = (engine.workspace_root / str(child["workspace"])).resolve()
        for key in ("source_path", "technical_path"):
            relative = candidate.get(key)
            if not isinstance(relative, str):
                raise RuntimeError(f"child candidate missing {key}")
            absolute = (child_workspace / relative).resolve()
            try:
                candidate[key] = absolute.relative_to(context.workspace.resolve()).as_posix()
            except ValueError as exc:
                raise RuntimeError("child candidate escaped parent workspace") from exc
        candidate["child_run_id"] = str(child["run_id"])
        candidate["attempts"] = self._child_attempts(child)
        return candidate

    async def _execute_with_child_runs(
        self,
        context: OperatorContext,
        inputs: dict[str, Any],
    ) -> OperatorResult:
        engine = self._require_pipeline_engine()
        count = int(inputs.get("count", 10))
        if not 1 <= count <= 20:
            raise ValueError("count debe estar entre 1 y 20")
        retries = int(inputs.get("retries", 5))
        if not 0 <= retries <= 5:
            raise ValueError("retries debe estar entre 0 y 5")
        max_attempts = retries + 1
        directions = [
            str(item).strip() for item in inputs.get("directions", []) if str(item).strip()
        ]
        directions.extend(DEFAULT_DIRECTIONS[len(directions) : count])
        if len(directions) < count:
            raise ValueError("no hay suficientes direcciones para el lote solicitado")
        execution_mode = str(inputs.get("execution_mode") or "native")
        if execution_mode not in {"native", "imported"}:
            raise ValueError("execution_mode must be native or imported")
        imported_sources: list[dict[str, Any]] = []
        raw_imported_sources = inputs.get("imported_sources")
        if execution_mode == "imported":
            if not self._supports_imported:
                raise ValueError("design batch operator v7 does not accept imported sources")
            if (
                not isinstance(raw_imported_sources, list)
                or len(raw_imported_sources) != count
                or not all(
                    isinstance(item, dict)
                    and set(item) == {"source_path", "sha256"}
                    for item in raw_imported_sources
                )
            ):
                raise ValueError(
                    "imported_sources must contain one source_path/sha256 object per candidate"
                )
            imported_sources = [dict(item) for item in raw_imported_sources]
        elif raw_imported_sources is not None:
            raise ValueError("imported_sources requires execution_mode=imported")

        root = context.resolve_path("artifacts/design-batch")
        root.mkdir(parents=True, exist_ok=True)
        manifest_path = root / "manifest.json"
        candidates: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        selected_models = self._models(inputs.get("model"))
        parent = engine.repository.get_run(context.run_id, include_stages=False)
        try:
            parent_workspace_rel = context.workspace.resolve().relative_to(
                engine.workspace_root.resolve()
            )
        except ValueError as exc:
            raise RuntimeError("design batch workspace is outside pipeline root") from exc

        async def persist() -> None:
            manifest = {
                "schema": self._manifest_schema,
                "recipe_id": DESIGN_BATCH_RECIPE_ID,
                "recipe_version": self._recipe_version,
                "operator_version": self.spec.version,
                "run_id": context.run_id,
                "brief": str(inputs["brief"]),
                "product": str(inputs["product"]),
                "requested": count,
                "completed": len(candidates),
                "failed": len(failures),
                "candidates": candidates,
                "failures": failures,
            }
            if self._supports_imported:
                manifest["execution_mode"] = execution_mode
            atomic_write_json(manifest_path, manifest)

        propagated_keys = (
            "brief",
            "product",
            "negative_prompt",
            "width",
            "height",
            "steps",
            "cfg",
            "seed",
            "timeout_per_design",
            "target_width_px",
            "target_height_px",
            "dpi",
            "artwork_maximum_cm",
            "background_tolerance",
        )
        for index in range(1, count + 1):
            if await context.is_cancelled():
                raise ClassifiedOperationError(
                    "design batch cancelled",
                    RetryDecision(
                        RetryClass.CANCELLED,
                        False,
                        "parent design batch requested cancellation",
                    ),
                    cause_type="DesignBatchCancelled",
                )
            child = self._find_child_run(context.run_id, index)
            if child is None:
                child_inputs = {key: inputs[key] for key in propagated_keys if key in inputs}
                child_inputs.update(
                    {
                        "direction": directions[index - 1],
                        "candidate_index": index,
                        "count": count,
                        "models": selected_models,
                        "batch_run_id": context.run_id,
                    }
                )
                if execution_mode == "imported":
                    child_inputs["imported_source"] = imported_sources[index - 1]
                child_workspace = (
                    parent_workspace_rel / "artifacts" / "design-batch" / f"{index:02d}"
                ).as_posix()
                child, _deduplicated = engine.create_run(
                    design_candidate_recipe(self._candidate_recipe_version),
                    child_inputs,
                    workspace=child_workspace,
                    priority=int(parent["priority"]),
                    parent_run_id=context.run_id,
                )
                await context.emit(
                    "design_candidate_child_created",
                    {"index": index, "child_run_id": child["run_id"]},
                )
                child = engine.repository.get_run(str(child["run_id"]))

            while True:
                child_status = str(child["status"])
                attempts = self._child_attempts(child)
                if child_status == "completed":
                    candidates.append(self._candidate_from_child(context, child))
                    await persist()
                    break
                if child_status == "cancelled":
                    if await context.is_cancelled():
                        raise ClassifiedOperationError(
                            "design batch cancelled while candidate was running",
                            RetryDecision(
                                RetryClass.CANCELLED,
                                False,
                                "parent cancellation propagated through child to provider",
                                provider="comfyui",
                                hard_cancel=True,
                            ),
                            cause_type="DesignBatchCancelled",
                        )
                    failures.append(
                        {
                            "index": index,
                            "direction": directions[index - 1],
                            "child_run_id": child["run_id"],
                            "retryable": False,
                            "retry_class": "cancelled",
                            "error": "candidate child run cancelled",
                        }
                    )
                    await persist()
                    break
                if child_status in {"failed", "paused"}:
                    raw_error = child.get("error")
                    error = raw_error if isinstance(raw_error, dict) else {}
                    retryable = error.get("safe_to_retry") is True
                    if child_status == "paused":
                        retryable = any(
                            isinstance(stage, dict)
                            and stage.get("status") == "failed"
                            and isinstance(stage.get("error"), dict)
                            and stage["error"].get("code") == "orphaned"
                            for stage in child.get("stages", [])
                        )
                    if retryable and attempts < max_attempts:
                        await context.emit(
                            "design_candidate_retry",
                            {
                                "index": index,
                                "child_run_id": child["run_id"],
                                "attempt": attempts + 1,
                                "max_attempts": max_attempts,
                                "retry_class": error.get("retry_class", "orphaned"),
                            },
                        )
                        engine.safe_retry(str(child["run_id"]))
                        child = engine.repository.get_run(str(child["run_id"]))
                    else:
                        failures.append(
                            {
                                "index": index,
                                "direction": directions[index - 1],
                                "child_run_id": child["run_id"],
                                "retryable": retryable,
                                "retry_class": error.get("retry_class", "unknown"),
                                "error": str(error.get("message") or "candidate failed"),
                                "attempts": attempts,
                            }
                        )
                        await persist()
                        break
                if str(child["status"]) in {"queued", "retrying"}:
                    child = await self._execute_child_with_parent_cancel(
                        context, str(child["run_id"])
                    )
                    child = engine.repository.get_run(str(child["run_id"]))
                    continue
                if str(child["status"]) == "running":
                    if await context.is_cancelled() and not bool(child.get("cancel_requested")):
                        engine.cancel(str(child["run_id"]))
                        await context.emit(
                            "design_candidate_cancel_forwarded",
                            {
                                "child_run_id": child["run_id"],
                                "owner": "remote_worker",
                            },
                        )
                    await asyncio.sleep(0.1)
                    child = engine.repository.get_run(str(child["run_id"]))
                    continue
                if str(child["status"]) not in {"completed", "failed", "cancelled", "paused"}:
                    failures.append(
                        {
                            "index": index,
                            "direction": directions[index - 1],
                            "child_run_id": child["run_id"],
                            "retryable": False,
                            "retry_class": "invalid_state",
                            "error": f"unexpected child state {child['status']}",
                        }
                    )
                    await persist()
                    break

        if not candidates:
            raise RuntimeError(
                f"{len(failures)} de {count} candidatos fallaron despues de sus reintentos"
            )

        candidates.sort(key=lambda item: int(item["index"]))
        board_path = root / "review-board.jpg"
        board = _review_board(candidates, context.workspace)
        buffer = io.BytesIO()
        board.save(buffer, format="JPEG", quality=91, optimize=True)
        atomic_write_bytes(board_path, buffer.getvalue())
        await persist()

        artifacts: list[OperatorArtifact] = [
            OperatorArtifact(manifest_path, role="design_batch_manifest"),
            OperatorArtifact(board_path, role="design_review_board"),
        ]
        for candidate in candidates:
            raw_index = candidate.get("index")
            if not isinstance(raw_index, int):
                raise ValueError("candidate index invalido al registrar artefactos")
            artifacts.extend(
                (
                    OperatorArtifact(
                        context.resolve_path(str(candidate["source_path"])),
                        role=f"design_source_{raw_index:02d}",
                    ),
                    OperatorArtifact(
                        context.resolve_path(str(candidate["technical_path"])),
                        role=f"candidate_technical_{raw_index:02d}",
                    ),
                )
            )
        outputs = {
            "manifest_path": manifest_path.relative_to(context.workspace).as_posix(),
            "review_board_path": board_path.relative_to(context.workspace).as_posix(),
            "candidate_count": len(candidates),
            "failure_count": len(failures),
            "candidates": candidates,
        }
        if self._supports_imported:
            outputs.update(
                {
                    "native_candidate_count": sum(
                        item.get("execution_mode") == "native" for item in candidates
                    ),
                    "imported_candidate_count": sum(
                        item.get("execution_mode") == "imported" for item in candidates
                    ),
                }
            )
        return OperatorResult(outputs=outputs, artifacts=tuple(artifacts))

    async def execute(self, context: OperatorContext, inputs: dict[str, Any]) -> OperatorResult:
        if self._pipeline_engine is not None:
            return await self._execute_with_child_runs(context, inputs)
        if inputs.get("execution_mode") == "imported" or inputs.get("imported_sources") is not None:
            raise RuntimeError("imported design batches require durable child-run execution")
        count = int(inputs.get("count", 10))
        if not 1 <= count <= 20:
            raise ValueError("count debe estar entre 1 y 20")
        retries = int(inputs.get("retries", 5))
        if not 0 <= retries <= 5:
            raise ValueError("retries debe estar entre 0 y 5")
        directions = [
            str(item).strip() for item in inputs.get("directions", []) if str(item).strip()
        ]
        directions.extend(DEFAULT_DIRECTIONS[len(directions) : count])
        if len(directions) < count:
            raise ValueError("no hay suficientes direcciones para el lote solicitado")

        root = context.resolve_path("artifacts/design-batch")
        root.mkdir(parents=True, exist_ok=True)
        manifest_path = root / "manifest.json"
        existing: dict[str, Any] = {}
        if manifest_path.is_file():
            try:
                existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                existing = {}
        previous = {
            int(item["index"]): item
            for item in existing.get("candidates", [])
            if isinstance(item, dict) and isinstance(item.get("index"), int)
        }
        candidates: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        selected_models = self._models(inputs.get("model"))

        async def persist() -> None:
            manifest = {
                "schema": self._manifest_schema,
                "recipe_id": DESIGN_BATCH_RECIPE_ID,
                "recipe_version": self._recipe_version,
                "operator_version": self.spec.version,
                "run_id": context.run_id,
                "brief": str(inputs["brief"]),
                "product": str(inputs["product"]),
                "requested": count,
                "completed": len(candidates),
                "failed": len(failures),
                "candidates": candidates,
                "failures": failures,
            }
            if self._supports_imported:
                manifest["execution_mode"] = "native"
            atomic_write_json(manifest_path, manifest)

        for index in range(1, count + 1):
            if await context.is_cancelled():
                raise RuntimeError("design batch cancelado por el operador")
            cached = previous.get(index)
            if isinstance(cached, dict):
                normalized = dict(cached)
                technical_rel = normalized.get("technical_path")
                if not isinstance(technical_rel, str):
                    technical_rel = normalized.pop("final_path", None)
                    if isinstance(technical_rel, str):
                        normalized["technical_path"] = technical_rel
                if (
                    isinstance(technical_rel, str)
                    and context.resolve_path(technical_rel).is_file()
                ):
                    candidates.append(normalized)
                    continue

            direction = directions[index - 1]
            last_error: Exception | None = None
            for attempt in range(retries + 1):
                try:
                    prompt = self._prompt(str(inputs["brief"]), direction, attempt=attempt)
                    selected_model = selected_models[attempt % len(selected_models)]
                    requested_seed = inputs.get("seed")
                    seed = (
                        None
                        if requested_seed is None
                        else int(requested_seed) + index - 1 + attempt * count
                    )
                    result = await self.engine.generate_sync(
                        prompt=prompt,
                        negative_prompt=self._negative(
                            str(inputs.get("negative_prompt", "")), str(inputs["brief"])
                        ),
                        model=selected_model,
                        width=int(inputs.get("width", 1024)),
                        height=int(inputs.get("height", 1024)),
                        steps=int(inputs.get("steps", 30)),
                        cfg=float(inputs.get("cfg", 7.0)),
                        seed=seed,
                        sampler=None,
                        scheduler=None,
                        clip_skip=None,
                        vae=None,
                        loras=None,
                        controls=None,
                        group_id=context.run_id,
                        timeout=float(inputs.get("timeout_per_design", 600.0)),
                        project=None,
                    )
                    images = [str(item) for item in result.get("images", [])]
                    if not images:
                        raise ValueError("la generacion no devolvio imagenes")
                    source_path = gallery.resolve_image(images[0])
                    if source_path is None:
                        # Portable fallback: a direct uvicorn launch may not
                        # share FORJA_OUTPUT_DIR with the ComfyUI installation.
                        candidate_root = root / f"{index:02d}"
                        candidate_root.mkdir(parents=True, exist_ok=True)
                        downloaded = candidate_root / "comfy-output.png"
                        atomic_write_bytes(
                            downloaded,
                            await ComfyUIClient().download_image(images[0]),
                        )
                        source_path = downloaded
                    with Image.open(source_path) as source_file:
                        source = source_file.convert("RGBA")
                    trimmed, trim = trim_uniform_outer_frame(source)
                    cleaned = remove_edge_background(
                        trimmed, int(inputs.get("background_tolerance", 36))
                    )
                    cleaned, edge_cleanup = clear_edge_foreground_components(cleaned)
                    cleaned, speck_cleanup = clear_foreground_specks(cleaned)
                    isolation = validate_isolated_artwork(
                        cleaned,
                        forbid_surrounding_shapes=_forbids_surrounding_shapes(
                            f"{inputs['brief']} {direction}"
                        ),
                    )
                    normalized_candidate, qa = normalize_print_canvas(
                        cleaned,
                        width=int(inputs.get("target_width_px", 5316)),
                        height=int(inputs.get("target_height_px", 5906)),
                        dpi=int(inputs.get("dpi", 300)),
                        artwork_maximum_cm=float(inputs.get("artwork_maximum_cm", 45.0)),
                    )
                    qa["isolation"] = isolation
                    qa["outer_frame_trim"] = trim
                    qa["edge_cleanup"] = edge_cleanup
                    qa["speck_cleanup"] = speck_cleanup
                    candidate_root = root / f"{index:02d}"
                    candidate_root.mkdir(parents=True, exist_ok=True)
                    source_target = candidate_root / "source.png"
                    technical_target = candidate_root / "candidate-normalized.png"
                    dpi = int(inputs.get("dpi", 300))
                    atomic_write_bytes(source_target, _png_bytes(source, dpi=dpi))
                    atomic_write_bytes(
                        technical_target, _png_bytes(normalized_candidate, dpi=dpi)
                    )
                    entry = history.get_entry(str(result.get("prompt_id"))) or {}
                    actual_seed = (entry.get("params") or {}).get("seed", seed)
                    candidate = {
                        "index": index,
                        "direction": direction,
                        "prompt": prompt,
                        "prompt_id": str(result.get("prompt_id", "")),
                        "model": selected_model,
                        "seed": actual_seed if isinstance(actual_seed, int) else seed,
                        "source_image": images[0],
                        "source_path": source_target.relative_to(context.workspace).as_posix(),
                        "technical_path": technical_target.relative_to(
                            context.workspace
                        ).as_posix(),
                        "sha256": hashlib.sha256(technical_target.read_bytes()).hexdigest(),
                        "qa": qa,
                        "attempts": attempt + 1,
                    }
                    candidates.append(candidate)
                    await context.emit(
                        "design_candidate_completed",
                        {"index": index, "count": count, "sha256": candidate["sha256"]},
                    )
                    await persist()
                    last_error = None
                    break
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - retries are the contract
                    last_error = exc
                    await context.emit(
                        "design_candidate_retry",
                        {
                            "index": index,
                            "attempt": attempt + 1,
                            "max_attempts": retries + 1,
                            "error": type(exc).__name__,
                        },
                    )
                    if attempt < retries:
                        await asyncio.sleep(min(2**attempt, 8))
            if last_error is not None:
                failures.append({"index": index, "direction": direction, "error": str(last_error)})
                await persist()

        if not candidates:
            raise RuntimeError(
                f"{len(failures)} de {count} candidatos fallaron despues de sus reintentos"
            )

        board_path = root / "review-board.jpg"
        board = _review_board(candidates, context.workspace)
        buffer = io.BytesIO()
        board.save(buffer, format="JPEG", quality=91, optimize=True)
        atomic_write_bytes(board_path, buffer.getvalue())
        await persist()

        artifacts: list[OperatorArtifact] = [
            OperatorArtifact(manifest_path, role="design_batch_manifest"),
            OperatorArtifact(board_path, role="design_review_board"),
        ]
        for candidate in candidates:
            raw_index = candidate.get("index")
            if not isinstance(raw_index, int):
                raise ValueError("candidate index invalido al registrar artefactos")
            index = raw_index
            artifacts.extend(
                (
                    OperatorArtifact(
                        context.resolve_path(str(candidate["source_path"])),
                        role=f"design_source_{index:02d}",
                    ),
                    OperatorArtifact(
                        context.resolve_path(str(candidate["technical_path"])),
                        role=f"candidate_technical_{index:02d}",
                    ),
                )
            )
        outputs = {
            "manifest_path": manifest_path.relative_to(context.workspace).as_posix(),
            "review_board_path": board_path.relative_to(context.workspace).as_posix(),
            "candidate_count": len(candidates),
            "failure_count": len(failures),
            "candidates": candidates,
        }
        if self._supports_imported:
            outputs.update(
                {"native_candidate_count": len(candidates), "imported_candidate_count": 0}
            )
        return OperatorResult(outputs=outputs, artifacts=tuple(artifacts))
