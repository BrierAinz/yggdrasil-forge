from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts import audit_imported_execution_evidence as audit


CASES = ("A_clean", "B_alpha_edges", "C_revision")


def _fixture(tmp_path: Path) -> tuple[dict[str, object], dict[str, object]]:
    cases: list[dict[str, object]] = []
    for index, case_id in enumerate(CASES, start=1):
        root = tmp_path / "exports" / case_id
        root.mkdir(parents=True, exist_ok=True)
        asset = root / "print-master.png"
        asset.write_bytes(f"asset-{index}".encode())
        digest = hashlib.sha256(asset.read_bytes()).hexdigest()
        manifest = {
            "schema": "forja-apparel-candidate/1",
            "project_id": "project",
            "collection_id": "DES",
            "design_id": f"DES-{index}",
            "design_name": f"Design {index}",
            "paths": {"print_master": asset.name},
            "sha256": {"print_master": digest},
            "artistic_review": {"status": "approved", "authority": "legacy"},
        }
        (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        cases.append(
            {
                "case": case_id,
                "project_id": "project",
                "collection_id": "DES",
                "design_id": f"DES-{index}",
                "design_version": 1,
                "name": f"Design {index}",
                "asset_path": asset.relative_to(tmp_path).as_posix(),
                "asset_sha256": digest,
                "expected_result": "fail" if case_id == "C_revision" else "pass",
            }
        )
    config: dict[str, object] = {
        "wave_id": "wave-1",
        "asset_roots": ["exports"],
        "admission": {
            "gate": "WAVE1_ADMISSION_LOCKED",
            "state": "SELECTED_NOT_PROCESSED",
            "production_canaries_credited": 0,
        },
        "authority": dict(audit.FAIL_CLOSED_AUTHORITY),
        "cases": cases,
    }
    admission = {
        "status": "PASS",
        "admission_fingerprint": "a" * 64,
        "production_canaries_credited": 0,
    }
    return config, admission


def _patch_reports(
    monkeypatch: pytest.MonkeyPatch,
    config: dict[str, object],
    admission: dict[str, object],
) -> None:
    cases = config["cases"]
    assert isinstance(cases, list)
    technical = {
        "status": "PASS",
        "results": [
            {
                "case": item["case"],
                "status": "PASS",
                "actual_result": item["expected_result"],
                "qa_metrics": {"visible_ratio": 0.25}
                if item["expected_result"] == "pass"
                else None,
                "qa_error": "marco o forma envolvente"
                if item["expected_result"] == "fail"
                else None,
            }
            for item in cases
        ],
    }
    fresh_cases = []
    for item in cases:
        fresh_cases.append(
            {
                "case": item["case"],
                "observed": {
                    "pipeline_status": "blocked",
                    "native_candidate_count": 0,
                    "imported_candidate_count": 0,
                    "verified_local_approval_count": 0,
                    "unverified_legacy_approval_count": 3,
                    "human_challenge_count": 0,
                    "commercial_release_count": 0,
                },
            }
        )
    fresh = {**admission, "cases": fresh_cases}
    monkeypatch.setattr(audit, "preflight", lambda *_: technical)
    monkeypatch.setattr(audit, "admit_wave", lambda *_: fresh)


def test_audit_is_deterministic_and_never_credits_imported_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, admission = _fixture(tmp_path)
    _patch_reports(monkeypatch, config, admission)

    first = audit.audit_imported_execution(
        tmp_path / "unused.sqlite3", tmp_path, config, admission
    )
    second = audit.audit_imported_execution(
        tmp_path / "unused.sqlite3", tmp_path, config, admission
    )

    assert first == second
    assert first["status"] == "PASS"
    assert first["gate"] is None
    assert first["interpretation"] == "AUDIT_ONLY_IMPORTED_IDENTITY_AND_CPU_QA"
    assert first["production_canaries_credited"] == 0
    assert first["accepted_imported_execution_record_created"] is False
    assert [item["evidence_state"] for item in first["cases"]] == [
        "QA_VERIFIED_AUDIT_ONLY",
        "QA_VERIFIED_AUDIT_ONLY",
        "QA_REJECTED_AUDIT_ONLY",
    ]
    assert all(item["production_canary_completion_credited"] == 0 for item in first["cases"])
    assert first["cases"][2]["next_required_action"] == "REAL_REPLACEMENT_REVISION_INPUT"

    cases = config["cases"]
    assert isinstance(cases, list)
    for item in cases:
        del item["collection_id"]
    derived = audit.audit_imported_execution(
        tmp_path / "unused.sqlite3", tmp_path, config, admission
    )
    assert derived["status"] == "PASS"
    assert [item["collection_id"] for item in derived["cases"]] == ["DES"] * 3


def test_audit_fails_manifest_hash_drift_without_upgrading_legacy_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, admission = _fixture(tmp_path)
    _patch_reports(monkeypatch, config, admission)
    cases = config["cases"]
    assert isinstance(cases, list)
    manifest_path = tmp_path / Path(str(cases[0]["asset_path"])).with_name("manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["sha256"]["print_master"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    report = audit.audit_imported_execution(
        tmp_path / "unused.sqlite3", tmp_path, config, admission
    )

    assert report["status"] == "FAIL"
    assert report["cases"][0]["checks"]["print_master_manifest_sha256"] is False
    assert (
        report["cases"][0]["manifest"][
            "historical_artistic_review_accepted_as_current_authority"
        ]
        is False
    )
    assert report["production_canaries_credited"] == 0


def test_audit_rejects_stale_admission_authority_and_path_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, admission = _fixture(tmp_path)
    _patch_reports(monkeypatch, config, admission)
    stale = {**admission, "admission_fingerprint": "b" * 64}
    with pytest.raises(audit.ImportedExecutionAuditError, match="stale"):
        audit.audit_imported_execution(
            tmp_path / "unused.sqlite3", tmp_path, config, stale
        )

    config, admission = _fixture(tmp_path)
    config["authority"] = {**audit.FAIL_CLOSED_AUTHORITY, "gpu_authorized": True}
    with pytest.raises(audit.ImportedExecutionAuditError, match="authority"):
        audit.audit_imported_execution(
            tmp_path / "unused.sqlite3", tmp_path, config, admission
        )

    config, admission = _fixture(tmp_path)
    cases = config["cases"]
    assert isinstance(cases, list)
    cases[0]["asset_path"] = "../outside.png"
    _patch_reports(monkeypatch, config, admission)
    with pytest.raises(audit.ImportedExecutionAuditError, match="workspace-relative"):
        audit.audit_imported_execution(
            tmp_path / "unused.sqlite3", tmp_path, config, admission
        )


def test_manifest_evidence_preserves_logical_path_for_trusted_external_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    archive = tmp_path / "archive"
    archive.mkdir()
    asset = archive / "print-master.png"
    asset.write_bytes(b"archived-master")
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    (archive / "manifest.json").write_text(
        json.dumps(
            {
                "schema": "forja-apparel-candidate/1",
                "project_id": "project",
                "collection_id": "COL-1",
                "design_id": "DES-1",
                "design_name": "Design 1",
                "paths": {"print_master": "print-master.png"},
                "sha256": {"print_master": digest},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(audit, "_resolve_asset", lambda *_args, **_kwargs: asset)

    report = audit._manifest_evidence(
        workspace,
        {
            "case": "A_clean",
            "project_id": "project",
            "collection_id": "COL-1",
            "design_id": "DES-1",
            "name": "Design 1",
            "asset_path": "exports/design/print-master.png",
            "asset_sha256": digest,
        },
        roots=(archive,),
    )

    assert report["print_master_path"] == "exports/design/print-master.png"
    assert report["manifest_path"] == "exports/design/manifest.json"
    assert all(report["checks"].values())
