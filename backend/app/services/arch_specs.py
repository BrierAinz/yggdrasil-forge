"""Specs de arquitectura por familia de modelo.

Declara, por familia, cómo se construye su workflow en ComfyUI:
- Familias ``all_in_one`` (SDXL / Illustrious / Pony / NoobAI / SD1.5): el
  checkpoint trae transformer + CLIP + VAE en un solo archivo y se carga con
  ``CheckpointLoaderSimple``.
- Familias diffusion-only (anima / zimage / flux2-klein): el .safetensors trae
  SOLO el transformer; se cargan con ``UNETLoader`` + ``CLIPLoader`` +
  ``VAELoader`` usando archivos separados de ``text_encoders/`` y ``vae/``.

Los valores salen de los templates oficiales de ComfyUI 0.28.0, verificados
contra ``/object_info``. Los steps/cfg de las familias all-in-one reflejan los
defaults actuales del motor (``steps=30``, ``cfg=7.0``).

Este módulo es puramente declarativo: nadie lo consume todavía (eso es M2).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class ArchSpec:
    """Cómo se construye el workflow de una familia."""

    familia: str
    template: str  # nombre del archivo en app/workflows/
    all_in_one: bool  # True = CheckpointLoaderSimple, False = UNETLoader
    text_encoder: str | None  # archivo esperado en text_encoders/
    clip_type: str | None  # tipo del nodo CLIPLoader
    vae: str | None  # archivo esperado en vae/
    steps: int
    cfg: float
    sampler: str
    scheduler: str | None


# Defaults de las familias all-in-one = defaults actuales del motor.
_ALL_IN_ONE_TEMPLATE = "txt2img_base.json"
_ALL_IN_ONE_STEPS = 30
_ALL_IN_ONE_CFG = 7.0
_ALL_IN_ONE_SAMPLER = "euler_ancestral"
_ALL_IN_ONE_SCHEDULER = "normal"

# Text encoder por defecto de flux2-klein: el checkpoint local
# (example-9b-bf16, 17 GB) es 9B bf16, así que usa el encoder
# del 9B. Sobreescribible por env var para el caso 4B.
FLUX2_TEXT_ENCODER_DEFAULT = "qwen_3_8b_fp8mixed.safetensors"
FLUX2_TEXT_ENCODER_ENV = "FORJA_FLUX2_TEXT_ENCODER"

_SPECS: dict[str, ArchSpec] = {
    familia: ArchSpec(
        familia=familia,
        template=_ALL_IN_ONE_TEMPLATE,
        all_in_one=True,
        text_encoder=None,
        clip_type=None,
        vae=None,
        steps=_ALL_IN_ONE_STEPS,
        cfg=_ALL_IN_ONE_CFG,
        sampler=_ALL_IN_ONE_SAMPLER,
        scheduler=_ALL_IN_ONE_SCHEDULER,
    )
    for familia in ("sdxl", "illustrious", "pony", "noobai", "sd15")
}

_SPECS["anima"] = ArchSpec(
    familia="anima",
    template="anima_base.json",
    all_in_one=False,
    text_encoder="qwen_3_06b_base.safetensors",
    clip_type="stable_diffusion",
    vae="qwen_image_vae.safetensors",
    steps=30,
    cfg=4.0,
    sampler="er_sde",
    scheduler="simple",
)

_SPECS["zimage"] = ArchSpec(
    familia="zimage",
    template="zimage_base.json",
    all_in_one=False,
    text_encoder="qwen_3_4b.safetensors",
    clip_type="lumina2",
    vae="ae.safetensors",
    steps=8,
    cfg=1.0,
    sampler="res_multistep",
    scheduler="simple",
)

_SPECS["flux2-klein"] = ArchSpec(
    familia="flux2-klein",
    template="flux2_base.json",
    all_in_one=False,
    text_encoder=FLUX2_TEXT_ENCODER_DEFAULT,
    clip_type="flux2",
    vae="flux2-vae.safetensors",
    steps=20,
    cfg=5.0,
    sampler="euler",
    scheduler=None,  # flux2 usa Flux2Scheduler, no el campo scheduler de KSampler
)


def spec_para(familia: str) -> ArchSpec | None:
    """Devuelve el ArchSpec de una familia, o None si es desconocida.

    Nunca lanza. Para ``flux2-klein`` aplica el override de la env var
    ``FORJA_FLUX2_TEXT_ENCODER`` si está seteada (caso checkpoint 4B).
    """
    spec = _SPECS.get(familia)
    if spec is None:
        return None
    if familia == "flux2-klein":
        override = os.environ.get(FLUX2_TEXT_ENCODER_ENV, "").strip()
        if override:
            spec = replace(spec, text_encoder=override)
    return spec


def familias_conocidas() -> tuple[str, ...]:
    """Tupla con todas las familias declaradas (orden estable)."""
    return tuple(_SPECS.keys())


# Defaults actuales del motor cuando no hay spec (camino permisivo SDXL).
_UI_DEFAULT_STEPS = 30
_UI_DEFAULT_CFG = 7.0
_UI_DEFAULT_SAMPLER = ""
_UI_DEFAULT_SCHEDULER = ""

_SUPPORTS_ALL = {
    "supports_loras": True,
    "supports_controlnet": True,
    "supports_vae_override": True,
    "supports_clip_skip": True,
    "supports_sampler_override": True,
}


def capacidades_ui(familia: str | None) -> dict[str, object]:
    """Capacidades de UI de una familia (qué controles aplican y defaults).

    Para familias desconocidas o None -> asume all-in-one permisivo (no rompe
    la UI de SDXL). Para diffusion-only, ``supports_loras`` (LoraLoaderModelOnly)
    y ``supports_controlnet`` (injerto sobre KSampler/CFGGuider) son True; vae y
    clip_skip siguen en False porque esos nodos no existen en sus templates.
    steps/cfg/sampler son los recomendados de la spec (pisables por override
    per-request).

    Describe lo que el MOTOR sabe hacer con la familia, no lo que hay instalado:
    un ControlNet solo sirve si es de la misma arquitectura, y de eso sabe el
    registry. El router refina ``supports_controlnet`` con el catálogo real.
    """
    spec = spec_para(familia) if familia else None
    if spec is None:
        # Camino permisivo: lo que la UI hace hoy con SDXL y desconocidos.
        return {
            "familia": familia,
            "all_in_one": True,
            "diffusion_only": False,
            "steps": _UI_DEFAULT_STEPS,
            "cfg": _UI_DEFAULT_CFG,
            "sampler": _UI_DEFAULT_SAMPLER,
            "scheduler": _UI_DEFAULT_SCHEDULER,
            **_SUPPORTS_ALL,
        }
    if spec.all_in_one:
        # Familia conocida all-in-one: todos los controles aplican, pero los
        # steps/cfg recomendados salen de la spec.
        return {
            "familia": familia,
            "all_in_one": True,
            "diffusion_only": False,
            "steps": spec.steps,
            "cfg": spec.cfg,
            "sampler": _UI_DEFAULT_SAMPLER,
            "scheduler": _UI_DEFAULT_SCHEDULER,
            **_SUPPORTS_ALL,
        }
    # Diffusion-only: el motor soporta loras (LoraLoaderModelOnly) y controlnet
    # (mismo injerto que all-in-one), pero no vae/clip_skip: esos nodos no
    # existen en sus templates. La UI muestra el picker de loras, el panel de
    # control y los recomendados de la spec (pisables por override).
    _soportado = {"supports_loras", "supports_controlnet"}
    return {
        "familia": familia,
        "all_in_one": False,
        "diffusion_only": True,
        "steps": spec.steps,
        "cfg": spec.cfg,
        "sampler": spec.sampler,
        "scheduler": spec.scheduler,
        **{key: (key in _soportado) for key in _SUPPORTS_ALL},
    }
