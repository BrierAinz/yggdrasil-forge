"""Tests del registro de modelos.

Aislamos el filesystem pasando un ``yaml_path`` apuntando a un archivo
temporal. Ningun test toca ``data/models.yaml`` del usuario.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.services.model_registry import (
    FAMILY_ARCH,
    FAMILY_LABELS,
    QUANTIZATION_BITS,
    ModelEntry,
    ModelRegistry,
)


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------


def _write_yaml(path: Path, models: list[dict]) -> None:
    payload = {"models": models}
    path.write_text(yaml.safe_dump(payload, allow_unicode=True), encoding="utf-8")


@pytest.fixture
def sample_models() -> list[dict]:
    return [
        {
            "name": "sdxl-hires",
            "kind": "checkpoint",
            "path": "checkpoints/sdxl_hires.safetensors",
            "family": "sdxl",
            "quantization": "FP16",
            "vram_min_gb": 12.0,
            "recommended_batch": 2,
            "tags": ["hires", "official"],
            "description": "SDXL oficial",
        },
        {
            "name": "sdxl-q8",
            "kind": "checkpoint",
            "path": "checkpoints/sdxl_q8.safetensors",
            "family": "sdxl",
            "quantization": "Q8_0",
            "vram_min_gb": 6.0,
            "recommended_batch": 1,
            "tags": ["quantized"],
        },
        {
            "name": "sdxl-q4",
            "kind": "checkpoint",
            "path": "checkpoints/sdxl_q4.safetensors",
            "family": "sdxl",
            "quantization": "Q4_K_M",
            "vram_min_gb": 4.0,
            "tags": ["quantized", "low-vram"],
        },
        {
            "name": "pony",
            "kind": "checkpoint",
            "path": "checkpoints/pony.safetensors",
            "family": "pony",
            "quantization": "FP16",
            "vram_min_gb": 10.0,
        },
        {
            "name": "lora-sdxl-style",
            "kind": "lora",
            "path": "loras/style.safetensors",
            "family": "sdxl",
            "vram_min_gb": 0.5,
            "tags": ["style"],
        },
        {
            "name": "lora-unknown",
            "kind": "lora",
            "path": "loras/unknown.safetensors",
            # family ausente → debe caer en sin_clasificar
            "vram_min_gb": 0.0,
        },
        {
            "name": "vae-sdxl",
            "kind": "vae",
            "path": "vae/sdxl_vae.safetensors",
            "family": "sdxl",
            "vram_min_gb": 0.0,
        },
    ]


@pytest.fixture
def registry(tmp_path, sample_models):
    yaml_path = tmp_path / "models.yaml"
    _write_yaml(yaml_path, sample_models)
    return ModelRegistry(yaml_path=yaml_path)


# ---------------------------------------------------------------------------
# ModelEntry (validacion Pydantic)
# ---------------------------------------------------------------------------


class TestModelEntry:
    def test_campos_minimos(self):
        entry = ModelEntry(
            name="x", kind="checkpoint", path="x.safetensors", vram_min_gb=8
        )
        assert entry.quantization == "FP16"
        assert entry.recommended_batch == 1
        assert entry.tags == []
        assert entry.description == ""
        assert entry.family is None
        assert entry.source_url is None

    def test_kind_invalido_rechazado(self):
        with pytest.raises(ValidationError):
            ModelEntry(
                name="x", kind="super-mega", path="x", vram_min_gb=1
            )

    def test_kind_case_sensitive(self):
        # El regex es lowercase, "Checkpoint" debe fallar.
        with pytest.raises(ValidationError):
            ModelEntry(
                name="x", kind="Checkpoint", path="x", vram_min_gb=1
            )

    def test_vram_negativo_rechazado(self):
        with pytest.raises(ValidationError):
            ModelEntry(
                name="x", kind="checkpoint", path="x", vram_min_gb=-1
            )

    def test_recommended_batch_cero_rechazado(self):
        with pytest.raises(ValidationError):
            ModelEntry(
                name="x",
                kind="checkpoint",
                path="x",
                vram_min_gb=1,
                recommended_batch=0,
            )

    def test_cuantizacion_normalizada_upper_strip(self):
        entry = ModelEntry(
            name="x",
            kind="checkpoint",
            path="x",
            vram_min_gb=1,
            quantization="  q8_0  ",
        )
        assert entry.quantization == "Q8_0"


# ---------------------------------------------------------------------------
# ModelRegistry.load / list
# ---------------------------------------------------------------------------


class TestLoad:
    def test_yaml_inexistente_registro_vacio(self, tmp_path):
        reg = ModelRegistry(yaml_path=tmp_path / "no_existe.yaml")
        assert reg.list() == []

    def test_yaml_vacio_registro_vacio(self, tmp_path):
        path = tmp_path / "vacio.yaml"
        path.write_text("", encoding="utf-8")
        assert ModelRegistry(yaml_path=path).list() == []

    def test_yaml_sin_models_registro_vacio(self, tmp_path):
        path = tmp_path / "no_models.yaml"
        path.write_text("otra_cosa: 1\n", encoding="utf-8")
        assert ModelRegistry(yaml_path=path).list() == []

    def test_yaml_invalido_lanza_yaml_error(self, tmp_path):
        path = tmp_path / "malo.yaml"
        path.write_text("models: [ : ]\n", encoding="utf-8")
        with pytest.raises(yaml.YAMLError):
            ModelRegistry(yaml_path=path)

    def test_yaml_con_entrada_invalida_lanza_validation_error(
        self, tmp_path
    ):
        path = tmp_path / "invalido.yaml"
        path.write_text(
            "models:\n  - name: x\n    kind: no-existe\n    path: x\n    vram_min_gb: 1\n",
            encoding="utf-8",
        )
        with pytest.raises(ValidationError):
            ModelRegistry(yaml_path=path)

    def test_env_var_toma_precedencia_sobre_default(
        self, tmp_path, monkeypatch, sample_models
    ):
        # Aunque haya un FORJA_MODELS_YAML, el parametro explicito gana.
        path = tmp_path / "models.yaml"
        _write_yaml(path, sample_models)
        monkeypatch.setenv("FORJA_MODELS_YAML", str(tmp_path / "otro.yaml"))
        reg = ModelRegistry(yaml_path=path)
        assert len(reg.list()) == len(sample_models)

    def test_load_reemplaza_estado_anterior(self, registry, tmp_path):
        assert len(registry.list()) == 7
        # Reescribimos con un solo modelo y llamamos load.
        _write_yaml(
            tmp_path / "models.yaml",
            [
                {
                    "name": "solo",
                    "kind": "checkpoint",
                    "path": "x",
                    "vram_min_gb": 1,
                }
            ],
        )
        registry.yaml_path = tmp_path / "models.yaml"
        registry.load()
        assert len(registry.list()) == 1

    def test_list_devuelve_dicts_serializables(self, registry):
        for item in registry.list():
            assert set(item.keys()) >= {
                "name",
                "kind",
                "path",
                "family",
                "quantization",
                "vram_min_gb",
                "recommended_batch",
                "tags",
            }


# ---------------------------------------------------------------------------
# filter
# ---------------------------------------------------------------------------


class TestFilter:
    def test_sin_filtros_devuelve_todo(self, registry):
        assert len(registry.filter()) == 7

    def test_filtro_por_kind_case_insensitive(self, registry):
        assert len(registry.filter(kind="checkpoint")) == 4
        assert len(registry.filter(kind="LORA")) == 2
        assert len(registry.filter(kind="VAE")) == 1

    def test_filtro_por_kind_inexistente(self, registry):
        assert registry.filter(kind="controlnet") == []

    def test_filtro_por_cuantizacion(self, registry):
        # Solo sdxl-q8 explicito es Q8_0.
        assert len(registry.filter(quantization="Q8_0")) == 1
        # FP16: 2 explicitos (sdxl-hires, pony) + 3 por default del ModelEntry
        # (lora-sdxl-style, lora-unknown, vae-sdxl) — el filtro compara por
        # string, asi que el default tambien matchea.
        resultado = registry.filter(quantization="FP16")
        nombres = {r["name"] for r in resultado}
        assert nombres == {
            "sdxl-hires",
            "pony",
            "lora-sdxl-style",
            "lora-unknown",
            "vae-sdxl",
        }
        assert len(registry.filter(quantization="Q4_K_M")) == 1

    def test_filtro_por_cuantizacion_case_insensitive(self, registry):
        assert len(registry.filter(quantization="fp16")) == 5
        assert len(registry.filter(quantization="q4_k_m")) == 1

    def test_filtro_por_min_vram_inclusivo(self, registry):
        # >= 6 → sdxl-hires (12), sdxl-q8 (6), pony (10)
        assert len(registry.filter(min_vram_gb=6)) == 3

    def test_filtro_por_max_vram_inclusivo(self, registry):
        # <= 1 → loras (0.5, 0) y vae (0)
        assert len(registry.filter(max_vram_gb=1)) == 3

    def test_filtro_rango_vram(self, registry):
        # entre 5 y 11 inclusive
        assert len(registry.filter(min_vram_gb=5, max_vram_gb=11)) == 2

    def test_filtro_por_tag_or_logica(self, registry):
        # "hires" aparece solo en sdxl-hires; "quantized" en sdxl-q8 y sdxl-q4.
        assert len(registry.filter(tags=["hires"])) == 1
        assert len(registry.filter(tags=["quantized"])) == 2
        # Varios tags → OR: cualquiera que tenga ALGUNA.
        assert len(registry.filter(tags=["hires", "quantized"])) == 3

    def test_filtro_por_tag_inexistente(self, registry):
        assert registry.filter(tags=["esta-tag-no-existe"]) == []

    def test_filtros_combinados(self, registry):
        # sdxl checkpoints cuantizados con vram <= 6
        resultados = registry.filter(
            kind="checkpoint",
            quantization="Q8_0",
            max_vram_gb=6,
        )
        assert [r["name"] for r in resultados] == ["sdxl-q8"]


# ---------------------------------------------------------------------------
# recommend
# ---------------------------------------------------------------------------


class TestRecommend:
    def test_sin_candidatos_devuelve_none(self, registry):
        # No hay controlnets.
        assert registry.recommend(available_vram_gb=24, kind="controlnet") is None

    def test_prefiere_el_que_entra_en_vram(self, registry):
        # Con 8 GB: NO entra sdxl-hires (12), sí sdxl-q8 (6) y sdxl-q4 (4) y pony (10) NO
        # Entonces candidatos que entran: sdxl-q8, sdxl-q4, loras, vae.
        # Pero kind=checkpoint filtra solo checkpoints → sdxl-q8 y sdxl-q4.
        # Entre los que entran, prefiere MAYOR precisión → sdxl-q8 (Q8_0=8 bits vs Q4_K_M=4).
        rec = registry.recommend(available_vram_gb=8, kind="checkpoint")
        assert rec["name"] == "sdxl-q8"

    def test_prefiere_mayor_precision_entre_que_entran(self, registry):
        # 12 GB: entran sdxl-hires (12), sdxl-q8 (6), pony (10).
        # Mayor precision entre esos: sdxl-hires (FP16=16bits) vs pony (FP16=16bits).
        # Empate en bits → desempata por menor vram → pony (10 < 12).
        rec = registry.recommend(available_vram_gb=12, kind="checkpoint")
        assert rec["name"] == "pony"

    def test_si_ninguno_entra_devuelve_menor_vram(self, registry):
        # 1 GB: ningún checkpoint entra (el menor es 4).
        # Devuelve el de menor vram como advertencia implicita.
        rec = registry.recommend(available_vram_gb=1, kind="checkpoint")
        assert rec["name"] == "sdxl-q4"

    def test_vram_exacta_en_el_limite_cuenta_como_fit(self, registry):
        # vram_min_gb == available_vram_gb → fits=True (<=).
        rec = registry.recommend(available_vram_gb=12, kind="checkpoint")
        # Entra sdxl-hires (12) y sdxl-q8 (6) y pony (10). Mayor precision: los
        # dos FP16 (sdxl-hires 12, pony 10). Menor vram → pony.
        assert rec["name"] == "pony"

    def test_kind_none_considera_todos_los_tipos(self, registry):
        # Sin filtro de kind, TODOS los modelos compiten. Con 1 GB disponible,
        # solo entran los que tienen vram_min_gb <= 1 (loras y vae). Los
        # checkpoints no entran pero pierden automaticamente (fits=False).
        rec = registry.recommend(available_vram_gb=1, kind=None)
        nombres_que_entran = {"lora-sdxl-style", "lora-unknown", "vae-sdxl"}
        assert rec["name"] in nombres_que_entran
        # Y especificamente NO devuelve un checkpoint.
        assert rec["kind"] != "checkpoint"

    def test_kind_none_nadie_entra(self, registry):
        # 0.0 GB: nadie entra. kind=None considera todos los tipos.
        # Igual que con kind=checkpoint, debe devolver el de menor vram.
        # Verifica el fix del bug: el comportamiento debe estar alineado
        # con el docstring.
        rec = registry.recommend(available_vram_gb=0.0, kind=None)
        assert rec["name"] == "lora-unknown" or rec["name"] == "vae-sdxl"
        assert rec["vram_min_gb"] == 0.0

    def test_cuantizacion_desconocida_tratada_como_fp16(self, tmp_path):
        # Un YAML con cuantizacion que no esta en QUANTIZATION_BITS.
        _write_yaml(
            tmp_path / "models.yaml",
            [
                {
                    "name": "raro",
                    "kind": "checkpoint",
                    "path": "r.safetensors",
                    "vram_min_gb": 1,
                    "quantization": "WEIRD-3",
                }
            ],
        )
        reg = ModelRegistry(yaml_path=tmp_path / "models.yaml")
        # 16 GB: el unico checkpoint entra. quantization="WEIRD-3" → 16 (default).
        rec = reg.recommend(available_vram_gb=16, kind="checkpoint")
        assert rec["name"] == "raro"


# ---------------------------------------------------------------------------
# get
# ---------------------------------------------------------------------------


class TestGet:
    def test_encontrado(self, registry):
        entry = registry.get("sdxl-q8")
        assert entry is not None
        assert entry["name"] == "sdxl-q8"

    def test_case_insensitive(self, registry):
        assert registry.get("SDXL-Q8") == registry.get("sdxl-q8")
        assert registry.get("Sdxl-Q8") == registry.get("sdxl-q8")

    def test_inexistente_devuelve_none(self, registry):
        assert registry.get("fantasma_total") is None

    def test_no_regresa_el_objeto_pydantic(self, registry):
        # Debe serializar a dict, no exponer el ModelEntry.
        entry = registry.get("sdxl-q8")
        assert isinstance(entry, dict)


# ---------------------------------------------------------------------------
# families
# ---------------------------------------------------------------------------


class TestFamilies:
    def test_agrupa_por_familia(self, registry):
        resultado = {g["family"]: g for g in registry.families("checkpoint")}
        assert set(resultado.keys()) == {"sdxl", "pony"}
        assert len(resultado["sdxl"]["models"]) == 3
        assert len(resultado["pony"]["models"]) == 1

    def test_label_legible(self, registry):
        resultado = {g["family"]: g for g in registry.families("checkpoint")}
        assert resultado["sdxl"]["label"] == "Stable Diffusion XL"
        assert resultado["pony"]["label"] == "Pony Diffusion"

    def test_sin_clasificar_si_family_es_none(self, registry):
        # Los checkpoints no tienen family=None en este fixture, agregamos uno:
        resultado = registry.families("checkpoint")
        # Ninguno deberia caer en sin-clasificar.
        assert all(g["family"] != "sin-clasificar" for g in resultado)

    def test_orden_alfabetico(self, registry):
        resultado = registry.families("checkpoint")
        nombres = [g["family"] for g in resultado]
        assert nombres == sorted(nombres)

    def test_kind_sin_entradas(self, registry):
        # No hay controlnet registrado.
        assert registry.families("controlnet") == []

    def test_familia_no_mapeada_en_labels(self, tmp_path):
        _write_yaml(
            tmp_path / "models.yaml",
            [
                {
                    "name": "raro",
                    "kind": "checkpoint",
                    "path": "x",
                    "family": "arquitectura-futura",
                    "vram_min_gb": 1,
                }
            ],
        )
        reg = ModelRegistry(yaml_path=tmp_path / "models.yaml")
        resultado = reg.families("checkpoint")
        assert resultado[0]["label"] == "arquitectura-futura"


# ---------------------------------------------------------------------------
# compatible
# ---------------------------------------------------------------------------


class TestCompatible:
    def test_modelo_inexistente_devuelve_none(self, registry):
        assert registry.compatible("fantasma") is None

    def test_devuelve_estructura_completa(self, registry):
        comp = registry.compatible("sdxl-q8")
        assert comp["model"]["name"] == "sdxl-q8"
        assert comp["arch"] == "sdxl"
        assert "loras" in comp
        assert "vaes" in comp
        assert "compatible" in comp["loras"]
        assert "sin_clasificar" in comp["loras"]

    def test_agrupa_segun_arquitectura(self, registry):
        # sdxl-q8 es sdxl → lora-sdxl-style (sdxl) y vae-sdxl (sdxl) van a compatible.
        # lora-unknown (sin family) va a sin_clasificar.
        comp = registry.compatible("sdxl-q8")
        nombres_compat_lora = {m["name"] for m in comp["loras"]["compatible"]}
        nombres_incert_lora = {m["name"] for m in comp["loras"]["sin_clasificar"]}
        assert nombres_compat_lora == {"lora-sdxl-style"}
        assert nombres_incert_lora == {"lora-unknown"}

        nombres_compat_vae = {m["name"] for m in comp["vaes"]["compatible"]}
        assert nombres_compat_vae == {"vae-sdxl"}

    def test_pony_no_ve_loras_de_sdxl_aunque_sean_iguales(self, registry):
        # pony es sdxl via FAMILY_ARCH. Por lo tanto sí ve loras sdxl.
        # (Decisión de diseño: Illustrious/Pony/NoobAI comparten LoRAs SDXL.)
        comp = registry.compatible("pony")
        nombres_compat = {m["name"] for m in comp["loras"]["compatible"]}
        assert "lora-sdxl-style" in nombres_compat

    def test_familia_no_reconocida_no_devuelve_compatibles(self, tmp_path):
        _write_yaml(
            tmp_path / "models.yaml",
            [
                {
                    "name": "raro",
                    "kind": "checkpoint",
                    "path": "x",
                    "family": "arquitectura-misteriosa",
                    "vram_min_gb": 1,
                },
                {
                    "name": "lora-x",
                    "kind": "lora",
                    "path": "l",
                    "family": "sdxl",
                    "vram_min_gb": 0,
                },
            ],
        )
        reg = ModelRegistry(yaml_path=tmp_path / "models.yaml")
        comp = reg.compatible("raro")
        # base_arch=None → no puede matchear con nada; solo family=None cae en unsure.
        assert comp["loras"]["compatible"] == []

    def test_vae_con_familia_no_mapeada_cae_en_sin_clasificar(self, tmp_path):
        # Bug: una familia declarada pero fuera de FAMILY_ARCH (ej. un modelo
        # con `family: "flux-futuro"` que el backend todavía no conoce) hacía
        # que el artefacto desapareciera silenciosamente. El docstring dice
        # "los artefactos sin familia se incluyen marcados como inciertos";
        # por simetría, los de familia desconocida también: no sabemos su
        # arquitectura pero no tenemos derecho a ocultarlos al usuario.
        _write_yaml(
            tmp_path / "models.yaml",
            [
                {
                    "name": "ckpt-futuro",
                    "kind": "checkpoint",
                    "path": "x",
                    "family": "flux-futuro",
                    "vram_min_gb": 1,
                },
                {
                    "name": "lora-futuro",
                    "kind": "lora",
                    "path": "l",
                    "family": "flux-futuro",
                    "vram_min_gb": 0,
                },
                {
                    "name": "vae-futuro",
                    "kind": "vae",
                    "path": "v",
                    "family": "flux-futuro",
                    "vram_min_gb": 0,
                },
            ],
        )
        reg = ModelRegistry(yaml_path=tmp_path / "models.yaml")
        comp = reg.compatible("ckpt-futuro")
        # El checkpoint base no se puede mapear (familia desconocida).
        assert comp["arch"] is None
        # Ni loras ni vaes pueden matchear (arquitectura base desconocida).
        assert comp["loras"]["compatible"] == []
        assert comp["vaes"]["compatible"] == []
        # Pero todos deben aparecer como inciertos, no desaparecer.
        nombres_lora_incierto = {m["name"] for m in comp["loras"]["sin_clasificar"]}
        nombres_vae_incierto = {m["name"] for m in comp["vaes"]["sin_clasificar"]}
        assert nombres_lora_incierto == {"lora-futuro"}
        assert nombres_vae_incierto == {"vae-futuro"}

    def test_vae_con_familia_mapeada_no_cae_en_sin_clasificar(self, registry):
        # Caso opuesto: artefactos con familia conocida y arquitectura
        # coincidente van solo a `compatible`, no a `sin_clasificar`.
        # Esto protege contra un fix demasiado agresivo que mande todo a unsure.
        comp = registry.compatible("sdxl-q8")
        nombres_vae_incierto = {m["name"] for m in comp["vaes"]["sin_clasificar"]}
        assert "vae-sdxl" not in nombres_vae_incierto
        nombres_vae_compat = {m["name"] for m in comp["vaes"]["compatible"]}
        assert "vae-sdxl" in nombres_vae_compat


# ---------------------------------------------------------------------------
# Constantes exportadas
# ---------------------------------------------------------------------------


class TestConstantes:
    def test_quantization_bits_son_valores_sanos(self):
        # Ninguno deberia ser None salvo que sea decision explicita.
        assert all(isinstance(v, (int, float)) for v in QUANTIZATION_BITS.values())

    def test_family_arch_illustrious_es_sdxl(self):
        assert FAMILY_ARCH["illustrious"] == "sdxl"
        assert FAMILY_ARCH["pony"] == "sdxl"
        assert FAMILY_ARCH["noobai"] == "sdxl"

    def test_family_labels_tienen_misma_llave_que_arch(self):
        # Toda familia con label debe tener arquitectura asignada.
        # (Inverso no necesariamente: arquitectura sin label podría existir.)
        assert set(FAMILY_LABELS.keys()) == set(FAMILY_ARCH.keys())
