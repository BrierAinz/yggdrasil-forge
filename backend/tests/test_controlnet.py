"""Tests del motor de generación con ControlNet.

Cubre ``GenerationEngine._apply_control`` (vía ``_build_workflow``) sin
tocar ComfyUI real: se construye el dict de workflow y se aserta sobre
los nodos insertados y el recableado del KSampler.
"""

from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient

from app.services.comfyui_client import ComfyUIUnavailable
from app.services.generation_engine import GenerationEngine


def _nodes_by_class(workflow: dict) -> dict[str, list[tuple[str, dict]]]:
    """Agrupa nodos del workflow por ``class_type``."""
    out: dict[str, list[tuple[str, dict]]] = {}
    for node_id, node in workflow.items():
        out.setdefault(node.get("class_type", ""), []).append((node_id, node))
    return out


def _build(engine: GenerationEngine, **kwargs) -> dict:
    return engine._build_workflow(prompt="a test prompt", **kwargs)


def test_control_with_canny_inserts_all_four_nodes():
    """Con preprocess=canny hay LoadImage + Canny + ControlNetLoader + ApplyAdvanced."""
    engine = GenerationEngine()
    workflow = _build(
        engine,
        control={
            "image_name": "x.png",
            "strength": 0.7,
            "preprocess": "canny",
            "model": "my_cn.safetensors",
        },
        seed=123,
    )

    by_class = _nodes_by_class(workflow)

    load_images = by_class.get("LoadImage", [])
    assert len(load_images) == 1, f"esperaba 1 LoadImage, hay {len(load_images)}"
    ctrl_img_id, ctrl_img_node = load_images[0]
    assert ctrl_img_node["inputs"]["image"] == "x.png"

    canny_nodes = by_class.get("Canny", [])
    assert len(canny_nodes) == 1, f"esperaba 1 Canny, hay {len(canny_nodes)}"
    ctrl_canny_id, ctrl_canny_node = canny_nodes[0]
    assert ctrl_canny_node["inputs"]["image"] == [ctrl_img_id, 0]
    assert ctrl_canny_node["inputs"]["low_threshold"] == pytest.approx(0.4)
    assert ctrl_canny_node["inputs"]["high_threshold"] == pytest.approx(0.8)

    cn_loaders = by_class.get("ControlNetLoader", [])
    assert len(cn_loaders) == 1, f"esperaba 1 ControlNetLoader, hay {len(cn_loaders)}"
    ctrl_loader_id, ctrl_loader_node = cn_loaders[0]
    # No está en el registry ⇒ pasa el valor tal cual.
    assert ctrl_loader_node["inputs"]["control_net_name"] == "my_cn.safetensors"

    apply_nodes = by_class.get("ControlNetApplyAdvanced", [])
    assert len(apply_nodes) == 1, f"esperaba 1 ControlNetApplyAdvanced, hay {len(apply_nodes)}"
    ctrl_apply_id, ctrl_apply_node = apply_nodes[0]
    assert ctrl_apply_node["inputs"]["strength"] == pytest.approx(0.7)
    assert ctrl_apply_node["inputs"]["start_percent"] == 0.0
    assert ctrl_apply_node["inputs"]["end_percent"] == 1.0
    assert ctrl_apply_node["inputs"]["control_net"] == [ctrl_loader_id, 0]
    # Con canny, el apply toma la salida de Canny, no la del LoadImage.
    assert ctrl_apply_node["inputs"]["image"] == [ctrl_canny_id, 0]
    # Hereda el conditioning original del KSampler.
    assert ctrl_apply_node["inputs"]["positive"] == ["2", 0]
    assert ctrl_apply_node["inputs"]["negative"] == ["3", 0]

    # KSampler recableado al apply.
    ksampler = workflow["4"]
    assert ksampler["class_type"] == "KSampler"
    assert ksampler["inputs"]["positive"] == [ctrl_apply_id, 0]
    assert ksampler["inputs"]["negative"] == [ctrl_apply_id, 1]


def test_control_without_preprocess_skips_canny_node():
    """Sin preprocess no se crea nodo Canny y el apply toma directo del LoadImage."""
    engine = GenerationEngine()
    workflow = _build(
        engine,
        control={
            "image_name": "y.png",
            "strength": 0.5,
            # preprocess ausente
        },
        seed=42,
    )

    by_class = _nodes_by_class(workflow)

    assert "Canny" not in by_class, "no debe haber nodo Canny sin preprocess"

    assert by_class.get("LoadImage"), "debe haber LoadImage"
    assert by_class.get("ControlNetLoader"), "debe haber ControlNetLoader"
    assert by_class.get("ControlNetApplyAdvanced"), "debe haber ControlNetApplyAdvanced"

    ctrl_img_id, _ = by_class["LoadImage"][0]
    ctrl_loader_id, _ = by_class["ControlNetLoader"][0]
    ctrl_apply_id, ctrl_apply_node = by_class["ControlNetApplyAdvanced"][0]

    assert ctrl_apply_node["inputs"]["image"] == [ctrl_img_id, 0]
    assert ctrl_apply_node["inputs"]["control_net"] == [ctrl_loader_id, 0]
    assert ctrl_apply_node["inputs"]["strength"] == pytest.approx(0.5)

    ksampler = workflow["4"]
    assert ksampler["inputs"]["positive"] == [ctrl_apply_id, 0]
    assert ksampler["inputs"]["negative"] == [ctrl_apply_id, 1]


