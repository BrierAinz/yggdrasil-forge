"""Tests de familias y compatibilidad del registry."""

import textwrap

import pytest

from app.services.model_registry import ModelRegistry


@pytest.fixture()
def registry(tmp_path):
    yaml_file = tmp_path / "models.yaml"
    yaml_file.write_text(
        textwrap.dedent(
            """
            models:
            - name: check-il
              kind: checkpoint
              family: illustrious
              path: il.safetensors
              vram_min_gb: 8
            - name: check-flux
              kind: checkpoint
              family: flux2-klein
              path: fx.safetensors
              vram_min_gb: 10
            - name: lora-sdxl
              kind: lora
              family: sdxl
              path: l1.safetensors
              vram_min_gb: 0
            - name: lora-flux
              kind: lora
              family: flux2-klein
              path: l2.safetensors
              vram_min_gb: 0
            - name: lora-misterio
              kind: lora
              path: l3.safetensors
              vram_min_gb: 0
            """
        ),
        encoding="utf-8",
    )
    return ModelRegistry(yaml_path=yaml_file)


def test_families_agrupa_por_familia(registry):
    grupos = registry.families(kind="checkpoint")
    claves = {g["family"] for g in grupos}
    assert claves == {"illustrious", "flux2-klein"}


def test_compatible_cruza_arquitecturas(registry):
    res = registry.compatible("check-il")
    nombres = [m["name"] for m in res["loras"]["compatible"]]
    assert nombres == ["lora-sdxl"]
    inciertos = [m["name"] for m in res["loras"]["sin_clasificar"]]
    assert inciertos == ["lora-misterio"]


def test_compatible_flux_no_ve_sdxl(registry):
    res = registry.compatible("check-flux")
    nombres = [m["name"] for m in res["loras"]["compatible"]]
    assert nombres == ["lora-flux"]


def test_compatible_modelo_inexistente(registry):
    assert registry.compatible("no-existe") is None


def test_familia_desconocida_va_a_sin_clasificar(registry):
    grupos = registry.families(kind="lora")
    claves = {g["family"] for g in grupos}
    assert "sin-clasificar" in claves
