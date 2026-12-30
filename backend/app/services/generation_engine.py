from __future__ import annotations

import json
import logging
import math
import random
from pathlib import Path
from typing import TYPE_CHECKING, cast

from app.application.generation import GenerationControlMixin, GenerationExecutionMixin
from app.application.generation.types import JsonObject, Workflow
from app.domain.generation import (
    CONTROLNET_TYPE_ALIASES as CONTROLNET_TYPE_ALIASES,
    CONTROLNET_TYPE_BY_ALIAS as CONTROLNET_TYPE_BY_ALIAS,
)
from app.services.comfyui_client import ComfyUIClient as ComfyUIClient

if TYPE_CHECKING:
    from app.application.generation.broker import GenerationBroker
    from app.services.arch_specs import ArchSpec

logger = logging.getLogger(__name__)


class GenerationEngine(GenerationControlMixin, GenerationExecutionMixin):
    """Motor de generación de imágenes sobre ComfyUI."""

    def __init__(self) -> None:
        self.template_path = Path(__file__).parent.parent / "workflows" / "txt2img_base.json"
        self.img2img_template_path = (
            Path(__file__).parent.parent / "workflows" / "img2img_base.json"
        )
        self.inpaint_template_path = (
            Path(__file__).parent.parent / "workflows" / "inpaint_base.json"
        )

    @staticmethod
    def _comfyui_client() -> ComfyUIClient:
        """Build the low-level client through the historical patch point."""
        return ComfyUIClient()

    @staticmethod
    def _generation_broker() -> GenerationBroker:
        """Resolve the active broker dynamically so tests can isolate its runtime."""
        from app.application.generation import broker_runtime

        return broker_runtime.runtime.broker

    def _load_template(self, template_path: Path | None = None) -> str:
        path = template_path or self.template_path
        return path.read_text(encoding="utf-8")

    def _build_workflow(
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
    ) -> Workflow:
        if seed is None:
            seed = random.randint(0, 2**32 - 1)
        if model is None:
            model = self._resolve_default_model()

        # Rama por familia: las diffusion-only (anima/zimage/flux2-klein) usan
        # su propio template (UNETLoader + CLIPLoader + VAELoader). Todo lo
        # demas sigue el camino all-in-one de siempre, intacto.
        familia = self._resolve_family(model)
        if familia is not None:
            from app.services.arch_specs import spec_para

            spec = spec_para(familia)
            if spec is not None and not spec.all_in_one:
                return self._build_diffusion_workflow(
                    spec,
                    prompt=prompt,
                    negative_prompt=negative_prompt,
                    model=model,
                    width=width,
                    height=height,
                    seed=seed,
                    steps_override=steps_override,
                    cfg_override=cfg_override,
                    sampler_override=sampler_override,
                    scheduler_override=scheduler_override,
                    loras=loras,
                    control=control,
                    controls=controls,
                )

        if not math.isfinite(cfg):
            raise ValueError(f"cfg debe ser un número finito, recibido {cfg!r}")

        raw = self._load_template(self.template_path)
        # Orden crítico: primero los placeholders de config, y el texto del
        # usuario (negative y positive) AL FINAL. Si se insertara el prompt
        # antes, un placeholder que el usuario escribió literalmente (p. ej.
        # "{{seed}}" o "{{negative_prompt}}") sería sustituido por los replace
        # siguientes: eso corrompía el prompt e incluso filtraba el
        # negative_prompt al positive. Insertándolo último, su contenido ya no
        # sufre reemplazos. positive va después de negative por la misma razón.
        raw = raw.replace("{{model}}", json.dumps(model)[1:-1])
        raw = raw.replace("{{seed}}", str(seed))
        raw = raw.replace("{{steps}}", str(steps))
        raw = raw.replace("{{cfg}}", str(cfg))
        raw = raw.replace("{{width}}", str(width))
        raw = raw.replace("{{height}}", str(height))
        raw = raw.replace("{{negative_prompt}}", json.dumps(negative_prompt)[1:-1])
        raw = raw.replace("{{positive_prompt}}", json.dumps(prompt)[1:-1])

        workflow = cast(Workflow, json.loads(raw))
        workflow = self._apply_advanced(
            workflow,
            sampler=sampler,
            scheduler=scheduler,
            clip_skip=clip_skip,
            vae=vae,
            loras=loras,
        )
        # Retrocompat: ``control`` (singular) se concatena primero; ``controls``
        # (plural) es la lista multi-senal. El engine procesa como maximo 4.
        all_controls: list[JsonObject] = []
        if control:
            all_controls.append(control)
        if controls:
            all_controls.extend(c for c in controls if isinstance(c, dict))
        return self._apply_controls(workflow, all_controls or None)

    def _build_img2img_workflow(
        self,
        image_name: str,
        prompt: str,
        negative_prompt: str = "",
        model: str | None = None,
        steps: int = 30,
        cfg: float = 7.0,
        seed: int | None = None,
        denoise: float = 0.75,
        width: int = 1024,
        height: int = 1024,
        sampler: str | None = None,
        scheduler: str | None = None,
        clip_skip: int | None = None,
        vae: str | None = None,
        loras: list[JsonObject] | None = None,
    ) -> Workflow:
        if seed is None:
            seed = random.randint(0, 2**32 - 1)
        if model is None:
            model = self._resolve_default_model()

        if not math.isfinite(cfg):
            raise ValueError(f"cfg debe ser un número finito, recibido {cfg!r}")

        raw = self._load_template(self.img2img_template_path)
        # Config e imagen primero; el texto del usuario (negative, luego
        # positive) al final para que sus placeholders literales no se
        # sustituyan. Ver la nota en _build_workflow.
        raw = raw.replace("{{model}}", json.dumps(model)[1:-1])
        raw = raw.replace("{{seed}}", str(seed))
        raw = raw.replace("{{steps}}", str(steps))
        raw = raw.replace("{{cfg}}", str(cfg))
        raw = raw.replace("{{width}}", str(width))
        raw = raw.replace("{{height}}", str(height))
        raw = raw.replace("{{input_image}}", json.dumps(image_name)[1:-1])
        raw = raw.replace("{{denoise}}", str(denoise))
        raw = raw.replace("{{negative_prompt}}", json.dumps(negative_prompt)[1:-1])
        raw = raw.replace("{{positive_prompt}}", json.dumps(prompt)[1:-1])

        workflow = cast(Workflow, json.loads(raw))
        return self._apply_advanced(
            workflow,
            sampler=sampler,
            scheduler=scheduler,
            clip_skip=clip_skip,
            vae=vae,
            loras=loras,
        )

    def _build_inpaint_workflow(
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
        width: int = 1024,
        height: int = 1024,
        sampler: str | None = None,
        scheduler: str | None = None,
        clip_skip: int | None = None,
        vae: str | None = None,
        loras: list[JsonObject] | None = None,
    ) -> Workflow:
        if seed is None:
            seed = random.randint(0, 2**32 - 1)
        if model is None:
            model = self._resolve_default_model()

        if not math.isfinite(cfg):
            raise ValueError(f"cfg debe ser un número finito, recibido {cfg!r}")

        raw = self._load_template(self.inpaint_template_path)
        # Config, imagen y máscara primero; el texto del usuario (negative,
        # luego positive) al final. Ver la nota en _build_workflow.
        raw = raw.replace("{{model}}", json.dumps(model)[1:-1])
        raw = raw.replace("{{seed}}", str(seed))
        raw = raw.replace("{{steps}}", str(steps))
        raw = raw.replace("{{cfg}}", str(cfg))
        raw = raw.replace("{{width}}", str(width))
        raw = raw.replace("{{height}}", str(height))
        raw = raw.replace("{{input_image}}", json.dumps(image_name)[1:-1])
        raw = raw.replace("{{mask_image}}", json.dumps(mask_name)[1:-1])
        raw = raw.replace("{{denoise}}", str(denoise))
        raw = raw.replace("{{negative_prompt}}", json.dumps(negative_prompt)[1:-1])
        raw = raw.replace("{{positive_prompt}}", json.dumps(prompt)[1:-1])

        workflow = cast(Workflow, json.loads(raw))
        return self._apply_advanced(
            workflow,
            sampler=sampler,
            scheduler=scheduler,
            clip_skip=clip_skip,
            vae=vae,
            loras=loras,
        )

    def _resolve_family(self, model: str) -> str | None:
        """Resuelve la familia de un modelo (nombre de display o path).

        Busca primero en el ``ModelRegistry``: por nombre exacto y luego
        recorriendo los checkpoints comparando por ``name`` y por ``path``
        (con separador Windows y POSIX). Si el registry trae ``family``, la
        devuelve.

        Fallback: si el modelo no esta registrado, resuelve el path real del
        archivo bajo el models dir de ComfyUI y clasifica con
        ``family_detect.detectar_familia`` (lee el header safetensors).

        Nunca lanza: ante cualquier error devuelve ``None`` (el caller cae al
        camino all-in-one, que es el comportamiento historico).
        """
        try:
            from app.services.model_registry import ModelRegistry

            reg = ModelRegistry()
            entry = reg.get(model)
            if entry and entry.get("family"):
                return str(entry["family"])

            model_norm = model.replace("/", chr(92)).lower()
            for cand in reg.filter(kind="checkpoint"):
                cand_name = (cand.get("name") or "").lower()
                cand_path = (cand.get("path") or "").replace("/", chr(92)).lower()
                if model_norm in (cand_name, cand_path):
                    family = cand.get("family")
                    return str(family) if family else None
        except Exception:
            pass

        # Fallback por archivo: solo si el path existe en disco.
        try:
            from app.services.family_detect import detectar_familia
            from app.services.model_manager import _models_dir

            candidato = Path(model)
            if not candidato.is_absolute():
                candidato = _models_dir() / "checkpoints" / model
            if candidato.exists():
                return detectar_familia(candidato)
        except Exception:
            pass
        return None

    def _build_diffusion_workflow(
        self,
        spec: ArchSpec,
        prompt: str,
        negative_prompt: str = "",
        model: str | None = None,
        width: int = 1024,
        height: int = 1024,
        seed: int | None = None,
        steps_override: int | None = None,
        cfg_override: float | None = None,
        sampler_override: str | None = None,
        scheduler_override: str | None = None,
        loras: list[JsonObject] | None = None,
        control: JsonObject | None = None,
        controls: list[JsonObject] | None = None,
    ) -> Workflow:
        """Construye el workflow de una familia diffusion-only segun su ArchSpec.

        Carga ``spec.template`` (UNETLoader + CLIPLoader + VAELoader) y hace el
        mismo mustache-replace que el camino all-in-one. NO pasa por
        ``_apply_advanced`` (clip_skip/vae override no aplican a estos
        templates), pero SI por ``_apply_controls``: el injerto de ControlNet
        es identico, solo cambia el nodo consumidor del conditioning. Los LoRAs
        van por ``_insert_diffusion_lora_chain`` (cadena model-only).

        Decision steps/cfg/sampler (M2, actualizada M3): la API manda
        ``steps=30, cfg=7.0`` por defecto y NO se puede distinguir "el usuario
        eligio 30" de "quedo el default". Por eso los valores base salen de la
        spec (``spec.steps``, ``spec.cfg``, ``spec.sampler``,
        ``spec.scheduler``), que es lo que genera bien en estas familias
        (Z-Image necesita 8 pasos / cfg 1, no 30/7). Si la request trae un
        override explicito (``steps_override``/``cfg_override``/
        ``sampler_override``/``scheduler_override``, None por defecto), ese
        valor pisa al de la spec: valor_efectivo = override si no es None,
        si no spec.<campo>. Sin override el comportamiento es identico a M2.
        """
        if seed is None:
            seed = random.randint(0, 2**32 - 1)
        if model is None:
            model = self._resolve_default_model()

        effective_steps = steps_override if steps_override is not None else spec.steps
        effective_cfg = cfg_override if cfg_override is not None else spec.cfg
        effective_sampler = sampler_override if sampler_override is not None else spec.sampler
        effective_scheduler = (
            scheduler_override if scheduler_override is not None else spec.scheduler
        )

        if not math.isfinite(effective_cfg):
            raise ValueError(f"cfg debe ser un número finito, recibido {effective_cfg!r}")

        template_path = Path(__file__).parent.parent / "workflows" / spec.template
        raw = self._load_template(template_path)
        # Config primero; el texto del usuario (negative, luego positive) al
        # final para que sus placeholders literales no se sustituyan. Ver la
        # nota en _build_workflow.
        raw = raw.replace("{{model}}", json.dumps(model)[1:-1])
        raw = raw.replace("{{text_encoder}}", json.dumps(spec.text_encoder or "")[1:-1])
        raw = raw.replace("{{clip_type}}", json.dumps(spec.clip_type or "")[1:-1])
        raw = raw.replace("{{vae}}", json.dumps(spec.vae or "")[1:-1])
        raw = raw.replace("{{sampler}}", json.dumps(effective_sampler)[1:-1])
        # flux2 no tiene {{scheduler}} (usa Flux2Scheduler): si el placeholder
        # no esta, el replace simplemente no encuentra nada.
        raw = raw.replace("{{scheduler}}", json.dumps(effective_scheduler or "")[1:-1])
        raw = raw.replace("{{seed}}", str(seed))
        raw = raw.replace("{{steps}}", str(effective_steps))
        raw = raw.replace("{{cfg}}", str(effective_cfg))
        raw = raw.replace("{{width}}", str(width))
        raw = raw.replace("{{height}}", str(height))
        raw = raw.replace("{{negative_prompt}}", json.dumps(negative_prompt)[1:-1])
        raw = raw.replace("{{positive_prompt}}", json.dumps(prompt)[1:-1])

        workflow = cast(Workflow, json.loads(raw))
        if loras:
            self._insert_diffusion_lora_chain(workflow, loras)

        # ControlNet: mismo injerto que all-in-one (el consumidor es KSampler
        # en anima/zimage y CFGGuider en flux2). Se pasa la familia para que
        # un ControlNet de otra arquitectura falle con 422 accionable en vez
        # de romper dentro de ComfyUI.
        all_controls: list[JsonObject] = []
        if control:
            all_controls.append(control)
        if controls:
            all_controls.extend(controls)
        if all_controls:
            workflow = self._apply_controls(workflow, all_controls, familia=spec.familia)
        return workflow

    def _resolve_default_model(self) -> str:
        try:
            from app.services.model_registry import ModelRegistry

            reg = ModelRegistry()
            entries = reg.filter(kind="checkpoint")
            if entries:
                return str(entries[0]["path"]).replace("/", chr(92))
        except Exception:
            pass
        return "sd_xl_base_1.0.safetensors"

    def _resolve_model_name(self, model: str) -> str:
        try:
            from app.services.model_registry import ModelRegistry

            reg = ModelRegistry()
            entry = reg.get(model)
            if entry:
                return str(entry["path"]).replace("/", chr(92))
        except Exception:
            pass
        return model

    def _resolve_artifact_name(self, name: str, kind: str) -> str:
        """Resuelve un nombre de artefacto (LoRA o VAE) contra el registry.

        Si lo encuentra, devuelve ``entry['path']`` con separador Windows (como
        ``_resolve_model_name``). Si no, devuelve ``name`` tal cual.
        """
        try:
            from app.services.model_registry import ModelRegistry

            reg = ModelRegistry()
            # El registry guarda `name` único, así que probamos lookup directo
            # y luego por kind/family para tolerar nombres no registrados.
            entry = reg.get(name)
            if entry and entry.get("kind", "").lower() == kind.lower():
                return str(entry["path"]).replace("/", chr(92))
            candidates = reg.filter(kind=kind)
            for cand in candidates:
                if cand.get("name", "").lower() == name.lower():
                    return str(cand["path"]).replace("/", chr(92))
        except Exception:
            pass
        return name

    def _apply_advanced(
        self,
        workflow: Workflow,
        sampler: str | None = None,
        scheduler: str | None = None,
        clip_skip: int | None = None,
        vae: str | None = None,
        loras: list[JsonObject] | None = None,
    ) -> Workflow:
        """Aplica settings avanzados (LoRAs, clip_skip, VAE, sampler) al workflow.

        Muta el dict en su lugar. Localiza los nodos por ``class_type`` para
        ser robusto a ids distintos entre txt2img/img2img/inpaint.

        Orden interno: loras → clip_skip → vae → sampler.
        """
        # 1) LoRAs: cadena LoraLoader en serie, recableando model/clip.
        if loras:
            checkpoint_id = self._find_node_id(workflow, "CheckpointLoaderSimple")
            if checkpoint_id is not None:
                self._insert_lora_chain(workflow, loras, checkpoint_id)

        # 2) CLIPSetLastLayer: se interpone entre el último productor de clip
        #    (lora chain o checkpoint) y los CLIPTextEncode.
        if clip_skip is not None:
            self._insert_clip_skip(workflow, int(clip_skip))

        # 3) VAE: un VAELoader único, recableado a VAEDecode/VAEEncode/VAEEncodeForInpaint.
        if vae:
            self._insert_vae(workflow, vae)

        # 4) Sampler/scheduler: setear en todo KSampler.
        if sampler is not None or scheduler is not None:
            for node in workflow.values():
                if node.get("class_type") == "KSampler":
                    inputs = node.setdefault("inputs", {})
                    if sampler is not None:
                        inputs["sampler_name"] = sampler
                    if scheduler is not None:
                        inputs["scheduler"] = scheduler

        return workflow

    @staticmethod
    def _find_node_id(workflow: Workflow, class_type: str) -> str | None:
        for node_id, node in workflow.items():
            if node.get("class_type") == class_type:
                return node_id
        return None

    def _insert_lora_chain(
        self,
        workflow: Workflow,
        loras: list[JsonObject],
        checkpoint_id: str,
    ) -> None:
        """Inserta nodos ``LoraLoader`` encadenados entre checkpoint y samplers.

        El primero toma model/clip del CheckpointLoaderSimple; cada siguiente
        del anterior. Recablea:
          - todo ``KSampler.inputs.model`` → último LoraLoader
          - todo ``CLIPTextEncode.inputs.clip`` → último LoraLoader
        """
        prev_model = [checkpoint_id, 0]
        prev_clip = [checkpoint_id, 1]

        last_id: str | None = None
        for idx, lora in enumerate(loras):
            name = lora.get("name") if isinstance(lora, dict) else None
            if not name:
                continue
            strength_raw = lora.get("strength", 1.0) if isinstance(lora, dict) else 1.0
            try:
                strength = float(strength_raw)
            except (TypeError, ValueError):
                strength = 1.0

            resolved = self._resolve_artifact_name(name, "lora")
            node_id = f"lora_{idx}"
            # Evitar colisión con ids existentes (no debería pasar, pero por las dudas).
            counter = idx
            while node_id in workflow:
                counter += 1
                node_id = f"lora_{counter}"

            workflow[node_id] = {
                "inputs": {
                    "model": list(prev_model),
                    "clip": list(prev_clip),
                    "lora_name": resolved,
                    "strength_model": strength,
                    "strength_clip": strength,
                },
                "class_type": "LoraLoader",
                "_meta": {"title": f"LoRA {name}"},
            }

            prev_model = [node_id, 0]
            prev_clip = [node_id, 1]
            last_id = node_id

        if last_id is not None:
            for node in workflow.values():
                ct = node.get("class_type")
                inputs = node.get("inputs")
                if not isinstance(inputs, dict):
                    continue
                if ct == "KSampler" and inputs.get("model") == [checkpoint_id, 0]:
                    inputs["model"] = [last_id, 0]
                elif ct == "CLIPTextEncode" and inputs.get("clip") == [checkpoint_id, 1]:
                    inputs["clip"] = [last_id, 1]

    def _insert_diffusion_lora_chain(
        self,
        workflow: Workflow,
        loras: list[JsonObject],
    ) -> None:
        """Inserta ``LoraLoaderModelOnly`` encadenados en un grafo diffusion-only.

        A diferencia de ``_insert_lora_chain`` (all-in-one: ``LoraLoader``
        model+clip desde el CheckpointLoaderSimple), las familias diffusion-only
        cargan el transformer con ``UNETLoader`` y el CLIP por separado. El nodo
        oficial de ComfyUI para LoRAs de flux/diffusion es
        ``LoraLoaderModelOnly`` (solo model, encadenable). Recablea todo input
        que leyera ``[unet_id, 0]`` al ultimo LoRA. Al ser model-only no toca el
        CLIP, asi que el mismo patron sirve para anima/zimage/flux2 (la LoRA se
        aplica sobre el model crudo, antes de cualquier ModelSampling/Guider).
        """
        # Localizar el productor de model (UNETLoader).
        unet_id = None
        for nid, node in workflow.items():
            if isinstance(node, dict) and node.get("class_type") == "UNETLoader":
                unet_id = nid
                break
        if unet_id is None:
            logger.warning(
                "diffusion lora: no se encontro UNETLoader en el grafo; se ignoran los loras"
            )
            return

        prev_model = [unet_id, 0]
        last_id: str | None = None
        for idx, lora in enumerate(loras):
            name = lora.get("name") if isinstance(lora, dict) else None
            if not name:
                continue
            strength_raw = lora.get("strength", 1.0) if isinstance(lora, dict) else 1.0
            try:
                strength = float(strength_raw)
            except (TypeError, ValueError):
                strength = 1.0

            resolved = self._resolve_artifact_name(name, "lora")
            node_id = f"dlora_{idx}"
            counter = idx
            while node_id in workflow:
                counter += 1
                node_id = f"dlora_{counter}"

            workflow[node_id] = {
                "inputs": {
                    "model": list(prev_model),
                    "lora_name": resolved,
                    "strength_model": strength,
                },
                "class_type": "LoraLoaderModelOnly",
                "_meta": {"title": f"LoRA {name}"},
            }
            prev_model = [node_id, 0]
            last_id = node_id

        if last_id is not None:
            # Recablear todo consumidor del model del UNETLoader al ultimo LoRA.
            # Se saltan los propios nodos LoRA: el primero debe seguir leyendo
            # ``[unet_id, 0]`` (los demas ya leen del LoRA anterior).
            for nid, node in workflow.items():
                if nid.startswith("dlora_"):
                    continue
                inputs = node.get("inputs")
                if not isinstance(inputs, dict):
                    continue
                for key, val in inputs.items():
                    if val == [unet_id, 0]:
                        inputs[key] = [last_id, 0]

    def _insert_clip_skip(self, workflow: Workflow, clip_skip: int) -> None:
        """Inserta un ``CLIPSetLastLayer`` antes de los ``CLIPTextEncode``.

        Toma el clip que estén leyendo los encode en ese momento (sea del
        checkpoint o del último LoraLoader) y los re-cablea a él.
        """
        # Detectar el productor de clip actual observando qué hay conectado
        # a los CLIPTextEncode.
        producers: set[tuple[str, int]] = set()
        for node in workflow.values():
            if node.get("class_type") == "CLIPTextEncode":
                clip_in = node.get("inputs", {}).get("clip")
                if isinstance(clip_in, list) and len(clip_in) == 2:
                    producers.add((str(clip_in[0]), int(clip_in[1])))

        # Si por alguna razón no hay producers, caer al checkpoint.
        if not producers:
            ckpt = self._find_node_id(workflow, "CheckpointLoaderSimple")
            if ckpt is None:
                return
            producers = {(ckpt, 1)}

        # Si todos los encode leen del mismo nodo, lo usamos tal cual.
        # Si leen de varios, usamos uno representativo (el primero) y
        # recableamos todos al nuevo CLIPSetLastLayer.
        src = next(iter(producers))

        clip_id = "clip_skip"
        counter = 0
        while clip_id in workflow:
            counter += 1
            clip_id = f"clip_skip_{counter}"

        workflow[clip_id] = {
            "inputs": {
                "clip": [src[0], src[1]],
                "stop_at_clip_layer": -abs(clip_skip),
            },
            "class_type": "CLIPSetLastLayer",
            "_meta": {"title": "CLIP Skip"},
        }

        for node in workflow.values():
            if node.get("class_type") == "CLIPTextEncode":
                inputs = node.get("inputs")
                if isinstance(inputs, dict) and isinstance(inputs.get("clip"), list):
                    inputs["clip"] = [clip_id, 0]

    def _insert_vae(self, workflow: Workflow, vae: str) -> None:
        """Inserta un ``VAELoader`` y lo conecta a nodos que consumen VAE."""
        resolved = self._resolve_artifact_name(vae, "vae")
        vae_id = "vae_loader"
        counter = 0
        while vae_id in workflow:
            counter += 1
            vae_id = f"vae_loader_{counter}"

        workflow[vae_id] = {
            "inputs": {"vae_name": resolved},
            "class_type": "VAELoader",
            "_meta": {"title": "Load VAE"},
        }

        vae_consumers = {"VAEDecode", "VAEEncode", "VAEEncodeForInpaint"}
        for node in workflow.values():
            if node.get("class_type") in vae_consumers:
                inputs = node.get("inputs")
                if isinstance(inputs, dict) and "vae" in inputs:
                    inputs["vae"] = [vae_id, 0]
