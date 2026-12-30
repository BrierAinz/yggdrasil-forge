"""Detección de familia de un modelo leyendo el header safetensors.

La arquitectura se infiere de los nombres de tensores del header (fuente de
verdad); el nombre del archivo aporta la sub-familia (Illustrious y Pony son
SDXL de arquitectura, pero familias distintas para la UI).
"""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path


def leer_keys_safetensors(path: Path) -> list[str]:
    """Lee solo el header JSON de un .safetensors (no carga tensores)."""
    with path.open("rb") as fh:
        (n,) = struct.unpack("<Q", fh.read(8))
        header = json.loads(fh.read(n))
    return [k for k in header.keys() if k != "__metadata__"]


def detectar_arch(keys: list[str]) -> str | None:
    joined = "\n".join(keys)
    if "double_blocks" in joined or "single_blocks" in joined:
        return "flux"
    if "conditioner.embedders.1" in joined or "conditioner.embedders.0" in joined:
        return "sdxl"
    if "cond_stage_model.transformer" in joined:
        return "sd15"
    if "lora_unet_double_blocks" in joined or "lora_transformer_" in joined:
        return "flux"
    if "lora_unet_input_blocks" in joined or "lora_unet_output_blocks" in joined:
        return "sdxl"
    return None


def familia_por_nombre(name: str) -> str | None:
    n = name.lower()
    # Los publicadores escriben el separador como quieren: "flux2", "flux-2" y
    # "FLUX.2" son el mismo modelo, e igual "zimage" vs "Z-Image". Sin cubrir
    # las variantes con punto/guion, artefactos oficiales quedan sin familia:
    # los ControlNet de estas arquitecturas se llaman literalmente
    # "Z-Image-Turbo-Fun-Controlnet-Union-2.1" y "FLUX.2-dev-Fun-Controlnet-
    # Union", y sin clasificar la UI no los ofrece nunca (el panel de control
    # solo aparece si hay uno de la arquitectura del checkpoint).
    if "klein" in n or re.search(r"flux[._-]?2", n):
        return "flux2-klein"
    if "anima" in n:
        return "anima"
    if re.search(r"zit|zib|-ziv|z[._-]?image", n):
        return "zimage"
    if re.search(r"-il|illustrious", n):
        return "illustrious"
    if "pony" in n:
        return "pony"
    if "noob" in n:
        return "noobai"
    # Último recurso por nombre: VAEs y similares no delatan arquitectura por header.
    if "sdxl" in n or re.search(r"(^|[_-])xl([_-]|$)", n):
        return "sdxl"
    if re.search(r"sd\s*-?1[._]5|ft-mse|840000", n):
        return "sd15"
    return None


def detectar_familia(path: Path) -> str | None:
    """Combina header y nombre. Devuelve None si no se puede clasificar."""
    por_nombre = familia_por_nombre(path.stem)
    arch = None
    if path.suffix == ".safetensors" and path.exists():
        try:
            arch = detectar_arch(leer_keys_safetensors(path))
        except Exception:
            arch = None
    familia = por_nombre or arch
    if familia == "flux":
        familia = "flux2-klein" if "klein" in path.stem.lower() else "flux1"
    return familia


_CLIP_MARKERS = ("conditioner.embedders", "cond_stage_model", "text_encoders.")
_VAE_MARKERS = ("first_stage_model",)
_UNET_MARKERS = ("model.diffusion_model", "diffusion_model.", "double_blocks", "single_blocks")


def detectar_componentes(path: Path) -> dict[str, bool]:
    """Reporta qué componentes trae embebidos un .safetensors.

    -> ``{"unet": bool, "clip": bool, "vae": bool}``

    Lee SOLO el header safetensors (nunca carga tensores) y NUNCA lanza:
    ante cualquier error devuelve todo False.

    Reglas verificadas contra los 17 checkpoints reales:
    - ``clip``: alguna key contiene ``conditioner.embedders`` o
      ``cond_stage_model`` o ``text_encoders.``
    - ``vae``: alguna key contiene ``first_stage_model`` o empieza con ``vae.``
    - ``unet``: alguna key contiene ``model.diffusion_model`` o
      ``diffusion_model.`` o ``double_blocks`` o ``single_blocks``; si el
      archivo tiene keys pero no matchea clip ni vae, se asume unet=True
      (los diffusion-only usan prefijo ``model.`` a secas).
    """
    vacio = {"unet": False, "clip": False, "vae": False}
    try:
        keys = leer_keys_safetensors(path)
    except Exception:
        return dict(vacio)
    if not keys:
        return dict(vacio)
    joined = "\n".join(keys)
    clip = any(m in joined for m in _CLIP_MARKERS)
    vae = any(m in joined for m in _VAE_MARKERS) or any(k.startswith("vae.") for k in keys)
    unet = any(m in joined for m in _UNET_MARKERS) or (not clip and not vae)
    return {"unet": unet, "clip": clip, "vae": vae}


def es_all_in_one(path: Path) -> bool:
    """True si trae unet + clip + vae (sirve con CheckpointLoaderSimple).

    Nunca lanza: ante cualquier error devuelve False.
    """
    try:
        comp = detectar_componentes(path)
    except Exception:
        return False
    return comp["unet"] and comp["clip"] and comp["vae"]
