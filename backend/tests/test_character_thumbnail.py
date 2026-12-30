"""Thumbnail del personaje: la última imagen generada con él.

Solo es posible porque el ``character`` quedó registrado en cada entry del
historial. El historial y la biblioteca de personajes se aíslan a tmp_path
(el conftest ya redirige ``history._HISTORY_PATH``; acá se aísla characters).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.services import characters, gallery, history


@pytest.fixture
def isolated_characters_fs(monkeypatch, tmp_path):
    target_dir = tmp_path / "cdata"
    target_file = target_dir / "characters.json"
    target_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(characters, "DATA_DIR", target_dir)
    monkeypatch.setattr(characters, "CHARACTERS_FILE", target_file)
    return target_file


def _generar(prompt_id: str, character: str | None, images: list[str]) -> None:
    """Simula una generación registrada: entry con character + imágenes.

    Crea también los archivos en el output dir: ``last_image_for_character``
    devuelve la última imagen que TODAVÍA existe en disco (no la última
    registrada a secas), así que un nombre fantasma ya no cuenta.
    """
    params = {"prompt": "x", "model": "m"}
    if character is not None:
        params["character"] = character
    history.append_entry(prompt_id, params)
    if images:
        out = gallery.get_output_dir()
        out.mkdir(parents=True, exist_ok=True)
        for nombre in images:
            (out / nombre).write_bytes(b"")
        history.attach_images(prompt_id, images)


class TestLastImageForCharacter:
    def test_devuelve_la_ultima_imagen_del_personaje(self, isolated_characters_fs):
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "moonfern", ["Forja_0002_.png"])  # más reciente

        assert history.last_image_for_character("moonfern") == "Forja_0002_.png"

    def test_ignora_las_de_otros_personajes(self, isolated_characters_fs):
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "mist", ["Forja_0002_.png"])

        assert history.last_image_for_character("moonfern") == "Forja_0001_.png"

    def test_ignora_entradas_del_personaje_sin_imagen_aun(self, isolated_characters_fs):
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "moonfern", [])  # más reciente pero sin imagen todavía

        # Cae a la anterior que sí tiene imagen, no devuelve None.
        assert history.last_image_for_character("moonfern") == "Forja_0001_.png"

    def test_sin_generaciones_del_personaje_devuelve_none(self, isolated_characters_fs):
        _generar("p1", "otro", ["Forja_0001_.png"])

        assert history.last_image_for_character("moonfern") is None

    def test_id_vacio_devuelve_none(self, isolated_characters_fs):
        assert history.last_image_for_character("") is None


class TestThumbnailEndpoint:
    def test_404_si_el_personaje_no_existe(
        self, isolated_characters_fs, client: TestClient
    ):
        r = client.get("/api/v1/characters/fantasma/thumbnail")
        assert r.status_code == 404

    def test_personaje_sin_imagenes_devuelve_thumbnail_null(
        self, isolated_characters_fs, client: TestClient
    ):
        characters.save_character(name="Moonfern")

        r = client.get("/api/v1/characters/moonfern/thumbnail")

        assert r.status_code == 200
        assert r.json() == {"character_id": "moonfern", "thumbnail": None}

    def test_devuelve_la_ultima_imagen(
        self, isolated_characters_fs, client: TestClient
    ):
        characters.save_character(name="Moonfern")
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "moonfern", ["Forja_0009_.png"])

        r = client.get("/api/v1/characters/moonfern/thumbnail")

        assert r.status_code == 200
        assert r.json()["thumbnail"] == "Forja_0009_.png"
