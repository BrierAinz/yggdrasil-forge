"""Tests de detección de familia por header y nombre."""

import json
import struct
from pathlib import Path

import pytest

from app.services.family_detect import (
    detectar_arch,
    detectar_familia,
    familia_por_nombre,
    leer_keys_safetensors,
)


def _safetensors_falso(path: Path, keys: list[str]) -> None:
    header = {k: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for k in keys}
    raw = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\x00\x00")


def test_sdxl_por_header(tmp_path):
    f = tmp_path / "misterio.safetensors"
    _safetensors_falso(f, ["conditioner.embedders.1.model.ln_final.bias"])
    assert detectar_familia(f) == "sdxl"


def test_flux_lora_por_header(tmp_path):
    f = tmp_path / "algo.safetensors"
    _safetensors_falso(f, ["lora_unet_double_blocks_0_img_attn_proj.alpha"])
    assert detectar_familia(f) == "flux1"


def test_nombre_le_gana_al_header(tmp_path):
    f = tmp_path / "miModelo-ILv2.safetensors"
    _safetensors_falso(f, ["conditioner.embedders.1.model.x"])
    assert detectar_familia(f) == "illustrious"


def test_klein_por_nombre(tmp_path):
    f = tmp_path / "cosa_flux-2-klein.safetensors"
    _safetensors_falso(f, ["lora_unet_double_blocks_0.alpha"])
    assert detectar_familia(f) == "flux2-klein"


def test_sin_pistas_devuelve_none(tmp_path):
    f = tmp_path / "enigma.safetensors"
    _safetensors_falso(f, ["tensor.raro.inclasificable"])
    assert detectar_familia(f) is None


def test_familia_por_nombre_puro():
    assert familia_por_nombre("uwazumimixAnima_v2") == "anima"
    assert familia_por_nombre("solordzZITAndZIB") == "zimage"
    assert familia_por_nombre("ponyRealism_v22") == "pony"


# --- Cobertura adicional: nombre, header y robustez --------------------------


@pytest.mark.parametrize(
    "nombre,esperado",
    [
        ("noobaiXL_v10", "noobai"),
        ("NoobAI_Illust", "noobai"),
        ("ponyV6", "pony"),
        ("PonyRealism_v22", "pony"),
        ("uwazumimixAnima_v2", "anima"),
        ("illustriousXL", "illustrious"),
        ("SOL-ILv1", "illustrious"),
        ("revAnima_v3", "anima"),
        ("KleinBase", "flux2-klein"),
        ("flux2klein_v1", "flux2-klein"),
        ("flkleinAnything", "flux2-klein"),
        ("animeIllustrious", "illustrious"),
    ],
)
def test_familia_por_nombre_variantes(nombre, esperado):
    assert familia_por_nombre(nombre) == esperado


@pytest.mark.parametrize(
    "nombre,esperado",
    [
        # Nombres OFICIALES de los ControlNet publicados para estas familias
        # (alibaba-pai en HuggingFace). Escriben el separador con punto o
        # guion, y sin cubrirlo quedaban sin familia: el panel de ControlNet
        # solo se ofrece si hay un artefacto de la arquitectura del checkpoint,
        # asi que un CN correcto recien descargado no aparecia nunca.
        ("Z-Image-Turbo-Fun-Controlnet-Union-2.1-8steps.safetensors", "zimage"),
        ("Z-Image-Turbo-Fun-Controlnet-Tile-2.1-8steps.safetensors", "zimage"),
        ("FLUX.2-dev-Fun-Controlnet-Union-2602.safetensors", "flux2-klein"),
        ("z_image_turbo_bf16", "zimage"),
        ("flux-2-klein-9b", "flux2-klein"),
    ],
)
def test_familia_por_nombre_separadores_de_publicadores(nombre, esperado):
    assert familia_por_nombre(nombre) == esperado


def test_sd15_por_header_legacy_clip(tmp_path):
    """SD 1.5 con CLIP legacy (cond_stage_model.transformer)."""
    f = tmp_path / "sd15_realistic.safetensors"
    _safetensors_falso(
        f,
        [
            "model.diffusion_model.input_blocks.0.0.weight",
            "cond_stage_model.transformer.text_model.encoder.layers.0.attn.to_q.weight",
            "first_stage_model.encoder.conv_in.weight",
        ],
    )
    assert detectar_familia(f) == "sd15"
    assert detectar_arch(
        leer_keys_safetensors(f)
    ) == "sd15"


def test_sdxl_lora_por_header(tmp_path):
    """LoRA SDXL: prefijo ``lora_unet_input_blocks`` -> sdxl."""
    f = tmp_path / "loraXL.safetensors"
    _safetensors_falso(f, ["lora_unet_input_blocks.0.0.alpha", "lora_unet_output_blocks.0.0.alpha"])
    assert detectar_familia(f) == "sdxl"


def test_flux1_full_por_header_sin_klein_en_nombre(tmp_path):
    """Header flux (double_blocks) + nombre sin 'klein' -> flux1."""
    f = tmp_path / "miModelo.safetensors"
    _safetensors_falso(f, ["double_blocks.0.img_attn.qkv.weight", "single_blocks.0.linear1.weight"])
    assert detectar_familia(f) == "flux1"


def test_detectar_arch_tabla_completa(tmp_path):
    """detectar_arch devuelve la familia correcta por cada marcador único."""
    casos = [
        (["double_blocks.0.x"], "flux"),
        (["single_blocks.0.x"], "flux"),
        (["conditioner.embedders.1.x"], "sdxl"),
        (["cond_stage_model.transformer.x"], "sd15"),
        (["lora_unet_double_blocks_0.x"], "flux"),
        (["lora_transformer_block_0.x"], "flux"),
        (["lora_unet_input_blocks.0.x"], "sdxl"),
        (["lora_unet_output_blocks.0.x"], "sdxl"),
        (["tensor.sin.marcador"], None),
        (["__metadata__"], None),  # __metadata__ se filtra en leer_keys_safetensors
    ]
    for keys, esperado in casos:
        assert detectar_arch(keys) == esperado, f"keys={keys}"


