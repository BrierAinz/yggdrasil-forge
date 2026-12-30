"""Tests del ruteo por familia de arquitectura en el motor (M2).

Sin ComfyUI real: se construye el dict de workflow y se aserta sobre el
grafo. El registry se mockea con un YAML temporal o monkeypatchando
``_resolve_family``: lo que importa es la ramificacion y el grafo resultante,
no el I/O del registry.
"""

from __future__ import annotations

import json

import pytest

from app.services.arch_specs import spec_para
from app.services.generation_engine import GenerationEngine

MODELS_YAML = """\
models:
  - name: AnimA
    kind: checkpoint
    path: anima_pencil.safetensors
    family: anima
    vram_min_gb: 8
  - name: ZIT
    kind: checkpoint
    path: zimage_turbo.safetensors
    family: zimage
    vram_min_gb: 8
  - name: Flux2 Klein
    kind: checkpoint
    path: flux2_klein.safetensors
    family: flux2-klein
    vram_min_gb: 12
  - name: Mi SDXL
    kind: checkpoint
    path: sdxl_base.safetensors
    family: sdxl
    vram_min_gb: 6
"""


def _nodes_by_class(workflow: dict) -> dict[str, list[tuple[str, dict]]]:
    out: dict[str, list[tuple[str, dict]]] = {}
    for node_id, node in workflow.items():
        out.setdefault(node.get("class_type", ""), []).append((node_id, node))
    return out


def _assert_links_validos(workflow: dict) -> None:
    """Todo nodo referenciado en algun ``inputs`` existe en el grafo."""
    ids = set(workflow.keys())
    for node_id, node in workflow.items():
        for value in (node.get("inputs") or {}).values():
            if (
                isinstance(value, list)
                and len(value) == 2
                and isinstance(value[0], str)
                and isinstance(value[1], int)
            ):
                assert value[0] in ids, (
                    f"nodo {node_id} referencia '{value[0]}' que no existe en el grafo"
                )


def _assert_sin_placeholders(workflow: dict) -> None:
    assert "{{" not in json.dumps(workflow), "quedo algun placeholder sin reemplazar"


@pytest.fixture
def registry_yaml(tmp_path, monkeypatch):
    yaml_path = tmp_path / "models.yaml"
    yaml_path.write_text(MODELS_YAML, encoding="utf-8")
    monkeypatch.setenv("FORJA_MODELS_YAML", str(yaml_path))
    return yaml_path


# ---------------------------------------------------------------------------
# _resolve_family
# ---------------------------------------------------------------------------


def test_resolve_family_por_nombre_del_registry(registry_yaml):
    engine = GenerationEngine()
    assert engine._resolve_family("AnimA") == "anima"
    assert engine._resolve_family("zit") == "zimage"
    assert engine._resolve_family("Flux2 Klein") == "flux2-klein"
    assert engine._resolve_family("Mi SDXL") == "sdxl"


def test_resolve_family_por_path_del_registry(registry_yaml):
    engine = GenerationEngine()
    assert engine._resolve_family("zimage_turbo.safetensors") == "zimage"
    # Con separador Windows tambien matchea.
    assert engine._resolve_family("checkpoints\\zimage_turbo.safetensors".split("\\", 1)[1]) == "zimage"


def test_resolve_family_desconocido_devuelve_none_sin_lanzar(registry_yaml):
    engine = GenerationEngine()
    assert engine._resolve_family("modelo_que_no_existe_en_ningun_lado.safetensors") is None


# ---------------------------------------------------------------------------
# Anti-regresion: camino all-in-one intacto
# ---------------------------------------------------------------------------


def test_sdxl_sigue_por_el_camino_all_in_one(registry_yaml):
    engine = GenerationEngine()
    workflow = engine._build_workflow(prompt="a test prompt", model="Mi SDXL", seed=123)

    by_class = _nodes_by_class(workflow)
    assert "CheckpointLoaderSimple" in by_class, "un sdxl debe usar CheckpointLoaderSimple"
    assert "UNETLoader" not in by_class, "un sdxl NO debe usar UNETLoader"

    # Mismo grafo que hoy: el template txt2img_base sin cambios estructurales.
    raw = engine._load_template(engine.template_path)
    raw = (
        raw.replace("{{model}}", json.dumps("Mi SDXL")[1:-1])
        .replace("{{positive_prompt}}", json.dumps("a test prompt")[1:-1])
        .replace("{{negative_prompt}}", json.dumps("")[1:-1])
        .replace("{{seed}}", "123")
        .replace("{{steps}}", "30")
        .replace("{{cfg}}", "7.0")
        .replace("{{width}}", "1024")
        .replace("{{height}}", "1024")
    )
    expected = json.loads(raw)
    assert workflow == expected


