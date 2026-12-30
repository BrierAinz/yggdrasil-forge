from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.application.apparel.recipe import apparel_v1_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.persistence.database import Database
from scripts.report_production_metrics import (
    ProductionMetricsError,
    design_metrics,
    wave_metrics,
)


def _fixture(tmp_path: Path) -> tuple[Path, str]:
    database_path = tmp_path / "forja.sqlite3"
    runtime = PipelineRuntime(Database(database_path))
    runtime.initialize()
    run, _ = runtime.engine.create_run(
        apparel_v1_recipe(),
        {
            "apparel_spec": {
                "project_id": "project",
                "collection_id": "collection",
                "design_id": "DES-001",
                "version": 1,
                "approved_source_sha256": "a" * 64,
            },
            "external_source": {"sha256": "a" * 64},
        },
        force=True,
    )
    run_id = str(run["run_id"])
    with runtime.database.transaction() as connection:
        connection.execute(
            "UPDATE pipeline_runs SET created_iso = ?, updated_iso = ? WHERE run_id = ?",
            ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00", run_id),
        )
        connection.execute(
            "INSERT INTO pipeline_stage_runs(run_id, stage_id, operator_name, "
            "operator_version, attempt, status, inputs_json, outputs_json, started_iso, "
            "finished_iso) VALUES (?, 'review', 'fixture', '1', 1, 'completed', '{}', "
            "'{}', ?, ?)",
            (run_id, "2026-01-01T00:00:05+00:00", "2026-01-01T00:00:10+00:00"),
        )
        stage_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
        connection.execute(
            "INSERT INTO artifacts(digest, algorithm, size_bytes, media_type, extension, "
            "relative_path, kind, metadata_json, created_iso, last_accessed_iso) VALUES "
            "(?, 'sha256', 100, 'image/png', '.png', 'fixture/review.png', 'review', "
            "'{}', ?, ?)",
            ("b" * 64, "2026-01-01T00:00:10+00:00", "2026-01-01T00:00:10+00:00"),
        )
        connection.execute(
            "INSERT INTO pipeline_stage_artifacts(stage_run_id, artifact_digest, role, "
            "workspace_relative_path, created_iso) VALUES (?, ?, 'review_board', "
            "'review.png', ?)",
            (stage_id, "b" * 64, "2026-01-01T00:00:10+00:00"),
        )
        connection.execute(
            "INSERT INTO pipeline_events(run_id, event_type, payload_json, created_iso) "
            "VALUES (?, 'run_recovered', '{}', ?), (?, 'cancel_requested', '{}', ?)",
            (
                run_id,
                "2026-01-01T00:00:02+00:00",
                run_id,
                "2026-01-01T00:00:03+00:00",
            ),
        )
        connection.execute(
            "INSERT INTO apparel_projects(project_id, name, created_iso, updated_iso) "
            "VALUES ('project', 'Project', ?, ?)",
            ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
        )
        connection.execute(
            "INSERT INTO apparel_collections(project_id, collection_id, name, created_iso) "
            "VALUES ('project', 'collection', 'Collection', ?)",
            ("2026-01-01T00:00:00+00:00",),
        )
        connection.execute(
            "INSERT INTO apparel_designs(project_id, design_id, version, collection_id, "
            "name, fingerprint, spec_json, created_iso) VALUES "
            "('project', 'DES-001', 1, 'collection', 'Design', 'fixture-fingerprint', '{}', ?)",
            ("2026-01-01T00:00:00+00:00",),
        )
        connection.execute(
            "INSERT INTO apparel_approvals(approval_id, project_id, design_id, "
            "design_version, gate_name, decision, authority, evidence_json, created_iso, "
            "actor_type, assurance_level, attestation_provider) VALUES "
            "('approval', 'project', 'DES-001', 1, 'reviewer_art_approved', 'approved', "
            "'reviewer', '{}', ?, 'human', 'verified', 'local_relay')",
            ("2026-01-01T00:00:20+00:00",),
        )
        connection.execute(
            "INSERT INTO provider_executions(execution_id, provider_name, operation, status, "
            "request_json, response_json, workspace_rel, created_iso, started_iso, "
            "finished_iso) SELECT 'provider', 'fixture', 'test', 'failed', '{}', '{}', "
            "workspace_rel, ?, ?, ? FROM pipeline_runs WHERE run_id = ?",
            (
                "2026-01-01T00:00:01+00:00",
                "2026-01-01T00:00:01+00:00",
                "2026-01-01T00:00:02+00:00",
                run_id,
            ),
        )
        connection.execute(
            "INSERT INTO generation_jobs(job_id, kind, source, status, workflow_json, "
            "metadata_json, timeout_seconds, attempt, cancel_requested, created_iso, "
            "updated_iso, started_iso, finished_iso) VALUES "
            "('generation', 'comfyui_workflow', 'fixture', 'failed', '{}', ?, 30, 2, 1, "
            "?, ?, ?, ?)",
            (
                json.dumps(
                    {
                        "group_id": run_id,
                        "generation_cost": 0.25,
                        "generation_cost_currency": "USD",
                    }
                ),
                "2026-01-01T00:00:01+00:00",
                "2026-01-01T00:00:08+00:00",
                "2026-01-01T00:00:03+00:00",
                "2026-01-01T00:00:08+00:00",
            ),
        )
        connection.execute(
            "INSERT INTO generation_job_events(job_id, event_type, payload_json, created_iso) "
            "VALUES ('generation', 'job_recovered', '{}', ?)",
            ("2026-01-01T00:00:04+00:00",),
        )
    return database_path, run_id


