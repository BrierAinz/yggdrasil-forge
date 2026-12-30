"""Read-only hash and technical-QA preflight for configured production waves."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from PIL import Image

from app.application.design_batches import validate_isolated_artwork
from app.persistence.atomic import atomic_write_json


SCHEMA = "forja-production-wave/1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")


class ProductionWaveValidationError(ValueError):
    """Wave configuration or immutable input evidence is invalid."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative_path(raw: object, *, field: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ProductionWaveValidationError(f"{field} must be a non-empty string")
    relative = Path(raw)
    if relative.is_absolute() or relative.anchor:
        raise ProductionWaveValidationError(f"{field} must be workspace-relative")
    if ".." in relative.parts:
        raise ProductionWaveValidationError(f"{field} escapes its configured root")
    return relative


def _trusted_asset_roots(workspace: Path, raw_roots: object) -> tuple[Path, ...]:
    if not isinstance(raw_roots, list) or not raw_roots:
        raise ProductionWaveValidationError("asset_roots must be a non-empty list")
    roots: list[Path] = []
    for raw in raw_roots:
        relative = _relative_path(raw, field="asset_root")
        try:
            resolved = (workspace / relative).resolve(strict=True)
        except OSError as exc:
            raise ProductionWaveValidationError("asset_root does not exist") from exc
        if not resolved.is_dir():
            raise ProductionWaveValidationError("asset_root is not a directory")
        roots.append(resolved)
    return tuple(roots)


def _asset_path(workspace: Path, raw: object, trusted_roots: tuple[Path, ...]) -> Path:
    relative = _relative_path(raw, field="asset_path")
    try:
        resolved = (workspace / relative).resolve(strict=True)
    except OSError as exc:
        raise ProductionWaveValidationError("asset_path does not exist") from exc
    if not any(resolved.is_relative_to(root) for root in trusted_roots):
        raise ProductionWaveValidationError("asset_path escapes its configured roots")
    if not resolved.is_file():
        raise ProductionWaveValidationError("asset_path is not a regular file")
    return resolved


def _case_result(
    workspace: Path, item: object, trusted_roots: tuple[Path, ...]
) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ProductionWaveValidationError("each case must be an object")
    case_id = item.get("case")
    design_id = item.get("design_id")
    if not isinstance(case_id, str) or not case_id:
        raise ProductionWaveValidationError("case must be a non-empty string")
    if not isinstance(design_id, str) or not design_id:
        raise ProductionWaveValidationError("design_id must be a non-empty string")
    expected_digest = item.get("asset_sha256")
    if not isinstance(expected_digest, str) or SHA256.fullmatch(expected_digest) is None:
        raise ProductionWaveValidationError("asset_sha256 must be lowercase SHA-256")
    expected_result = item.get("expected_result")
    if expected_result not in {"pass", "fail"}:
        raise ProductionWaveValidationError("expected_result must be pass or fail")

    raw_asset_path = item.get("asset_path")
    path = _asset_path(workspace, raw_asset_path, trusted_roots)
    actual_digest = _sha256(path)
    if actual_digest != expected_digest:
        return {
            "case": case_id,
            "design_id": design_id,
            "status": "FAIL",
            "reason": "asset_hash_mismatch",
            "expected_sha256": expected_digest,
            "actual_sha256": actual_digest,
        }

    try:
        with Image.open(path) as source:
            metrics = validate_isolated_artwork(
                source,
                forbid_surrounding_shapes=bool(item.get("strict_surrounding_shape_qa")),
            )
        actual_result = "pass"
        error = None
    except (OSError, ValueError) as exc:
        actual_result = "fail"
        metrics = None
        error = str(exc)

    expected_error = item.get("expected_error_contains")
    error_matches = expected_error is None or (
        isinstance(expected_error, str) and error is not None and expected_error in error
    )
    matches = actual_result == expected_result and error_matches
    return {
        "case": case_id,
        "design_id": design_id,
        "name": item.get("name"),
        "asset_path": Path(str(raw_asset_path)).as_posix(),
        "asset_sha256": actual_digest,
        "expected_result": expected_result,
        "actual_result": actual_result,
        "expected_outcome_observed": matches,
        "status": "PASS" if matches else "FAIL",
        "qa_metrics": metrics,
        "qa_error": error,
    }


def preflight(workspace: Path, config: dict[str, Any]) -> dict[str, Any]:
    workspace = workspace.expanduser().resolve(strict=True)
    if config.get("schema") != SCHEMA:
        raise ProductionWaveValidationError("unsupported production wave schema")
    cases = config.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ProductionWaveValidationError("cases must be a non-empty list")
    trusted_roots = _trusted_asset_roots(workspace, config.get("asset_roots", ["."]))
    results = [_case_result(workspace, item, trusted_roots) for item in cases]
    passed = all(result["status"] == "PASS" for result in results)
    return {
        "schema": "forja-production-wave-preflight/1",
        "wave_id": config.get("wave_id"),
        "gate": config.get("gate") if passed else None,
        "status": "PASS" if passed else "FAIL",
        "case_count": len(results),
        "results": results,
        "authority": {
            "human_decisions_written": False,
            "commercial_release_authorized": False,
            "gpu_used": False,
        },
    }


def main() -> int:
    workspace_default = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=workspace_default)
    parser.add_argument(
        "--config", type=Path, default=Path("config/production-wave-1.json")
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve(strict=True)
    config_path = args.config if args.config.is_absolute() else workspace / args.config
    config = json.loads(config_path.read_text(encoding="utf-8"))
    report = preflight(workspace, config)
    if args.output is not None:
        output = args.output if args.output.is_absolute() else workspace / args.output
        atomic_write_json(output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