def test_modelo_desconocido_cae_al_camino_all_in_one(registry_yaml):
    """Familia None (no registrado, sin archivo) -> flujo historico."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="p", model="no_registrado_xyz.safetensors", seed=1,
    )
    by_class = _nodes_by_class(workflow)
    assert "CheckpointLoaderSimple" in by_class
    assert "UNETLoader" not in by_class


# ---------------------------------------------------------------------------
# Rama diffusion-only
# ---------------------------------------------------------------------------


def test_anima_usa_template_diffusion_only(registry_yaml):
    engine = GenerationEngine()
    workflow = engine._build_workflow(prompt="hola", model="AnimA", seed=7)

    by_class = _nodes_by_class(workflow)
    assert "UNETLoader" in by_class
    assert "CheckpointLoaderSimple" not in by_class

    _, clip = by_class["CLIPLoader"][0]
    assert clip["inputs"]["clip_name"] == "qwen_3_06b_base.safetensors"
    assert clip["inputs"]["type"] == "stable_diffusion"

    _, vae = by_class["VAELoader"][0]
    assert vae["inputs"]["vae_name"] == "qwen_image_vae.safetensors"

    _, ksampler = by_class["KSampler"][0]
    # Valores de la spec (30/4.0), NO los defaults de la API (30/7.0).
    assert ksampler["inputs"]["steps"] == 30
    assert ksampler["inputs"]["cfg"] == pytest.approx(4.0)
    assert ksampler["inputs"]["sampler_name"] == "er_sde"
    assert ksampler["inputs"]["scheduler"] == "simple"

    _assert_sin_placeholders(workflow)
    _assert_links_validos(workflow)


def test_zimage_usa_template_diffusion_only(registry_yaml):
    engine = GenerationEngine()
    # Aunque el caller pida steps=30/cfg=7, la spec manda: 8 pasos, cfg 1.
    workflow = engine._build_workflow(
        prompt="hola", model="ZIT", seed=7, steps=30, cfg=7.0,
    )

    by_class = _nodes_by_class(workflow)
    assert "UNETLoader" in by_class
    assert "EmptySD3LatentImage" in by_class
    assert "ModelSamplingAuraFlow" in by_class

    _, ksampler = by_class["KSampler"][0]
    assert ksampler["inputs"]["steps"] == 8
    assert ksampler["inputs"]["cfg"] == pytest.approx(1.0)
    assert ksampler["inputs"]["sampler_name"] == "res_multistep"

    _assert_sin_placeholders(workflow)
    _assert_links_validos(workflow)


def test_flux2_klein_usa_template_diffusion_only(registry_yaml):
    engine = GenerationEngine()
    workflow = engine._build_workflow(prompt="hola", model="Flux2 Klein", seed=7)

    by_class = _nodes_by_class(workflow)
    assert "UNETLoader" in by_class
    assert "SamplerCustomAdvanced" in by_class
    assert "Flux2Scheduler" in by_class
    assert "CheckpointLoaderSimple" not in by_class

    _, guider = by_class["CFGGuider"][0]
    assert guider["inputs"]["cfg"] == pytest.approx(5.0)

    _, scheduler = by_class["Flux2Scheduler"][0]
    assert scheduler["inputs"]["steps"] == 20

    _, select = by_class["KSamplerSelect"][0]
    assert select["inputs"]["sampler_name"] == "euler"

    _assert_sin_placeholders(workflow)
    _assert_links_validos(workflow)


def test_spec_desconocida_cae_al_camino_all_in_one(monkeypatch):
    """Familia conocida por registry pero sin ArchSpec -> defensivo all-in-one."""
    engine = GenerationEngine()
    monkeypatch.setattr(engine, "_resolve_family", lambda model: "flux1")

    assert spec_para("flux1") is None  # la familia no tiene spec en M1

    workflow = engine._build_workflow(prompt="p", model="cualquiera", seed=1)
    by_class = _nodes_by_class(workflow)
    assert "CheckpointLoaderSimple" in by_class
    assert "UNETLoader" not in by_class


# ---------------------------------------------------------------------------
# Control en diffusion-only: ahora SÍ se injerta (antes se descartaba con un
# warning invisible para el usuario). El detalle del injerto y el guard de
# arquitectura viven en test_controlnet_diffusion.py; acá solo se comprueba
# que el ruteo por familia lo propaga y el grafo sigue siendo válido.
# ---------------------------------------------------------------------------


def test_control_en_diffusion_only_se_aplica(registry_yaml):
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="hola",
        model="ZIT",
        seed=7,
        control={"image_name": "img.png", "strength": 0.5},
        controls=[{"image_name": "img2.png", "strength": 0.3}],
    )

    by_class = _nodes_by_class(workflow)
    assert "UNETLoader" in by_class, "debe seguir siendo el grafo zimage"
    assert len(by_class.get("ControlNetLoader", [])) == 2, "las 2 señales deben cargarse"
    assert len(by_class.get("ControlNetApplyAdvanced", [])) == 2

    _assert_sin_placeholders(workflow)
    _assert_links_validos(workflow)


# ---------------------------------------------------------------------------
# LoRAs en diffusion-only: LoraLoaderModelOnly encadenado desde el UNETLoader
# ---------------------------------------------------------------------------


def test_diffusion_only_inserta_lora_model_only(registry_yaml):
    """Un lora en diffusion-only inserta un LoraLoaderModelOnly que lee el model
    del UNETLoader, y el consumidor del model se recablea al lora."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="hola",
        model="ZIT",
        seed=7,
        loras=[{"name": "un_lora.safetensors", "strength": 0.9}],
    )

    by_class = _nodes_by_class(workflow)
    assert "LoraLoaderModelOnly" in by_class, "el lora debe insertarse en diffusion-only"
    assert len(by_class["LoraLoaderModelOnly"]) == 1

    unet_id = by_class["UNETLoader"][0][0]
    lora_id, lora_node = by_class["LoraLoaderModelOnly"][0]

    # el lora lee el model crudo del UNETLoader y respeta la strength
    assert lora_node["inputs"]["model"] == [unet_id, 0]
    assert lora_node["inputs"]["strength_model"] == 0.9
    assert lora_node["inputs"]["lora_name"]  # resuelto (o el nombre tal cual)

    # ningun otro nodo debe seguir leyendo el model crudo del UNETLoader
    for node_id, node in workflow.items():
        if node_id == lora_id:
            continue
        for value in (node.get("inputs") or {}).values():
            assert value != [unet_id, 0], (
                f"{node_id} sigue leyendo el model crudo del UNETLoader"
            )

    _assert_sin_placeholders(workflow)
    _assert_links_validos(workflow)


