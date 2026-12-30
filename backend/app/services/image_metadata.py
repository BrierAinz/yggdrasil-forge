"""Extracción de parámetros de generación desde los text chunks de un PNG.

ComfyUI embebe la clave "prompt" con el workflow JSON; de ahí se recuperan
modelo, prompts, seed, sampler, LoRAs, etc. buscando nodos por class_type.

Las imágenes generadas en la nube (Seedream) no traen workflow de ComfyUI;
embeben un chunk "forja" con un JSON simple del que se recuperan prompt,
tamaño y modelo para que la galería también muestre sus parámetros.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image


def _extraer_metadata_forja(path: Path) -> dict[str, Any] | None:
    """Lee el chunk "forja" de un PNG cloud y devuelve sus parámetros normalizados."""
    try:
        with Image.open(path) as img:
            raw = getattr(img, "text", {}).get("forja")
            width, height = img.size
    except Exception:
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return {
        "model": "seedream-5.0 (cloud)",
        "prompt": data.get("prompt"),
        "width": width,
        "height": height,
        "source": "seedream",
    }


def extraer_metadata(path: Path) -> dict[str, Any] | None:
    """Devuelve los parámetros de generación o None si el PNG no trae workflow."""
    try:
        with Image.open(path) as img:
            raw = getattr(img, "text", {}).get("prompt")
    except Exception:
        return None
    if not raw:
        return _extraer_metadata_forja(path)
    try:
        workflow = json.loads(raw)
    except json.JSONDecodeError:
        return None
    # El chunk "prompt" es JSON válido pero puede no ser un objeto: una lista,
    # un número, un string o null (PNG manipulado, corrupto o escrito por otra
    # herramienta) pasan ``json.loads`` y luego ``.values()`` reventaba con
    # AttributeError FUERA del try — y como ``search_images`` llama esto dentro
    # de su bucle sin capturar, una sola imagen así tumbaba la galería entera
    # con un 500. Mismo guard que ``_extraer_metadata_forja`` ya tiene.
    if not isinstance(workflow, dict):
        return None

    resultado: dict[str, Any] = {"loras": []}
    for node in workflow.values():
        if not isinstance(node, dict):
            continue
        ct = node.get("class_type")
        inputs = node.get("inputs", {})
        if ct == "CheckpointLoaderSimple":
            resultado["model"] = inputs.get("ckpt_name")
        elif ct == "UNETLoader":
            # Familias diffusion-only (anima/zimage/flux2) cargan el transformer
            # por separado con UNETLoader en vez de CheckpointLoaderSimple.
            resultado["model"] = inputs.get("unet_name")
        elif ct == "KSampler":
            for campo in ("seed", "steps", "cfg", "sampler_name", "scheduler", "denoise"):
                if campo in inputs:
                    resultado[campo] = inputs[campo]
        elif ct == "RandomNoise":
            # flux2: la semilla vive en RandomNoise (el grafo no tiene KSampler).
            if "noise_seed" in inputs:
                resultado.setdefault("seed", inputs["noise_seed"])
        elif ct == "Flux2Scheduler":
            # flux2: los pasos viven en el scheduler.
            if "steps" in inputs:
                resultado.setdefault("steps", inputs["steps"])
        elif ct in ("EmptyLatentImage", "EmptySD3LatentImage", "EmptyFlux2LatentImage"):
            resultado["width"] = inputs.get("width")
            resultado["height"] = inputs.get("height")
        elif ct == "CLIPTextEncode":
            titulo = node.get("_meta", {}).get("title", "")
            if "Negative" in titulo:
                resultado["negative_prompt"] = inputs.get("text")
            else:
                resultado.setdefault("prompt", inputs.get("text"))
        elif ct in ("LoraLoader", "LoraLoaderModelOnly"):
            # LoraLoaderModelOnly = LoRAs de las familias diffusion-only.
            resultado["loras"].append({
                "name": inputs.get("lora_name"),
                "strength": inputs.get("strength_model"),
            })
        elif ct == "CLIPSetLastLayer":
            stop = inputs.get("stop_at_clip_layer")
            if stop is not None:
                resultado["clip_skip"] = abs(stop)
        elif ct == "VAELoader":
            resultado["vae"] = inputs.get("vae_name")
    return resultado
