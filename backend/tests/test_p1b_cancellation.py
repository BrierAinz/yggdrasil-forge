from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.application.design_batches import DesignCandidateOperator, design_batch_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.application.retry_policy import RetryClass, classify_retry
from app.domain.providers import ProviderTransientError


class _BlockingBroker:
    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.cancelled: list[str] = []

    def get_job(self, prompt_id: str) -> dict[str, Any]:
        return self.jobs[prompt_id]

    async def wait_result(self, prompt_id: str, timeout: float | None = None) -> dict[str, Any]:
        raise AssertionError("blocking broker must be cancelled before completion")

    async def cancel(self, prompt_id: str) -> dict[str, Any]:
        self.cancelled.append(prompt_id)
        job = self.jobs[prompt_id]
        job["status"] = "cancelled"
        return job


class _BlockingGenerationEngine:
    def __init__(self) -> None:
        self.broker = _BlockingBroker()
        self.submitted = asyncio.Event()

    def _generation_broker(self) -> _BlockingBroker:
        return self.broker

    async def generate(self, **_kwargs: Any) -> str:
        prompt_id = "blocking-job"
        self.broker.jobs[prompt_id] = {
            "job_id": prompt_id,
            "status": "submitted",
            "error": None,
        }
        self.submitted.set()
        return prompt_id


def _inputs() -> dict[str, Any]:
    return {
        "brief": "original frost wolf insignia",
        "count": 1,
        "product": "black t-shirt",
        "directions": ["bold emblem"],
        "retries": 3,
        "timeout_per_design": 30.0,
        "target_width_px": 240,
        "target_height_px": 300,
        "dpi": 100,
        "artwork_maximum_cm": 6.0,
    }


@pytest.mark.asyncio
async def test_parent_cancel_hard_cancels_owned_comfy_job_and_cancels_child_and_parent(
    tmp_path: Path,
) -> None:
    from app.persistence.database import Database

    runtime = PipelineRuntime(Database(tmp_path / "runtime.sqlite3"))
    blocking = _BlockingGenerationEngine()
    candidate_operator = runtime.operators.get("design_candidate_produce", "2")
    assert isinstance(candidate_operator, DesignCandidateOperator)
    candidate_operator.engine = blocking  # type: ignore[assignment]
    parent, _ = runtime.engine.create_run(
        design_batch_recipe(),
        _inputs(),
        workspace="batches/cancel",
        force=True,
    )
    parent_id = str(parent["run_id"])

    execution = asyncio.create_task(runtime.engine.execute_run(parent_id))
    await asyncio.wait_for(blocking.submitted.wait(), timeout=2.0)
    runtime.engine.cancel(parent_id)
    result = await asyncio.wait_for(execution, timeout=3.0)

    assert result["status"] == "cancelled"
    assert result["stages"][0]["status"] == "cancelled"
    assert result["error"]["retry_class"] == "cancelled"
    assert result["error"]["hard_cancel"] is True
    children = runtime.repository.list_child_runs(parent_id)
    assert len(children) == 1
    child = runtime.repository.get_run(str(children[0]["run_id"]))
    assert child["status"] == "cancelled"
    assert child["stages"][0]["status"] == "cancelled"
    assert child["error"]["retry_class"] == "cancelled"
    assert child["error"]["hard_cancel"] is True
    assert blocking.broker.cancelled == ["blocking-job"]
    child_events = runtime.repository.events(str(child["run_id"]))
    assert any(
        event["type"] == "design_candidate_hard_cancel_requested"
        and event["payload"]["provider"] == "comfyui"
        for event in child_events
    )


def test_retry_taxonomy_marks_hard_cancel_only_for_provider_that_supports_it() -> None:
    comfy = classify_retry(
        ProviderTransientError("offline"),
        phase="generation",
        provider="comfyui",
    )
    generic = classify_retry(
        ProviderTransientError("offline"),
        phase="generation",
        provider="seedream",
    )
    invalid = classify_retry(
        ValueError("unknown model"),
        phase="generation",
        provider="comfyui",
    )

    assert comfy.retry_class == RetryClass.TRANSIENT_PROVIDER
    assert comfy.retryable is True
    assert comfy.hard_cancel is True
    assert generic.retry_class == RetryClass.TRANSIENT_PROVIDER
    assert generic.retryable is True
    assert generic.hard_cancel is False
    assert invalid.retry_class == RetryClass.INVALID_REQUEST
    assert invalid.retryable is False
    assert invalid.hard_cancel is False
