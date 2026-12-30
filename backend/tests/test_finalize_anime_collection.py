from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts.finalize_anime_collection import (
    REQUIRED_DELIVERY_ROLES,
    REQUIRED_STAGES,
    audit_run,
)


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _auditable_run(tmp_path: Path) -> tuple[dict[str, object], Path]:
    workspace = tmp_path / "atelier" / "anime-capsules" / "SKY-001"
    validation_path = workspace / "qa.json"
    validation_payload = json.dumps(
        {
            "status": "validated_layered_master",
            "comparison": {
                "exact_pixel_percent": 100.0,
                "alpha_equal_percent": 100.0,
                "mean_absolute_delta": 0.0,
            },
        }
    ).encode()
    validation_path.parent.mkdir(parents=True)
    validation_path.write_bytes(validation_payload)

    files = []
    tamper_target = workspace / "files" / "black_mask.bin"
    for role in sorted(REQUIRED_DELIVERY_ROLES):
        path = validation_path if role == "editable_validation" else workspace / "files" / f"{role}.bin"
        path.parent.mkdir(parents=True, exist_ok=True)
        if role != "editable_validation":
            path.write_bytes(role.encode())
        payload = path.read_bytes()
        files.append(
            {
                "role": role,
                "path": path.relative_to(workspace).as_posix(),
                "sha256": _digest(payload),
                "size_bytes": len(payload),
            }
        )

    delivery_path = workspace / "delivery.json"
    delivery_path.write_text(
        json.dumps(
            {
                "schema": "forja-apparel-delivery/1",
                "design": {"design_id": "SKY-001"},
                "files": files,
                "digital_master_validated": True,
                "commercial_release_authorized": False,
            }
        ),
        encoding="utf-8",
    )
    stages = [
        {"stage_id": stage, "status": "completed", "outputs": {}}
        for stage in sorted(REQUIRED_STAGES)
    ]
    next(stage for stage in stages if stage["stage_id"] == "write_delivery")["outputs"] = {
        "delivery_manifest_path": "delivery.json"
    }
    next(stage for stage in stages if stage["stage_id"] == "validate_roundtrip")[
        "outputs"
    ] = {"editable_validation_path": "qa.json"}
    run: dict[str, object] = {
        "run_id": "a" * 32,
        "status": "blocked",
        "workspace": workspace.relative_to(tmp_path).as_posix(),
        "inputs": {
            "apparel_spec": {"design_id": "SKY-001", "collection_id": "SKY"}
        },
        "stages": stages,
    }
    return run, tamper_target


def test_audit_run_verifies_all_delivery_files_and_roundtrip(tmp_path: Path) -> None:
    run, _tamper_target = _auditable_run(tmp_path)

    result = audit_run(run, tmp_path)

    assert result["design_id"] == "SKY-001"
    assert result["checked_files"] == len(REQUIRED_DELIVERY_ROLES)
    assert result["roundtrip"]["exact_pixel_percent"] == 100.0


def test_audit_run_rejects_tampered_delivery_file(tmp_path: Path) -> None:
    run, tamper_target = _auditable_run(tmp_path)
    tamper_target.write_bytes(b"tampered")

    with pytest.raises(ValueError, match="mismatch"):
        audit_run(run, tmp_path)
