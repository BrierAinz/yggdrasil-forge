from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from scripts.preflight_production_wave import (
    ProductionWaveValidationError,
    preflight,
)


def _image(path: Path, *, opaque: bool = False) -> str:
    image = Image.new("RGBA", (256, 256), (10, 10, 10, 255) if opaque else (0, 0, 0, 0))
    if not opaque:
        draw = ImageDraw.Draw(image)
        draw.polygon(
            (
                (54, 58),
                (82, 30),
                (102, 74),
                (154, 74),
                (174, 30),
                (202, 58),
                (188, 182),
                (128, 224),
                (68, 182),
            ),
            fill=(120, 70, 190, 255),
        )
        draw.ellipse((72, 66, 184, 198), fill=(120, 70, 190, 255))
    image.save(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _config(path: Path, digest: str, *, expected: str) -> dict[str, object]:
    return {
        "schema": "forja-production-wave/1",
        "wave_id": "test-wave",
        "gate": "TEST_PREFLIGHT_READY",
        "cases": [
            {
                "case": "fixture",
                "design_id": "TST-001",
                "name": "Fixture",
                "asset_path": path.name,
                "asset_sha256": digest,
                "strict_surrounding_shape_qa": True,
                "expected_result": expected,
            }
        ],
    }


def test_preflight_accepts_expected_pass_and_writes_no_authority(tmp_path: Path) -> None:
    path = tmp_path / "clean.png"
    report = preflight(tmp_path, _config(path, _image(path), expected="pass"))

    assert report["status"] == "PASS"
    assert report["gate"] == "TEST_PREFLIGHT_READY"
    assert report["results"][0]["actual_result"] == "pass"
    assert report["authority"] == {
        "human_decisions_written": False,
        "commercial_release_authorized": False,
        "gpu_used": False,
    }


def test_preflight_treats_expected_qa_rejection_as_valid_canary(tmp_path: Path) -> None:
    path = tmp_path / "opaque.png"
    report = preflight(tmp_path, _config(path, _image(path, opaque=True), expected="fail"))

    assert report["status"] == "PASS"
    assert report["results"][0]["actual_result"] == "fail"
    assert "rectangulo casi opaco" in report["results"][0]["qa_error"]


def test_preflight_fails_closed_on_hash_mismatch_and_path_escape(tmp_path: Path) -> None:
    path = tmp_path / "clean.png"
    config = _config(path, _image(path), expected="pass")
    config["cases"][0]["asset_sha256"] = "0" * 64  # type: ignore[index]
    assert preflight(tmp_path, config)["status"] == "FAIL"

    config = _config(path, hashlib.sha256(path.read_bytes()).hexdigest(), expected="pass")
    config["cases"][0]["asset_path"] = "../clean.png"  # type: ignore[index]
    with pytest.raises(ProductionWaveValidationError, match="escapes"):
        preflight(tmp_path, config)


def test_preflight_confines_assets_to_explicit_trusted_roots(tmp_path: Path) -> None:
    trusted = tmp_path / "trusted"
    trusted.mkdir()
    path = trusted / "clean.png"
    config = _config(path, _image(path), expected="pass")
    config["asset_roots"] = ["trusted"]
    config["cases"][0]["asset_path"] = "trusted/clean.png"  # type: ignore[index]

    assert preflight(tmp_path, config)["status"] == "PASS"

    outside = tmp_path / "outside.png"
    _image(outside)
    config["cases"][0]["asset_path"] = "outside.png"  # type: ignore[index]
    with pytest.raises(ProductionWaveValidationError, match="configured roots"):
        preflight(tmp_path, config)
