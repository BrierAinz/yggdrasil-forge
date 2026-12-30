"""Prepare and register the approved 45-design anime apparel capsule.

The script is intentionally idempotent at the filesystem and pipeline layers. It
turns visually approved, transparent ImageGen sources into 4500x5400/300-DPI
print masters, records reproducible provenance, and can enqueue every master in
the durable ``apparel-v1`` Atelier workflow through the public API.
"""

from __future__ import annotations

import argparse
import hashlib
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFont

from app.application.design_batches import normalize_print_canvas, validate_isolated_artwork
from app.persistence.atomic import atomic_write_bytes, atomic_write_json


CANVAS = {"width_px": 4500, "height_px": 5400, "dpi": 300}
ARTWORK_MAXIMUM_CM = 40.0
PROJECT_ID = "anime-capsules"
PROJECT_NAME = "Atlas Editions"


@dataclass(frozen=True)
class Design:
    slug: str
    name: str
    concept: str


@dataclass(frozen=True)
class Collection:
    slug: str
    collection_id: str
    name: str
    designs: tuple[Design, ...]


COLLECTIONS = tuple(
    Collection(code.lower(), code, f"{code.title()} Atlas",
               tuple(Design(f"{i:02d}-study", f"Study {i}", f"Landscape {i}") for i in range(1,6)))
    for code in ("SKY", "SEA", "SUN", "OAK", "ICE", "ELM", "RAY", "ASH", "BAY")
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_png(path: Path, image: Image.Image) -> None:
    payload = io.BytesIO()
    image.save(payload, format="PNG", dpi=(CANVAS["dpi"], CANVAS["dpi"]), compress_level=6)
    atomic_write_bytes(path, payload.getvalue())


def _review_font(
    size: int, *, bold: bool = False
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(name, size)
    except OSError:
        return ImageFont.load_default(size=size)


def build_review_boards(root: Path) -> dict[str, Any]:
    """Render technical candidates as collection and global contact sheets."""
    tile_width, tile_height = 500, 640
    rows: list[Image.Image] = []
    collections: list[dict[str, str]] = []
    for collection in COLLECTIONS:
        board = Image.new("RGB", (tile_width * 5, tile_height), "#d9d2c5")
        draw = ImageDraw.Draw(board)
        for index, design in enumerate(collection.designs, start=1):
            left = (index - 1) * tile_width
            draw.rectangle(
                (left + 6, 6, left + tile_width - 6, tile_height - 6),
                fill="#11171a",
                outline="#a98955",
                width=3,
            )
            path = root / collection.slug / design.slug / "candidate-normalized.png"
            with Image.open(path) as source:
                art = source.convert("RGBA")
            art.thumbnail((tile_width - 60, tile_height - 135), Image.Resampling.LANCZOS)
            x = left + (tile_width - art.width) // 2
            y = 25 + (tile_height - 135 - art.height) // 2
            board.paste(art, (x, y), art)
            art.close()
            draw.text(
                (left + 22, tile_height - 92),
                f"{collection.collection_id}-{index:03d}",
                font=_review_font(18),
                fill="#c6a46b",
            )
            draw.text(
                (left + 22, tile_height - 62),
                design.name,
                font=_review_font(26, bold=True),
                fill="#f4efe6",
            )
        relative = f"review/{collection.slug}-review-board.png"
        _write_png(root / relative, board)
        collections.append({"collection_id": collection.collection_id, "path": relative})
        rows.append(board)

    overall = Image.new("RGB", (tile_width * 5, tile_height * 9 + 90), "#0b1012")
    draw = ImageDraw.Draw(overall)
    draw.text(
        (28, 20),
        "BRIER ANIME CAPSULES · 45 TECHNICAL CANDIDATES",
        font=_review_font(34, bold=True),
        fill="#f3eee4",
    )
    draw.text(
        (28, 60),
        "Review board · technical candidates · dark garment preview",
        font=_review_font(22),
        fill="#b9aa91",
    )
    for index, row in enumerate(rows):
        overall.paste(row, (0, 90 + index * tile_height))
        row.close()
    overall_relative = "review/anime-capsules-45-review-board.png"
    _write_png(root / overall_relative, overall)
    overall.close()
    return {
        "overall": {
            "path": overall_relative,
            "sha256": _sha256(root / overall_relative),
        },
        "collections": [
            {**item, "sha256": _sha256(root / item["path"])} for item in collections
        ],
    }


def prepare(root: Path) -> list[dict[str, Any]]:
    prepared_iso = datetime.now(timezone.utc).isoformat()
    records: list[dict[str, Any]] = []
    for collection in COLLECTIONS:
        for index, design in enumerate(collection.designs, start=1):
            design_root = root / collection.slug / design.slug
            chroma = design_root / "source-chroma.png"
            transparent = design_root / "artwork-transparent.png"
            upscaled = design_root / "artwork-upscaled.png"
            technical_candidate = design_root / "candidate-normalized.png"
            required = (chroma, transparent, upscaled)
            missing = [path.name for path in required if not path.is_file()]
            if missing:
                raise FileNotFoundError(f"{collection.slug}/{design.slug}: missing {missing}")

            with Image.open(upscaled) as source_file:
                source = source_file.convert("RGBA")
            bbox = source.getchannel("A").getbbox()
            if bbox is None:
                raise ValueError(f"{collection.slug}/{design.slug}: empty alpha")
            source_margins = (
                bbox[0],
                bbox[1],
                source.width - bbox[2],
                source.height - bbox[3],
            )
            if min(source_margins) <= 0:
                raise ValueError(f"{collection.slug}/{design.slug}: source touches an edge")

            # Preserve the approved pixels and add only transparent safety space.
            pad = max(64, round(max(source.size) * 0.08))
            padded = Image.new("RGBA", (source.width + pad * 2, source.height + pad * 2))
            padded.alpha_composite(source, (pad, pad))
            isolated_qa = validate_isolated_artwork(padded)
            normalized, canvas_qa = normalize_print_canvas(
                padded,
                width=CANVAS["width_px"],
                height=CANVAS["height_px"],
                dpi=CANVAS["dpi"],
                artwork_maximum_cm=ARTWORK_MAXIMUM_CM,
            )
            technical_qa = validate_isolated_artwork(normalized)
            _write_png(technical_candidate, normalized)

            design_id = f"{collection.collection_id}-{index:03d}"
            record: dict[str, Any] = {
                "schema": "forja-apparel-candidate/1",
                "project_id": PROJECT_ID,
                "collection_id": collection.collection_id,
                "collection_name": collection.name,
                "design_id": design_id,
                "design_name": design.name,
                "concept": design.concept,
                "paths": {
                    "source_chroma": chroma.name,
                    "transparent": transparent.name,
                    "upscaled": upscaled.name,
                    "technical_candidate": technical_candidate.name,
                },
                "sha256": {
                    "source_chroma": _sha256(chroma),
                    "transparent": _sha256(transparent),
                    "upscaled": _sha256(upscaled),
                    "technical_candidate": _sha256(technical_candidate),
                },
                "generation": {
                    "tool": "OpenAI built-in imagegen",
                    "background_removal": "imagegen/remove_chroma_key.py soft matte + despill",
                    "upscaler": "Real-ESRGAN realesrgan-x4plus-anime x4",
                    "prompt_summary": design.concept,
                },
                "print": {
                    **CANVAS,
                    "maximum_dimension_cm": 45.72,
                    "artwork_maximum_cm": ARTWORK_MAXIMUM_CM,
                    "colorways": ["dark_garment", "light_garment"],
                    "methods": ["DTF", "DTG", "SCREEN_PRINT"],
                },
                "qa": {
                    "source_margins_px": source_margins,
                    "isolated": isolated_qa,
                    "canvas": canvas_qa,
                    "technical_candidate": technical_qa,
                    "alpha_corners_clear": canvas_qa["corner_alpha"] == [0, 0, 0, 0],
                },
                "artistic_review": {
                    "status": "pending_human_review",
                    "authority": None,
                    "prepared_iso": prepared_iso,
                    "scope": "composition, anatomy, crop, text, apparel readability",
                },
                "release": {
                    "catalog_ready": False,
                    "commercial_rights": "manual-review-required",
                    "supplier_specification": "manual-review-required",
                    "physical_sample": "manual-review-required",
                },
            }
            atomic_write_json(design_root / "manifest.json", record)
            records.append(record)

    review = build_review_boards(root)
    manifest = {
        "schema": "forja-anime-capsules/1",
        "generated_iso": datetime.now(timezone.utc).isoformat(),
        "project_id": PROJECT_ID,
        "collections": len(COLLECTIONS),
        "designs": len(records),
        "canvas": {**CANVAS, "artwork_maximum_cm": ARTWORK_MAXIMUM_CM},
        "artistic_status": "pending_human_review",
        "review": review,
        "release_status": "blocked-on-human-and-external-gates",
        "items": records,
    }
    atomic_write_json(root / "collection-manifest.json", manifest)
    return records


def _check(response: httpx.Response) -> Any:
    if response.is_error:
        raise RuntimeError(
            f"{response.request.method} {response.request.url}: {response.status_code} {response.text}"
        )
    return response.json()


def _recover_selected_run(
    client: httpx.Client, base: str, run: dict[str, Any]
) -> str:
    run_id = str(run["run_id"])
    current = _check(client.get(f"{base}/pipelines/runs/{run_id}"))
    if current["status"] == "failed":
        _check(client.post(f"{base}/pipelines/runs/{run_id}/retry"))
    return run_id


def register(root: Path, records: list[dict[str, Any]], api_url: str) -> list[str]:
    base = api_url.rstrip("/") + "/api/v1"
    run_ids: list[str] = []
    with httpx.Client(timeout=180.0) as client:
        _check(
            client.post(
                f"{base}/atelier/projects", json={"project_id": PROJECT_ID, "name": PROJECT_NAME}
            )
        )
        for collection in COLLECTIONS:
            _check(
                client.post(
                    f"{base}/atelier/collections",
                    json={
                        "project_id": PROJECT_ID,
                        "collection_id": collection.collection_id,
                        "name": collection.name,
                        "metadata": {
                            "catalog_ready": False,
                            "origin": "imagegen-technical-candidate",
                        },
                    },
                )
            )

        existing = {
            item["design_id"]
            for item in _check(
                client.get(f"{base}/atelier/designs", params={"project_id": PROJECT_ID})
            )
        }
        reusable_runs: dict[str, dict[str, Any]] = {}
        for item in _check(
            client.get(f"{base}/pipelines/runs", params={"limit": 500})
        ):
            inputs = item.get("inputs")
            apparel_spec = inputs.get("apparel_spec") if isinstance(inputs, dict) else None
            design_id = (
                apparel_spec.get("design_id") if isinstance(apparel_spec, dict) else None
            )
            if (
                item.get("recipe_id") == "apparel-v1"
                and isinstance(design_id, str)
                and item.get("status") != "cancelled"
            ):
                reusable_runs.setdefault(design_id, item)
        for record in records:
            collection_slug = next(
                item.slug for item in COLLECTIONS if item.collection_id == record["collection_id"]
            )
            design_slug = next(
                item.slug
                for item in next(
                    c for c in COLLECTIONS if c.collection_id == record["collection_id"]
                ).designs
                if item.name == record["design_name"]
            )
            manifest_path = f"{collection_slug}/{design_slug}/manifest.json"
            reusable = reusable_runs.get(record["design_id"])
            if reusable is not None:
                run_ids.append(
                    _recover_selected_run(client, base, reusable)
                )
                continue
            technical_candidate = (
                root / collection_slug / design_slug / "candidate-normalized.png"
            )
            uploads: dict[str, Any] = {}
            for role in ("approved_source", "restored_source", "semantic_guide"):
                with technical_candidate.open("rb") as handle:
                    uploads[role] = _check(
                        client.post(
                            f"{base}/atelier/uploads",
                            data={
                                "project_id": PROJECT_ID,
                                "design_id": record["design_id"],
                                "role": role,
                            },
                            files={
                                "asset": (technical_candidate.name, handle, "image/png")
                            },
                        )
                    )

            spec = {
                "project_id": PROJECT_ID,
                "collection_id": record["collection_id"],
                "design_id": record["design_id"],
                "version": 1,
                "name": record["design_name"],
                "approved_source_sha256": record["sha256"]["technical_candidate"],
                "canvas": {
                    **CANVAS,
                    "maximum_dimension_cm": 45.72,
                    "artwork_maximum_cm": ARTWORK_MAXIMUM_CM,
                },
                "colorways": record["print"]["colorways"],
                "print_methods": record["print"]["methods"],
                "gate_status": {},
            }
            if record["design_id"] not in existing:
                _check(client.post(f"{base}/atelier/designs", json={"spec": spec}))
            paths = {role: item["path"] for role, item in uploads.items()}
            workspace = uploads["approved_source"]["workspace"]
            created = _check(
                client.post(
                    f"{base}/pipelines/runs",
                    json={
                        "recipe_id": "apparel-v1",
                        "recipe_version": 2,
                        "workspace": workspace,
                        "inputs": {
                            "apparel_spec": spec,
                            "approved_source_path": paths["approved_source"],
                            "restored_source_path": paths["restored_source"],
                            "semantic_guide_path": paths["semantic_guide"],
                            "checkpoint_paths": paths,
                            "krita_timeout_seconds": 600,
                            "external_source": {
                                "manifest": manifest_path,
                                "sha256": record["sha256"]["technical_candidate"],
                            },
                        },
                    },
                )
            )
            reusable_runs[record["design_id"]] = created["run"]
            run_ids.append(
                _recover_selected_run(client, base, created["run"])
            )
    atomic_write_json(root / "atelier-runs.json", {"run_ids": run_ids})
    return run_ids


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "exports" / "apparel" / "anime",
    )
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--api-url", default="http://127.0.0.1:8010")
    args = parser.parse_args()
    records = prepare(args.root.resolve())
    print(f"prepared={len(records)} root={args.root.resolve()}")
    if args.register:
        run_ids = register(args.root.resolve(), records, args.api_url)
        print(f"registered={len(run_ids)}")


if __name__ == "__main__":
    main()
