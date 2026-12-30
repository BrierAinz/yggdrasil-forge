"""Fail-closed, read-only operational audit for Framework v1 closure."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from app.persistence.atomic import atomic_write_json
from app.persistence.paths import database_path


CONFIG_SCHEMA = "forja-framework-v1-closure/1"
REPORT_SCHEMA = "forja-framework-v1-closure-audit/1"
PROOF_SCHEMA = "forja-framework-v1-criterion-proof/1"
V2_TRIGGER_PROOF_SCHEMA = "forja-framework-v2-trigger-proof/1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
ALLOWED_STATUSES = {"PASS", "PENDING", "NOT_RUN", "NOT_AUTHORIZED"}

EXPECTED_CRITERIA = {
    "framework_contracts_frozen",
    "backend_matrix_green",
    "frontend_matrix_green",
    "migration_integrity",
    "human_authority_contract",
    "archive_to_forja",
    "forja_to_apparel",
    "review_inbox",
    "multiprocess_recovery",
    "backup_restore_drill",
    "physical_sample_workflow_contract",
    "commercial_release_gate_contract",
    "security_regression_matrix",
    "operational_documentation",
    "docker_dynamic_acceptance",
    "comfyui_gpu_certification",
    "windows_native_visual_acceptance",
    "exact_source_local_candidate_evidence",
    "genuine_human_decisions",
    "production_canaries",
    "ten_designs_without_core_changes",
    "live_supplier_specification",
    "live_physical_sample",
    "live_commercial_release",
    "full_collection",
    "remote_ci_matrix",
}
OPTIONAL_CRITERIA = {
    "windows_native_visual_acceptance",
    "exact_source_local_candidate_evidence",
    "remote_ci_matrix",
}
PRODUCTION_EVIDENCE_CRITERIA = {
    "genuine_human_decisions",
    "production_canaries",
    "ten_designs_without_core_changes",
    "live_supplier_specification",
    "live_physical_sample",
    "live_commercial_release",
    "full_collection",
}
FUNCTIONAL_ACCEPTANCE_CRITERIA = {
    "backend_matrix_green",
    "frontend_matrix_green",
    "migration_integrity",
    "human_authority_contract",
    "archive_to_forja",
    "forja_to_apparel",
    "review_inbox",
    "multiprocess_recovery",
    "backup_restore_drill",
    "physical_sample_workflow_contract",
    "commercial_release_gate_contract",
    "security_regression_matrix",
    "operational_documentation",
}
HASH_LOCKED_PROOF_CRITERIA = {
    "comfyui_gpu_certification",
    "production_canaries",
    "full_collection",
}
V2_TRIGGERS = {
    "multiple_physical_machines",
    "distributed_workers",
    "multi_user_organizations",
    "remote_gpu_farms",
    "sqlite_capacity_proven_insufficient",
    "distributed_broker_requirement",
    "multi_tenant_authority",
    "cloud_deployment",
    "provider_fleet",
    "horizontal_scaling",
}
V2_RESOLUTION_ALTERNATIVES = {"BUGFIX", "ADAPTER", "CONFIG", "REFACTOR_V1_1"}
EXPECTED_BASELINE = {
    "commit": "e0ef7a2",
    "schema_version": 15,
    "tag": "forja-framework-v1-accepted",
    "freeze_tag": "forja-framework-v1-freeze",
}


class FrameworkClosureAuditError(ValueError):
    """Closure input or live evidence cannot be audited safely."""


def _read_only_connection(path: Path) -> sqlite3.Connection:
    resolved = path.expanduser().resolve(strict=True)
    connection = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _json_object(raw: object) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _maximum_core_streak(connection: sqlite3.Connection) -> int:
    rows = connection.execute(
        "SELECT inputs_json FROM pipeline_runs WHERE recipe_id = 'apparel-v1' "
        "AND status = 'completed' ORDER BY created_iso, run_id"
    ).fetchall()
    streak = 0
    maximum = 0
    baseline: str | None = None
    identities: set[tuple[str, str, int]] = set()
    for row in rows:
        inputs = _json_object(row["inputs_json"])
        evidence = inputs.get("production_evidence")
        spec = inputs.get("apparel_spec")
        if not isinstance(evidence, dict) or not isinstance(spec, dict):
            streak = 0
            baseline = None
            identities.clear()
            continue
        current_baseline = evidence.get("framework_baseline")
        identity: tuple[str, str, int] | None = None
        try:
            identity = (
                str(spec["project_id"]),
                str(spec["design_id"]),
                int(spec["version"]),
            )
        except (KeyError, TypeError, ValueError):
            identity = None
        qualifies = (
            isinstance(current_baseline, str)
            and bool(current_baseline)
            and evidence.get("core_contract_changed") is False
            and identity is not None
        )
        if not qualifies:
            streak = 0
            baseline = None
            identities.clear()
            continue
        assert identity is not None
        if current_baseline != baseline:
            streak = 0
            identities.clear()
            baseline = current_baseline
        if identity in identities:
            continue
        identities.add(identity)
        streak += 1
        maximum = max(maximum, streak)
    return maximum


def _live_observations(database: Path) -> dict[str, int]:
    try:
        with closing(_read_only_connection(database)) as connection:
            schema_row = connection.execute(
                "SELECT MAX(version) FROM schema_migrations"
            ).fetchone()
            observations = {
                "schema_version": int(schema_row[0]) if schema_row and schema_row[0] else 0,
                "design_identities": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM (SELECT project_id, design_id "
                        "FROM apparel_designs GROUP BY project_id, design_id)"
                    ).fetchone()[0]
                ),
                "design_versions": int(
                    connection.execute("SELECT COUNT(*) FROM apparel_designs").fetchone()[0]
                ),
                "approval_decisions": int(
                    connection.execute("SELECT COUNT(*) FROM apparel_approvals").fetchone()[0]
                ),
                "verified_human_approvals": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM apparel_approvals AS a "
                        "WHERE a.actor_type = 'human' AND a.assurance_level = 'verified' "
                        "AND a.authentication_method = 'local_relay_approval' "
                        "AND a.attestation_provider = 'local_relay' "
                        "AND a.attestation_id IS NOT NULL AND EXISTS ("
                        "SELECT 1 FROM apparel_human_challenges AS h "
                        "WHERE h.approval_id = a.approval_id "
                        "AND h.consumed_iso IS NOT NULL "
                        "AND h.relay_approval_id = a.attestation_id "
                        "AND h.relay_run_id IS NOT NULL)"
                    ).fetchone()[0]
                ),
                "supplier_specifications": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM apparel_manufacturing_specifications AS s "
                        "JOIN apparel_suppliers AS p ON p.supplier_id = s.supplier_id"
                    ).fetchone()[0]
                ),
                "passing_physical_samples_with_photos": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM apparel_physical_samples AS s "
                        "WHERE s.outcome = 'pass' AND EXISTS ("
                        "SELECT 1 FROM apparel_physical_sample_photos AS p "
                        "WHERE p.sample_id = s.sample_id)"
                    ).fetchone()[0]
                ),
                "commercial_releases": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM apparel_commercial_releases"
                    ).fetchone()[0]
                ),
                "complete_commercial_releases": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM apparel_commercial_releases AS r "
                        "WHERE EXISTS (SELECT 1 FROM apparel_commercial_release_artifacts AS a "
                        "WHERE a.release_id = r.release_id) AND 5 <= ("
                        "SELECT COUNT(*) FROM apparel_commercial_release_decisions AS d "
                        "WHERE d.release_id = r.release_id)"
                    ).fetchone()[0]
                ),
                "maximum_designs_without_core_changes": _maximum_core_streak(connection),
            }
    except (OSError, sqlite3.Error) as exc:
        raise FrameworkClosureAuditError("live SQLite evidence is unavailable") from exc
    return observations


def _issue(violations: list[dict[str, Any]], kind: str, **evidence: Any) -> None:
    violations.append({"kind": kind, **evidence})


def _criteria(
    config: dict[str, Any], violations: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    raw = config.get("criteria")
    if not isinstance(raw, list):
        _issue(violations, "criteria_not_a_list")
        return {}
    result: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            _issue(violations, "criterion_not_an_object", index=index)
            continue
        criterion_id = item.get("id")
        if not isinstance(criterion_id, str) or not criterion_id:
            _issue(violations, "criterion_id_invalid", index=index)
            continue
        if criterion_id in result:
            _issue(violations, "criterion_id_duplicate", criterion_id=criterion_id)
            continue
        if item.get("status") not in ALLOWED_STATUSES:
            _issue(violations, "criterion_status_invalid", criterion_id=criterion_id)
        required = item.get("required_for_production_stable")
        if not isinstance(required, bool):
            _issue(violations, "criterion_required_flag_invalid", criterion_id=criterion_id)
        elif required != (criterion_id not in OPTIONAL_CRITERIA):
            _issue(
                violations,
                "criterion_required_flag_mismatch",
                criterion_id=criterion_id,
                required=required,
                expected=criterion_id not in OPTIONAL_CRITERIA,
            )
        if not isinstance(item.get("evidence"), str) or not item["evidence"].strip():
            _issue(violations, "criterion_evidence_missing", criterion_id=criterion_id)
        result[criterion_id] = item
    missing = sorted(EXPECTED_CRITERIA - result.keys())
    unexpected = sorted(result.keys() - EXPECTED_CRITERIA)
    if missing:
        _issue(violations, "criteria_missing", criterion_ids=missing)
    if unexpected:
        _issue(violations, "criteria_unexpected", criterion_ids=unexpected)
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _evidence_path(workspace: Path, raw: object) -> Path:
    if not isinstance(raw, str) or not raw:
        raise FrameworkClosureAuditError("proof path must be a non-empty string")
    relative = Path(raw)
    if relative.is_absolute() or relative.anchor or ".." in relative.parts:
        raise FrameworkClosureAuditError("proof path must be workspace-relative")
    resolved_workspace = workspace.expanduser().resolve(strict=True)
    candidate = resolved_workspace / relative
    if candidate.is_symlink():
        raise FrameworkClosureAuditError("proof path cannot be a symlink")
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(resolved_workspace):
        raise FrameworkClosureAuditError("proof path escapes the workspace")
    if not resolved.is_file():
        raise FrameworkClosureAuditError("proof path is not a regular file")
    return resolved


def _validate_source_records(
    proof: dict[str, Any],
    workspace: Path,
    violations: list[dict[str, Any]],
    *,
    identity: dict[str, str],
) -> None:
    sources = proof.get("source_records")
    if not isinstance(sources, list) or not sources:
        _issue(violations, "proof_source_records_missing", **identity)
        return
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            _issue(
                violations,
                "proof_source_record_invalid",
                **identity,
                index=index,
            )
            continue
        digest = source.get("sha256")
        try:
            source_path = _evidence_path(workspace, source.get("path"))
        except (OSError, FrameworkClosureAuditError) as exc:
            _issue(
                violations,
                "proof_source_path_invalid",
                **identity,
                index=index,
                detail=str(exc),
            )
            continue
        if not isinstance(digest, str) or SHA256.fullmatch(digest) is None:
            _issue(
                violations,
                "proof_source_sha256_invalid",
                **identity,
                index=index,
            )
        elif _sha256(source_path) != digest:
            _issue(
                violations,
                "proof_source_hash_mismatch",
                **identity,
                index=index,
            )


def _validate_proof(
    criterion_id: str,
    criterion: dict[str, Any],
    workspace: Path,
    violations: list[dict[str, Any]],
) -> None:
    proof_binding = criterion.get("proof")
    if not isinstance(proof_binding, dict):
        _issue(
            violations,
            "criterion_pass_requires_hash_locked_proof",
            criterion_id=criterion_id,
        )
        return
    expected_sha = proof_binding.get("sha256")
    if not isinstance(expected_sha, str) or SHA256.fullmatch(expected_sha) is None:
        _issue(violations, "proof_sha256_invalid", criterion_id=criterion_id)
        return
    try:
        path = _evidence_path(workspace, proof_binding.get("path"))
    except (OSError, FrameworkClosureAuditError) as exc:
        _issue(violations, "proof_path_invalid", criterion_id=criterion_id, detail=str(exc))
        return
    actual_sha = _sha256(path)
    if actual_sha != expected_sha:
        _issue(
            violations,
            "proof_hash_mismatch",
            criterion_id=criterion_id,
            expected=expected_sha,
            actual=actual_sha,
        )
        return
    try:
        proof = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        _issue(violations, "proof_json_invalid", criterion_id=criterion_id)
        return
    if not isinstance(proof, dict):
        _issue(violations, "proof_not_an_object", criterion_id=criterion_id)
        return
    if (
        proof.get("schema") != PROOF_SCHEMA
        or proof.get("criterion_id") != criterion_id
        or proof.get("status") != "PASS"
        or not isinstance(proof.get("gate"), str)
        or not proof["gate"]
    ):
        _issue(violations, "proof_identity_invalid", criterion_id=criterion_id)
    _validate_source_records(
        proof,
        workspace,
        violations,
        identity={"criterion_id": criterion_id},
    )
    if criterion_id == "comfyui_gpu_certification":
        authority = proof.get("authority")
        if not isinstance(authority, dict) or (
            authority.get("explicit_gpu_authorization") is not True
            or not isinstance(authority.get("relay_approval_id"), str)
            or not authority["relay_approval_id"]
            or proof.get("gate") != "COMFYUI_GPU_ADAPTER_CERTIFIED"
        ):
            _issue(violations, "gpu_proof_authority_invalid", criterion_id=criterion_id)
    if criterion_id in {"production_canaries", "full_collection"}:
        measurements = proof.get("measurements")
        invariants = proof.get("invariants")
        minimum = 3 if criterion_id == "production_canaries" else 25
        if not isinstance(measurements, dict) or (
            not isinstance(measurements.get("designs_processed"), int)
            or measurements["designs_processed"] < minimum
        ):
            _issue(violations, "production_proof_measurements_invalid", criterion_id=criterion_id)
        if criterion_id == "full_collection" and (
            not isinstance(measurements, dict)
            or measurements.get("full_collection_complete") is not True
        ):
            _issue(violations, "full_collection_proof_incomplete", criterion_id=criterion_id)
        required_invariants = {
            "authority_violations": 0,
            "lost_artifacts": 0,
            "duplicated_child_execution": 0,
            "silent_overwrites": 0,
            "incorrect_releases": 0,
        }
        if not isinstance(invariants, dict) or any(
            invariants.get(key) != value for key, value in required_invariants.items()
        ):
            _issue(violations, "production_proof_invariants_invalid", criterion_id=criterion_id)


def _validate_v2_trigger_proof(
    trigger_id: str,
    proof_binding: object,
    workspace: Path,
    violations: list[dict[str, Any]],
) -> bool:
    initial_violations = len(violations)
    identity = {"trigger_id": trigger_id}
    if not isinstance(proof_binding, dict):
        _issue(
            violations,
            "framework_v2_trigger_requires_hash_locked_proof",
            **identity,
        )
        return False
    expected_sha = proof_binding.get("sha256")
    if not isinstance(expected_sha, str) or SHA256.fullmatch(expected_sha) is None:
        _issue(violations, "framework_v2_trigger_proof_sha256_invalid", **identity)
        return False
    try:
        path = _evidence_path(workspace, proof_binding.get("path"))
    except (OSError, FrameworkClosureAuditError) as exc:
        _issue(
            violations,
            "framework_v2_trigger_proof_path_invalid",
            **identity,
            detail=str(exc),
        )
        return False
    actual_sha = _sha256(path)
    if actual_sha != expected_sha:
        _issue(
            violations,
            "framework_v2_trigger_proof_hash_mismatch",
            **identity,
            expected=expected_sha,
            actual=actual_sha,
        )
        return False
    try:
        proof = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        _issue(violations, "framework_v2_trigger_proof_json_invalid", **identity)
        return False
    if not isinstance(proof, dict):
        _issue(violations, "framework_v2_trigger_proof_not_an_object", **identity)
        return False
    if (
        proof.get("schema") != V2_TRIGGER_PROOF_SCHEMA
        or proof.get("trigger_id") != trigger_id
        or proof.get("status") != "EVIDENCED"
        or proof.get("gate") != "FRAMEWORK_V2_TRIGGER_EVIDENCED"
    ):
        _issue(violations, "framework_v2_trigger_proof_identity_invalid", **identity)

    violated_contract = proof.get("violated_v1_contract")
    contract_valid = isinstance(violated_contract, str) and bool(
        violated_contract.strip()
    )
    capacity = proof.get("measured_capacity_limit")
    capacity_valid = False
    if isinstance(capacity, dict):
        observed = capacity.get("observed")
        supported = capacity.get("supported_limit")
        capacity_valid = (
            isinstance(capacity.get("metric"), str)
            and bool(capacity["metric"].strip())
            and isinstance(observed, int | float)
            and not isinstance(observed, bool)
            and isinstance(supported, int | float)
            and not isinstance(supported, bool)
            and observed > supported
            and isinstance(capacity.get("unit"), str)
            and bool(capacity["unit"].strip())
        )
    if not contract_valid and not capacity_valid:
        _issue(violations, "framework_v2_trigger_basis_invalid", **identity)

    workload = proof.get("production_workload")
    if not isinstance(workload, dict) or (
        not isinstance(workload.get("description"), str)
        or not workload["description"].strip()
        or not isinstance(workload.get("measurements"), dict)
        or not workload["measurements"]
    ):
        _issue(violations, "framework_v2_trigger_workload_invalid", **identity)

    alternatives = proof.get("v1_resolution_assessment")
    alternatives_valid = False
    if isinstance(alternatives, dict) and (
        set(alternatives) == V2_RESOLUTION_ALTERNATIVES
    ):
        alternatives_valid = True
        for name in V2_RESOLUTION_ALTERNATIVES:
            assessment = alternatives.get(name)
            if not isinstance(assessment, dict) or (
                assessment.get("status") != "INSUFFICIENT"
                or not isinstance(assessment.get("reason"), str)
                or not assessment["reason"].strip()
            ):
                alternatives_valid = False
                break
    if not alternatives_valid:
        _issue(violations, "framework_v2_trigger_alternatives_invalid", **identity)

    _validate_source_records(
        proof,
        workspace,
        violations,
        identity=identity,
    )
    return len(violations) == initial_violations


def derive_state(
    criteria: dict[str, dict[str, Any]], evidenced_triggers: list[str]
) -> dict[str, Any]:
    """Derive closure state; no configured boolean is trusted as authority."""
    required = [
        item for item in criteria.values() if item.get("required_for_production_stable") is True
    ]
    production_stable = bool(required) and all(item.get("status") == "PASS" for item in required)
    architecture_pass = criteria.get("framework_contracts_frozen", {}).get("status") == "PASS"
    functional_pass = all(
        criteria.get(criterion_id, {}).get("status") == "PASS"
        for criterion_id in FUNCTIONAL_ACCEPTANCE_CRITERIA
    )
    gpu_pass = criteria.get("comfyui_gpu_certification", {}).get("status") == "PASS"
    docker_pass = criteria.get("docker_dynamic_acceptance", {}).get("status") == "PASS"
    production_complete = all(
        criteria.get(criterion_id, {}).get("status") == "PASS"
        for criterion_id in PRODUCTION_EVIDENCE_CRITERIA
    )
    return {
        "architecture_freeze": "PASS" if architecture_pass else "PARTIAL",
        "functional_acceptance": "PASS" if functional_pass else "PARTIAL",
        "environmental_acceptance": "PASS" if gpu_pass and docker_pass else "PARTIAL",
        "production_evidence": "COMPLETE" if production_complete else "INCOMPLETE",
        "production_stable": production_stable,
        "maintenance_mode": production_stable,
        "framework_v2_open": bool(evidenced_triggers),
    }


def audit_framework_v1_closure(
    config: dict[str, Any],
    database: Path,
    *,
    workspace: Path,
) -> dict[str, Any]:
    """Cross-check the closure declaration against immutable and live evidence."""
    violations: list[dict[str, Any]] = []
    if config.get("schema") != CONFIG_SCHEMA:
        _issue(violations, "config_schema_invalid")
    if config.get("baseline") != EXPECTED_BASELINE:
        _issue(violations, "immutable_baseline_invalid")
    criteria = _criteria(config, violations)
    policy = config.get("framework_v2")
    evidenced_triggers: list[str] = []
    if not isinstance(policy, dict):
        _issue(violations, "framework_v2_policy_invalid")
    else:
        allowed = policy.get("allowed_triggers")
        evidenced = policy.get("evidenced_triggers")
        trigger_proofs = policy.get("trigger_proofs")
        if not isinstance(allowed, list) or (
            len(allowed) != len(V2_TRIGGERS) or set(allowed) != V2_TRIGGERS
        ):
            _issue(violations, "framework_v2_allowed_triggers_invalid")
        if not isinstance(evidenced, list) or not all(
            isinstance(item, str) for item in evidenced
        ):
            _issue(violations, "framework_v2_evidenced_triggers_invalid")
        else:
            claimed_triggers = list(evidenced)
            if len(claimed_triggers) != len(set(claimed_triggers)):
                _issue(violations, "framework_v2_evidenced_triggers_duplicate")
            unexpected = sorted(set(claimed_triggers) - V2_TRIGGERS)
            if unexpected:
                _issue(violations, "framework_v2_trigger_unknown", triggers=unexpected)
            if not isinstance(trigger_proofs, dict) or not all(
                isinstance(key, str) for key in trigger_proofs
            ):
                _issue(violations, "framework_v2_trigger_proofs_invalid")
            else:
                claimed_known = set(claimed_triggers) & V2_TRIGGERS
                proof_keys = set(trigger_proofs)
                missing = sorted(claimed_known - proof_keys)
                orphaned = sorted(proof_keys - claimed_known)
                if missing:
                    _issue(
                        violations,
                        "framework_v2_trigger_proofs_missing",
                        triggers=missing,
                    )
                if orphaned:
                    _issue(
                        violations,
                        "framework_v2_trigger_proofs_orphaned",
                        triggers=orphaned,
                    )
                for trigger_id in dict.fromkeys(claimed_triggers):
                    if trigger_id in V2_TRIGGERS and _validate_v2_trigger_proof(
                        trigger_id,
                        trigger_proofs.get(trigger_id),
                        workspace,
                        violations,
                    ):
                        evidenced_triggers.append(trigger_id)

    observations = _live_observations(database)
    current = config.get("current_evidence")
    evidence_mapping = {
        "schema_version": "schema_version",
        "live_design_identities": "design_identities",
        "live_design_versions": "design_versions",
        "live_approval_decisions": "approval_decisions",
        "live_verified_human_approvals": "verified_human_approvals",
        "live_commercial_releases": "commercial_releases",
    }
    if not isinstance(current, dict):
        _issue(violations, "current_evidence_invalid")
    else:
        for declared_key, observed_key in evidence_mapping.items():
            if current.get(declared_key) != observations[observed_key]:
                _issue(
                    violations,
                    "current_evidence_mismatch",
                    field=declared_key,
                    declared=current.get(declared_key),
                    observed=observations[observed_key],
                )

    live_claims = {
        "genuine_human_decisions": observations["verified_human_approvals"] > 0,
        "ten_designs_without_core_changes": (
            observations["maximum_designs_without_core_changes"] >= 10
        ),
        "live_supplier_specification": observations["supplier_specifications"] > 0,
        "live_physical_sample": observations["passing_physical_samples_with_photos"] > 0,
        "live_commercial_release": observations["complete_commercial_releases"] > 0,
    }
    for criterion_id, supported in live_claims.items():
        if criteria.get(criterion_id, {}).get("status") == "PASS" and not supported:
            _issue(
                violations,
                "pass_claim_not_supported_by_live_evidence",
                criterion_id=criterion_id,
            )
    for criterion_id in HASH_LOCKED_PROOF_CRITERIA:
        criterion = criteria.get(criterion_id)
        if criterion is not None and criterion.get("status") == "PASS":
            _validate_proof(criterion_id, criterion, workspace, violations)

    derived = derive_state(criteria, evidenced_triggers)
    configured_state = config.get("state")
    if not isinstance(configured_state, dict):
        _issue(violations, "configured_state_invalid")
        configured_state = {}
    for key, expected in derived.items():
        if configured_state.get(key) != expected:
            _issue(
                violations,
                "configured_state_mismatch",
                field=key,
                configured=configured_state.get(key),
                derived=expected,
            )

    blocking = [
        {
            "id": criterion_id,
            "status": item.get("status"),
            "evidence": item.get("evidence"),
        }
        for criterion_id, item in sorted(criteria.items())
        if item.get("required_for_production_stable") is True
        and item.get("status") != "PASS"
    ]
    advisories = [
        {"id": criterion_id, "status": item.get("status")}
        for criterion_id, item in sorted(criteria.items())
        if item.get("required_for_production_stable") is False
        and item.get("status") != "PASS"
    ]
    audit_passed = not violations
    ready = (
        audit_passed
        and derived["production_stable"] is True
        and derived["maintenance_mode"] is True
    )
    return {
        "schema": REPORT_SCHEMA,
        "status": "PASS" if audit_passed else "FAIL",
        "decision": "PRODUCTION_STABLE" if ready else "NOT_READY",
        "configured_state": configured_state,
        "derived_state": derived,
        "live_observations": observations,
        "blocking_criteria": blocking,
        "advisories": advisories,
        "violations": violations,
        "authority": {
            "config_mutated": False,
            "database_mutated": False,
            "human_decision_written": False,
            "commercial_release_authorized": False,
            "gpu_used": False,
            "publication_performed": False,
        },
    }


def main() -> int:
    workspace_default = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(prog="forja framework-v1 audit", description=__doc__)
    parser.add_argument("--workspace", type=Path, default=workspace_default)
    parser.add_argument(
        "--config", type=Path, default=Path("config/framework-v1-closure.json")
    )
    parser.add_argument("--database", type=Path, default=database_path())
    parser.add_argument("--output", type=Path)
    parser.add_argument("--require-production-stable", action="store_true")
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve(strict=True)
    config_path = args.config if args.config.is_absolute() else workspace / args.config
    report = audit_framework_v1_closure(
        json.loads(config_path.read_text(encoding="utf-8")),
        args.database,
        workspace=workspace,
    )
    if args.output is not None:
        output = args.output if args.output.is_absolute() else workspace / args.output
        atomic_write_json(output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    if report["status"] == "FAIL":
        return 1
    if args.require_production_stable and report["decision"] != "PRODUCTION_STABLE":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
