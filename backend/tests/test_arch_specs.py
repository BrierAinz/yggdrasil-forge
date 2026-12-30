"""Tests de las specs de arquitectura por familia (arch_specs)."""

from app.services.arch_specs import (
    FLUX2_TEXT_ENCODER_DEFAULT,
    FLUX2_TEXT_ENCODER_ENV,
    ArchSpec,
    familias_conocidas,
    spec_para,
)


def test_tabla_completa():
    assert set(familias_conocidas()) == {
        "sdxl",
        "illustrious",
        "pony",
        "noobai",
        "sd15",
        "anima",
        "zimage",
        "flux2-klein",
    }


def test_familias_all_in_one():
    for familia in ("sdxl", "illustrious", "pony", "noobai", "sd15"):
        spec = spec_para(familia)
        assert spec is not None
        assert spec.all_in_one is True
        assert spec.template == "txt2img_base.json"
        assert spec.text_encoder is None
        assert spec.clip_type is None
        assert spec.vae is None
        assert spec.steps == 30
        assert spec.cfg == 7.0
        assert spec.sampler == "euler_ancestral"
        assert spec.scheduler == "normal"


def test_anima_diffusion_only():
    spec = spec_para("anima")
    assert spec is not None
    assert spec.all_in_one is False
    assert spec.template == "anima_base.json"
    assert spec.text_encoder == "qwen_3_06b_base.safetensors"
    assert spec.clip_type == "stable_diffusion"
    assert spec.vae == "qwen_image_vae.safetensors"
    assert spec.steps == 30
    assert spec.cfg == 4.0
    assert spec.sampler == "er_sde"
    assert spec.scheduler == "simple"


def test_zimage_diffusion_only():
    spec = spec_para("zimage")
    assert spec is not None
    assert spec.all_in_one is False
    assert spec.template == "zimage_base.json"
    assert spec.text_encoder == "qwen_3_4b.safetensors"
    assert spec.clip_type == "lumina2"
    assert spec.vae == "ae.safetensors"
    assert spec.steps == 8
    assert spec.cfg == 1.0
    assert spec.sampler == "res_multistep"
    assert spec.scheduler == "simple"


def test_flux2_klein_diffusion_only():
    spec = spec_para("flux2-klein")
    assert spec is not None
    assert spec.all_in_one is False
    assert spec.template == "flux2_base.json"
    assert spec.text_encoder == FLUX2_TEXT_ENCODER_DEFAULT
    assert spec.clip_type == "flux2"
    assert spec.vae == "flux2-vae.safetensors"
    assert spec.steps == 20
    assert spec.cfg == 5.0
    assert spec.sampler == "euler"
    assert spec.scheduler is None


def test_flux2_text_encoder_override_env(monkeypatch):
    monkeypatch.setenv(FLUX2_TEXT_ENCODER_ENV, "qwen_3_4b.safetensors")
    spec = spec_para("flux2-klein")
    assert spec is not None
    assert spec.text_encoder == "qwen_3_4b.safetensors"
    # El resto de la spec no se toca
    assert spec.clip_type == "flux2"
    assert spec.vae == "flux2-vae.safetensors"


def test_flux2_env_vacia_no_override(monkeypatch):
    monkeypatch.setenv(FLUX2_TEXT_ENCODER_ENV, "   ")
    spec = spec_para("flux2-klein")
    assert spec is not None
    assert spec.text_encoder == FLUX2_TEXT_ENCODER_DEFAULT


def test_spec_inmutable():
    spec = spec_para("anima")
    assert isinstance(spec, ArchSpec)
    import dataclasses

    try:
        spec.steps = 99  # type: ignore[misc]
    except dataclasses.FrozenInstanceError:
        pass
    else:  # pragma: no cover
        raise AssertionError("ArchSpec debería ser frozen")


def test_familia_desconocida_devuelve_none():
    assert spec_para("no-existe") is None
    assert spec_para("") is None
    assert spec_para("FLUX2-KLEIN") is None  # case-sensitive, no explota
