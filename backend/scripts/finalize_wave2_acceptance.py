"""Fail-closed final acceptance document for Production Ramp Wave 2."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(path)
    return value


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, default=root)
    parser.add_argument("--output", type=Path, default=root / "Docs/PRODUCTION_WAVE_2_ACCEPTANCE_2026-08-12.json")
    args = parser.parse_args()
    workspace = args.workspace.resolve(strict=True)
    admission = _load(workspace / "Docs/PRODUCTION_WAVE_2_ADMISSION_2026-08-12.json")
    execution = _load(workspace / "data/acceptance/production-wave-2-execution.json")
    verification = _load(workspace / "data/acceptance/wave2-technical-verifications.json")
    retry = _load(workspace / "data/acceptance/wave2-retry-acceptance.json")
    inbox = _load(workspace / "data/acceptance/wave2-review-projection.json")
    integrity = _load(workspace / "data/acceptance/wave2-integrity-audit.json")
    metrics = _load(workspace / "data/acceptance/wave1-wave2-metrics.json")
    checks = {
        "admission_lock": admission.get("status") == "WAVE_2_PREFLIGHT_PASS" and len(admission.get("candidates", [])) == 5,
        "execution": execution.get("status") == "PASS" and len(execution.get("cases", [])) == 5,
        "technical_verifications": verification.get("status") == "PASS" and len(verification.get("results", [])) == 5,
        "retry_acceptance": retry.get("status") == "PASS" and retry.get("invariants", {}).get("duplicate_final_candidates") == 0,
        "review_inbox": inbox.get("status") == "PASS" and inbox.get("wave2_pending") == 5 and inbox.get("reconciliation", {}).get("technical_status_pass") is True,
        "integrity": integrity.get("status") == "PASS" and integrity.get("failures", {}).get("count") == 0 and integrity.get("artifact_store", {}).get("orphan_blobs") == 0,
        "authority": execution.get("human_decisions_written") is False and execution.get("commercial_release_authorized") is False,
        "gpu": execution.get("gpu_used") is False and verification.get("gpu_used") is False and retry.get("gpu_used") is False,
        "core_changes": metrics.get("strategic_metric", {}).get("core_changes_required") == 0,
        "commercial_release": metrics.get("authority", {}).get("commercial_releases") == 0,
    }
    passed = all(checks.values())
    acceptance = {
        "schema": "forja-production-wave-acceptance/1",
        "wave_id": "production-ramp-wave-2",
        "gate": "WAVE_2_PASS" if passed else "WAVE_2_PARTIAL",
        "status": "PASS" if passed else "FAIL",
        "created_iso": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
        "scope": {
            "designs": ["ICE-002", "BAY-003", "OAK-003", "RAY-002", "ELM-005"],
            "frontier": "Review Inbox",
            "review_pending": 5,
            "gpu_used": False,
            "gpu_note": "No GPU/provider generation was authorized or started; all five sources used the hash-locked imported CPU path.",
            "human_authority_touched": False,
            "commercial_release": 0,
            "supplier": 0,
            "publication": 0,
            "core_changes_required": 0,
        },
        "evidence": {
            "admission": "Docs/PRODUCTION_WAVE_2_ADMISSION_2026-08-12.json",
            "execution": "data/acceptance/production-wave-2-execution.json",
            "technical_verifications": "data/acceptance/wave2-technical-verifications.json",
            "retry": "data/acceptance/wave2-retry-acceptance.json",
            "review_projection": "data/acceptance/wave2-review-projection.json",
            "integrity": "data/acceptance/wave2-integrity-audit.json",
            "metrics": "data/acceptance/wave1-wave2-metrics.json",
            "kimi": {"reviewer": "Kimi Code 0.34.0", "verdict": "KIMI_WAVE2_GATE PASS"},
        },
        "next_step": "Wave 3 admission: select and lock ten additional diverse designs; obtain explicit GPU approval before any native/provider generation. Do not declare Production Stable.",
    }
    args.output.resolve().parent.mkdir(parents=True, exist_ok=True)
    args.output.resolve().write_text(json.dumps(acceptance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(acceptance, ensure_ascii=False, sort_keys=True))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
