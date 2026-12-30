"""Tests de ControlNet en las familias diffusion-only (anima/zimage/flux2).

Hasta este cambio ``_build_diffusion_workflow`` descartaba ``control``/
``controls`` con un ``logger.warning``: el usuario pedia una senal y la
generacion salia sin ella, sin ningun aviso visible. Ahora se injerta con el
mismo codigo que all-in-one.

Dos cosas se cubren aca:

1. El injerto en si. En anima y zimage el consumidor del conditioning es
   ``KSampler`` (como en all-in-one), pero flux2-klein muestrea con
   ``SamplerCustomAdvanced`` y toma positive/negative en ``CFGGuider``: si el
   recableado solo mirara KSampler, flux2 quedaria con el ControlNet cargado
   pero desconectado (peor que el warning, porque parece que funciono).
2. El guard de arquitectura. El unico ControlNet instalado hoy es de SDXL, y
   aplicarlo a un UNET de flux2 revienta dentro de ComfyUI. Se rechaza con
   ValueError -> 422 accionable.
"""

from __future__ import annotations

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
  - name: CN Canny SDXL
    kind: controlnet
    path: controlnet/controlnet-canny-sdxl.safetensors
    family: sdxl
    vram_min_gb: 2
  - name: CN Canny Flux2
    kind: controlnet
    path: controlnet/controlnet-canny-flux2.safetensors
    family: flux2-klein
    vram_min_gb: 2
  - name: CN Canny Anima
    kind: controlnet
    path: controlnet/controlnet-canny-anima.safetensors
    family: anima
    vram_min_gb: 2
  - name: CN Canny ZImage
    kind: controlnet
    path: controlnet/controlnet-canny-zimage.safetensors
    family: zimage
    vram_min_gb: 2
  - name: CN Depth sin familia
    kind: controlnet
    path: controlnet/controlnet-depth-misterioso.safetensors
    vram_min_gb: 2
