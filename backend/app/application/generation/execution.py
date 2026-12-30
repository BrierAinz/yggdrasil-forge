"""Generation workflow submission and history orchestration.

The public ``GenerationEngine`` keeps owning these methods through inheritance.
Workflow assembly remains local, while every ComfyUI submission crosses the
canonical durable broker.
"""

from __future__ import annotations

import asyncio
import random
import time
from typing import TYPE_CHECKING, Any, Protocol, cast

from app.application.generation.types import JsonObject, Workflow
from app.domain.generation_broker import GenerationJobNotFoundError

if TYPE_CHECKING:
    from app.application.generation.broker import GenerationBroker
    from app.services.comfyui_client import ComfyUIClient

    class _GenerationContext(Protocol):
        def _generation_broker(self) -> GenerationBroker: ...

        def _comfyui_client(self) -> ComfyUIClient: ...

        def _resolve_default_model(self) -> str: ...

        def _resolve_model_name(self, requested: str) -> str: ...

        def _build_workflow(self, **kwargs: Any) -> Workflow: ...

        def _build_img2img_workflow(self, **kwargs: Any) -> Workflow: ...

        def _build_inpaint_workflow(self, **kwargs: Any) -> Workflow: ...


class GenerationExecutionMixin:
    """Build workflows, enqueue durable jobs, and collect their results."""

    async def generate(
        self,
        prompt: str,
        negative_prompt: str = "",
        model: str | None = None,
        width: int = 1024,
        height: int = 1024,
        steps: int = 30,
        cfg: float = 7.0,
        seed: int | None = None,
        sampler: str | None = None,
        scheduler: str | None = None,
        steps_override: int | None = None,
        cfg_override: float | None = None,
        sampler_override: str | None = None,
        scheduler_override: str | None = None,
        clip_skip: int | None = None,
        vae: str | None = None,
        loras: list[JsonObject] | None = None,
        control: JsonObject | None = None,
        controls: list[JsonObject] | None = None,
        group_id: str | None = None,
        front: bool = False,
        character: str | None = None,
        project: JsonObject | None = None,
        timeout_seconds: float = 600.0,
    ) -> str:
        engine = cast("_GenerationContext", self)
        effective_model = (
            engine._resolve_default_model() if model is None else engine._resolve_model_name(model)
        )
        effective_seed = seed if seed is not None else random.randint(0, 2**32 - 1)
        workflow = engine._build_workflow(
            prompt=prompt,
            negative_prompt=negative_prompt,
            model=effective_model,
            width=width,
            height=height,
            steps=steps,
            cfg=cfg,
            seed=effective_seed,
            sampler=sampler,
            scheduler=scheduler,
            steps_override=steps_override,
            cfg_override=cfg_override,
            sampler_override=sampler_override,
            scheduler_override=scheduler_override,
            clip_skip=clip_skip,
            vae=vae,
            loras=loras,
            control=control,
            controls=controls,
        )
        prompt_id = await engine._generation_broker().submit(
            workflow,
            source="generation:txt2img",
            priority=100 if front else 0,
            timeout_seconds=timeout_seconds,
            front=front,
            metadata={
                "mode": "txt2img",
                "group_id": group_id,
                "character": character,
                "seed": effective_seed,
            },
        )

        from app.services import history

        entry: JsonObject = {
            "prompt": prompt,
            "negative_prompt": negative_prompt,
            "model": effective_model,
            "width": width,
            "height": height,
            "steps": steps,
            "cfg": cfg,
            "seed": effective_seed,
        }
        if sampler is not None:
            entry["sampler"] = sampler
        if scheduler is not None:
            entry["scheduler"] = scheduler
        if clip_skip is not None:
            entry["clip_skip"] = clip_skip
        if vae:
            entry["vae"] = vae
        if loras:
            entry["loras"] = loras
        if control is not None:
            entry["control"] = control
        if controls:
            entry["controls"] = controls
        if character:
            entry["character"] = character
        if project:
            project_context = dict(project)
            input_prompt = project_context.pop("_input_prompt", None)
            input_negative = project_context.pop("_input_negative_prompt", None)
            if isinstance(input_prompt, str):
                entry["prepared_prompt"] = prompt
                entry["prompt"] = input_prompt
            if isinstance(input_negative, str):
                entry["prepared_negative_prompt"] = negative_prompt
                entry["negative_prompt"] = input_negative
            entry["project"] = project_context
            entry["project_id"] = project_context.get("id")
            entry["project_stage"] = project_context.get("stage", "concept")
            if project_context.get("collection_id"):
                entry["collection_id"] = project_context["collection_id"]
            if project_context.get("design_id"):
                entry["design_id"] = project_context["design_id"]
        history.append_entry(prompt_id, entry, group_id=group_id)
        return prompt_id

    async def generate_img2img(
        self,
        image_name: str,
        prompt: str,
        negative_prompt: str = "",
        model: str | None = None,
        steps: int = 30,
        cfg: float = 7.0,
        seed: int | None = None,
        denoise: float = 0.75,
        sampler: str | None = None,
        scheduler: str | None = None,
        clip_skip: int | None = None,
        vae: str | None = None,
        loras: list[JsonObject] | None = None,
        character: str | None = None,
        timeout_seconds: float = 600.0,
    ) -> str:
        engine = cast("_GenerationContext", self)
        effective_model = (
            engine._resolve_default_model() if model is None else engine._resolve_model_name(model)
        )
        effective_seed = seed if seed is not None else random.randint(0, 2**32 - 1)
        workflow = engine._build_img2img_workflow(
            image_name=image_name,
            prompt=prompt,
            negative_prompt=negative_prompt,
            model=effective_model,
            steps=steps,
            cfg=cfg,
            seed=effective_seed,
            denoise=denoise,
            sampler=sampler,
            scheduler=scheduler,
            clip_skip=clip_skip,
            vae=vae,
            loras=loras,
        )
        prompt_id = await engine._generation_broker().submit(
            workflow,
            source="generation:img2img",
            timeout_seconds=timeout_seconds,
            metadata={"mode": "img2img", "character": character, "seed": effective_seed},
        )

        from app.services import history

        entry: JsonObject = {
            "prompt": prompt,
            "negative_prompt": negative_prompt,
            "model": effective_model,
            "steps": steps,
            "cfg": cfg,
            "seed": effective_seed,
            "denoise": denoise,
            "mode": "img2img",
        }
        if sampler is not None:
            entry["sampler"] = sampler
        if scheduler is not None:
            entry["scheduler"] = scheduler
        if clip_skip is not None:
            entry["clip_skip"] = clip_skip
        if vae:
            entry["vae"] = vae
        if loras:
            entry["loras"] = loras
        if character:
            entry["character"] = character
        history.append_entry(prompt_id, entry)
        return prompt_id

    async def generate_inpaint(
        self,
        image_name: str,
        mask_name: str,
        prompt: str,
        negative_prompt: str = "",
        model: str | None = None,
        steps: int = 30,
        cfg: float = 7.0,
        seed: int | None = None,
        denoise: float = 1.0,
        sampler: str | None = None,
        scheduler: str | None = None,
        clip_skip: int | None = None,
        vae: str | None = None,
        loras: list[JsonObject] | None = None,
        character: str | None = None,
        timeout_seconds: float = 600.0,
    ) -> str:
        engine = cast("_GenerationContext", self)
        effective_model = (
            engine._resolve_default_model() if model is None else engine._resolve_model_name(model)
        )
        effective_seed = seed if seed is not None else random.randint(0, 2**32 - 1)
        workflow = engine._build_inpaint_workflow(
            image_name=image_name,
            mask_name=mask_name,
            prompt=prompt,
            negative_prompt=negative_prompt,
            model=effective_model,
            steps=steps,
            cfg=cfg,
            seed=effective_seed,
            denoise=denoise,
            sampler=sampler,
            scheduler=scheduler,
            clip_skip=clip_skip,
            vae=vae,
            loras=loras,
        )
        prompt_id = await engine._generation_broker().submit(
            workflow,
            source="generation:inpaint",
            timeout_seconds=timeout_seconds,
            metadata={"mode": "inpaint", "character": character, "seed": effective_seed},
        )

        from app.services import history

        entry: JsonObject = {
            "prompt": prompt,
            "negative_prompt": negative_prompt,
            "model": effective_model,
            "steps": steps,
            "cfg": cfg,
            "seed": effective_seed,
            "denoise": denoise,
            "mode": "inpaint",
        }
        if sampler is not None:
            entry["sampler"] = sampler
        if scheduler is not None:
            entry["scheduler"] = scheduler
        if clip_skip is not None:
            entry["clip_skip"] = clip_skip
        if vae:
            entry["vae"] = vae
        if loras:
            entry["loras"] = loras
        if character:
            entry["character"] = character
        history.append_entry(prompt_id, entry)
        return prompt_id

    async def status(self, prompt_id: str) -> JsonObject:
        engine = cast("_GenerationContext", self)
        return await engine._generation_broker().history(prompt_id)

    async def wait_result(
        self,
        prompt_id: str,
        timeout: float = 600.0,
        poll_interval: float = 2.0,
    ) -> JsonObject:
        """Wait for a broker job, with direct ComfyUI fallback for legacy IDs."""
        engine = cast("_GenerationContext", self)
        try:
            await engine._generation_broker().wait_result(prompt_id, timeout=timeout)
            history = await engine._generation_broker().history(prompt_id)
            result = history.get(prompt_id)
            if isinstance(result, dict):
                return result
            raise ValueError(f"historial invalido para {prompt_id}: se esperaba un objeto")
        except GenerationJobNotFoundError:
            deadline = time.monotonic() + timeout
            while True:
                legacy_history = await engine._comfyui_client().get_history(prompt_id)
                if prompt_id in legacy_history:
                    result = legacy_history[prompt_id]
                    if isinstance(result, dict):
                        return cast(JsonObject, result)
                    raise ValueError(
                        f"historial invalido para {prompt_id}: se esperaba un objeto"
                    )
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"timeout esperando el resultado de {prompt_id}")
                await asyncio.sleep(poll_interval)

    @staticmethod
    def _extract_filenames(status_entry: JsonObject) -> list[str]:
        """Extract unique image filenames from a ComfyUI history entry."""
        filenames: list[str] = []
        outputs = status_entry.get("outputs", {})
        if not isinstance(outputs, dict):
            return filenames
        for node in outputs.values():
            if not isinstance(node, dict) or "images" not in node:
                continue
            for item in node.get("images") or []:
                if not isinstance(item, dict):
                    continue
                filename = item.get("filename")
                if isinstance(filename, str) and filename and filename not in filenames:
                    filenames.append(filename)
        return filenames

    async def generate_sync(
        self,
        prompt: str,
        negative_prompt: str = "",
        model: str | None = None,
        width: int = 1024,
        height: int = 1024,
        steps: int = 30,
        cfg: float = 7.0,
        seed: int | None = None,
        sampler: str | None = None,
        scheduler: str | None = None,
        steps_override: int | None = None,
        cfg_override: float | None = None,
        sampler_override: str | None = None,
        scheduler_override: str | None = None,
        clip_skip: int | None = None,
        vae: str | None = None,
        loras: list[JsonObject] | None = None,
        control: JsonObject | None = None,
        controls: list[JsonObject] | None = None,
        group_id: str | None = None,
        timeout: float = 600.0,
        project: JsonObject | None = None,
    ) -> JsonObject:
        """Queue txt2img through the durable broker and wait for its result."""
        prompt_id = await self.generate(
            prompt=prompt,
            negative_prompt=negative_prompt,
            model=model,
            width=width,
            height=height,
            steps=steps,
            cfg=cfg,
            seed=seed,
            sampler=sampler,
            scheduler=scheduler,
            steps_override=steps_override,
            cfg_override=cfg_override,
            sampler_override=sampler_override,
            scheduler_override=scheduler_override,
            clip_skip=clip_skip,
            vae=vae,
            loras=loras,
            control=control,
            controls=controls,
            group_id=group_id,
            project=project,
            timeout_seconds=timeout,
        )
        status_entry = await self.wait_result(prompt_id, timeout=timeout)
        images = self._extract_filenames(status_entry)
        if images:
            from app.services import history

            history.attach_images(prompt_id, images)
        return {
            "prompt_id": prompt_id,
            "images": images,
            "status": status_entry.get("status", {}),
        }
