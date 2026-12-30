from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from scripts.audit_framework_v1_closure import (
    EXPECTED_CRITERIA,
    PRODUCTION_EVIDENCE_CRITERIA,
    V2_TRIGGERS,
    audit_framework_v1_closure,
    derive_state,
)


OPEN_REQUIRED = {
    "comfyui_gpu_certification": "NOT_AUTHORIZED",
    "genuine_human_decisions": "PENDING",
    "production_canaries": "PENDING",
    "ten_designs_without_core_changes": "PENDING",
    "live_supplier_specification": "PENDING",
    "live_physical_sample": "PENDING",
    "live_commercial_release": "PENDING",
    "full_collection": "PENDING",
}
OPTIONAL = {
    "windows_native_visual_acceptance": "PASS",
    "exact_source_local_candidate_evidence": "PASS",
    "remote_ci_matrix": "NOT_RUN",
}


def _database(path: Path) -> Path:
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE schema_migrations(version INTEGER NOT NULL);
        INSERT INTO schema_migrations VALUES (18);
        CREATE TABLE apparel_designs(project_id TEXT, design_id TEXT, version INTEGER);
        CREATE TABLE apparel_approvals(
            approval_id TEXT, actor_type TEXT, assurance_level TEXT,
            authentication_method TEXT, attestation_provider TEXT, attestation_id TEXT
        );
        CREATE TABLE apparel_human_challenges(
            approval_id TEXT, consumed_iso TEXT, relay_approval_id TEXT, relay_run_id TEXT
        );
        CREATE TABLE apparel_suppliers(supplier_id TEXT);
        CREATE TABLE apparel_manufacturing_specifications(
            specification_id TEXT, supplier_id TEXT
        );
        CREATE TABLE apparel_physical_samples(sample_id TEXT, outcome TEXT);
        CREATE TABLE apparel_physical_sample_photos(sample_id TEXT);
        CREATE TABLE apparel_commercial_releases(release_id TEXT);
        CREATE TABLE apparel_commercial_release_artifacts(release_id TEXT);
        CREATE TABLE apparel_commercial_release_decisions(release_id TEXT);
        CREATE TABLE pipeline_runs(
            run_id TEXT, recipe_id TEXT, status TEXT, created_iso TEXT, inputs_json TEXT
        );
        """
    )
    connection.commit()
    connection.close()
    return path


def _config() -> dict[str, Any]:
    criteria = []
    for criterion_id in sorted(EXPECTED_CRITERIA):
        status = OPEN_REQUIRED.get(criterion_id, OPTIONAL.get(criterion_id, "PASS"))
        criteria.append(
            {
                "id": criterion_id,
                "status": status,
                "required_for_production_stable": criterion_id not in OPTIONAL,
                "evidence": f"fixture:{criterion_id}",
            }
        )
    return {
        "schema": "forja-framework-v1-closure/1",
        "baseline": {
            "commit": "e0ef7a2",
            "schema_version": 15,
            "tag": "forja-framework-v1-accepted",
            "freeze_tag": "forja-framework-v1-freeze",
        },
        "current_evidence": {
            "schema_version": 18,
            "live_design_identities": 0,
            "live_design_versions": 0,
            "live_approval_decisions": 0,
            "live_verified_human_approvals": 0,
            "live_commercial_releases": 0,
        },
        "criteria": criteria,
        "state": {
            "architecture_freeze": "PASS",
            "functional_acceptance": "PASS",
            "environmental_acceptance": "PARTIAL",
            "production_evidence": "INCOMPLETE",
            "production_stable": False,
            "maintenance_mode": False,
            "framework_v2_open": False,
        },
        "framework_v2": {
            "allowed_triggers": sorted(V2_TRIGGERS),
            "evidenced_triggers": [],
            "trigger_proofs": {},
        },
    }


def _criterion(config: dict[str, Any], criterion_id: str) -> dict[str, Any]:
    return next(item for item in config["criteria"] if item["id"] == criterion_id)


def test_current_shape_is_consistent_but_not_ready(tmp_path: Path) -> None:
    report = audit_framework_v1_closure(
        _config(), _database(tmp_path / "forja.sqlite3"), workspace=tmp_path
    )

    assert report["status"] == "PASS"
    assert report["decision"] == "NOT_READY"
    assert report["configured_state"] == report["derived_state"]
    assert {item["id"] for item in report["blocking_criteria"]} == set(OPEN_REQUIRED)
    assert report["live_observations"]["maximum_designs_without_core_changes"] == 0
    assert report["violations"] == []
    assert not any(report["authority"].values())


def test_manual_stable_promotion_fails_closed(tmp_path: Path) -> None:
    config = _config()
    config["state"]["production_stable"] = True
    config["state"]["maintenance_mode"] = True

    report = audit_framework_v1_closure(
        config, _database(tmp_path / "forja.sqlite3"), workspace=tmp_path
    )

    assert report["status"] == "FAIL"
    assert report["decision"] == "NOT_READY"
    mismatches = {
        item.get("field")
        for item in report["violations"]
        if item["kind"] == "configured_state_mismatch"
    }
    assert {"production_stable", "maintenance_mode"} <= mismatches


def test_required_criterion_cannot_be_demoted_to_optional(tmp_path: Path) -> None:
    config = _config()
    _criterion(config, "genuine_human_decisions")[
        "required_for_production_stable"
    ] = False

    report = audit_framework_v1_closure(
        config, _database(tmp_path / "forja.sqlite3"), workspace=tmp_path
    )

    assert any(
        item["kind"] == "criterion_required_flag_mismatch"
        and item["criterion_id"] == "genuine_human_decisions"
        for item in report["violations"]
    )


def test_functional_regression_cannot_keep_functional_acceptance_pass(tmp_path: Path) -> None:
    config = _config()
    _criterion(config, "review_inbox")["status"] = "PENDING"

    report = audit_framework_v1_closure(
        config, _database(tmp_path / "forja.sqlite3"), workspace=tmp_path
    )

    assert report["derived_state"]["functional_acceptance"] == "PARTIAL"
    assert any(
        item["kind"] == "configured_state_mismatch"
        and item.get("field") == "functional_acceptance"
        for item in report["violations"]
    )


def test_pass_claim_requires_matching_live_evidence(tmp_path: Path) -> None:
    config = _config()
    _criterion(config, "genuine_human_decisions")["status"] = "PASS"

    report = audit_framework_v1_closure(
        config, _database(tmp_path / "forja.sqlite3"), workspace=tmp_path
    )

    assert any(
        item["kind"] == "pass_claim_not_supported_by_live_evidence"
        and item["criterion_id"] == "genuine_human_decisions"
        for item in report["violations"]
    )


def test_gpu_pass_requires_hash_locked_authorized_proof(tmp_path: Path) -> None:
    config = _config()
    _criterion(config, "comfyui_gpu_certification")["status"] = "PASS"
    config["state"]["environmental_acceptance"] = "PASS"

    missing = audit_framework_v1_closure(
        config, _database(tmp_path / "forja.sqlite3"), workspace=tmp_path
    )
    assert any(
        item["kind"] == "criterion_pass_requires_hash_locked_proof"
        for item in missing["violations"]
    )

    source = tmp_path / "gpu-source.json"
    source.write_text('{"status":"PASS"}\n', encoding="utf-8")
    proof = {
        "schema": "forja-framework-v1-criterion-proof/1",
        "criterion_id": "comfyui_gpu_certification",
        "status": "PASS",
        "gate": "COMFYUI_GPU_ADAPTER_CERTIFIED",
        "source_records": [
            {
                "path": source.name,
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            }
        ],
        "authority": {
            "explicit_gpu_authorization": True,
            "relay_approval_id": "approval_fixture",
        },
    }
    proof_path = tmp_path / "gpu-proof.json"
    proof_path.write_text(json.dumps(proof), encoding="utf-8")
    _criterion(config, "comfyui_gpu_certification")["proof"] = {
        "path": proof_path.name,
        "sha256": hashlib.sha256(proof_path.read_bytes()).hexdigest(),
    }

    accepted = audit_framework_v1_closure(
        config, tmp_path / "forja.sqlite3", workspace=tmp_path
    )
    assert not any(
        item["kind"].startswith("proof_") or item["kind"] == "gpu_proof_authority_invalid"
        for item in accepted["violations"]
    )


def test_core_streak_counts_unique_completed_designs(tmp_path: Path) -> None:
    database = _database(tmp_path / "forja.sqlite3")
    connection = sqlite3.connect(database)
    for index in range(10):
        inputs = {
            "apparel_spec": {
                "project_id": "studio",
                "design_id": f"DESIGN-{index:02d}",
                "version": 1,
            },
            "production_evidence": {
                "framework_baseline": "forja-framework-v1-freeze",
                "core_contract_changed": False,
            },
        }
        connection.execute(
            "INSERT INTO pipeline_runs VALUES (?, 'apparel-v1', 'completed', ?, ?)",
            (f"run-{index:02d}", f"2026-08-11T00:{index:02d}:00+00:00", json.dumps(inputs)),
        )
    connection.commit()
    connection.close()
    config = _config()
    _criterion(config, "ten_designs_without_core_changes")["status"] = "PASS"

    report = audit_framework_v1_closure(config, database, workspace=tmp_path)

    assert report["live_observations"]["maximum_designs_without_core_changes"] == 10
    assert not any(
        item.get("criterion_id") == "ten_designs_without_core_changes"
        for item in report["violations"]
    )


def test_all_pass_criteria_derive_final_state() -> None:
    config = _config()
    criteria = {item["id"]: deepcopy(item) for item in config["criteria"]}
    for item in criteria.values():
        if item["required_for_production_stable"]:
            item["status"] = "PASS"

    state = derive_state(criteria, [])

    assert state == {
        "architecture_freeze": "PASS",
        "functional_acceptance": "PASS",
        "environmental_acceptance": "PASS",
        "production_evidence": "COMPLETE",
        "production_stable": True,
        "maintenance_mode": True,
        "framework_v2_open": False,
    }
    assert PRODUCTION_EVIDENCE_CRITERIA <= criteria.keys()


def test_bare_v2_trigger_cannot_open_framework_v2(tmp_path: Path) -> None:
    config = _config()
    config["framework_v2"]["evidenced_triggers"] = ["cloud_deployment"]
    config["state"]["framework_v2_open"] = True

    report = audit_framework_v1_closure(
        config, _database(tmp_path / "forja.sqlite3"), workspace=tmp_path
    )

    assert report["status"] == "FAIL"
    assert report["derived_state"]["framework_v2_open"] is False
    assert any(
        item["kind"] == "framework_v2_trigger_proofs_missing"
        and item["triggers"] == ["cloud_deployment"]
        for item in report["violations"]
    )
    assert any(
        item["kind"] == "framework_v2_trigger_requires_hash_locked_proof"
        and item["trigger_id"] == "cloud_deployment"
        for item in report["violations"]
    )


def test_hash_locked_v2_trigger_proof_can_open_framework_v2(tmp_path: Path) -> None:
    database = _database(tmp_path / "forja.sqlite3")
    source = tmp_path / "cloud-telemetry.json"
    source.write_text('{"remote_nodes":2,"status":"measured"}\n', encoding="utf-8")
    proof = {
        "schema": "forja-framework-v2-trigger-proof/1",
        "trigger_id": "cloud_deployment",
        "status": "EVIDENCED",
        "gate": "FRAMEWORK_V2_TRIGGER_EVIDENCED",
        "violated_v1_contract": "single-machine loopback deployment boundary",
        "production_workload": {
            "description": "two measured remote production nodes",
            "measurements": {"remote_nodes": 2},
        },
        "v1_resolution_assessment": {
            name: {
                "status": "INSUFFICIENT",
                "reason": "cannot satisfy the measured multi-machine boundary",
            }
            for name in ("BUGFIX", "ADAPTER", "CONFIG", "REFACTOR_V1_1")
        },
        "source_records": [
            {
                "path": source.name,
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            }
        ],
    }
    proof_path = tmp_path / "cloud-trigger-proof.json"
    proof_path.write_text(json.dumps(proof), encoding="utf-8")
    config = _config()
    config["framework_v2"]["evidenced_triggers"] = ["cloud_deployment"]
    config["framework_v2"]["trigger_proofs"] = {
        "cloud_deployment": {
            "path": proof_path.name,
            "sha256": hashlib.sha256(proof_path.read_bytes()).hexdigest(),
        }
    }
    config["state"]["framework_v2_open"] = True

    report = audit_framework_v1_closure(config, database, workspace=tmp_path)

    assert report["status"] == "PASS"
    assert report["derived_state"]["framework_v2_open"] is True
    assert report["violations"] == []

    source.write_text('{"remote_nodes":3,"status":"tampered"}\n', encoding="utf-8")
    tampered = audit_framework_v1_closure(config, database, workspace=tmp_path)
    assert tampered["status"] == "FAIL"
    assert tampered["derived_state"]["framework_v2_open"] is False
    assert any(
        item["kind"] == "proof_source_hash_mismatch"
        and item["trigger_id"] == "cloud_deployment"
        for item in tampered["violations"]
    )
