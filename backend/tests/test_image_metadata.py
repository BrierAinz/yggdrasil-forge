"""Tests de extracción de metadata y descarga JPEG."""

import json
from pathlib import Path

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from app.services.image_metadata import extraer_metadata


def _png_con_workflow(path: Path, workflow: dict) -> None:
    img = Image.new("RGB", (8, 8), "red")
    info = PngInfo()
    info.add_text("prompt", json.dumps(workflow))
    img.save(path, pnginfo=info)


def test_extrae_parametros_del_workflow(tmp_path):
    wf = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "SOL-ILv1.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "un lobo"}, "_meta": {"title": "Positive Prompt"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "borroso"}, "_meta": {"title": "Negative Prompt"}},
        "4": {"class_type": "KSampler", "inputs": {"seed": 7, "steps": 20, "cfg": 6.0, "sampler_name": "dpmpp_2m", "scheduler": "karras"}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": 768, "height": 1024}},
        "lora_0": {"class_type": "LoraLoader", "inputs": {"lora_name": "RATA2.safetensors", "strength_model": 0.8}},
    }
    f = tmp_path / "img.png"
    _png_con_workflow(f, wf)
    meta = extraer_metadata(f)
    assert meta["model"] == "SOL-ILv1.safetensors"
    assert meta["prompt"] == "un lobo"
    assert meta["negative_prompt"] == "borroso"
    assert meta["seed"] == 7
    assert meta["sampler_name"] == "dpmpp_2m"
    assert meta["width"] == 768
    assert meta["loras"] == [{"name": "RATA2.safetensors", "strength": 0.8}]


def test_png_sin_workflow_devuelve_none(tmp_path):
    f = tmp_path / "plano.png"
    Image.new("RGB", (8, 8), "blue").save(f)
    assert extraer_metadata(f) is None


def test_archivo_corrupto_devuelve_none(tmp_path):
    f = tmp_path / "roto.png"
    f.write_bytes(b"no soy un png")
    assert extraer_metadata(f) is None


def test_extrae_parametros_de_workflow_diffusion_only(tmp_path):
    """Grafo diffusion-only (flux2 + LoRA model-only): model del UNETLoader, dims
    del latente flux2, seed de RandomNoise, steps del Flux2Scheduler, y el LoRA."""
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux2_klein.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "un dragon"}, "_meta": {"title": "Positive Prompt"}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "feo"}, "_meta": {"title": "Negative Prompt"}},
        "6": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": 1024, "height": 1344}},
        "7": {"class_type": "RandomNoise", "inputs": {"noise_seed": 12345}},
        "10": {"class_type": "Flux2Scheduler", "inputs": {"steps": 20}},
        "dlora_0": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "estilo.safetensors", "strength_model": 0.7}},
    }
    f = tmp_path / "flux.png"
    _png_con_workflow(f, wf)
    meta = extraer_metadata(f)
    assert meta["model"] == "flux2_klein.safetensors"
    assert meta["prompt"] == "un dragon"
    assert meta["negative_prompt"] == "feo"
    assert meta["seed"] == 12345
    assert meta["steps"] == 20
    assert meta["width"] == 1024
    assert meta["height"] == 1344
    assert meta["loras"] == [{"name": "estilo.safetensors", "strength": 0.7}]
