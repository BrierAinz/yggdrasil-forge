"""Tests de resolucion de ControlNet por tipo de senal.

Bug que cubren: hasta F18, una senal sin ``model`` explicito resolvia
SIEMPRE al primer ``kind='controlnet'`` del registry. Con un solo ControlNet
instalado es correcto; con varios (canny + depth + openpose, que el Model
Manager ofrece descargar) todas las senales de un mismo request usaban el
mismo artefacto silenciosamente. La UI nunca manda ``model``, asi que el
caso roto era el normal.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.services.generation_engine import (
    CONTROLNET_TYPE_ALIASES,
    CONTROLNET_TYPE_BY_ALIAS,
    GenerationEngine,
)

MODELS_YAML = """\
models:
  - name: Mi SDXL
    kind: checkpoint
    path: sdxl_base.safetensors
    family: sdxl
    vram_min_gb: 6
  - name: CN Canny SDXL
    kind: controlnet
    path: controlnet/controlnet-canny-sdxl.safetensors
    vram_min_gb: 2
  - name: CN Depth SDXL
    kind: controlnet
    path: controlnet/controlnet-depth-sdxl.safetensors
    vram_min_gb: 2
  - name: CN OpenPose SDXL
    kind: controlnet
    path: controlnet/OpenPoseXL2.safetensors
    vram_min_gb: 2
"""

# Registry con un unico ControlNet: el caso donde el comportamiento viejo
# (primer candidato) y el nuevo (por tipo) coinciden.
SOLO_CANNY_YAML = """\
models:
  - name: CN Canny SDXL
    kind: controlnet
    path: controlnet/controlnet-canny-sdxl.safetensors
    vram_min_gb: 2