"""


@pytest.fixture
def registry_yaml(tmp_path, monkeypatch):
    yaml_path = tmp_path / "models.yaml"
    yaml_path.write_text(MODELS_YAML, encoding="utf-8")
    monkeypatch.setenv("FORJA_MODELS_YAML", str(yaml_path))
    return yaml_path


def _nodes_of(workflow: dict, class_type: str) -> list[tuple[str, dict]]:
    return [
        (node_id, node)
        for node_id, node in workflow.items()
        if node.get("class_type") == class_type
    ]


def _build(familia: str, **kwargs) -> dict:
    engine = GenerationEngine()
    spec = spec_para(familia)
    assert spec is not None and not spec.all_in_one
    return engine._build_diffusion_workflow(
        spec, prompt="un cuervo rúnico", model="modelo.safetensors", seed=7, **kwargs
    )


def _control(**extra) -> dict:
    base = {"image_name": "ref.png", "strength": 0.8, "type": "canny", "preprocess": "canny"}
    base.update(extra)
    return base


# ---------------------------------------------------------------------------
# Injerto del grafo
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "familia,cn", [("anima", "CN Canny Anima"), ("zimage", "CN Canny ZImage")]
)
def test_familias_con_ksampler_reciben_la_senal(registry_yaml, familia, cn):
    workflow = _build(familia, controls=[_control(model=cn)])

    assert _nodes_of(workflow, "ControlNetLoader"), "no se cargo el ControlNet"
    applies = _nodes_of(workflow, "ControlNetApplyAdvanced")
    assert len(applies) == 1

    apply_id, _ = applies[0]
    ks_id, ks_node = _nodes_of(workflow, "KSampler")[0]
    assert ks_node["inputs"]["positive"] == [apply_id, 0]
    assert ks_node["inputs"]["negative"] == [apply_id, 1]


def test_flux2_recablea_el_cfg_guider(registry_yaml):
    """Regresion: flux2 no tiene KSampler; el conditioning entra por CFGGuider.

    Si el injerto solo mirara KSampler, el ControlNet quedaria cargado pero
    colgando del grafo y la imagen saldria sin la senal.
    """
    workflow = _build("flux2-klein", controls=[_control(model="CN Canny Flux2")])

    assert not _nodes_of(workflow, "KSampler"), "el template flux2 no deberia tener KSampler"
    applies = _nodes_of(workflow, "ControlNetApplyAdvanced")
    assert len(applies) == 1, "la senal no se injerto en flux2"

    apply_id, _ = applies[0]
    _guider_id, guider = _nodes_of(workflow, "CFGGuider")[0]
    assert guider["inputs"]["positive"] == [apply_id, 0]
    assert guider["inputs"]["negative"] == [apply_id, 1]


def test_dos_senales_se_encadenan_en_flux2(registry_yaml):
    """La senal 2 debe tomar el conditioning ya modificado por la senal 1."""
    workflow = _build(
        "flux2-klein",
        controls=[
            _control(model="CN Canny Flux2"),
            _control(model="CN Canny Flux2", preprocess=None),
        ],
    )

    applies = sorted(_nodes_of(workflow, "ControlNetApplyAdvanced"), key=lambda x: x[0])
    assert len(applies) == 2
    primer_id, _primero = applies[0]
    _segundo_id, segundo = applies[1]

    assert segundo["inputs"]["positive"] == [primer_id, 0]
    assert segundo["inputs"]["negative"] == [primer_id, 1]

    _guider_id, guider = _nodes_of(workflow, "CFGGuider")[0]
    assert guider["inputs"]["positive"] == [_segundo_id, 0], "el guider debe colgar de la ultima"


def test_sin_control_el_grafo_queda_igual_que_antes(registry_yaml):
    """Anti-regresion: nada cambia cuando no se pide ControlNet."""
    workflow = _build("anima")
    assert not _nodes_of(workflow, "ControlNetLoader")
    assert not _nodes_of(workflow, "ControlNetApplyAdvanced")


def test_control_singular_tambien_se_injerta(registry_yaml):
    """Retrocompat: la forma vieja ``control`` (singular) sigue valiendo."""
    workflow = _build("anima", control=_control(model="CN Canny Anima"))
    assert len(_nodes_of(workflow, "ControlNetApplyAdvanced")) == 1


def test_preprocess_canny_inserta_el_nodo_canny(registry_yaml):
    workflow = _build("zimage", controls=[_control(model="CN Canny ZImage")])
    canny = _nodes_of(workflow, "Canny")
    assert len(canny) == 1
    canny_id, _ = canny[0]
    _apply_id, apply_node = _nodes_of(workflow, "ControlNetApplyAdvanced")[0]
    assert apply_node["inputs"]["image"] == [canny_id, 0]


# ---------------------------------------------------------------------------
# Guard de arquitectura
# ---------------------------------------------------------------------------


def test_controlnet_de_otra_arquitectura_es_rechazado(registry_yaml):
    """Un ControlNet SDXL sobre un checkpoint flux2 no puede llegar a ComfyUI."""
    with pytest.raises(ValueError) as exc:
        _build("flux2-klein", controls=[_control(model="CN Canny SDXL")])

    mensaje = str(exc.value)
    assert "sdxl" in mensaje
    assert "flux2-klein" in mensaje
    assert "Model Manager" in mensaje, "el error debe decir como resolverlo"


def test_controlnet_de_la_misma_arquitectura_pasa(registry_yaml):
    workflow = _build("flux2-klein", controls=[_control(model="CN Canny Flux2")])
    assert len(_nodes_of(workflow, "ControlNetApplyAdvanced")) == 1


def test_controlnet_sin_familia_declarada_no_bloquea(registry_yaml):
    """Sin dato de arquitectura no inventamos: se deja pasar (comportamiento previo)."""
    workflow = _build(
        "anima", controls=[_control(model="CN Depth sin familia", type="depth")]
    )
    assert len(_nodes_of(workflow, "ControlNetApplyAdvanced")) == 1


def test_all_in_one_no_valida_arquitectura(registry_yaml):
    """El camino all-in-one no pasa familia: conserva su comportamiento historico."""
    engine = GenerationEngine()
    workflow = engine._apply_controls(
        {"1": {"class_type": "KSampler", "inputs": {"positive": ["a", 0], "negative": ["b", 0]}}},
        [_control(model="CN Canny Flux2")],
    )
    assert len(_nodes_of(workflow, "ControlNetApplyAdvanced")) == 1


def test_arch_of_devuelve_none_para_un_controlnet_ausente(registry_yaml):
    engine = GenerationEngine()
    assert engine._controlnet_arch_of("no_existe_en_el_registry.safetensors") is None


def test_arch_of_resuelve_por_sufijo_de_path(registry_yaml):
    """El nombre resuelto viene sin el prefijo ``controlnet\\`` que trae el registry."""
    engine = GenerationEngine()
    assert engine._controlnet_arch_of("controlnet-canny-sdxl.safetensors") == "sdxl"
    assert engine._controlnet_arch_of("controlnet-canny-flux2.safetensors") == "flux2-klein"


# ---------------------------------------------------------------------------
# Integracion por HTTP: el ValueError del guard tiene que llegar como 422
# ---------------------------------------------------------------------------


def test_arquitectura_incompatible_da_422_no_500(registry_yaml, monkeypatch):
    """El guard corre dentro de engine.generate: verificamos que el router lo mapee."""
    from fastapi.testclient import TestClient

    from app.main import app

    resp = TestClient(app).post(
        "/api/v1/generate",
        json={
            "prompt": "x",
            "model": "Flux2 Klein",
            "control": {"image_name": "a.png", "model": "CN Canny SDXL"},
        },
    )
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert "sdxl" in detail and "Model Manager" in detail


# ---------------------------------------------------------------------------
# capabilities: la UI solo debe ofrecer el panel si hay un CN compatible
# ---------------------------------------------------------------------------


SOLO_CN_SDXL_YAML = """\
models:
  - name: ZIT
    kind: checkpoint
    path: zimage_turbo.safetensors
    family: zimage
    vram_min_gb: 8
  - name: CN Canny SDXL
    kind: controlnet
    path: controlnet/controlnet-canny-sdxl.safetensors
    family: sdxl
    vram_min_gb: 2
