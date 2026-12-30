"""Galería filtrada por personaje.

El personaje no vive en la metadata del PNG (los PNG locales embeben el
workflow de ComfyUI), así que la galería lo cruza con el historial: cada entry
registró el ``character`` y sus imágenes. Estos tests verifican ese cruce y
que el endpoint /images?character= lo exponga.

El conftest ya aísla ``FORJA_OUTPUT_DIR`` y ``history._HISTORY_PATH`` a
tmp_path, así que acá solo se crean las imágenes y las entradas del historial.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.services import gallery, history


@pytest.fixture(autouse=True)
def _limpiar_cache():
    gallery._META_CACHE.clear()
    yield
    gallery._META_CACHE.clear()


def _png(path: Path) -> None:
    Image.new("RGB", (8, 8), "blue").save(path)


def _generar(prompt_id: str, character: str | None, images: list[str]) -> None:
    """Simula una generación registrada: entry con character + imágenes en disco."""
    out_dir = gallery.get_output_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    for nombre in images:
        _png(out_dir / nombre)
    params = {"prompt": "x", "model": "m"}
    if character is not None:
        params["character"] = character
    history.append_entry(prompt_id, params)
    if images:
        history.attach_images(prompt_id, images)


class TestListImagesByCharacter:
    def test_solo_devuelve_imagenes_del_personaje(self):
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "mist", ["Forja_0002_.png"])
        _generar("p3", "moonfern", ["Forja_0003_.png"])

        nombres = {i["filename"] for i in gallery.list_images_by_character("moonfern")}

        assert nombres == {"Forja_0001_.png", "Forja_0003_.png"}

    def test_junta_todas_las_imagenes_de_una_entrada(self):
        # Una generación de N tomas deja varias imágenes en una sola entry.
        _generar("p1", "moonfern", ["Forja_0001_.png", "Forja_0002_.png"])

        nombres = {i["filename"] for i in gallery.list_images_by_character("moonfern")}

        assert nombres == {"Forja_0001_.png", "Forja_0002_.png"}

    def test_orden_por_mas_reciente(self):
        # list_images ordena por mtime; el filtro preserva ese orden. Creamos
        # 0002 después de 0001 para que sea más nuevo en disco.
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "moonfern", ["Forja_0002_.png"])

        nombres = [i["filename"] for i in gallery.list_images_by_character("moonfern")]

        assert nombres[0] == "Forja_0002_.png"

    def test_ignora_imagen_borrada_del_disco(self):
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "moonfern", ["Forja_0002_.png"])
        (gallery.get_output_dir() / "Forja_0001_.png").unlink()

        nombres = {i["filename"] for i in gallery.list_images_by_character("moonfern")}

        # La borrada desaparece sola: list_images solo lista lo que existe.
        assert nombres == {"Forja_0002_.png"}

    def test_personaje_sin_generaciones_devuelve_lista_vacia(self):
        _generar("p1", "mist", ["Forja_0001_.png"])

        assert gallery.list_images_by_character("moonfern") == []

    def test_id_vacio_devuelve_lista_vacia(self):
        _generar("p1", "moonfern", ["Forja_0001_.png"])

        assert gallery.list_images_by_character("") == []

    def test_paginacion(self):
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "moonfern", ["Forja_0002_.png"])
        _generar("p3", "moonfern", ["Forja_0003_.png"])

        pagina = gallery.list_images_by_character("moonfern", limit=1, offset=1)

        assert len(pagina) == 1


class TestEndpoint:
    def test_filtra_por_character(self, client: TestClient):
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "mist", ["Forja_0002_.png"])

        r = client.get("/api/v1/images", params={"character": "moonfern"})

        assert r.status_code == 200
        assert {i["filename"] for i in r.json()} == {"Forja_0001_.png"}

    def test_character_gana_sobre_search(self, client: TestClient):
        # Si vienen ambos, character tiene prioridad (es un filtro más fuerte).
        _generar("p1", "moonfern", ["Forja_0001_.png"])

        r = client.get(
            "/api/v1/images", params={"character": "moonfern", "search": "zzz"}
        )

        assert r.status_code == 200
        assert {i["filename"] for i in r.json()} == {"Forja_0001_.png"}

    def test_sin_character_lista_todo(self, client: TestClient):
        _generar("p1", "moonfern", ["Forja_0001_.png"])
        _generar("p2", "mist", ["Forja_0002_.png"])

        r = client.get("/api/v1/images")

        assert r.status_code == 200
        assert len(r.json()) == 2
