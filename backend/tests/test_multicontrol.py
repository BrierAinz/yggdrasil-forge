"""Tests de ControlNet multi-señal (hasta 4 encadenadas).

Cubre ``GenerationEngine._apply_controls`` (via ``_build_workflow`` con
``controls=[...]``) y el router ``POST /generate`` con el campo ``controls``.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.services.generation_engine import GenerationEngine


def _nodes_by_class(workflow: dict) -> dict[str, list[tuple[str, dict]]]:
    """Agrupa nodos del workflow por ``class_type``."""
    out: dict[str, list[tuple[str, dict]]] = {}
    for node_id, node in workflow.items():
        out.setdefault(node.get("class_type", ""), []).append((node_id, node))
    return out


def _build(engine: GenerationEngine, **kwargs) -> dict:
    return engine._build_workflow(prompt="a test prompt", **kwargs)


def test_two_controls_chained_second_takes_firsts_conditioning():
    """Con 2 señales, el apply de la 2da toma positive/negative del apply de la 1ra."""
    engine = GenerationEngine()
    workflow = _build(
        engine,
        controls=[
            {"image_name": "first.png", "strength": 0.8, "preprocess": "canny"},
            {"image_name": "second.png", "strength": 0.6},
        ],
        seed=100,
    )

    by_class = _nodes_by_class(workflow)
    apply_nodes = by_class.get("ControlNetApplyAdvanced", [])
    assert len(apply_nodes) == 2, f"esperaba 2 ApplyAdvanced, hay {len(apply_nodes)}"

    # Ordenar por id para tener apply1 y apply2 en orden de creacion.
    apply_nodes.sort(key=lambda x: x[0])
    (apply1_id, apply1_node), (apply2_id, apply2_node) = apply_nodes

    # El primero hereda el conditioning original del KSampler (nodos "2" y "3").
    assert apply1_node["inputs"]["positive"] == ["2", 0]
    assert apply1_node["inputs"]["negative"] == ["3", 0]

    # El segundo toma el conditioning MODIFICADO por el primero (encadenado).
    assert apply2_node["inputs"]["positive"] == [apply1_id, 0]
    assert apply2_node["inputs"]["negative"] == [apply1_id, 1]

    # El KSampler queda apuntando al ultimo apply.
    ksampler = workflow["4"]
    assert ksampler["inputs"]["positive"] == [apply2_id, 0]
    assert ksampler["inputs"]["negative"] == [apply2_id, 1]


def test_four_controls_all_chained():
    """4 señales: 4 LoadImage, 4 Loader, 4 Apply, encadenados en serie."""
    engine = GenerationEngine()
    workflow = _build(
        engine,
        controls=[
            {"image_name": f"ctrl_{i}.png", "strength": 0.5 + i * 0.1}
            for i in range(4)
        ],
        seed=200,
    )

    by_class = _nodes_by_class(workflow)
    assert len(by_class.get("LoadImage", [])) == 4
    assert len(by_class.get("ControlNetLoader", [])) == 4
    apply_nodes = by_class.get("ControlNetApplyAdvanced", [])
    assert len(apply_nodes) == 4

    # Verificar encadenamiento: cada apply toma el anterior.
    apply_nodes.sort(key=lambda x: x[0])
    for i in range(1, 4):
        prev_id, _ = apply_nodes[i - 1]
        curr_id, curr_node = apply_nodes[i]
        assert curr_node["inputs"]["positive"] == [prev_id, 0]
        assert curr_node["inputs"]["negative"] == [prev_id, 1]


def test_mixed_preprocess_one_canny_one_not():
    """Una señal con canny y otra sin: solo la primera tiene nodo Canny."""
    engine = GenerationEngine()
    workflow = _build(
        engine,
        controls=[
            {"image_name": "edges.png", "preprocess": "canny"},
            {"image_name": "raw.png"},
        ],
        seed=300,
    )

    by_class = _nodes_by_class(workflow)
    canny_nodes = by_class.get("Canny", [])
    assert len(canny_nodes) == 1, "solo una señal debe tener Canny"

    load_images = by_class.get("LoadImage", [])
    assert len(load_images) == 2

    # El primer apply toma del Canny; el segundo del LoadImage directo.
    apply_nodes = by_class.get("ControlNetApplyAdvanced", [])
    apply_nodes.sort(key=lambda x: x[0])
    (apply1_id, apply1_node), (apply2_id, apply2_node) = apply_nodes

    canny_id, _ = canny_nodes[0]
    # apply1 -> imagen viene del Canny
    assert apply1_node["inputs"]["image"] == [canny_id, 0]
    # apply2 -> imagen viene de un LoadImage (no del Canny)
    apply2_image_src = apply2_node["inputs"]["image"][0]
    assert apply2_image_src != canny_id
    assert workflow[apply2_image_src]["class_type"] == "LoadImage"


def test_retrocompat_single_control_still_works():
    """El campo singular ``control`` sigue funcionando (wrapper retrocompatible)."""
    engine = GenerationEngine()
    workflow = _build(
        engine,
        control={"image_name": "single.png", "strength": 0.9},
        seed=400,
    )

    by_class = _nodes_by_class(workflow)
    assert len(by_class.get("ControlNetApplyAdvanced", [])) == 1
    assert workflow["4"]["inputs"]["positive"] == [
        by_class["ControlNetApplyAdvanced"][0][0],
        0,
    ]


def test_control_plus_controls_concatenated():
    """``control`` singular + ``controls`` plural se concatenan (control primero)."""
    engine = GenerationEngine()
    workflow = _build(
        engine,
        control={"image_name": "first.png", "strength": 1.0},
        controls=[{"image_name": "second.png", "strength": 0.5}],
        seed=500,
    )

    by_class = _nodes_by_class(workflow)
    apply_nodes = by_class.get("ControlNetApplyAdvanced", [])
    assert len(apply_nodes) == 2

    apply_nodes.sort(key=lambda x: x[0])
    (apply1_id, apply1_node), (apply2_id, apply2_node) = apply_nodes

    # El primero (control singular) hereda conditioning original.
    assert apply1_node["inputs"]["positive"] == ["2", 0]
    # El segundo (controls[0]) toma del primero.
    assert apply2_node["inputs"]["positive"] == [apply1_id, 0]


def test_more_than_four_controls_truncated_in_engine():
    """El engine procesa como maximo 4 señales (defensa en profundidad)."""
    engine = GenerationEngine()
    workflow = _build(
        engine,
        controls=[{"image_name": f"c{i}.png"} for i in range(6)],
        seed=600,
    )

    by_class = _nodes_by_class(workflow)
    # Solo 4 applies aunque se pidieron 6.
    assert len(by_class.get("ControlNetApplyAdvanced", [])) == 4
    assert len(by_class.get("LoadImage", [])) == 4


# --- Tests de la API HTTP (router generation) -----------------------------


def test_generate_rejects_more_than_four_controls(client: TestClient, monkeypatch):
    """``controls`` con 5 elementos debe rechazarse con 422."""
    from app.services import generation_engine

    original_cls = generation_engine.ComfyUIClient

    class _Ok:
        async def submit_workflow(self, *args, **kwargs):
            return "pid-ok"

    monkeypatch.setattr(generation_engine, "ComfyUIClient", _Ok)
    try:
        response = client.post(
            "/api/v1/generate",
            json={
                "prompt": "a test prompt",
                "controls": [
                    {"image_name": f"c{i}.png", "strength": 0.5}
                    for i in range(5)
                ],
            },
        )
    finally:
        monkeypatch.setattr(generation_engine, "ComfyUIClient", original_cls)

    assert response.status_code == 422, response.text
    body = response.json()
    assert "controls" in json.dumps(body)


def test_generate_rejects_control_plus_controls_over_four(client: TestClient, monkeypatch):
    """``control`` + ``controls`` sumando mas de 4 debe rechazarse con 422."""
    from app.services import generation_engine

    original_cls = generation_engine.ComfyUIClient

    class _Ok:
        async def submit_workflow(self, *args, **kwargs):
            return "pid-ok"

    monkeypatch.setattr(generation_engine, "ComfyUIClient", _Ok)
    try:
        response = client.post(
            "/api/v1/generate",
            json={
                "prompt": "a test prompt",
                "control": {"image_name": "single.png"},
                "controls": [
                    {"image_name": f"c{i}.png"} for i in range(4)
                ],  # 1 + 4 = 5 > 4
            },
        )
    finally:
        monkeypatch.setattr(generation_engine, "ComfyUIClient", original_cls)

    assert response.status_code == 422, response.text
    assert "4" in response.json()["detail"]


def test_generate_accepts_controls_field(client: TestClient):
    """POST /generate accepts controls and returns one durable broker id."""
    from app.application.generation import broker_runtime

    response = client.post(
        "/api/v1/generate",
        json={
            "prompt": "multi control test",
            "controls": [
                {"image_name": "a.png", "strength": 0.7, "preprocess": "canny"},
                {"image_name": "b.png", "strength": 0.5},
            ],
        },
    )

    assert response.status_code == 202, response.text
    prompt_id = response.json()["prompt_id"]
    assert len(prompt_id) == 32
    job = broker_runtime.runtime.repository.get_job(prompt_id)
    assert job["source"] == "generation:txt2img"
    assert job["metadata"]["mode"] == "txt2img"