def test_diffusion_only_encadena_multiples_loras(registry_yaml):
    """Dos loras -> dos LoraLoaderModelOnly en cadena (uno lee del otro)."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="hola",
        model="ZIT",
        seed=7,
        loras=[
            {"name": "a.safetensors", "strength": 0.5},
            {"name": "b.safetensors", "strength": 0.7},
        ],
    )

    by_class = _nodes_by_class(workflow)
    lora_nodes = by_class["LoraLoaderModelOnly"]
    assert len(lora_nodes) == 2, "dos loras -> dos nodos"

    unet_id = by_class["UNETLoader"][0][0]
    lora_ids = {nid for nid, _ in lora_nodes}
    models_in = [node["inputs"]["model"] for _, node in lora_nodes]

    # exactamente uno lee del UNETLoader; el otro encadena de un nodo lora
    assert [unet_id, 0] in models_in, "el primer lora lee del UNETLoader"
    assert any(m[0] in lora_ids for m in models_in), "el segundo lora encadena del anterior"

    _assert_links_validos(workflow)


def test_diffusion_only_sin_loras_no_inserta_lora(registry_yaml):
    """Regresion: sin loras el grafo diffusion-only no gana ningun LoraLoader."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(prompt="hola", model="ZIT", seed=7)
    by_class = _nodes_by_class(workflow)
    assert "LoraLoaderModelOnly" not in by_class
    assert "LoraLoader" not in by_class
    _assert_links_validos(workflow)


