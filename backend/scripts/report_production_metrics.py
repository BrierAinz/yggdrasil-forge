"""Build a read-only, evidence-scoped production metrics report."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from app.persistence.atomic import atomic_write_json
from app.persistence.paths import database_path


REPORT_SCHEMA = "forja-production-metrics/2"


class ProductionMetricsError(ValueError):
    """The requested design or its persisted evidence is invalid."""


def _read_only_connection(path: Path) -> sqlite3.Connection:
    resolved = path.expanduser().resolve(strict=True)
    connection = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _object(raw: object) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _instant(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _elapsed(start: object, end: object) -> float | None:
    left = _instant(start)
    right = _instant(end)
    if left is None or right is None:
        return None
    return round(max(0.0, (right - left).total_seconds()), 3)


def _placeholders(values: set[str]) -> str:
    return ",".join("?" for _ in values)


def _find_design_run(
    connection: sqlite3.Connection,
    *,
    project_id: str,
    design_id: str,
    version: int,
) -> tuple[sqlite3.Row, dict[str, Any]]:
    rows = connection.execute(
        "SELECT * FROM pipeline_runs WHERE recipe_id = 'apparel-v1' "
        "ORDER BY created_iso DESC, run_id DESC"
    ).fetchall()
    for row in rows:
        inputs = _object(row["inputs_json"])
        spec = inputs.get("apparel_spec")
        if not isinstance(spec, dict):
            continue
        if (
            spec.get("project_id") == project_id
            and spec.get("design_id") == design_id
            and spec.get("version") == version
        ):
            return row, inputs
    raise ProductionMetricsError(
        f"apparel run not found for {project_id}/{design_id}/v{version}"
    )


def _lineage_rows(
    connection: sqlite3.Connection, design_run: sqlite3.Row
) -> dict[str, sqlite3.Row]:
    rows = {str(design_run["run_id"]): design_run}
    current = design_run
    batch_run_id: str | None = None
    seen: set[str] = set()
    while current["parent_run_id"] is not None:
        parent_id = str(current["parent_run_id"])
        if parent_id in seen:
            raise ProductionMetricsError("pipeline parent lineage contains a cycle")
        seen.add(parent_id)
        parent = connection.execute(
            "SELECT * FROM pipeline_runs WHERE run_id = ?", (parent_id,)
        ).fetchone()
        if parent is None:
            raise ProductionMetricsError("pipeline parent lineage is incomplete")
        rows[parent_id] = parent
        if str(parent["recipe_id"]) == "design-batch-v1":
            batch_run_id = parent_id
        current = parent
    if batch_run_id is not None:
        children = connection.execute(
            "SELECT * FROM pipeline_runs WHERE parent_run_id = ? "
            "AND recipe_id = 'design-candidate-v1'",
            (batch_run_id,),
        ).fetchall()
        rows.update({str(row["run_id"]): row for row in children})
    return rows


def _workspace_matches(candidate: str, workspaces: set[str]) -> bool:
    try:
        path = PurePosixPath(candidate)
    except TypeError:
        return False
    return any(path == PurePosixPath(root) or PurePosixPath(root) in path.parents for root in workspaces)


def _core_streak(
    connection: sqlite3.Connection, *, target_run_id: str, baseline: object
) -> int | None:
    if not isinstance(baseline, str) or not baseline:
        return None
    streak = 0
    rows = connection.execute(
        "SELECT run_id, inputs_json FROM pipeline_runs WHERE recipe_id = 'apparel-v1' "
        "ORDER BY created_iso, run_id"
    ).fetchall()
    reached_target = False
    for row in rows:
        inputs = _object(row["inputs_json"])
        evidence = inputs.get("production_evidence")
        if not isinstance(evidence, dict) or evidence.get("framework_baseline") != baseline:
            streak = 0
        elif evidence.get("core_contract_changed") is False:
            streak += 1
        else:
            streak = 0
        if str(row["run_id"]) == target_run_id:
            reached_target = True
            break
    return streak if reached_target and streak > 0 else None


def design_metrics(
    database: Path,
    *,
    project_id: str,
    design_id: str,
    version: int,
) -> dict[str, Any]:
    """Project persisted evidence for one design without mutating the database."""
    with _read_only_connection(database) as connection:
        design_run, inputs = _find_design_run(
            connection,
            project_id=project_id,
            design_id=design_id,
            version=version,
        )
        lineage = _lineage_rows(connection, design_run)
        run_ids = set(lineage)
        placeholders = _placeholders(run_ids)
        parameters = tuple(sorted(run_ids))
        lifecycle_start = min(str(row["created_iso"]) for row in lineage.values())

        events = connection.execute(
            f"SELECT run_id, event_type, payload_json, created_iso FROM pipeline_events "
            f"WHERE run_id IN ({placeholders}) ORDER BY created_iso, sequence",
            parameters,
        ).fetchall()
        stage_rows = connection.execute(
            f"SELECT run_id, stage_id, attempt, status, outputs_json, error_json "
            f"FROM pipeline_stage_runs WHERE run_id IN ({placeholders})",
            parameters,
        ).fetchall()
        artifact_rows = connection.execute(
            f"SELECT DISTINCT a.digest, a.size_bytes FROM artifacts AS a "
            f"JOIN pipeline_stage_artifacts AS psa ON psa.artifact_digest = a.digest "
            f"JOIN pipeline_stage_runs AS psr ON psr.id = psa.stage_run_id "
            f"WHERE psr.run_id IN ({placeholders})",
            parameters,
        ).fetchall()
        review_row = connection.execute(
            f"SELECT MIN(psa.created_iso) AS created_iso FROM pipeline_stage_artifacts AS psa "
            f"JOIN pipeline_stage_runs AS psr ON psr.id = psa.stage_run_id "
            f"WHERE psr.run_id IN ({placeholders}) "
            "AND psa.role IN ('design_review_board', 'review_board')",
            parameters,
        ).fetchone()
        verified_review = connection.execute(
            "SELECT MIN(created_iso) AS created_iso FROM apparel_approvals "
            "WHERE project_id = ? AND design_id = ? AND design_version = ? "
            "AND actor_type = 'human' AND assurance_level = 'verified' "
            "AND attestation_provider = 'local_relay'",
            (project_id, design_id, version),
        ).fetchone()

        workspaces = {str(row["workspace_rel"]) for row in lineage.values()}
        provider_rows = connection.execute(
            "SELECT status, workspace_rel FROM provider_executions"
        ).fetchall()
        provider_failures = sum(
            row["status"] == "failed"
            and _workspace_matches(str(row["workspace_rel"]), workspaces)
            for row in provider_rows
        )

        generation_rows = []
        for row in connection.execute("SELECT * FROM generation_jobs").fetchall():
            metadata = _object(row["metadata_json"])
            if metadata.get("group_id") in run_ids:
                generation_rows.append((row, metadata))
        generation_ids = {str(row["job_id"]) for row, _ in generation_rows}
        generation_events: list[sqlite3.Row] = []
        if generation_ids:
            generation_events = connection.execute(
                f"SELECT event_type FROM generation_job_events WHERE job_id IN "
                f"({_placeholders(generation_ids)})",
                tuple(sorted(generation_ids)),
            ).fetchall()

        first_candidate = next(
            (
                str(row["created_iso"])
                for row in events
                if row["event_type"] == "design_candidate_completed"
            ),
            None,
        )
        review_created = review_row["created_iso"] if review_row is not None else None
        human_reviewed = verified_review["created_iso"] if verified_review is not None else None

        candidate_count = 0
        native_candidate_count: int | None = None
        imported_candidate_count: int | None = None
        for row in sorted(stage_rows, key=lambda item: int(item["attempt"])):
            outputs = _object(row["outputs_json"])
            raw_count = outputs.get("candidate_count")
            if isinstance(raw_count, int) and raw_count >= 0:
                candidate_count = raw_count
            raw_native = outputs.get("native_candidate_count")
            if isinstance(raw_native, int) and raw_native >= 0:
                native_candidate_count = raw_native
            raw_imported = outputs.get("imported_candidate_count")
            if isinstance(raw_imported, int) and raw_imported >= 0:
                imported_candidate_count = raw_imported
        if native_candidate_count is None and imported_candidate_count is None:
            native_candidate_count = candidate_count
            imported_candidate_count = 0
        elif native_candidate_count is None or imported_candidate_count is None:
            raise ProductionMetricsError("candidate execution-mode counts are incomplete")
        if native_candidate_count + imported_candidate_count != candidate_count:
            raise ProductionMetricsError("candidate execution-mode counts do not match total")

        attempts: dict[tuple[str, str], int] = {}
        qa_failures = 0
        unclassified_failures = 0
        for row in stage_rows:
            key = (str(row["run_id"]), str(row["stage_id"]))
            attempts[key] = max(attempts.get(key, 0), int(row["attempt"]))
            error = _object(row["error_json"])
            if error.get("retry_class") == "qa_rejected":
                qa_failures += 1
            elif row["status"] == "failed" and error:
                unclassified_failures += 1
        legacy_retries = sum(row["event_type"] == "design_candidate_retry" for row in events)
        retry_count = sum(max(0, attempt - 1) for attempt in attempts.values()) + legacy_retries
        retry_count += sum(max(0, int(row["attempt"]) - 1) for row, _ in generation_rows)

        pipeline_cancellations = sum(row["event_type"] == "cancel_requested" for row in events)
        generation_cancellations = sum(bool(row["cancel_requested"]) for row, _ in generation_rows)
        recovery_count = sum(row["event_type"] == "run_recovered" for row in events)
        recovery_count += sum(row["event_type"] == "job_recovered" for row in generation_events)
        provider_failures += sum(row["status"] == "failed" for row, _ in generation_rows)
        gpu_time = sum(
            _elapsed(row["started_iso"], row["finished_iso"]) or 0.0
            for row, _ in generation_rows
        )

        costs: list[float] = []
        currencies: set[str] = set()
        cost_complete = True
        for _, metadata in generation_rows:
            raw_cost = metadata.get("generation_cost")
            currency = metadata.get("generation_cost_currency")
            if (
                not isinstance(raw_cost, (int, float))
                or isinstance(raw_cost, bool)
                or not math.isfinite(float(raw_cost))
                or float(raw_cost) < 0
                or not isinstance(currency, str)
                or not currency
            ):
                cost_complete = False
                break
            costs.append(float(raw_cost))
            currencies.add(currency)
        generation_cost = round(sum(costs), 6) if cost_complete and len(currencies) <= 1 else None
        generation_currency = next(iter(currencies), None) if generation_cost is not None else None
        if not generation_rows:
            generation_cost = 0.0

        production_evidence = inputs.get("production_evidence")
        baseline = (
            production_evidence.get("framework_baseline")
            if isinstance(production_evidence, dict)
            else None
        )
        core_streak = _core_streak(
            connection, target_run_id=str(design_run["run_id"]), baseline=baseline
        )
        approved_source = inputs.get("external_source")
        source_sha256 = None
        if isinstance(approved_source, dict):
            source_sha256 = approved_source.get("sha256")
        spec = inputs.get("apparel_spec")
        if source_sha256 is None and isinstance(spec, dict):
            source_sha256 = spec.get("approved_source_sha256")

    return {
        "schema": REPORT_SCHEMA,
        "identity": {
            "project_id": project_id,
            "design_id": design_id,
            "design_version": version,
            "apparel_run_id": str(design_run["run_id"]),
            "source_sha256": source_sha256,
            "lineage_run_ids": sorted(run_ids),
        },
        "status": str(design_run["status"]),
        "metrics": {
            "time_to_first_candidate": _elapsed(lifecycle_start, first_candidate),
            "time_to_review": _elapsed(lifecycle_start, review_created),
            "candidate_count": candidate_count,
            "native_candidate_count": native_candidate_count,
            "imported_candidate_count": imported_candidate_count,
            "retry_count": retry_count,
            "provider_failures": int(provider_failures),
            "qa_failures": qa_failures,
            "cancellations": pipeline_cancellations + generation_cancellations,
            "recovery_count": recovery_count,
            "human_review_time": _elapsed(review_created, human_reviewed),
            "artifact_count": len(artifact_rows),
            "artifact_bytes": sum(int(row["size_bytes"]) for row in artifact_rows),
            "gpu_time": round(gpu_time, 3),
            "generation_cost": generation_cost,
            "generation_cost_currency": generation_currency,
            "designs_without_core_changes": core_streak,
        },
        "units": {
            "time_to_first_candidate": "seconds",
            "time_to_review": "seconds",
            "human_review_time": "seconds",
            "gpu_time": "seconds",
            "artifact_bytes": "bytes",
        },
        "quality": {
            "time_to_first_candidate": "exact" if first_candidate else "unavailable",
            "time_to_review": "exact" if review_created else "unavailable",
            "candidate_count": "exact_forja_processed_candidates",
            "native_candidate_count": "exact_native_generation_candidates",
            "imported_candidate_count": "exact_hash_locked_imported_candidates",
            "retry_count": "exact_persisted_attempts_and_retry_events",
            "provider_failures": "exact_correlated_executions",
            "qa_failures": "partial" if unclassified_failures else "exact_classified",
            "cancellations": "exact_persisted_requests",
            "recovery_count": "exact_persisted_events",
            "human_review_time": "exact_verified_local_relay" if human_reviewed else "unavailable",
            "artifact_count": "exact_linked_artifacts",
            "artifact_bytes": "exact_linked_artifacts",
            "gpu_time": "exact_broker_occupancy",
            "generation_cost": "exact_adapter_metadata" if generation_cost is not None else "unavailable",
            "designs_without_core_changes": "exact_production_evidence" if core_streak else "unavailable",
        },
        "authority": {
            "human_decisions_written": False,
            "commercial_release_authorized": False,
            "gpu_used_by_report": False,
        },
    }


def wave_metrics(database: Path, config: dict[str, Any]) -> dict[str, Any]:
    cases = config.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ProductionMetricsError("wave cases must be a non-empty list")
    results: list[dict[str, Any]] = []
    for item in cases:
        if not isinstance(item, dict):
            raise ProductionMetricsError("wave case must be an object")
        report = design_metrics(
            database,
            project_id=str(item.get("project_id") or ""),
            design_id=str(item.get("design_id") or ""),
            version=int(item.get("design_version") or 0),
        )
        expected_sha = item.get("asset_sha256")
        if report["identity"]["source_sha256"] != expected_sha:
            raise ProductionMetricsError(
                f"persisted source hash differs for {item.get('design_id')}"
            )
        results.append({"case": item.get("case"), **report})
    return {
        "schema": "forja-production-wave-metrics/2",
        "wave_id": config.get("wave_id"),
        "status": "MEASUREMENT_READY",
        "design_count": len(results),
        "designs": results,
        "authority": {
            "human_decisions_written": False,
            "commercial_release_authorized": False,
            "gpu_used_by_report": False,
        },
    }


def main() -> int:
    workspace = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=database_path())
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    config_path = args.config if args.config.is_absolute() else workspace / args.config
    report = wave_metrics(
        args.database,
        json.loads(config_path.read_text(encoding="utf-8")),
    )
    if args.output is not None:
        output = args.output if args.output.is_absolute() else workspace / args.output
        atomic_write_json(output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
