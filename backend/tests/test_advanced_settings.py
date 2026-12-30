"""Tests del motor de generación con settings avanzados.

Cubre ``GenerationEngine._build_workflow`` + ``_apply_advanced`` sin tocar
ComfyUI real: se construye el dict de workflow y se aserta sobre él.
"""

from __future__ import annotations

import pytest

from app.services.generation_engine import GenerationEngine


def _nodes_by_class(workflow: dict) -> dict[str, list[tuple[str, dict]]]:
    """Agrupa nodos del workflow por ``class_type``."""
    out: dict[str, list[tuple[str, dict]]] = {}
    for node_id, node in workflow.items():
        out.setdefault(node.get("class_type", ""), []).append((node_id, node))
    return out


def _build(engine: GenerationEngine, **kwargs) -> dict:
    return engine._build_workflow(prompt="a test prompt", **kwargs)


def test_no_advanced_settings_returns_baseline_workflow():
    """Sin params avanzados el workflow queda exactamente como antes."""
    engine = GenerationEngine()
    baseline = _build(engine)

    # Snapshot del workflow "tal cual" sin pasar por _apply_advanced.
    # Lo reconstruimos cargando la plantilla y haciendo el mismo mustache replace.
    import json as _json
    raw = engine._load_template(engine.template_path)
    raw = (
        raw.replace("{{model}}", _json.dumps(engine._resolve_default_model())[1:-1])
        .replace("{{positive_prompt}}", _json.dumps("a test prompt")[1:-1])
        .replace("{{negative_prompt}}", _json.dumps("")[1:-1])
        .replace("{{seed}}", str(baseline["4"]["inputs"]["seed"]))
        .replace("{{steps}}", "30")
        .replace("{{cfg}}", "7.0")
        .replace("{{width}}", "1024")
        .replace("{{height}}", "1024")
    )
    expected = _json.loads(raw)

    assert baseline == expected
    # Sanity: KSampler conserva los valores hardcodeados originales.
    ksampler = baseline["4"]
    assert ksampler["class_type"] == "KSampler"
    assert ksampler["inputs"]["sampler_name"] == "euler_ancestral"
    assert ksampler["inputs"]["scheduler"] == "normal"


def test_sampler_and_scheduler_are_set_on_ksampler():
    engine = GenerationEngine()
    workflow = _build(
        engine,
        sampler="dpmpp_2m",
        scheduler="karras",
        seed=1234,
    )

    ksamplers = [n for _, n in _nodes_by_class(workflow)["KSampler"]]
    assert ksamplers, "debe haber al menos un KSampler"
    for ks in ksamplers:
        assert ks["inputs"]["sampler_name"] == "dpmpp_2m"
        assert ks["inputs"]["scheduler"] == "karras"


def test_two_loras_create_chained_loraloaders():
    engine = GenerationEngine()
    workflow = _build(
        engine,
        loras=[
            {"name": "lora_a.safetensors", "strength": 0.8},
            {"name": "lora_b.safetensors", "strength": 0.5},
        ],
        seed=42,
    )

    by_class = _nodes_by_class(workflow)
    lora_nodes = by_class.get("LoraLoader", [])
    assert len(lora_nodes) == 2, f"esperaba 2 LoraLoader, hay {len(lora_nodes)}"

    # ids únicos no colisionan con los del template (1..7).
    ids = {nid for nid, _ in lora_nodes}
    assert ids.isdisjoint({"1", "2", "3", "4", "5", "6", "7"})

    # El primer LoraLoader toma model/clip del CheckpointLoaderSimple (id "1").
    first_id, first_node = lora_nodes[0]
    assert first_node["inputs"]["model"] == ["1", 0]
    assert first_node["inputs"]["clip"] == ["1", 1]

    # El segundo toma del primero.
    second_id, second_node = lora_nodes[1]
    assert second_node["inputs"]["model"] == [first_id, 0]
    assert second_node["inputs"]["clip"] == [first_id, 1]

    # Strength se aplica a modelo y clip.
    assert first_node["inputs"]["strength_model"] == pytest.approx(0.8)
    assert first_node["inputs"]["strength_clip"] == pytest.approx(0.8)
    assert second_node["inputs"]["strength_model"] == pytest.approx(0.5)
    assert second_node["inputs"]["strength_clip"] == pytest.approx(0.5)

    # KSampler.model -> último LoraLoader.
    ksampler = workflow["4"]
    assert ksampler["inputs"]["model"] == [second_id, 0]

    # CLIPTextEncode.clip -> último LoraLoader (salida 1).
    encode_nodes = by_class.get("CLIPTextEncode", [])
    assert encode_nodes, "debe haber CLIPTextEncode"
    for _, enc in encode_nodes:
        assert enc["inputs"]["clip"] == [second_id, 1]


def test_lora_strength_defaults_to_one_when_missing():
    engine = GenerationEngine()
    workflow = _build(engine, loras=[{"name": "solo_lora.safetensors"}], seed=1)

    lora_nodes = _nodes_by_class(workflow).get("LoraLoader", [])
    assert len(lora_nodes) == 1
    _, lora_node = lora_nodes[0]
    assert lora_node["inputs"]["strength_model"] == 1.0
    assert lora_node["inputs"]["strength_clip"] == 1.0


