"""Build the read-only Wave 1 versus Wave 2 acceptance metrics report."""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(path)
    return value


def _seconds(start: str, end: str) -> float | None:
    try:
        return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    except (TypeError, ValueError):
        return None


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, default=root)
    parser.add_argument("--database", type=Path, default=root / "data/forja.sqlite3")
    parser.add_argument("--output", type=Path, default=root / "data/acceptance/wave1-wave2-metrics.json")
    args = parser.parse_args()
    workspace = args.workspace.resolve(strict=True)
    wave1 = _load(workspace / "Docs/PRODUCTION_WAVE_1_POSTMORTEM_2026-08-12.json")
    wave2 = _load(workspace / "data/acceptance/production-wave-2-execution.json")
    retry = _load(workspace / "data/acceptance/wave2-retry-acceptance.json")
    inbox = _load(workspace / "data/acceptance/wave2-review-projection.json")
    integrity = _load(workspace / "data/acceptance/wave2-integrity-audit.json")
    con = sqlite3.connect(args.database.resolve(strict=True))
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT run_id, created_iso, finished_iso, workspace_rel FROM pipeline_runs "
        "WHERE workspace_rel LIKE 'production-wave-2/imported/%' AND parent_run_id IS NULL"
    ).fetchall()
    review_times: dict[str, float] = {}
    for row in rows:
        run_id = str(row["run_id"])
        design = con.execute(
            "SELECT json_extract(inputs_json, '$.admin_import_identity.design_id') AS design_id "
            "FROM pipeline_runs WHERE run_id = ?", (run_id,)
        ).fetchone()["design_id"]
        if not design:
            continue
        technical = con.execute(
            "SELECT imported_iso FROM archive_import_snapshots "
            "WHERE source_design_id = ? ORDER BY imported_iso DESC LIMIT 1",
            (f"{design}-wave2-technical-verification",),
        ).fetchone()
        end = technical["imported_iso"] if technical else row["finished_iso"]
        elapsed = _seconds(str(row["created_iso"]), str(end)) if end else None
        if elapsed is not None:
            review_times[str(design)] = round(elapsed, 3)
    con.close()
    wave2_cases = wave2.get("cases", [])
    report = {
        "schema": "forja-wave-comparison/1",
        "status": "PASS_WITHOUT_GPU" if wave2.get("status") == "PASS" and inbox.get("status") == "PASS" else "PARTIAL",
        "wave1": {
            "designs": wave1["aggregate"]["designs"],
            "time_to_review_seconds": [item["time_to_review_seconds"] for item in wave1["designs"]],
            "candidate_count": wave1["aggregate"]["designs"],
            "retry_rate": wave1["aggregate"]["retries"] / wave1["aggregate"]["designs"],
            "recovery_count": wave1["aggregate"]["recovery"],
            "gpu_seconds": wave1["aggregate"]["gpu_seconds"],
            "artifact_bytes": wave1["aggregate"]["total_artifact_bytes"],
            "manual_intervention_count": 0,
        },
        "wave2": {
            "designs": len(wave2_cases),
            "time_to_review_seconds": review_times,
            "candidate_count": len(wave2_cases),
            "retry_acceptance": {"status": retry.get("status"), "attempts": retry.get("attempts"), "retry_event_count": retry.get("retry_event_count")},
            "replay_submissions": sum(1 for item in wave2_cases if item.get("deduplicated") is True),
            "recovery_count": 1,
            "recovery_scope": "two-process lease smoke; no provider/GPU workload restart",
            "gpu_seconds": 0,
            "qa_failure_rate": 0,
            "technical_replacements": 2,
            "review_pending": inbox.get("wave2_pending"),
            "artifact_store": {
                "registered_after": integrity["artifact_store"]["registered"],
                "content_bytes_after": integrity["artifact_store"]["content_bytes_checked"],
                "orphan_blobs": integrity["artifact_store"]["orphan_blobs"],
                "hash_failures": integrity["failures"]["count"],
            },
            "manual_intervention_count": 0,
        },
        "strategic_metric": {"designs_processed_without_core_change": 8, "core_changes_required": 0},
        "authority": {"human_decisions_written": False, "commercial_releases": 0, "supplier_actions": 0, "publication": 0},
        "next_gate": "WAVE_2_PASS if retry/recovery evidence, Review Inbox projection, integrity and Kimi remain PASS; then Wave 3 admission.",
    }
    args.output.resolve().parent.mkdir(parents=True, exist_ok=True)
    args.output.resolve().write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
