"""Tests de los templates diffusion-only (anima / zimage / flux2).

Sin necesitar ComfyUI: sustituyen los placeholders mustache con valores de
ejemplo y verifican que el resultado es JSON válido y que todos los nodos
referenciados en cada ``inputs`` existen en el grafo (detecta links rotos).
"""

import json
import re
from pathlib import Path

WORKFLOWS_DIR = Path(__file__).resolve().parents[1] / "app" / "workflows"

# Valores de ejemplo para TODOS los placeholders conocidos (los que no aplique
# un template simplemente no los usa).
VALORES = {
    "model": "modelo_ejemplo.safetensors",
    "positive_prompt": "un gato astronauta, obra maestra",
    "negative_prompt": "borroso, mala calidad",
    "seed": "123456789",
    "steps": "20",
    "cfg": "4.5",
    "width": "1024",
    "height": "1024",
    "text_encoder": "encoder_ejemplo.safetensors",
    "clip_type": "stable_diffusion",
    "vae": "vae_ejemplo.safetensors",
    "sampler": "euler",
    "scheduler": "simple",
}

_PLACEHOLDER_RE = re.compile(r"\{\{(\w+)\}\}")


def _render(template_name: str) -> dict:
    raw = (WORKFLOWS_DIR / template_name).read_text(encoding="utf-8")
    placeholders = set(_PLACEHOLDER_RE.findall(raw))
    faltantes = placeholders - set(VALORES)
    assert not faltantes, f"{template_name}: placeholders sin valor de ejemplo: {faltantes}"
    for clave, valor in VALORES.items():
        raw = raw.replace("{{%s}}" % clave, valor)
    assert not _PLACEHOLDER_RE.search(raw), f"{template_name}: quedaron placeholders sin sustituir"
    return json.loads(raw)


def _assert_links_validos(workflow: dict, template_name: str) -> None:
    for node_id, node in workflow.items():
        assert "class_type" in node, f"{template_name}:{node_id} sin class_type"
        for input_name, valor in node.get("inputs", {}).items():
            if isinstance(valor, list):
                assert len(valor) == 2, (
                    f"{template_name}:{node_id}.{input_name} link mal formado: {valor}"
                )
                ref_id, ref_slot = valor
                assert ref_id in workflow, (
                    f"{template_name}:{node_id}.{input_name} referencia nodo inexistente '{ref_id}'"
                )
                assert isinstance(ref_slot, int), (
                    f"{template_name}:{node_id}.{input_name} slot no entero: {ref_slot}"
                )


def test_templates_existen():
    for nombre in ("anima_base.json", "zimage_base.json", "flux2_base.json"):
        assert (WORKFLOWS_DIR / nombre).is_file(), f"falta {nombre}"


def test_anima_grafo_valido():
    wf = _render("anima_base.json")
    _assert_links_validos(wf, "anima_base.json")
    clases = {n["class_type"] for n in wf.values()}
    assert clases == {
        "UNETLoader",
        "CLIPLoader",
        "VAELoader",
        "CLIPTextEncode",
        "EmptyLatentImage",
        "KSampler",
        "VAEDecode",
        "SaveImage",
    }
    # El KSampler toma el modelo directo del UNETLoader
    ksampler = next(n for n in wf.values() if n["class_type"] == "KSampler")
    unet_id = next(k for k, n in wf.items() if n["class_type"] == "UNETLoader")
    assert ksampler["inputs"]["model"] == [unet_id, 0]


def test_zimage_grafo_valido():
    wf = _render("zimage_base.json")
    _assert_links_validos(wf, "zimage_base.json")
    clases = {n["class_type"] for n in wf.values()}
    assert "EmptySD3LatentImage" in clases
    assert "ModelSamplingAuraFlow" in clases
    assert "ConditioningZeroOut" in clases
    # No hay CLIPTextEncode negativo: el negativo es ConditioningZeroOut del positivo
    encodes = [n for n in wf.values() if n["class_type"] == "CLIPTextEncode"]
    assert len(encodes) == 1
    zero = next(n for n in wf.values() if n["class_type"] == "ConditioningZeroOut")
    positivo_id = next(k for k, n in wf.items() if n["class_type"] == "CLIPTextEncode")
    assert zero["inputs"]["conditioning"] == [positivo_id, 0]
    # El KSampler toma el MODEL de ModelSamplingAuraFlow, no del UNETLoader
    ksampler = next(n for n in wf.values() if n["class_type"] == "KSampler")
    auraflow_id = next(k for k, n in wf.items() if n["class_type"] == "ModelSamplingAuraFlow")
    assert ksampler["inputs"]["model"] == [auraflow_id, 0]
    assert ksampler["inputs"]["negative"] == [
        next(k for k, n in wf.items() if n["class_type"] == "ConditioningZeroOut"),
        0,
    ]


def test_flux2_grafo_valido():
    wf = _render("flux2_base.json")
    _assert_links_validos(wf, "flux2_base.json")
    clases = {n["class_type"] for n in wf.values()}
    assert clases == {
        "UNETLoader",
        "CLIPLoader",
        "VAELoader",
        "CLIPTextEncode",
        "EmptyFlux2LatentImage",
        "RandomNoise",
        "CFGGuider",
        "KSamplerSelect",
        "Flux2Scheduler",
        "SamplerCustomAdvanced",
        "VAEDecode",
        "SaveImage",
    }
    # Flux2Scheduler NO toma model: solo steps/width/height
    scheduler = next(n for n in wf.values() if n["class_type"] == "Flux2Scheduler")
    assert "model" not in scheduler["inputs"]
    assert set(scheduler["inputs"]) == {"steps", "width", "height"}
    # SamplerCustomAdvanced toma las 5 entradas y VAEDecode usa su salida 0
    sampler = next(n for n in wf.values() if n["class_type"] == "SamplerCustomAdvanced")
    assert set(sampler["inputs"]) == {"noise", "guider", "sampler", "sigmas", "latent_image"}
    decode = next(n for n in wf.values() if n["class_type"] == "VAEDecode")
    sampler_id = next(k for k, n in wf.items() if n["class_type"] == "SamplerCustomAdvanced")
    assert decode["inputs"]["samples"] == [sampler_id, 0]
