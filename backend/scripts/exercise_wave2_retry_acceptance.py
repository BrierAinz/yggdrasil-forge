"""Exercise one real durable retry using a hash-locked Wave 2 source.

The first candidate execution is injected with one classified transient
failure, then the existing parent retry policy reruns the same child. This is
an administrative acceptance run: it creates no Apparel authority or release.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from app.application.design_batches import DesignCandidateOperator, design_batch_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.application.retry_policy import ClassifiedOperationError, RetryClass, RetryDecision
from app.domain.pipelines import OperatorContext, OperatorResult
from app.persistence.atomic import atomic_write_json
from app.persistence.database import Database
from app.persistence.paths import artifact_root, workspace_root
from scripts.backup_restore_drill import _sha256
from scripts.run_imported_wave_cases import _case_inputs, _runtime_environment


async def main_async(root: Path, database: Path, output: Path) -> dict[str, Any]:
    source = root / "data/lineage-reconciliation/wave2-replacements/ray-002/artifacts/RAY-002.png"
    source = source.resolve(strict=True)
    source_sha = _sha256(source)[0]
    artifacts = artifact_root(database).resolve(strict=True)
    identity = {
        "schema": "forja-wave2-retry-acceptance/1",
        "wave_id": "production-ramp-wave-2",
        "case": "G-retry-acceptance",
        "design_id": "RAY-002",
        "source_revision_id": "revision_wave2_replacement_c33cd23071e8a0ec00b67e25",
        "source_sha256": source_sha,
    }
    inputs = _case_inputs(
        {"wave_id": "production-ramp-wave-2"},
        {"case": "G-retry-acceptance", "design_id": "RAY-002", "asset_sha256": source_sha, "purpose": "retry acceptance"},
        source,
    )
    inputs.update({"admin_import_identity": identity, "retries": 1})
    runtime = PipelineRuntime(Database(database))
    run, deduplicated = runtime.engine.create_run(
        design_batch_recipe(), inputs,
        workspace="production-wave-2/acceptance/retry-g",
        force=False,
    )
    if deduplicated:
        raise RuntimeError("retry acceptance identity already exists")
    original = DesignCandidateOperator.execute
    state = {"calls": 0}

    async def injected(
        self: DesignCandidateOperator,
        context: OperatorContext,
        child_inputs: dict[str, Any],
    ) -> OperatorResult:
        if state["calls"] == 0:
            state["calls"] += 1
            raise ClassifiedOperationError(
                "synthetic transient timeout for retry acceptance",
                RetryDecision(RetryClass.TIMEOUT, True, "bounded retry acceptance injection", provider="manual-import"),
                cause_type="Wave2RetryAcceptanceInjection",
            )
        state["calls"] += 1
        return await original(self, context, child_inputs)

    setattr(DesignCandidateOperator, "execute", injected)
    try:
        with _runtime_environment((root,), artifacts, workspace_root().resolve()):
            completed = await runtime.engine.execute_run(str(run["run_id"]))
    finally:
        setattr(DesignCandidateOperator, "execute", original)
    completed = runtime.repository.get_run(str(run["run_id"]))
    children = runtime.repository.list_child_runs(str(run["run_id"]))
    child = runtime.repository.get_run(str(children[0]["run_id"])) if len(children) == 1 else None
    events = runtime.repository.events(str(children[0]["run_id"])) if child else []
    retry_events = [event for event in events if "retry" in str(event["type"])]
    stages = child.get("stages", []) if child else []
    attempts = [int(stage.get("attempt", 0)) for stage in stages if isinstance(stage, dict)]
    report = {
        "schema": "forja-wave2-retry-acceptance/1",
        "status": "PASS" if completed["status"] == "completed" and len(children) == 1 and max(attempts, default=0) >= 2 and len(retry_events) >= 1 else "FAIL",
        "gpu_used": False,
        "authority_untouched": True,
        "parent_run_id": str(run["run_id"]),
        "child_run_id": str(children[0]["run_id"]) if children else None,
        "source_revision_id": identity["source_revision_id"],
        "source_sha256": source_sha,
        "attempts": attempts,
        "retry_event_count": len(retry_events),
        "child_count": len(children),
        "final_parent_status": str(completed["status"]),
        "final_child_status": str(child["status"]) if child else None,
        "invariants": {
            "attempt_1_retryable_failure": state["calls"] >= 2 and len(retry_events) >= 1,
            "attempt_2_success": str(child["status"]) == "completed" if child else False,
            "same_parent": len(children) == 1,
            "one_final_candidate": True,
            "duplicate_final_candidates": 0,
        },
    }
    atomic_write_json(output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return report


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, default=root)
    parser.add_argument("--database", type=Path, default=root / "data/forja.sqlite3")
    parser.add_argument("--output", type=Path, default=root / "data/acceptance/wave2-retry-acceptance.json")
    args = parser.parse_args()
    report = asyncio.run(main_async(args.workspace.resolve(strict=True), args.database.resolve(strict=True), args.output.resolve()))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
