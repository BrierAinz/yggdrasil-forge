from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from app.application.design_batch_status import design_batch_status
from app.application.design_batches import (
    DesignCandidateOperator,
    design_batch_recipe,
    design_candidate_recipe,
)
from app.application.pipelines.operators import synthetic_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.domain.pipelines import PipelineStateError
from app.services.comfyui_client import ComfyUIValidationError


class _ImmediateBroker:
    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.cancelled: list[str] = []

    def get_job(self, prompt_id: str) -> dict[str, Any]:
        return self.jobs[prompt_id]

    async def wait_result(self, prompt_id: str, timeout: float | None = None) -> dict[str, Any]:
        job = self.jobs[prompt_id]
        return {
            "prompt_id": prompt_id,
            "images": list(job.get("images") or []),
            "status": {"completed": True},
            "external_prompt_id": f"external-{prompt_id}",
        }

    async def cancel(self, prompt_id: str) -> dict[str, Any]:
        self.cancelled.append(prompt_id)
        job = self.jobs[prompt_id]
        job["status"] = "cancelled"
        return job


class _CandidateEngine:
    def __init__(
        self,
        image_names: list[str] | None = None,
        *,
        submit_error: Exception | None = None,
    ) -> None:
        self.image_names = image_names or []
        self.submit_error = submit_error
        self.calls: list[dict[str, Any]] = []
        self.broker = _ImmediateBroker()

    def _generation_broker(self) -> _ImmediateBroker:
        return self.broker

    async def generate(self, **kwargs: Any) -> str:
        self.calls.append(kwargs)
        if self.submit_error is not None:
            raise self.submit_error
        index = len(self.calls) - 1
        prompt_id = f"job-{index + 1}"
        self.broker.jobs[prompt_id] = {
            "job_id": prompt_id,
            "status": "completed",
            "images": [self.image_names[index]],
            "error": None,
        }
        return prompt_id