"""


@pytest.fixture
def registry_del_router(tmp_path, monkeypatch):
    """El router usa un ModelRegistry global creado al importar el modulo."""
    from app.routers import models as models_router
    from app.services.model_registry import ModelRegistry

    def _apuntar(contenido: str):
        yaml_path = tmp_path / "models.yaml"
        yaml_path.write_text(contenido, encoding="utf-8")
        monkeypatch.setattr(models_router, "registry", ModelRegistry(yaml_path))
        return yaml_path

    return _apuntar


def _caps(modelo: str) -> dict:
    from fastapi.testclient import TestClient

    from app.main import app

    resp = TestClient(app).get(f"/api/v1/models/{modelo}/compatible")
    assert resp.status_code == 200, resp.text
    return resp.json()["capabilities"]


def test_sin_controlnet_compatible_la_ui_no_lo_ofrece(registry_del_router):
    """Solo hay un CN de SDXL: ofrecerlo en zimage seria un control que siempre falla."""
    registry_del_router(SOLO_CN_SDXL_YAML)
    caps = _caps("ZIT")
    assert caps["diffusion_only"] is True
    assert caps["supports_controlnet"] is False


def test_con_controlnet_compatible_la_ui_lo_ofrece(registry_del_router):
    """Al instalar un CN de la arquitectura correcta, el panel aparece solo."""
    registry_del_router(MODELS_YAML)
    caps = _caps("ZIT")
    assert caps["diffusion_only"] is True
    assert caps["supports_controlnet"] is True


def test_all_in_one_no_se_ve_afectado_por_el_refinamiento(registry_del_router):
    """Regla de oro: SDXL conserva su comportamiento historico (siempre True)."""
    registry_del_router(SOLO_CN_SDXL_YAML.replace("family: zimage", "family: sdxl"))
    caps = _caps("ZIT")
    assert caps["all_in_one"] is True
    assert caps["supports_controlnet"] is True
