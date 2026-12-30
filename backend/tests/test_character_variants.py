"""Variantes (outfit/estilo) de personaje.

Una variante modifica la base con prompt_add (texto que se suma al prompt) y
loras propias (se encadenan con las de la base). El id se deriva del label.
aplicar_personaje(..., variant_id) combina base + variante.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.services import characters


@pytest.fixture
def isolated_characters_fs(monkeypatch, tmp_path):
    target_dir = tmp_path / "cdata"
    target_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(characters, "DATA_DIR", target_dir)
    monkeypatch.setattr(characters, "CHARACTERS_FILE", target_dir / "characters.json")


class TestValidateVariants:
    def test_normaliza_y_deriva_id(self, isolated_characters_fs):
        c = characters.save_character(
            name="Moonfern",
            variants=[{"label": "Traje Formal", "prompt_add": "business suit"}],
        )
        v = c["variants"][0]
        assert v["id"] == "traje-formal"
        assert v["label"] == "Traje Formal"
        assert v["prompt_add"] == "business suit"
        assert v["loras"] == []

    def test_label_vacio_es_error(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="label"):
            characters.save_character(name="X", variants=[{"prompt_add": "x"}])

    def test_ids_duplicados_es_error(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="duplicate"):
            characters.save_character(
                name="X",
                variants=[{"label": "Casual"}, {"label": "casual"}],
            )

    def test_loras_de_variante_se_validan(self, isolated_characters_fs):
        with pytest.raises(ValueError, match="strength"):
            characters.save_character(
                name="X",
                variants=[{"label": "V", "loras": [{"name": "l", "strength": 99}]}],
            )


class TestAplicarConVariante:
    def _crear(self):
        return characters.save_character(
            name="Moonfern",
            trigger="moonfern",
            loras=[{"name": "base_lora", "strength": 0.8}],
            variants=[
                {
                    "label": "Formal",
                    "prompt_add": "business suit, office",
                    "loras": [{"name": "suit_lora", "strength": 0.6}],
                }
            ],
        )

    def test_prompt_add_se_suma_al_final(self, isolated_characters_fs):
        self._crear()
        r = characters.aplicar_personaje(
            {"prompt": "a woman"}, {"prompt"}, "moonfern", "formal"
        )
        # trigger al frente, prompt_add al final.
        assert r["prompt"] == "moonfern, a woman, business suit, office"

    def test_loras_base_mas_variante(self, isolated_characters_fs):
        self._crear()
        r = characters.aplicar_personaje({"prompt": "x"}, {"prompt"}, "moonfern", "formal")
        nombres = [lora["name"] for lora in r["loras"]]
        assert nombres == ["base_lora", "suit_lora"]

    def test_sin_variante_solo_base(self, isolated_characters_fs):
        self._crear()
        r = characters.aplicar_personaje({"prompt": "x"}, {"prompt"}, "moonfern")
        assert [lora["name"] for lora in r["loras"]] == ["base_lora"]
        assert "business suit" not in r["prompt"]

    def test_variante_inexistente_es_error(self, isolated_characters_fs):
        self._crear()
        with pytest.raises(ValueError, match="variant 'fantasma' no existe"):
            characters.aplicar_personaje({"prompt": "x"}, {"prompt"}, "moonfern", "fantasma")

    def test_prompt_add_no_se_duplica(self, isolated_characters_fs):
        self._crear()
        # Si el prompt_add COMPLETO ya está en el prompt, no se re-agrega
        # (dedup por substring, igual criterio que el negative del personaje).
        r = characters.aplicar_personaje(
            {"prompt": "business suit, office"}, {"prompt"}, "moonfern", "formal"
        )
        assert r["prompt"].lower().count("business suit, office") == 1


class TestEndpointYRoundtrip:
    def test_crear_con_variantes_via_endpoint(
        self, isolated_characters_fs, client: TestClient
    ):
        r = client.post(
            "/api/v1/characters",
            json={"name": "Moonfern", "variants": [{"label": "Casual"}]},
        )
        assert r.status_code == 201
        assert r.json()["variants"][0]["id"] == "casual"

    def test_update_reemplaza_variantes(
        self, isolated_characters_fs, client: TestClient
    ):
        characters.save_character(name="Moonfern", variants=[{"label": "Casual"}])
        r = client.put(
            "/api/v1/characters/moonfern",
            json={"variants": [{"label": "Formal"}, {"label": "Deportivo"}]},
        )
        assert r.status_code == 200
        ids = {v["id"] for v in r.json()["variants"]}
        assert ids == {"formal", "deportivo"}

    def test_export_import_preserva_variantes(
        self, isolated_characters_fs, client: TestClient
    ):
        characters.save_character(
            name="Moonfern", variants=[{"label": "Formal", "prompt_add": "suit"}]
        )
        exportado = client.get("/api/v1/characters").json()["characters"]
        # limpiar y reimportar
        characters.delete_character("moonfern")
        r = client.post("/api/v1/characters/import", json={"characters": exportado})
        assert r.json()["imported"] == ["moonfern"]
        reimportado = characters.get_character("moonfern")
        assert reimportado["variants"][0]["prompt_add"] == "suit"
