"""Regresiones de la ronda de hardening del 2026-07-29 (auditoría de personajes).

Cuatro bugs reales encontrados por un bug-hunt del backend nuevo (personajes,
galería por personaje, thumbnail, metadata) y verificados rojo→verde. Cada uno
apunta a una interacción que los tests del camino feliz no cubrían.

El conftest ya aísla FORJA_OUTPUT_DIR e history._HISTORY_PATH a tmp_path; acá
se aísla además la biblioteca de personajes.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from app.services import characters, history
from app.services.image_metadata import extraer_metadata
from app.routers.generation import GenerationRequest, LoraSpec, _parse_loras_form


@pytest.fixture
def isolated_characters_fs(monkeypatch, tmp_path):
    target_dir = tmp_path / "cdata"
    target_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(characters, "DATA_DIR", target_dir)
    monkeypatch.setattr(characters, "CHARACTERS_FILE", target_dir / "characters.json")


# ── #1: chunk "prompt" que es JSON válido pero no un dict ────────────────────
# Reventaba con AttributeError en workflow.values() FUERA del try; como
# search_images lo llama en su bucle, una sola imagen así tumbaba la galería
# de búsqueda entera con un 500.
class TestMetadataChunkNoDict:
    @pytest.mark.parametrize("raw", ["[]", "null", "5", '"hola"', "true"])
    def test_no_crashea_y_devuelve_none(self, tmp_path, raw):
        p = tmp_path / "manipulada.png"
        info = PngInfo()
        info.add_text("prompt", raw)
        Image.new("RGB", (8, 8), "blue").save(p, pnginfo=info)

        assert extraer_metadata(p) is None  # antes: AttributeError

    def test_un_dict_valido_sigue_funcionando(self, tmp_path):
        p = tmp_path / "buena.png"
        info = PngInfo()
        info.add_text(
            "prompt",
            json.dumps({"1": {"class_type": "KSampler", "inputs": {"seed": 7}}}),
        )
        Image.new("RGB", (8, 8), "blue").save(p, pnginfo=info)

        assert extraer_metadata(p)["seed"] == 7


# ── #2: PUT /characters con name en blanco ───────────────────────────────────
# POST lo rechaza con 422; PUT lo aceptaba con 200 y dejaba name="" en disco.
class TestPutNameEnBlanco:
    def test_put_name_solo_espacios_es_422(
        self, isolated_characters_fs, client: TestClient
    ):
        characters.save_character(name="Moonfern")

        r = client.put("/api/v1/characters/moonfern", json={"name": "   "})

        assert r.status_code == 422
        # y no se corrompió el nombre en disco
        assert characters.get_character("moonfern")["name"] == "Moonfern"

    def test_put_name_valido_se_normaliza(
        self, isolated_characters_fs, client: TestClient
    ):
        characters.save_character(name="Moonfern")

        r = client.put("/api/v1/characters/moonfern", json={"name": "  Mist  "})

        assert r.status_code == 200
        assert r.json()["name"] == "Mist"


# ── #4: LoRA strength no finito / fuera de rango en el cliente JSON ───────────
# save_character validaba [0.1, 1.5] pero el LoraSpec de /generate aceptaba
# cualquier float, inf/-inf/NaN incluidos, que llegaban al workflow de ComfyUI.
class TestLoraStrengthValidacion:
    @pytest.mark.parametrize("valor", ["Infinity", "-Infinity", "NaN", "2.0", "0.05"])
    def test_strength_invalido_o_fuera_de_rango_se_rechaza(self, valor):
        with pytest.raises(Exception):
            GenerationRequest(
                **json.loads(
                    '{"prompt":"x","loras":[{"name":"l","strength":' + valor + "}]}"
                )
            )

    def test_strength_valido_pasa(self):
        assert LoraSpec(name="l", strength=0.8).strength == 0.8

    def test_default_sigue_siendo_uno(self):
        assert LoraSpec(name="l").strength == 1.0


# ── #7: thumbnail del personaje apuntando a una imagen borrada ────────────────
# last_image_for_character devolvía la última registrada sin mirar el disco: si
# se borró de la galería, el selector mostraba una miniatura rota (404).
class TestThumbnailImagenBorrada:
    def _entry(self, prompt_id: str, character: str, images: list[str]) -> None:
        history.append_entry(prompt_id, {"prompt": "x", "character": character})
        history.attach_images(prompt_id, images)

    def test_salta_la_borrada_y_devuelve_la_existente(self, tmp_path):
        # tmp_path es el FORJA_OUTPUT_DIR (conftest). La más reciente NO existe
        # en disco; la anterior sí.
        (tmp_path / "existe.png").write_bytes(b"")
        Image.new("RGB", (8, 8)).save(tmp_path / "existe.png")
        self._entry("p1", "moonfern", ["borrada.png", "existe.png"])

        assert history.last_image_for_character("moonfern") == "existe.png"

    def test_todas_borradas_devuelve_none(self, tmp_path):
        self._entry("p1", "moonfern", ["nada.png"])

        assert history.last_image_for_character("moonfern") is None


# ── #5 (bonus, camino Form del Canvas): LoRA con nombre vacío ─────────────────
# _parse_loras_form(":") producía {"name": ""}, que el motor enchufaba y
# ComfyUI recibía como lora_name="" (fallo silencioso, el cliente ya tiene 202).
class TestParseLorasFormNombreVacio:
    def test_chunk_sin_nombre_se_ignora(self):
        assert _parse_loras_form(":") == []
        assert _parse_loras_form(":0.5") == []

    def test_no_descarta_los_validos_del_medio(self):
        # El chunk vacío del medio se salta; los válidos quedan.
        assert _parse_loras_form("a:0.5, :, b:0.8") == [
            {"name": "a", "strength": 0.5},
            {"name": "b", "strength": 0.8},
        ]

    def test_lora_valido_sigue_funcionando(self):
        assert _parse_loras_form("mylora:0.7") == [
            {"name": "mylora", "strength": 0.7}
        ]