def test_clip_skip_inserts_clipsetlastlayer_with_negative_layer():
    engine = GenerationEngine()
    workflow = _build(engine, clip_skip=2, seed=99)

    by_class = _nodes_by_class(workflow)
    clip_nodes = by_class.get("CLIPSetLastLayer", [])
    assert len(clip_nodes) == 1, "debe haber exactamente un CLIPSetLastLayer"
    clip_id, clip_node = clip_nodes[0]

    assert clip_node["inputs"]["stop_at_clip_layer"] == -2

    # Los CLIPTextEncode leen de él.
    encode_nodes = by_class.get("CLIPTextEncode", [])
    assert encode_nodes
    for _, enc in encode_nodes:
        assert enc["inputs"]["clip"] == [clip_id, 0]


def test_clip_skip_uses_abs_value_for_negative_inputs():
    engine = GenerationEngine()
    workflow = _build(engine, clip_skip=-4, seed=7)

    clip_nodes = _nodes_by_class(workflow).get("CLIPSetLastLayer", [])
    assert len(clip_nodes) == 1
    _, clip_node = clip_nodes[0]
    assert clip_node["inputs"]["stop_at_clip_layer"] == -4


def test_vae_loader_is_created_and_vaedecode_reads_from_it():
    engine = GenerationEngine()
    workflow = _build(engine, vae="sdxl_vae.safetensors", seed=11)

    by_class = _nodes_by_class(workflow)
    vae_loaders = by_class.get("VAELoader", [])
    assert len(vae_loaders) == 1
    vae_id, vae_node = vae_loaders[0]
    assert vae_node["inputs"]["vae_name"] == "sdxl_vae.safetensors"

    # VAEDecode lee del nuevo loader (no del checkpoint).
    decode_nodes = by_class.get("VAEDecode", [])
    assert decode_nodes
    for _, dec in decode_nodes:
        assert dec["inputs"]["vae"] == [vae_id, 0]


def test_combined_settings_apply_in_correct_order():
    """loras -> clip_skip -> vae: los CLIPTextEncode leen del CLIPSetLastLayer
    cuyo clip viene del último LoraLoader, y el VAEDecode del VAELoader."""
    engine = GenerationEngine()
    workflow = _build(
        engine,
        loras=[{"name": "my_lora.safetensors", "strength": 0.6}],
        clip_skip=2,
        vae="vae_x.safetensors",
        sampler="euler",
        scheduler="sgm_uniform",
        seed=2024,
    )

    by_class = _nodes_by_class(workflow)

    # 1) lora encadenada.
    lora_nodes = by_class["LoraLoader"]
    assert len(lora_nodes) == 1
    lora_id, _ = lora_nodes[0]

    # 2) CLIPSetLastLayer sale del último LoraLoader.
    clip_nodes = by_class["CLIPSetLastLayer"]
    assert len(clip_nodes) == 1
    clip_id, clip_node = clip_nodes[0]
    assert clip_node["inputs"]["clip"] == [lora_id, 1]
    assert clip_node["inputs"]["stop_at_clip_layer"] == -2

    # 3) Los CLIPTextEncode leen del CLIPSetLastLayer.
    for _, enc in by_class["CLIPTextEncode"]:
        assert enc["inputs"]["clip"] == [clip_id, 0]

    # 4) VAEDecode del VAELoader independiente.
    vae_id, _ = by_class["VAELoader"][0]
    for _, dec in by_class["VAEDecode"]:
        assert dec["inputs"]["vae"] == [vae_id, 0]

    # 5) KSampler.model -> último LoraLoader.
    ksampler = workflow["4"]
    assert ksampler["inputs"]["model"] == [lora_id, 0]
    assert ksampler["inputs"]["sampler_name"] == "euler"
    assert ksampler["inputs"]["scheduler"] == "sgm_uniform"


def test_lora_not_in_registry_is_passed_through():
    """Si el name no está en el registry, _apply_advanced lo usa tal cual."""
    engine = GenerationEngine()

    # Llamamos _apply_advanced directamente para inspeccionar el resultado
    # sin depender del path de resolución del registry.
    import json as _json
    raw = engine._load_template(engine.template_path)
    raw = (
        raw.replace("{{model}}", _json.dumps("fake_model.safetensors")[1:-1])
        .replace("{{positive_prompt}}", _json.dumps("p")[1:-1])
        .replace("{{negative_prompt}}", _json.dumps("")[1:-1])
        .replace("{{seed}}", "1")
        .replace("{{steps}}", "30")
        .replace("{{cfg}}", "7.0")
        .replace("{{width}}", "1024")
        .replace("{{height}}", "1024")
    )
    workflow = _json.loads(raw)

    engine._apply_advanced(workflow, loras=[{"name": "unknown_lora_xyz.safetensors"}])

    lora_nodes = _nodes_by_class(workflow).get("LoraLoader", [])
    assert len(lora_nodes) == 1
    _, lora_node = lora_nodes[0]
    assert lora_node["inputs"]["lora_name"] == "unknown_lora_xyz.safetensors"
