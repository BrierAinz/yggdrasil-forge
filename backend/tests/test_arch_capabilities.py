"""Tests de las capacidades de UI por familia (M3).

``capacidades_ui`` declara qué controles aplican por familia y los valores
recomendados; el endpoint ``/models/{name}/compatible`` las adjunta como
``capabilities`` para que el frontend se adapte.
"""

from __future__ import annotations

import textwrap

from app.services.arch_specs import capacidades_ui
from app.services.model_registry import ModelRegistry

# ---------------------------------------------------------------------------
# capacidades_ui: camino permisivo (None / desconocida)
# ---------------------------------------------------------------------------


def test_none_es_all_in_one_permisivo():
    caps = capacidades_ui(None)
    assert caps["familia"] is None
    assert caps["all_in_one"] is True
    assert caps["diffusion_only"] is False
    # Defaults actuales del motor (SDXL): no cambia nada.
    assert caps["steps"] == 30
    assert caps["cfg"] == 7.0
    assert caps["sampler"] == ""
    assert caps["scheduler"] == ""
    for flag in (
        "supports_loras",
        "supports_controlnet",
        "supports_vae_override",
        "supports_clip_skip",
        "supports_sampler_override",
    ):
        assert caps[flag] is True, flag


def test_familia_desconocida_es_permisiva():
    caps = capacidades_ui("familia-que-no-existe")
    assert caps["all_in_one"] is True
    assert caps["diffusion_only"] is False
    assert caps["supports_loras"] is True
    assert caps["supports_sampler_override"] is True


# ---------------------------------------------------------------------------
# capacidades_ui: familias all-in-one con spec
# ---------------------------------------------------------------------------


def test_sdxl_es_all_in_one_con_defaults_de_spec():
    caps = capacidades_ui("sdxl")
    assert caps["all_in_one"] is True
    assert caps["diffusion_only"] is False
    assert caps["steps"] == 30
    assert caps["cfg"] == 7.0
    for flag in (
        "supports_loras",
        "supports_controlnet",
        "supports_vae_override",
        "supports_clip_skip",
        "supports_sampler_override",
    ):
        assert caps[flag] is True, flag


# ---------------------------------------------------------------------------
# capacidades_ui: familias diffusion-only
# ---------------------------------------------------------------------------


def _assert_diffusion_only(caps: dict) -> None:
    assert caps["all_in_one"] is False
    assert caps["diffusion_only"] is True
    # loras (LoraLoaderModelOnly) y controlnet (injerto sobre KSampler/
    # CFGGuider) SÍ se soportan; vae/clip_skip no existen en estos templates.
    assert caps["supports_loras"] is True
    assert caps["supports_controlnet"] is True
    for flag in (
        "supports_vae_override",
        "supports_clip_skip",
        "supports_sampler_override",
    ):
        assert caps[flag] is False, flag


def test_anima_es_diffusion_only_con_valores_de_spec():
    caps = capacidades_ui("anima")
    _assert_diffusion_only(caps)
    assert caps["familia"] == "anima"
    assert caps["steps"] == 30
    assert caps["cfg"] == 4.0
    assert caps["sampler"] == "er_sde"
    assert caps["scheduler"] == "simple"


def test_zimage_es_diffusion_only_con_valores_de_spec():
    caps = capacidades_ui("zimage")
    _assert_diffusion_only(caps)
    assert caps["steps"] == 8
    assert caps["cfg"] == 1.0
    assert caps["sampler"] == "res_multistep"
    assert caps["scheduler"] == "simple"


def test_flux2_klein_es_diffusion_only_con_valores_de_spec():
    caps = capacidades_ui("flux2-klein")
    _assert_diffusion_only(caps)
    assert caps["steps"] == 20
    assert caps["cfg"] == 5.0
    assert caps["sampler"] == "euler"
    # flux2 usa Flux2Scheduler: el campo scheduler queda None.
    assert caps["scheduler"] is None


# ---------------------------------------------------------------------------
# Endpoint /models/{name}/compatible enriquecido con capabilities
# ---------------------------------------------------------------------------

_MODELS_YAML = textwrap.dedent(
    """
    models:
    - name: check-sdxl
      kind: checkpoint
      family: sdxl
      path: sdxl.safetensors
      vram_min_gb: 8
    - name: check-zimage
      kind: checkpoint
      family: zimage
      path: zit.safetensors
      vram_min_gb: 8
    """
)


def test_compatible_incluye_capabilities_all_in_one(client, monkeypatch, tmp_path):
    yaml_file = tmp_path / "models.yaml"
    yaml_file.write_text(_MODELS_YAML, encoding="utf-8")
    # El registry del router se construye al importar el módulo (la env var no
    # lo alcanza), así que se re-apunta al YAML temporal.
    from app.routers import models as models_router

    monkeypatch.setattr(
        models_router, "registry", ModelRegistry(yaml_path=yaml_file)
    )

    res = client.get("/api/v1/models/check-sdxl/compatible")
    assert res.status_code == 200
    caps = res.json()["capabilities"]
    assert caps["all_in_one"] is True
    assert caps["diffusion_only"] is False
    assert caps["supports_loras"] is True
    assert caps["familia"] == "sdxl"


def test_compatible_incluye_capabilities_diffusion_only(client, monkeypatch, tmp_path):
    yaml_file = tmp_path / "models.yaml"
    yaml_file.write_text(_MODELS_YAML, encoding="utf-8")
    from app.routers import models as models_router

    monkeypatch.setattr(
        models_router, "registry", ModelRegistry(yaml_path=yaml_file)
    )

    res = client.get("/api/v1/models/check-zimage/compatible")
    assert res.status_code == 200
    caps = res.json()["capabilities"]
    assert caps["all_in_one"] is False
    assert caps["diffusion_only"] is True
    assert caps["supports_loras"] is True
    assert caps["supports_controlnet"] is False
    assert caps["steps"] == 8
    assert caps["cfg"] == 1.0
    assert caps["sampler"] == "res_multistep"
