"""Regresiones del hardening del motor (ronda 2 de la auditoría, 2026-07-29).

Dos bugs de construcción de workflow, en los cuatro pipelines (txt2img, img2img,
inpaint, diffusion-only), verificados rojo→verde:

- Inyección de placeholders: el texto del usuario se insertaba ANTES de
  reemplazar {{seed}}/{{cfg}}/{{negative_prompt}}/…, así que un placeholder que
  el usuario escribía literalmente en su prompt se sustituía después —
  corrompía el prompt y filtraba el negative_prompt al positive. Ahora el texto
  del usuario se inserta último.
- cfg no finito (inf/-inf/NaN) se interpolaba como literal en el JSON y rompía
  json.loads con JSONDecodeError. Ahora se rechaza con ValueError (→ 422).
"""

from __future__ import annotations

import random

import pytest

from app.services.generation_engine import GenerationEngine


@pytest.fixture
def engine():
    return GenerationEngine()


def _textos_clip(workflow: dict) -> list[str]:
    """Textos de todos los nodos CLIPTextEncode del workflow."""
    out = []
    for node in workflow.values():
        if isinstance(node, dict) and node.get("class_type") == "CLIPTextEncode":
            out.append(node.get("inputs", {}).get("text", ""))
    return out


class TestPlaceholderInjection:
    def test_txt2img_no_filtra_negative_al_positive(self, engine):
        random.seed(0)
        w = engine._build_workflow(
            prompt="POS {{negative_prompt}}", negative_prompt="SECRETO_NEG"
        )
        textos = _textos_clip(w)
        # El placeholder literal del usuario se preserva; el negative NO se
        # filtra al positive.
        assert "POS {{negative_prompt}}" in textos
        assert "POS SECRETO_NEG" not in textos

    def test_txt2img_no_inyecta_seed_en_el_prompt(self, engine):
        random.seed(0)
        w = engine._build_workflow(prompt="un gato {{seed}}", seed=99999)
        assert "un gato {{seed}}" in _textos_clip(w)
        assert "un gato 99999" not in _textos_clip(w)

    def test_img2img_no_filtra_negative_al_positive(self, engine):
        random.seed(0)
        w = engine._build_img2img_workflow(
            image_name="entrada.png",
            prompt="POS {{negative_prompt}}",
            negative_prompt="SECRETO_NEG",
        )
        textos = _textos_clip(w)
        assert "POS {{negative_prompt}}" in textos
        assert "POS SECRETO_NEG" not in textos

    def test_camino_feliz_intacto(self, engine):
        random.seed(0)
        w = engine._build_workflow(prompt="un zorro rúnico", negative_prompt="borroso")
        textos = _textos_clip(w)
        assert "un zorro rúnico" in textos
        assert "borroso" in textos


class TestCfgNoFinito:
    @pytest.mark.parametrize("valor", [float("inf"), float("-inf"), float("nan")])
    def test_txt2img_rechaza_cfg_no_finito(self, engine, valor):
        with pytest.raises(ValueError, match="finito"):
            engine._build_workflow(prompt="x", cfg=valor)

    @pytest.mark.parametrize("valor", [float("inf"), float("nan")])
    def test_img2img_rechaza_cfg_no_finito(self, engine, valor):
        with pytest.raises(ValueError, match="finito"):
            engine._build_img2img_workflow(
                image_name="e.png", prompt="x", cfg=valor
            )

    def test_cfg_finito_pasa(self, engine):
        random.seed(0)
        w = engine._build_workflow(prompt="x", cfg=7.5)
        assert w is not None
