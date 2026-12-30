"""Tests del prompting de escenas (cómo la Forja le habla a SDXL)."""

import pytest

from app.services import scene_prompts


class TestBuildPrompts:
    def test_escena_al_frente_y_estilo_al_final(self):
        prompts = scene_prompts.build_prompts('empty cafeteria', [], 1)
        assert len(prompts) == 1
        assert prompts[0].startswith('empty cafeteria, ')
        assert prompts[0].endswith(scene_prompts.STYLE_SUFFIX)

    def test_sin_beats_cicla_encuadres_genericos(self):
        prompts = scene_prompts.build_prompts('empty cafeteria', [], 3)
        for i, prompt in enumerate(prompts):
            assert scene_prompts.SHOTS[i] in prompt

    def test_encuadres_se_ciclan_cuando_n_supera_shots(self):
        n = len(scene_prompts.SHOTS) + 1
        prompts = scene_prompts.build_prompts('escena', None, n)
        assert scene_prompts.SHOTS[0] in prompts[len(scene_prompts.SHOTS)]

    def test_beats_mandan_sobre_shots(self):
        beats = ['plano uno', 'plano dos']
        prompts = scene_prompts.build_prompts('escena', beats, 3)
        assert 'plano uno' in prompts[0]
        assert 'plano dos' in prompts[1]
        assert 'plano uno' in prompts[2]  # cicla
        assert scene_prompts.SHOTS[0] not in prompts[0]

    def test_beats_vacios_o_en_blanco_se_ignoran(self):
        prompts = scene_prompts.build_prompts('escena', ['  ', ''], 1)
        assert scene_prompts.SHOTS[0] in prompts[0]

    def test_escena_vacia_rechaza(self):
        with pytest.raises(ValueError, match='scene no puede estar vacía'):
            scene_prompts.build_prompts('   ', [], 1)

    def test_n_menor_a_uno_rechaza(self):
        with pytest.raises(ValueError, match='n_images debe ser >= 1'):
            scene_prompts.build_prompts('escena', [], 0)

    def test_estilo_custom_reemplaza_suffix(self):
        prompts = scene_prompts.build_prompts('escena', [], 1, style='mi estilo')
        assert prompts[0].endswith('mi estilo')
        assert scene_prompts.STYLE_SUFFIX not in prompts[0]