def test_design_metrics_projects_only_persisted_evidence(tmp_path: Path) -> None:
    database, run_id = _fixture(tmp_path)
    report = design_metrics(
        database, project_id="project", design_id="DES-001", version=1
    )

    assert report["identity"]["apparel_run_id"] == run_id
    assert report["identity"]["source_sha256"] == "a" * 64
    assert report["metrics"] == {
        "time_to_first_candidate": None,
        "time_to_review": 10.0,
        "candidate_count": 0,
        "native_candidate_count": 0,
        "imported_candidate_count": 0,
        "retry_count": 1,
        "provider_failures": 2,
        "qa_failures": 0,
        "cancellations": 2,
        "recovery_count": 2,
        "human_review_time": 10.0,
        "artifact_count": 1,
        "artifact_bytes": 100,
        "gpu_time": 5.0,
        "generation_cost": 0.25,
        "generation_cost_currency": "USD",
        "designs_without_core_changes": None,
    }
    assert report["quality"]["human_review_time"] == "exact_verified_local_relay"
    assert report["quality"]["designs_without_core_changes"] == "unavailable"
    assert report["authority"]["human_decisions_written"] is False


def test_wave_metrics_verifies_persisted_source_identity(tmp_path: Path) -> None:
    database, _ = _fixture(tmp_path)
    before = database.read_bytes()
    config = {
        "wave_id": "wave",
        "cases": [
            {
                "case": "A",
                "project_id": "project",
                "design_id": "DES-001",
                "design_version": 1,
                "asset_sha256": "a" * 64,
            }
        ],
    }
    report = wave_metrics(database, config)
    assert report["status"] == "MEASUREMENT_READY"
    assert report["design_count"] == 1
    assert report["authority"] == {
        "human_decisions_written": False,
        "commercial_release_authorized": False,
        "gpu_used_by_report": False,
    }
    assert report["designs"][0]["authority"] == {
        "human_decisions_written": False,
        "commercial_release_authorized": False,
        "gpu_used_by_report": False,
    }
    assert database.read_bytes() == before

    config["cases"][0]["asset_sha256"] = "c" * 64
    with pytest.raises(ProductionMetricsError, match="source hash differs"):
        wave_metrics(database, config)