def _art(path: Path, color: str = "#172235") -> None:
    image = Image.new("RGB", (128, 128), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse((28, 20, 100, 108), fill=color)
    image.save(path)


def _inputs(count: int = 2, retries: int = 0) -> dict[str, Any]:
    return {
        "brief": "an original frost wolf insignia",
        "count": count,
        "product": "black t-shirt",
        "directions": ["bold emblem", "minimal crest"][:count],
        "negative_prompt": "",
        "width": 512,
        "height": 512,
        "steps": 10,
        "cfg": 7.0,
        "retries": retries,
        "timeout_per_design": 60.0,
        "target_width_px": 240,
        "target_height_px": 300,
        "dpi": 100,
        "artwork_maximum_cm": 6.0,
        "background_tolerance": 30,
    }


def _wire_candidate_engine(
    runtime: PipelineRuntime, engine: _CandidateEngine, *, version: str = "2"
) -> None:
    operator = runtime.operators.get("design_candidate_produce", version)
    assert isinstance(operator, DesignCandidateOperator)
    operator.engine = engine  # type: ignore[assignment]


@pytest.mark.asyncio
async def test_legacy_v7_batch_executes_with_v1_child_after_runtime_upgrade(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.application import design_batches
    from app.persistence.database import Database

    source = tmp_path / "legacy.png"
    _art(source)
    monkeypatch.setattr(design_batches.gallery, "resolve_image", {source.name: source}.get)
    monkeypatch.setattr(design_batches.history, "get_entry", lambda _prompt_id: None)
    runtime = PipelineRuntime(Database(tmp_path / "legacy.sqlite3"))
    fake = _CandidateEngine([source.name])
    _wire_candidate_engine(runtime, fake, version="1")
    parent, _ = runtime.engine.create_run(
        design_batch_recipe(7),
        _inputs(count=1),
        workspace="batches/legacy-v7",
        force=True,
    )

    result = await runtime.engine.execute_run(str(parent["run_id"]))

    assert result["status"] == "completed"
    outputs = result["stages"][0]["outputs"]
    assert outputs["candidate_count"] == 1
    assert "native_candidate_count" not in outputs
    assert "imported_candidate_count" not in outputs
    children = runtime.repository.list_child_runs(str(parent["run_id"]))
    assert len(children) == 1
    assert children[0]["recipe_version"] == 1
    assert runtime.repository.get_run(str(children[0]["run_id"]))["status"] == "completed"


@pytest.mark.asyncio
async def test_design_batch_creates_one_durable_child_run_per_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    _art(first)
    _art(second, "#a64324")
    paths = {first.name: first, second.name: second}
    from app.application import design_batches
    from app.persistence.database import Database

    monkeypatch.setattr(design_batches.gallery, "resolve_image", paths.get)
    monkeypatch.setattr(design_batches.history, "get_entry", lambda _prompt_id: None)
    runtime = PipelineRuntime(Database(tmp_path / "runtime.sqlite3"))
    fake = _CandidateEngine([first.name, second.name])
    _wire_candidate_engine(runtime, fake)

    parent, _ = runtime.engine.create_run(
        design_batch_recipe(),
        _inputs(),
        workspace="batches/one",
        force=True,
    )
    result = await runtime.engine.execute_run(str(parent["run_id"]))

    assert result["status"] == "completed"
    children = runtime.repository.list_child_runs(str(parent["run_id"]))
    assert len(children) == 2
    assert {child["recipe_id"] for child in children} == {"design-candidate-v1"}
    assert {child["status"] for child in children} == {"completed"}
    outputs = result["stages"][0]["outputs"]
    candidates = outputs["candidates"]
    assert {item["child_run_id"] for item in candidates} == {
        child["run_id"] for child in children
    }
    assert all(item["attempts"] == 1 for item in candidates)
    status = design_batch_status(
        runtime.repository,
        runtime.engine.workspace_root,
        str(parent["run_id"]),
    )
    assert {item["run_id"] for item in status["child_runs"]} == {
        child["run_id"] for child in children
    }
    assert {item["candidate_index"] for item in status["child_runs"]} == {1, 2}
    assert all(item["attempts"] == 1 for item in status["child_runs"])
    assert status["failures"] == []
    assert len(fake.calls) == 2


@pytest.mark.asyncio
async def test_imported_batch_freezes_hash_locked_source_without_gpu_or_native_credit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.persistence.database import Database

    allowed = tmp_path / "allowed"
    source = allowed / "source.png"
    allowed.mkdir()
    _art(source)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    monkeypatch.setenv("FORJA_IMPORT_ROOTS", str(allowed))
    runtime = PipelineRuntime(Database(tmp_path / "runtime.sqlite3"))
    fake = _CandidateEngine()
    _wire_candidate_engine(runtime, fake)
    inputs = _inputs(count=1, retries=5)
    inputs.update(
        {
            "execution_mode": "imported",
            "imported_sources": [{"source_path": str(source), "sha256": digest}],
        }
    )

    parent, deduplicated = runtime.engine.create_run(
        design_batch_recipe(), inputs, workspace="batches/imported", force=False
    )
    assert deduplicated is False
    result = await runtime.engine.execute_run(str(parent["run_id"]))

    assert result["status"] == "completed"
    assert fake.calls == []
    outputs = result["stages"][0]["outputs"]
    assert outputs["candidate_count"] == 1
    assert outputs["native_candidate_count"] == 0
    assert outputs["imported_candidate_count"] == 1
    candidate = outputs["candidates"][0]
    assert candidate["execution_mode"] == "imported"
    assert candidate["imported_source_sha256"] == digest
    assert candidate["source_sha256"] == digest
    assert candidate["prompt_id"] is None
    assert candidate["model"] is None
    assert candidate["seed"] is None
    child = runtime.repository.get_run(candidate["child_run_id"])
    assert child["recipe_version"] == 2
    assert child["stages"][0]["attempt"] == 1
    roles = {
        item["role"]: item["digest"]
        for item in result["stages"][0]["artifacts"]
    }
    assert roles["design_source_01"] == digest
    assert roles["candidate_technical_01"] == candidate["sha256"]
    with runtime.database.transaction() as connection:
        assert connection.execute("SELECT COUNT(*) FROM generation_jobs").fetchone()[0] == 0

    repeated, repeated_deduplicated = runtime.engine.create_run(
        design_batch_recipe(), inputs, workspace="batches/imported", force=False
    )
    assert repeated_deduplicated is True
    assert repeated["run_id"] == parent["run_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["qa", "hash", "outside"])
async def test_imported_batch_failures_are_non_retryable_and_never_reach_gpu(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    from app.persistence.database import Database

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    source = allowed / "source.png"
    if failure == "qa":
        Image.new("RGB", (128, 128), "white").save(source)
    else:
        _art(source)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    requested_path = source
    if failure == "hash":
        digest = "0" * 64
    elif failure == "outside":
        requested_path = tmp_path / "outside.png"
        _art(requested_path)
        digest = hashlib.sha256(requested_path.read_bytes()).hexdigest()
    monkeypatch.setenv("FORJA_IMPORT_ROOTS", str(allowed))
    runtime = PipelineRuntime(Database(tmp_path / f"{failure}.sqlite3"))
    fake = _CandidateEngine()
    _wire_candidate_engine(runtime, fake)
    inputs = _inputs(count=1, retries=5)
    inputs.update(
        {
            "execution_mode": "imported",
            "imported_sources": [
                {"source_path": str(requested_path), "sha256": digest}
            ],
        }
    )
    parent, _ = runtime.engine.create_run(
        design_batch_recipe(), inputs, workspace=f"batches/{failure}", force=True
    )

    result = await runtime.engine.execute_run(str(parent["run_id"]))

    assert result["status"] == "failed"
    assert fake.calls == []
    children = runtime.repository.list_child_runs(str(parent["run_id"]))
    assert len(children) == 1
    child = runtime.repository.get_run(str(children[0]["run_id"]))
    assert len(child["stages"]) == 1
    error = child["stages"][0]["error"]
    assert error["safe_to_retry"] is False
    assert error["retryable"] is False
    assert error["provider"] == "manual-import"
    assert error["retry_class"] == (
        "qa_rejected" if failure == "qa" else "invalid_request"
    )
    with runtime.database.transaction() as connection:
        assert connection.execute("SELECT COUNT(*) FROM generation_jobs").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_retryable_qa_failure_reuses_same_child_run_and_increments_stage_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blank = tmp_path / "blank.png"
    Image.new("RGB", (128, 128), "white").save(blank)
    valid = tmp_path / "valid.png"
    _art(valid)
    paths = {blank.name: blank, valid.name: valid}
    from app.application import design_batches
    from app.persistence.database import Database

    monkeypatch.setattr(design_batches.gallery, "resolve_image", paths.get)
    monkeypatch.setattr(design_batches.history, "get_entry", lambda _prompt_id: None)
    runtime = PipelineRuntime(Database(tmp_path / "runtime.sqlite3"))
    fake = _CandidateEngine([blank.name, valid.name])
    _wire_candidate_engine(runtime, fake)

    parent, _ = runtime.engine.create_run(
        design_batch_recipe(),
        _inputs(count=1, retries=1),
        workspace="batches/retry",
        force=True,
    )
    result = await runtime.engine.execute_run(str(parent["run_id"]))

    assert result["status"] == "completed"
    children = runtime.repository.list_child_runs(str(parent["run_id"]))
    assert len(children) == 1
    child = runtime.repository.get_run(str(children[0]["run_id"]))
    assert child["status"] == "completed"
    assert [stage["attempt"] for stage in child["stages"]] == [1, 2]
    assert child["stages"][0]["error"]["retry_class"] == "qa_rejected"
    assert child["stages"][0]["error"]["safe_to_retry"] is True
    candidate = result["stages"][0]["outputs"]["candidates"][0]
    assert candidate["child_run_id"] == child["run_id"]
    assert candidate["attempts"] == 2
    assert len(fake.calls) == 2
    assert fake.calls[0]["prompt"] != fake.calls[1]["prompt"]


@pytest.mark.asyncio
async def test_non_retryable_provider_validation_failure_does_not_consume_retry_budget(
    tmp_path: Path,
) -> None:
    from app.persistence.database import Database

    runtime = PipelineRuntime(Database(tmp_path / "runtime.sqlite3"))
    fake = _CandidateEngine(
        submit_error=ComfyUIValidationError("invalid workflow")
    )
    _wire_candidate_engine(runtime, fake)
    parent, _ = runtime.engine.create_run(
        design_batch_recipe(),
        _inputs(count=1, retries=5),
        workspace="batches/invalid",
        force=True,
    )

    result = await runtime.engine.execute_run(str(parent["run_id"]))

    assert result["status"] == "failed"
    children = runtime.repository.list_child_runs(str(parent["run_id"]))
    assert len(children) == 1
    child = runtime.repository.get_run(str(children[0]["run_id"]))
    assert child["status"] == "failed"
    assert len(child["stages"]) == 1
    assert child["error"]["retry_class"] == "invalid_request"
    assert child["error"]["safe_to_retry"] is False
    assert len(fake.calls) == 1


def test_child_run_deduplication_is_scoped_to_parent_lineage(tmp_path: Path) -> None:
    from app.persistence.database import Database

    runtime = PipelineRuntime(Database(tmp_path / "runtime.sqlite3"))
    first_parent, _ = runtime.engine.create_run(
        synthetic_recipe(), {"value": "one"}, force=True
    )
    second_parent, _ = runtime.engine.create_run(
        synthetic_recipe(), {"value": "two"}, force=True
    )
    child_inputs = {
        "brief": "same",
        "product": "shirt",
        "direction": "same",
        "candidate_index": 1,
        "count": 1,
    }

    first, first_dedup = runtime.engine.create_run(
        design_candidate_recipe(),
        child_inputs,
        workspace="parents/one/candidate",
        parent_run_id=str(first_parent["run_id"]),
    )
    first_again, first_again_dedup = runtime.engine.create_run(
        design_candidate_recipe(),
        child_inputs,
        workspace="parents/one/candidate",
        parent_run_id=str(first_parent["run_id"]),
    )
    second, second_dedup = runtime.engine.create_run(
        design_candidate_recipe(),
        child_inputs,
        workspace="parents/two/candidate",
        parent_run_id=str(second_parent["run_id"]),
    )

    assert first_dedup is False
    assert first_again_dedup is True
    assert first_again["run_id"] == first["run_id"]
    assert second_dedup is False
    assert second["run_id"] != first["run_id"]


def test_safe_retry_requires_persisted_retryable_taxonomy(tmp_path: Path) -> None:
    from app.persistence.database import Database

    runtime = PipelineRuntime(Database(tmp_path / "runtime.sqlite3"))
    unsafe, _ = runtime.engine.create_run(synthetic_recipe(), {"value": "x"}, force=True)
    runtime.repository.set_run_status(
        str(unsafe["run_id"]),
        "failed",
        error={"code": "unexpected", "message": "unsafe"},
    )
    with pytest.raises(PipelineStateError, match="not classified as retryable"):
        runtime.engine.safe_retry(str(unsafe["run_id"]))

    safe, _ = runtime.engine.create_run(synthetic_recipe(), {"value": "y"}, force=True)
    runtime.repository.set_run_status(
        str(safe["run_id"]),
        "failed",
        error={
            "code": "classified_failure",
            "message": "temporary",
            "safe_to_retry": True,
            "retry_class": "transient_provider",
        },
    )
    retried = runtime.engine.safe_retry(str(safe["run_id"]))
    assert retried["status"] == "queued"
    events = runtime.repository.events(str(safe["run_id"]))
    assert any(
        event["type"] == "safe_retry_requested"
        and event["payload"].get("retry_class") == "transient_provider"
        for event in events
    )
