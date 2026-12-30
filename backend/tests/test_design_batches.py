from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image, ImageDraw

from app.application.design_batches import (
    DesignBatchOperator,
    clear_edge_foreground_components,
    clear_foreground_specks,
    design_batch_recipe,
    trim_uniform_outer_frame,
    validate_isolated_artwork,
)
from app.application.pipelines.runtime import PipelineRuntime
from app.application.pipelines.operators import default_operator_registry
from app.domain.pipelines import OperatorContext


class _FakeEngine:
    def __init__(self, names: list[str]) -> None:
        self.names = names
        self.calls: list[dict[str, Any]] = []

    async def generate_sync(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        name = self.names[len(self.calls) - 1]
        return {"prompt_id": f"prompt-{len(self.calls)}", "images": [name]}


def _context(workspace: Path) -> OperatorContext:
    async def emit(_event: str, _payload: dict[str, Any]) -> None:
        return None

    async def cancelled() -> bool:
        return False

    return OperatorContext(
        run_id="a" * 32,
        stage_id="produce",
        attempt=1,
        workspace=workspace,
        emit=emit,
        is_cancelled=cancelled,
    )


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


def test_design_batch_delegates_gpu_ownership_to_the_durable_broker() -> None:
    assert DesignBatchOperator.spec.gpu is False


@pytest.mark.asyncio
async def test_design_batch_produces_final_png_manifest_and_review_board(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    _art(first)
    _art(second, "#a64324")
    paths = {first.name: first, second.name: second}
    from app.application import design_batches

    monkeypatch.setattr(design_batches.gallery, "resolve_image", paths.get)
    monkeypatch.setattr(
        design_batches.history,
        "get_entry",
        lambda prompt_id: {"params": {"seed": int(prompt_id.rsplit("-", 1)[1])}},
    )
    engine = _FakeEngine([first.name, second.name])
    result = await DesignBatchOperator(engine).execute(_context(tmp_path), _inputs())

    assert result.outputs["candidate_count"] == 2
    assert len(engine.calls) == 2
    assert engine.calls[0]["model"] in {"SOL-ILv1", "confoundAtelier_imperial", None}
    assert len(result.artifacts) == 6
    manifest = json.loads((tmp_path / result.outputs["manifest_path"]).read_text("utf-8"))
    assert manifest["completed"] == 2
    assert manifest["failed"] == 0
    assert manifest["schema"] == "forja-design-batch/8"
    assert manifest["recipe_version"] == 8
    assert manifest["operator_version"] == "8"
    assert manifest["execution_mode"] == "native"
    for candidate in manifest["candidates"]:
        technical = tmp_path / candidate["technical_path"]
        assert technical.is_file()
        with Image.open(technical) as image:
            assert image.size == (240, 300)
            assert image.mode == "RGBA"
            assert image.getpixel((0, 0))[3] == 0
    assert (tmp_path / result.outputs["review_board_path"]).is_file()


@pytest.mark.asyncio
async def test_design_batch_retries_failed_cleanup_without_user_intervention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blank = tmp_path / "blank.png"
    Image.new("RGB", (128, 128), "white").save(blank)
    valid = tmp_path / "valid.png"
    _art(valid)
    paths = {blank.name: blank, valid.name: valid}
    from app.application import design_batches

    monkeypatch.setattr(design_batches.gallery, "resolve_image", paths.get)
    monkeypatch.setattr(design_batches.history, "get_entry", lambda _prompt_id: None)
    monkeypatch.setattr(design_batches.asyncio, "sleep", lambda _delay: _no_sleep())
    engine = _FakeEngine([blank.name, valid.name])
    result = await DesignBatchOperator(engine).execute(
        _context(tmp_path), _inputs(count=1, retries=1)
    )

    assert len(engine.calls) == 2
    assert engine.calls[0]["prompt"] != engine.calls[1]["prompt"]
    assert "uninterrupted white space" in engine.calls[1]["prompt"]
    assert "simpler outer contour" in engine.calls[1]["prompt"]
    assert result.outputs["candidates"][0]["attempts"] == 2


@pytest.mark.asyncio
async def test_design_batch_keeps_passing_candidates_when_others_exhaust_qa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blank = tmp_path / "blank.png"
    Image.new("RGB", (128, 128), "white").save(blank)
    valid = tmp_path / "valid.png"
    _art(valid)
    paths = {blank.name: blank, valid.name: valid}
    from app.application import design_batches

    monkeypatch.setattr(design_batches.gallery, "resolve_image", paths.get)
    monkeypatch.setattr(design_batches.history, "get_entry", lambda _prompt_id: None)
    result = await DesignBatchOperator(_FakeEngine([blank.name, valid.name])).execute(
        _context(tmp_path), _inputs(count=2, retries=0)
    )

    assert result.outputs["candidate_count"] == 1
    assert result.outputs["failure_count"] == 1
    assert result.outputs["candidates"][0]["index"] == 2
    assert {artifact.role for artifact in result.artifacts} == {
        "design_batch_manifest",
        "design_review_board",
        "design_source_02",
        "candidate_technical_02",
    }
    manifest = json.loads((tmp_path / result.outputs["manifest_path"]).read_text("utf-8"))
    assert manifest["completed"] == 1
    assert manifest["failed"] == 1


@pytest.mark.asyncio
async def test_design_batch_fails_only_when_no_candidate_survives_qa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blank = tmp_path / "blank.png"
    Image.new("RGB", (128, 128), "white").save(blank)
    from app.application import design_batches

    monkeypatch.setattr(design_batches.gallery, "resolve_image", lambda _name: blank)
    monkeypatch.setattr(design_batches.history, "get_entry", lambda _prompt_id: None)

    with pytest.raises(RuntimeError, match="1 de 1"):
        await DesignBatchOperator(_FakeEngine([blank.name])).execute(
            _context(tmp_path), _inputs(count=1, retries=0)
        )


@pytest.mark.asyncio
async def test_design_batch_downloads_from_comfy_when_gallery_is_not_shared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "remote.png"
    _art(source)
    payload = source.read_bytes()
    from app.application import design_batches

    monkeypatch.setattr(design_batches.gallery, "resolve_image", lambda _name: None)
    monkeypatch.setattr(design_batches.history, "get_entry", lambda _prompt_id: None)

    async def download(_client, filename: str) -> bytes:
        assert filename == "remote.png"
        return payload

    monkeypatch.setattr(design_batches.ComfyUIClient, "download_image", download)
    result = await DesignBatchOperator(_FakeEngine(["remote.png"])).execute(
        _context(tmp_path), _inputs(count=1)
    )

    candidate = result.outputs["candidates"][0]
    assert (tmp_path / candidate["source_path"]).is_file()
    assert (tmp_path / candidate["technical_path"]).is_file()


def test_isolation_gate_rejects_nearly_opaque_mockup_scene() -> None:
    scene = Image.new("RGBA", (128, 128), (226, 236, 240, 255))
    draw = ImageDraw.Draw(scene)
    draw.rectangle((0, 0, 127, 2), fill=(255, 255, 255, 0))
    draw.rectangle((0, 125, 127, 127), fill=(255, 255, 255, 0))
    with pytest.raises(ValueError, match="mockup|escena"):
        validate_isolated_artwork(scene)


def test_isolation_gate_rejects_dense_rectangular_scene_inside_clear_margin() -> None:
    scene = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(scene)
    draw.rectangle((30, 28, 226, 228), fill=(226, 236, 240, 255))
    draw.rectangle((92, 70, 168, 220), fill=(20, 28, 38, 255))

    with pytest.raises(ValueError, match="rectangular|mockup|escena"):
        validate_isolated_artwork(scene)


def test_isolation_gate_rejects_art_that_consumes_source_margin() -> None:
    wrapped = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(wrapped)
    draw.ellipse((2, 2, 253, 220), outline="black", width=14)
    draw.polygon(((128, 30), (72, 214), (184, 214)), fill="black")

    with pytest.raises(ValueError, match="4% de margen"):
        validate_isolated_artwork(wrapped)


def test_isolation_gate_accepts_irregular_subject_with_safe_margin() -> None:
    subject = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(subject)
    draw.polygon(
        (
            (54, 58),
            (82, 30),
            (102, 74),
            (154, 74),
            (174, 30),
            (202, 58),
            (188, 182),
            (128, 224),
            (68, 182),
        ),
        fill="black",
    )
    draw.ellipse((72, 66, 184, 198), fill="black")

    metrics = validate_isolated_artwork(subject)

    assert min(metrics["margins"].values()) >= 0.04
    assert not all(metrics["rectangular_edge_axes"].values())


def test_isolation_gate_rejects_sparse_cleanup_fragments() -> None:
    sparse = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    ImageDraw.Draw(sparse).rectangle((60, 60, 64, 64), fill="black")
    with pytest.raises(ValueError, match="5%"):
        validate_isolated_artwork(sparse)


def test_isolation_gate_rejects_two_large_disconnected_motifs() -> None:
    composed = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(composed)
    draw.ellipse((45, 15, 211, 145), fill="black")
    draw.rectangle((78, 175, 178, 240), fill="black")

    with pytest.raises(ValueError, match="multiples|desconectados"):
        validate_isolated_artwork(composed)


def test_explicit_design_model_wins_over_automatic_routing() -> None:
    assert DesignBatchOperator._model("custom-checkpoint") == "custom-checkpoint"
    assert DesignBatchOperator._models("custom-checkpoint") == ["custom-checkpoint"]


def test_negative_direction_clauses_do_not_leak_into_positive_diffusion_prompt() -> None:
    prompt = DesignBatchOperator._prompt(
        "frost wolf",
        "head graphic only with no surrounding circles, no ornaments",
        attempt=1,
    )

    assert "head graphic only" in prompt
    assert "circle" not in prompt
    assert "ornament" not in prompt


def test_natural_language_brief_exclusions_move_to_negative_conditioning() -> None:
    brief = (
        "original frost raven head, angular black ink. "
        "No person, no cat, no circle, no frame, no text."
    )

    prompt = DesignBatchOperator._prompt(brief, "bold mascot head", attempt=0)
    negative = DesignBatchOperator._negative("low quality", brief)

    assert "frost raven head" in prompt
    assert "person" not in prompt
    assert "cat" not in prompt
    assert "circle" not in prompt
    assert "person" in negative
    assert "cat" in negative
    assert "circle" in negative
    assert "low quality" in negative
    assert "uninterrupted white space" in prompt


def test_uniform_black_outer_frame_is_trimmed_but_inner_art_is_preserved() -> None:
    image = Image.new("RGB", (128, 128), "black")
    draw = ImageDraw.Draw(image)
    draw.rectangle((8, 8, 119, 119), fill="white")
    draw.ellipse((40, 30, 88, 98), fill="#172235")

    trimmed, metrics = trim_uniform_outer_frame(image)

    assert trimmed.width < image.width
    assert trimmed.height < image.height
    assert min(metrics.values()) >= 7
    assert trimmed.getpixel((trimmed.width // 2, trimmed.height // 2))[:3] != (255, 255, 255)


def test_edge_connected_frame_is_removed_without_erasing_center_art() -> None:
    image = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 127, 127), outline="black", width=5)
    draw.ellipse((42, 30, 86, 98), fill="#172235")

    cleaned, metrics = clear_edge_foreground_components(image)

    assert metrics["components"] == 1
    assert cleaned.getpixel((0, 0))[3] == 0
    assert cleaned.getpixel((64, 64))[3] == 255


def test_detached_diffusion_specks_are_removed_without_erasing_main_art() -> None:
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((48, 30, 208, 220), fill="#172235")
    draw.point((12, 90), fill="black")
    draw.rectangle((238, 180, 239, 181), fill="black")

    cleaned, metrics = clear_foreground_specks(image)

    assert metrics["components"] == 2
    assert cleaned.getpixel((12, 90))[3] == 0
    assert cleaned.getpixel((128, 128))[3] == 255


def test_isolation_gate_rejects_dangling_medallion_shape() -> None:
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((36, 15, 220, 190), fill="black")
    draw.rectangle((127, 191, 128, 214), fill="black")
    draw.ellipse((106, 212, 149, 255), fill="black")

    with pytest.raises(ValueError, match="medallon|colgante"):
        validate_isolated_artwork(image)


def test_contextual_isolation_gate_rejects_large_surrounding_ring() -> None:
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((5, 5, 250, 250), outline="black", width=18)
    draw.polygon(((128, 35), (75, 210), (181, 210)), fill="black")
    draw.line((128, 35, 128, 5), fill="black", width=6)

    with pytest.raises(ValueError, match="alrededor|marco"):
        validate_isolated_artwork(image, forbid_surrounding_shapes=True)


def test_contextual_isolation_gate_requires_extra_margin_when_frame_is_forbidden() -> None:
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    ImageDraw.Draw(image).polygon(((12, 128), (140, 20), (220, 230)), fill="black")

    with pytest.raises(ValueError, match="6%|margen"):
        validate_isolated_artwork(image, forbid_surrounding_shapes=True)


def test_design_batch_recipe_versions_the_stricter_visual_contract() -> None:
    recipe = design_batch_recipe()

    assert recipe.version == 8
    assert recipe.stages[0].operator_version == "8"
    assert DesignBatchOperator.spec.version == "8"


def test_previous_design_batch_operator_versions_remain_registered() -> None:
    registry = default_operator_registry()

    assert registry.get("design_candidate_produce", "1").spec.version == "1"
    assert registry.get("design_candidate_produce", "2").spec.version == "2"
    assert registry.get("design_batch_produce", "7").spec.version == "7"
    assert registry.get("design_batch_produce", "8").spec.version == "8"
    assert design_batch_recipe(7).stages[0].operator_version == "7"


async def _no_sleep() -> None:
    return None


@pytest.mark.asyncio
async def test_runtime_auto_resumes_only_unattended_design_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.persistence.database import Database

    runtime = PipelineRuntime(Database(tmp_path / "runtime.sqlite3"))
    design_id = "a" * 32
    legacy_design_id = "c" * 32
    apparel_id = "b" * 32
    monkeypatch.setattr(
        runtime.scheduler,
        "start",
        AsyncMock(return_value=[design_id, legacy_design_id, apparel_id]),
    )
    monkeypatch.setattr(
        runtime.repository,
        "get_run",
        lambda run_id, include_stages=False: {
            "run_id": run_id,
            "recipe_id": (
                "design-batch-v1" if run_id in {design_id, legacy_design_id} else "apparel-v1"
            ),
            "recipe_version": (
                    1 if run_id == legacy_design_id else 7 if run_id == design_id else 2
            ),
            "priority": 20,
        },
    )
    resume = Mock(return_value={"run_id": design_id, "priority": 20})
    monkeypatch.setattr(runtime.engine, "resume", resume)
    submit = AsyncMock()
    monkeypatch.setattr(runtime.scheduler, "submit", submit)

    recovered = await runtime.start()

    assert recovered == [design_id, legacy_design_id, apparel_id]
    resume.assert_called_once_with(design_id)
    submit.assert_awaited_once_with(design_id, 20)
    state = runtime.recovery_state()
    assert state["count"] == 3
    assert state["auto_resumed_run_ids"] == [design_id]
