"""Import de personajes desde un export JSON.

El export es puramente cliente (descarga lo que da GET /characters). El import
valida cada personaje con save_character/update_character, re-deriva el id del
name y maneja duplicados (skip por defecto, overwrite opcional). Un personaje
inválido no aborta el lote.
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


class TestImportService:
    def test_importa_personajes_nuevos(self, isolated_characters_fs):
        r = characters.import_characters(
            [
                {"name": "Moonfern", "trigger": "moonfern"},
                {"name": "Mist", "defaults": {"steps": 8}},
            ]
        )
        assert set(r["imported"]) == {"moonfern", "mist"}
        assert r["skipped"] == []
        assert r["errors"] == []
        assert characters.get_character("moonfern")["trigger"] == "moonfern"

    def test_duplicado_se_salta_por_defecto(self, isolated_characters_fs):
        characters.save_character(name="Moonfern", trigger="v1")
        r = characters.import_characters([{"name": "Moonfern", "trigger": "v2"}])

        assert r["skipped"] == ["moonfern"]
        assert r["imported"] == []
        # No se tocó el existente.
        assert characters.get_character("moonfern")["trigger"] == "v1"

    def test_overwrite_actualiza_el_existente(self, isolated_characters_fs):
        characters.save_character(name="Moonfern", trigger="v1")
        r = characters.import_characters(
            [{"name": "Moonfern", "trigger": "v2"}], overwrite=True
        )

        assert r["imported"] == ["moonfern"]
        assert characters.get_character("moonfern")["trigger"] == "v2"

    def test_personaje_invalido_no_aborta_el_lote(self, isolated_characters_fs):
        # Segundo personaje con lora strength fuera de rango → error, pero el
        # primero y el tercero se importan igual.
        r = characters.import_characters(
            [
                {"name": "Uno"},
                {"name": "Dos", "loras": [{"name": "x", "strength": 99}]},
                {"name": "Tres"},
            ]
        )
        assert set(r["imported"]) == {"uno", "tres"}
        assert len(r["errors"]) == 1
        assert r["errors"][0]["name"] == "Dos"

    def test_name_vacio_es_error(self, isolated_characters_fs):
        r = characters.import_characters([{"name": "   "}, {"description": "sin name"}])
        assert r["imported"] == []
        assert len(r["errors"]) == 2

    def test_no_lista_lanza_valueerror(self, isolated_characters_fs):
        with pytest.raises(ValueError):
            characters.import_characters({"name": "x"})


class TestImportEndpoint:
    def test_import_via_endpoint(self, isolated_characters_fs, client: TestClient):
        r = client.post(
            "/api/v1/characters/import",
            json={"characters": [{"name": "Moonfern", "trigger": "moonfern"}]},
        )
        assert r.status_code == 200
        assert r.json()["imported"] == ["moonfern"]

    def test_import_no_pisa_la_ruta_de_id(
        self, isolated_characters_fs, client: TestClient
    ):
        # 'import' no debe interpretarse como un character_id en GET /{id}.
        r = client.get("/api/v1/characters/import")
        # GET /import no existe (solo POST) → 405, no un 200 con un personaje.
        assert r.status_code in (404, 405)

    def test_roundtrip_export_import(
        self, isolated_characters_fs, client: TestClient
    ):
        characters.save_character(name="Moonfern", trigger="moonfern", defaults={"steps": 8})
        exportado = client.get("/api/v1/characters").json()["characters"]

        # Importar el export en una biblioteca ya con ese personaje → skip.
        r = client.post("/api/v1/characters/import", json={"characters": exportado})
        assert r.json()["skipped"] == ["moonfern"]
