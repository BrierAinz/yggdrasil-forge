"""Tests de detectar_componentes() y es_all_in_one() con headers sintéticos.

NO usan los checkpoints reales (pesan GB): construyen headers safetensors
sintéticos en tmp_path (8 bytes little-endian con el largo del header JSON +
el JSON con las keys). Casos calibrados con los archivos reales:
- SOL-ILv1.safetensors (SDXL): unet+clip+vae -> all-in-one True
- exampleAnima_baseV1.safetensors: solo unet (prefijo model) -> False
- SOL-ZIv1.safetensors: unet+vae, sin clip -> False
- example-9b-bf16.safetensors: solo unet -> False
"""

import json
import struct
from pathlib import Path

from app.services.family_detect import detectar_componentes, es_all_in_one


def _safetensors_falso(path: Path, keys: list[str]) -> None:
    header = {k: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for k in keys}
    raw = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\x00\x00")


# --- Casos calibrados con checkpoints reales ---------------------------------


def test_sdxl_all_in_one(tmp_path):
    """SOL-ILv1: unet + clip + vae -> all-in-one True."""
    f = tmp_path / "SOL-ILv1.safetensors"
    _safetensors_falso(
        f,
        [
            "model.diffusion_model.input_blocks.0.0.weight",
            "conditioner.embedders.0.transformer.text_model.encoder.layers.0.mlp.fc1.weight",
            "first_stage_model.encoder.conv_in.weight",
        ],
    )
    assert detectar_componentes(f) == {"unet": True, "clip": True, "vae": True}
    assert es_all_in_one(f) is True


def test_anima_diffusion_only(tmp_path):
    """exampleAnima_baseV1: solo unet (prefijo model a secas) -> False."""
    f = tmp_path / "exampleAnima_baseV1.safetensors"
    _safetensors_falso(
        f,
        [
            "model.layers.0.self_attn.q_proj.weight",
            "model.layers.1.mlp.gate_proj.weight",
        ],
    )
    assert detectar_componentes(f) == {"unet": True, "clip": False, "vae": False}
    assert es_all_in_one(f) is False


def test_zimage_unet_y_vae_sin_clip(tmp_path):
    """SOL-ZIv1: unet + vae, sin clip -> False."""
    f = tmp_path / "SOL-ZIv1.safetensors"
    _safetensors_falso(
        f,
        [
            "model.diffusion_model.blocks.0.attn.to_q.weight",
            "first_stage_model.decoder.conv_out.weight",
        ],
    )
    assert detectar_componentes(f) == {"unet": True, "clip": False, "vae": True}
    assert es_all_in_one(f) is False


def test_flux2_klein_diffusion_only(tmp_path):
    """example-9b-bf16: solo unet (double/single blocks) -> False."""
    f = tmp_path / "example-9b-bf16.safetensors"
    _safetensors_falso(
        f,
        [
            "double_blocks.0.img_attn.qkv.weight",
            "single_blocks.0.linear1.weight",
        ],
    )
    assert detectar_componentes(f) == {"unet": True, "clip": False, "vae": False}
    assert es_all_in_one(f) is False


# --- Reglas individuales ------------------------------------------------------


def test_clip_por_cond_stage_model(tmp_path):
    f = tmp_path / "sd15.safetensors"
    _safetensors_falso(
        f,
        [
            "model.diffusion_model.input_blocks.1.1.transformer_blocks.0.attn1.to_k.weight",
            "cond_stage_model.transformer.text_model.encoder.layers.0.self_attn.k_proj.weight",
            "first_stage_model.encoder.down.0.block.0.norm1.weight",
        ],
    )
    assert detectar_componentes(f) == {"unet": True, "clip": True, "vae": True}
    assert es_all_in_one(f) is True


def test_clip_por_text_encoders(tmp_path):
    f = tmp_path / "algo.safetensors"
    _safetensors_falso(
        f,
        [
            "diffusion_model.blocks.0.weight",
            "text_encoders.qwen.layers.0.weight",
            "vae.encoder.conv.weight",
        ],
    )
    assert detectar_componentes(f) == {"unet": True, "clip": True, "vae": True}
    assert es_all_in_one(f) is True


def test_vae_por_prefijo_vae(tmp_path):
    f = tmp_path / "mix.safetensors"
    _safetensors_falso(
        f,
        [
            "model.diffusion_model.output_blocks.0.weight",
            "vae.decoder.up.0.weight",
        ],
    )
    comp = detectar_componentes(f)
    assert comp["vae"] is True
    assert comp["unet"] is True
    assert comp["clip"] is False
    assert es_all_in_one(f) is False


def test_fallback_unet_sin_clip_ni_vae(tmp_path):
    """Keys sin markers conocidos pero sin clip ni vae -> unet=True."""
    f = tmp_path / "raro.safetensors"
    _safetensors_falso(f, ["capas.0.peso", "capas.1.peso"])
    comp = detectar_componentes(f)
    assert comp == {"unet": True, "clip": False, "vae": False}
    assert es_all_in_one(f) is False


# --- Robustez: nunca lanzan ---------------------------------------------------


def test_archivo_inexistente(tmp_path):
    f = tmp_path / "no_existe.safetensors"
    assert detectar_componentes(f) == {"unet": False, "clip": False, "vae": False}
    assert es_all_in_one(f) is False


def test_archivo_corrupto(tmp_path):
    f = tmp_path / "roto.safetensors"
    f.write_bytes(b"\xff\xff esto no es safetensors")
    assert detectar_componentes(f) == {"unet": False, "clip": False, "vae": False}
    assert es_all_in_one(f) is False


def test_archivo_vacio(tmp_path):
    f = tmp_path / "vacio.safetensors"
    f.write_bytes(b"")
    assert detectar_componentes(f) == {"unet": False, "clip": False, "vae": False}
    assert es_all_in_one(f) is False


def test_header_vacio(tmp_path):
    """Header JSON válido pero sin keys de tensores -> todo False."""
    f = tmp_path / "solo_metadata.safetensors"
    raw = json.dumps({"__metadata__": {"format": "pt"}}).encode()
    f.write_bytes(struct.pack("<Q", len(raw)) + raw)
    assert detectar_componentes(f) == {"unet": False, "clip": False, "vae": False}
    assert es_all_in_one(f) is False


def test_no_es_safetensors(tmp_path):
    f = tmp_path / "texto.txt"
    f.write_text("hola", encoding="utf-8")
    assert detectar_componentes(f) == {"unet": False, "clip": False, "vae": False}
    assert es_all_in_one(f) is False