"""


@pytest.fixture
def registry_yaml(tmp_path, monkeypatch):
    yaml_path = tmp_path / "models.yaml"
    yaml_path.write_text(MODELS_YAML, encoding="utf-8")
    monkeypatch.setenv("FORJA_MODELS_YAML", str(yaml_path))
    return yaml_path


@pytest.fixture
def solo_canny_yaml(tmp_path, monkeypatch):
    yaml_path = tmp_path / "models.yaml"
    yaml_path.write_text(SOLO_CANNY_YAML, encoding="utf-8")
    monkeypatch.setenv("FORJA_MODELS_YAML", str(yaml_path))
    return yaml_path


def _loader_names(workflow: dict) -> list[str]:
    """Nombres de ControlNet cargados, en orden de id de nodo."""
    loaders = [
        (node_id, node)
        for node_id, node in workflow.items()
        if node.get("class_type") == "ControlNetLoader"
    ]
    loaders.sort(key=lambda x: x[0])
    return [n["inputs"]["control_net_name"] for _, n in loaders]


# ---------------------------------------------------------------------------
# _controlnet_type_of: inferencia del tipo
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "entry,esperado",
    [
        ({"name": "CN Canny", "path": "controlnet-canny-sdxl.safetensors"}, "canny"),
        ({"name": "x", "path": "controlnet-depth-sdxl.safetensors"}, "depth"),
        ({"name": "x", "path": "OpenPoseXL2.safetensors"}, "openpose"),
        ({"name": "dw_pose xl", "path": "a.safetensors"}, "openpose"),
        ({"name": "x", "path": "control_v11p_sd15_scribble.pth"}, "scribble"),
        ({"name": "x", "path": "control_v11p_sd15_lineart.pth"}, "lineart"),
        ({"name": "x", "path": "control_v11p_sd15_softedge.pth"}, "softedge"),
        ({"name": "x", "path": "control_v11f1e_sd15_tile.pth"}, "tile"),
        ({"name": "x", "path": "control_v11p_sd15_mlsd.pth"}, "mlsd"),
        ({"name": "zoe depther", "path": "z.safetensors"}, "depth"),
        ({"name": "cositas", "path": "modelo_raro.safetensors"}, None),
    ],
)
def test_controlnet_type_of_infiere_desde_nombre_y_ruta(entry, esperado):
    assert GenerationEngine._controlnet_type_of(entry) == esperado


def test_controlnet_type_of_prioriza_tags_sobre_el_nombre():
    """El tag es explicito: gana aunque el nombre sugiera otro tipo."""
    entry = {
        "name": "controlnet-canny-sdxl",
        "path": "controlnet-canny-sdxl.safetensors",
        "tags": ["depth"],
    }
    assert GenerationEngine._controlnet_type_of(entry) == "depth"


def test_controlnet_type_of_sin_tags_ni_match_devuelve_none():
    assert GenerationEngine._controlnet_type_of({}) is None


# ---------------------------------------------------------------------------
# _resolve_controlnet_model con signal_type
# ---------------------------------------------------------------------------


def test_resuelve_cada_tipo_a_su_propio_artefacto(registry_yaml):
    engine = GenerationEngine()
    assert engine._resolve_controlnet_model(None, "canny") == "controlnet-canny-sdxl.safetensors"
    assert engine._resolve_controlnet_model(None, "depth") == "controlnet-depth-sdxl.safetensors"
    assert engine._resolve_controlnet_model(None, "openpose") == "OpenPoseXL2.safetensors"


def test_alias_de_tipo_resuelve_al_canonico(registry_yaml):
    """'pose' es alias de openpose; 'midas' de depth."""
    engine = GenerationEngine()
    assert engine._resolve_controlnet_model(None, "pose") == "OpenPoseXL2.safetensors"
    assert engine._resolve_controlnet_model(None, "midas") == "controlnet-depth-sdxl.safetensors"


def test_tipo_con_espacios_y_mayusculas_se_normaliza(registry_yaml):
    engine = GenerationEngine()
    assert engine._resolve_controlnet_model(None, "  DEPTH ") == "controlnet-depth-sdxl.safetensors"


def test_modelo_explicito_gana_sobre_el_tipo(registry_yaml):
    """Si el cliente pide un artefacto concreto, el tipo no lo pisa."""
    engine = GenerationEngine()
    resuelto = engine._resolve_controlnet_model("CN Canny SDXL", "depth")
    assert resuelto == "controlnet-canny-sdxl.safetensors"


def test_tipo_sin_controlnet_instalado_es_error_accionable(solo_canny_yaml):
    engine = GenerationEngine()
    with pytest.raises(ValueError) as exc:
        engine._resolve_controlnet_model(None, "depth")
    mensaje = str(exc.value)
    assert "depth" in mensaje
    assert "Model Manager" in mensaje


def test_tipo_desconocido_es_error_con_la_lista_de_conocidos(registry_yaml):
    engine = GenerationEngine()
    with pytest.raises(ValueError) as exc:
        engine._resolve_controlnet_model(None, "telepatia")
    mensaje = str(exc.value)
    assert "telepatia" in mensaje
    assert "canny" in mensaje


def test_sin_tipo_mantiene_el_comportamiento_viejo(registry_yaml):
    """Retrocompat: sin type se sigue usando el primer controlnet del registry."""
    engine = GenerationEngine()
    assert engine._resolve_controlnet_model(None, None) == "controlnet-canny-sdxl.safetensors"


def test_registry_ilegible_con_tipo_falla_en_vez_de_adivinar(tmp_path, monkeypatch):
    monkeypatch.setenv("FORJA_MODELS_YAML", str(tmp_path / "no_existe.yaml"))
    engine = GenerationEngine()
    with pytest.raises(ValueError):
        engine._resolve_controlnet_model(None, "depth")


# ---------------------------------------------------------------------------
# _apply_controls: el bug original, extremo a extremo sobre el grafo
# ---------------------------------------------------------------------------


def test_dos_senales_de_distinto_tipo_cargan_distinto_controlnet(registry_yaml):
    """El bug: sin type ambas cargaban el mismo artefacto."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="test",
        controls=[
            {"image_name": "bordes.png", "strength": 0.8, "preprocess": "canny", "type": "canny"},
            {"image_name": "profundidad.png", "strength": 0.5, "type": "depth"},
        ],
        seed=1,
    )
    assert _loader_names(workflow) == [
        "controlnet-canny-sdxl.safetensors",
        "controlnet-depth-sdxl.safetensors",
    ]