def test_control_none_is_regression_safe():
    """control=None deja el workflow exactamente como la baseline sin control."""
    engine = GenerationEngine()

    # Reconstruimos la baseline esperada cargando la plantilla + mustache,
    # exactamente como hace test_no_advanced_settings_returns_baseline_workflow.
    raw = engine._load_template(engine.template_path)
    seed_val = 99
    raw = (
        raw.replace("{{model}}", json.dumps(engine._resolve_default_model())[1:-1])
        .replace("{{positive_prompt}}", json.dumps("a test prompt")[1:-1])
        .replace("{{negative_prompt}}", json.dumps("")[1:-1])
        .replace("{{seed}}", str(seed_val))
        .replace("{{steps}}", "30")
        .replace("{{cfg}}", "7.0")
        .replace("{{width}}", "1024")
        .replace("{{height}}", "1024")
    )
    expected = json.loads(raw)

    actual = _build(engine, control=None, seed=seed_val)
    assert actual == expected

    # Y explícitamente: sin ControlNet en el dict.
    assert "LoadImage" not in _nodes_by_class(actual)
    assert "Canny" not in _nodes_by_class(actual)
    assert "ControlNetLoader" not in _nodes_by_class(actual)
    assert "ControlNetApplyAdvanced" not in _nodes_by_class(actual)


# --- Tests de la API HTTP (router generation) -----------------------------

class _StubUploadClient:
    """``ComfyUIClient`` fake para el router: solo expone ``upload_image``."""

    def __init__(self, *, raise_unavailable: bool = False, return_name: str = "stub.png"):
        self._raise_unavailable = raise_unavailable
        self._return_name = return_name
        self.calls: list[tuple[bytes, str]] = []

    async def upload_image(self, image_bytes: bytes, filename: str) -> str:
        self.calls.append((image_bytes, filename))
        if self._raise_unavailable:
            raise ComfyUIUnavailable("ComfyUI no responde")
        return self._return_name


def test_generate_rejects_invalid_control_preprocess(client: TestClient, monkeypatch):
    """``control.preprocess`` fuera de {None, 'canny'} debe rechazarse con 422."""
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
                "control": {
                    "image_name": "x.png",
                    "strength": 0.7,
                    "preprocess": "sobel",  # no permitido
                    "model": "cn.safetensors",
                },
            },
        )
    finally:
        monkeypatch.setattr(generation_engine, "ComfyUIClient", original_cls)

    assert response.status_code == 422, response.text
    # El validador de Pydantic debe nombrar el campo en el detalle.
    body = response.json()
    detail_str = json.dumps(body)
    assert "preprocess" in detail_str


def test_upload_control_returns_503_when_comfyui_down(client: TestClient, monkeypatch):
    """Si ``upload_image`` lanza ``ComfyUIUnavailable``, el endpoint responde 503."""
    from app.routers import generation as generation_router

    original_cls = generation_router.ComfyUIClient
    fake = _StubUploadClient(raise_unavailable=True)
    monkeypatch.setattr(generation_router, "ComfyUIClient", lambda: fake)
    try:
        response = client.post(
            "/api/v1/generate/upload-control",
            files={"image": ("ref.png", io.BytesIO(b"\x89PNG\r\n\x1a\n"), "image/png")},
        )
    finally:
        monkeypatch.setattr(generation_router, "ComfyUIClient", original_cls)

    assert response.status_code == 503, response.text
    assert "ComfyUI" in response.json()["detail"]
    assert fake.calls, "upload_image debe haberse invocado al menos una vez"


def test_upload_control_succeeds_and_returns_image_name(client: TestClient, monkeypatch):
    """Happy path: la respuesta trae ``{"image_name": ...}`` y la subida se delega."""
    from app.routers import generation as generation_router

    original_cls = generation_router.ComfyUIClient
    fake = _StubUploadClient(return_name="abc123.png")
    monkeypatch.setattr(generation_router, "ComfyUIClient", lambda: fake)
    try:
        response = client.post(
            "/api/v1/generate/upload-control",
            files={"image": ("ref.png", io.BytesIO(b"fake-png-bytes"), "image/png")},
        )
    finally:
        monkeypatch.setattr(generation_router, "ComfyUIClient", original_cls)

    assert response.status_code == 202, response.text
    assert response.json() == {"image_name": "abc123.png"}
    assert len(fake.calls) == 1
    payload, filename = fake.calls[0]
    assert payload == b"fake-png-bytes"
    assert filename.endswith(".png")