def test_diffusion_only_ignora_loras_sin_nombre(registry_yaml):
    """Entradas de lora sin ``name`` se saltan sin romper (ni insertan nodo)."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="hola",
        model="ZIT",
        seed=7,
        loras=[{"strength": 0.5}, {"name": "", "strength": 1.0}],
    )
    by_class = _nodes_by_class(workflow)
    assert "LoraLoaderModelOnly" not in by_class, "ninguna entrada valida -> ningun nodo"
    assert "UNETLoader" in by_class
    _assert_links_validos(workflow)


def test_diffusion_only_strength_invalida_cae_a_1(registry_yaml):
    """Una ``strength`` no numerica cae a 1.0 en lugar de romper."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="hola",
        model="ZIT",
        seed=7,
        loras=[{"name": "x.safetensors", "strength": "no-es-un-numero"}],
    )
    by_class = _nodes_by_class(workflow)
    lora_nodes = by_class["LoraLoaderModelOnly"]
    assert len(lora_nodes) == 1
    assert lora_nodes[0][1]["inputs"]["strength_model"] == 1.0
    _assert_links_validos(workflow)


# ---------------------------------------------------------------------------
# Overrides por-request de steps/cfg/sampler/scheduler (M3)
# ---------------------------------------------------------------------------


def test_diffusion_only_con_override_respeta_el_request(registry_yaml):
    """Z-Image con overrides explicitos: el request pisa a la spec (8/1.0)."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="hola",
        model="ZIT",
        seed=7,
        steps_override=12,
        cfg_override=2.5,
        sampler_override="euler",
        scheduler_override="karras",
    )

    by_class = _nodes_by_class(workflow)
    assert "UNETLoader" in by_class

    _, ksampler = by_class["KSampler"][0]
    assert ksampler["inputs"]["steps"] == 12
    assert ksampler["inputs"]["cfg"] == pytest.approx(2.5)
    assert ksampler["inputs"]["sampler_name"] == "euler"
    assert ksampler["inputs"]["scheduler"] == "karras"

    _assert_sin_placeholders(workflow)
    _assert_links_validos(workflow)


def test_diffusion_only_sin_override_sigue_usando_spec(registry_yaml):
    """Regresion: overrides en None -> valores de la spec, igual que M2."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="hola", model="ZIT", seed=7, steps=30, cfg=7.0,
    )

    _, ksampler = _nodes_by_class(workflow)["KSampler"][0]
    assert ksampler["inputs"]["steps"] == 8
    assert ksampler["inputs"]["cfg"] == pytest.approx(1.0)
    assert ksampler["inputs"]["sampler_name"] == "res_multistep"
    assert ksampler["inputs"]["scheduler"] == "simple"

    _assert_sin_placeholders(workflow)
    _assert_links_validos(workflow)


def test_all_in_one_ignora_overrides_y_no_cambia(registry_yaml):
    """El camino all-in-one (SDXL) queda byte a byte igual, con o sin override."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="a test prompt",
        model="Mi SDXL",
        seed=123,
        steps_override=50,
        cfg_override=3.0,
        sampler_override="dpmpp_2m",
        scheduler_override="karras",
    )

    by_class = _nodes_by_class(workflow)
    assert "CheckpointLoaderSimple" in by_class
    assert "UNETLoader" not in by_class

    # El grafo es identico al esperado SIN overrides: se ignoran por completo.
    raw = engine._load_template(engine.template_path)
    raw = (
        raw.replace("{{model}}", json.dumps("Mi SDXL")[1:-1])
        .replace("{{positive_prompt}}", json.dumps("a test prompt")[1:-1])
        .replace("{{negative_prompt}}", json.dumps("")[1:-1])
        .replace("{{seed}}", "123")
        .replace("{{steps}}", "30")
        .replace("{{cfg}}", "7.0")
        .replace("{{width}}", "1024")
        .replace("{{height}}", "1024")
    )
    expected = json.loads(raw)
    assert workflow == expected