def test_tres_senales_cada_una_con_su_tipo(registry_yaml):
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="test",
        controls=[
            {"image_name": "a.png", "type": "canny", "preprocess": "canny"},
            {"image_name": "b.png", "type": "depth"},
            {"image_name": "c.png", "type": "openpose"},
        ],
        seed=1,
    )
    assert _loader_names(workflow) == [
        "controlnet-canny-sdxl.safetensors",
        "controlnet-depth-sdxl.safetensors",
        "OpenPoseXL2.safetensors",
    ]


def test_sin_type_todas_las_senales_siguen_usando_el_primero(registry_yaml):
    """Comportamiento viejo intacto para clientes que no mandan type."""
    engine = GenerationEngine()
    workflow = engine._build_workflow(
        prompt="test",
        controls=[
            {"image_name": "a.png"},
            {"image_name": "b.png"},
        ],
        seed=1,
    )
    assert _loader_names(workflow) == ["controlnet-canny-sdxl.safetensors"] * 2


# ---------------------------------------------------------------------------
# Router: validacion de `type` y mapeo del error a 422
# ---------------------------------------------------------------------------


def _client():
    from app.main import app

    return TestClient(app)


def test_router_rechaza_type_invalido_con_422():
    resp = _client().post(
        "/api/v1/generate",
        json={"prompt": "x", "control": {"image_name": "a.png", "type": "telepatia"}},
    )
    assert resp.status_code == 422


def test_router_acepta_alias_y_lo_normaliza():
    from app.routers.generation import ControlSpec

    assert ControlSpec(image_name="a.png", type="POSE").type == "openpose"


def test_router_type_none_sigue_siendo_valido():
    from app.routers.generation import ControlSpec

    assert ControlSpec(image_name="a.png").type is None


def test_tipo_faltante_en_el_registry_da_422_no_500(solo_canny_yaml, monkeypatch):
    """Pedir depth sin tenerlo instalado: 422 accionable, no un 500."""
    resp = _client().post(
        "/api/v1/generate",
        json={"prompt": "x", "control": {"image_name": "a.png", "type": "depth"}},
    )
    assert resp.status_code == 422
    assert "depth" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# Endpoint GET /models/controlnets
# ---------------------------------------------------------------------------


@pytest.fixture
def registry_del_router(registry_yaml, monkeypatch):
    """El router usa un ModelRegistry global creado al importar el modulo, asi
    que el env var del fixture no lo alcanza: lo reemplazamos por uno que
    apunta al YAML temporal."""
    from app.routers import models as models_router
    from app.services.model_registry import ModelRegistry

    monkeypatch.setattr(models_router, "registry", ModelRegistry(registry_yaml))
    return registry_yaml


def test_endpoint_lista_controlnets_con_su_tipo(registry_del_router):
    resp = _client().get("/api/v1/models/controlnets")
    assert resp.status_code == 200
    tipos = {item["name"]: item["type"] for item in resp.json()}
    assert tipos == {
        "CN Canny SDXL": "canny",
        "CN Depth SDXL": "depth",
        "CN OpenPose SDXL": "openpose",
    }


def test_endpoint_no_incluye_checkpoints(registry_del_router):
    resp = _client().get("/api/v1/models/controlnets")
    assert all(item["name"] != "Mi SDXL" for item in resp.json())


def test_endpoint_expone_path_para_elegir_por_nombre(registry_del_router):
    resp = _client().get("/api/v1/models/controlnets")
    depth = next(i for i in resp.json() if i["type"] == "depth")
    assert depth["path"].endswith("controlnet-depth-sdxl.safetensors")


# ---------------------------------------------------------------------------
# Coherencia de las tablas de tipos
# ---------------------------------------------------------------------------


def test_cada_tipo_es_alias_de_si_mismo():
    for type_name in CONTROLNET_TYPE_ALIASES:
        assert CONTROLNET_TYPE_BY_ALIAS[type_name] == type_name


def test_no_hay_alias_ambiguos_entre_tipos():
    vistos: dict[str, str] = {}
    for type_name, aliases in CONTROLNET_TYPE_ALIASES.items():
        for alias in aliases:
            assert alias not in vistos, (
                f"alias '{alias}' repetido en '{type_name}' y '{vistos[alias]}'"
            )
            vistos[alias] = type_name