def test_leer_keys_safetensors_filtra_metadata(tmp_path):
    """``__metadata__`` NO aparece en la lista de keys (es metadata, no tensor)."""
    f = tmp_path / "con_meta.safetensors"
    header = {
        "__metadata__": {"format": "pt"},
        "layer.weight": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]},
    }
    raw = json.dumps(header).encode()
    f.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\x00\x00")
    keys = leer_keys_safetensors(f)
    assert keys == ["layer.weight"]


# --- Robustez: detectar_familia nunca debe lanzar ----------------------------


def test_detectar_familia_archivo_vacio_devuelve_none(tmp_path):
    f = tmp_path / "vacio.safetensors"
    f.write_bytes(b"")
    # Sin 8 bytes para unpack -> el except interno lo come -> None
    assert detectar_familia(f) is None


def test_detectar_familia_header_truncado_devuelve_none(tmp_path):
    f = tmp_path / "trunc.safetensors"
    f.write_bytes(b"\x01\x02\x03\x04")  # < 8 bytes
    assert detectar_familia(f) is None


def test_detectar_familia_header_no_json_devuelve_none(tmp_path):
    f = tmp_path / "basura.safetensors"
    raw = b"\xff\xfe esto definitivamente no es json"
    f.write_bytes(struct.pack("<Q", len(raw)) + raw)
    assert detectar_familia(f) is None


def test_detectar_familia_header_n_cero_devuelve_none(tmp_path):
    """n=0 -> json.loads('') -> JSONDecodeError -> el except lo come."""
    f = tmp_path / "n_zero.safetensors"
    f.write_bytes(struct.pack("<Q", 0))
    assert detectar_familia(f) is None


def test_detectar_familia_header_n_mas_grande_que_archivo_devuelve_none(tmp_path):
    """Header declara 1000 bytes pero el archivo tiene 5."""
    f = tmp_path / "corto.safetensors"
    f.write_bytes(struct.pack("<Q", 1000) + b"hello")
    assert detectar_familia(f) is None


def test_detectar_familia_n_inexistente_solo_nombre(tmp_path):
    """Archivo .safetensors que no existe -> solo aplica nombre (no parsea)."""
    f = tmp_path / "noexisteAnima.safetensors"
    # No existe en disco; la familia debe salir por el nombre.
    assert detectar_familia(f) == "anima"


def test_detectar_familia_formato_legacy_ckpt_no_parsea_header(tmp_path):
    """``detectar_familia`` SOLO parsea header si suffix es .safetensors."""
    f = tmp_path / "model.ckpt"
    f.write_bytes(b"pickle garbage")
    # Aunque el archivo existe y es "binario", no se interpreta como safetensors.
    assert detectar_familia(f) is None


def test_detectar_familia_extension_mayuscula_no_parsea_header(tmp_path):
    """.SAFETENSORS (mayúsculas) -> path.suffix es case-sensitive en Python,
    por lo tanto NO parsea header (solo nombre).

    Documenta el comportamiento actual: si ComfyUI alguna vez entrega archivos
    con la extensión en mayúsculas, dependeremos SOLO del nombre.
    """
    f = tmp_path / "kleinMODEL.SAFETENSORS"
    keys = ["double_blocks.0.img_attn.qkv.weight"]
    raw = json.dumps({k: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for k in keys}).encode()
    f.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\x00\x00")
    # Como el nombre contiene 'klein', igual lo identifica por nombre.
    assert detectar_familia(f) == "flux2-klein"


def test_detectar_familia_sin_extension_solo_nombre(tmp_path):
    f = tmp_path / "cosita_pony"
    f.write_bytes(b"")
    assert detectar_familia(f) == "pony"


# --- Fallback por nombre cuando el header es ambiguo -------------------------


def test_header_inclasificable_fallback_a_nombre(tmp_path):
    """Header con keys que NO matchean ningún marcador conocido -> cae al nombre."""
    f = tmp_path / "miModelo_pony.safetensors"
    _safetensors_falso(f, ["tensor.sin.marca", "tensor.raro.x"])
    assert detectar_familia(f) == "pony"


def test_header_inclasificable_nombre_tambien_inclasificable_devuelve_none(tmp_path):
    """Header y nombre sin pistas -> None."""
    f = tmp_path / "enigmaTotal.safetensors"
    _safetensors_falso(f, ["foo.bar.baz"])
    assert detectar_familia(f) is None


# --- Precedencia: nombre le gana al header ----------------------------------


def test_nombre_zimage_le_gana_a_header_flux(tmp_path):
    """Header dice flux pero el nombre tiene 'zimage' -> nombre gana (zimage)."""
    f = tmp_path / "modeloZimage_v1.safetensors"
    _safetensors_falso(f, ["double_blocks.0.img_attn.qkv.weight"])
    assert detectar_familia(f) == "zimage"


def test_nombre_klein_sobre_header_flux_no_clasifica_como_flux1(tmp_path):
    """Si el header dice flux y el nombre dice klein, NO termina como flux1."""
    f = tmp_path / "modelo_klein.safetensors"
    _safetensors_falso(f, ["double_blocks.0.img_attn.qkv.weight"])
    # Primero familia = 'flux' (por nombre, no matchea nada) -> cae al header -> 'flux'.
    # Pero el bloque final re-mapea flux+klein -> 'flux2-klein'.
    assert detectar_familia(f) == "flux2-klein"
