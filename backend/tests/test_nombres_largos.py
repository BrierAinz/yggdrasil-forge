"""Un nombre que el SO no puede representar es un 404, no un 500.

En Linux, un componente de ruta de más de 255 bytes hace que ``exists()`` /
``is_file()`` levanten ``OSError`` (ENAMETOOLONG) en vez de devolver ``False``.
Cuatro endpoints respondían 500 con un nombre de 300 caracteres:

    GET/DELETE /api/v1/images/{filename}
    GET        /api/v1/images/{name}/metadata
    GET        /api/v1/workflows/{name}

En Windows el límite se comporta distinto, así que los 1042 tests de la suite
nunca lo vieron: lo encontró la sonda de fuzzing la primera vez que CI corrió
en Linux.

Estos tests **simulan el OSError** en vez de mandar un nombre larguísimo y
confiar en que el SO reaccione igual. Así fallan en cualquier plataforma —
incluida la de desarrollo, que es donde importa que fallen— y describen el
contrato de verdad: el límite del filesystem llega como excepción, no como
valor de retorno, y ningún resolver debería dejarla escapar.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services import gallery, workflow_presets

NOMBRE_LARGO = "a" * 300


def _boom(*_args, **_kwargs):
    raise OSError(36, "File name too long")


class TestResolvers:
    def test_resolve_image_devuelve_none_si_el_so_rechaza_el_nombre(self, monkeypatch):
        monkeypatch.setattr(Path, "is_file", _boom)

        assert gallery.resolve_image(f"{NOMBRE_LARGO}.png") is None

    def test_resolve_image_devuelve_none_si_falla_al_resolver(self, monkeypatch):
        monkeypatch.setattr(Path, "resolve", _boom)

        assert gallery.resolve_image(f"{NOMBRE_LARGO}.png") is None

    def test_get_workflow_devuelve_none_si_el_so_rechaza_el_nombre(self, monkeypatch):
        monkeypatch.setattr(Path, "exists", _boom)

        assert workflow_presets.get_workflow(NOMBRE_LARGO) is None


class TestEndpoints:
    """Lo que importa de verdad: que el cliente NO reciba un 5xx."""

    @pytest.mark.parametrize(
        "metodo,ruta",
        [
            ("GET", f"/api/v1/images/{NOMBRE_LARGO}.png"),
            ("DELETE", f"/api/v1/images/{NOMBRE_LARGO}.png"),
            ("GET", f"/api/v1/images/{NOMBRE_LARGO}/metadata"),
        ],
    )
    def test_imagenes_no_dan_5xx(self, client: TestClient, monkeypatch, metodo, ruta):
        monkeypatch.setattr(Path, "is_file", _boom)

        respuesta = client.request(metodo, ruta)

        assert respuesta.status_code < 500, respuesta.text

    def test_workflows_no_da_5xx(self, client: TestClient, monkeypatch):
        monkeypatch.setattr(Path, "exists", _boom)

        respuesta = client.get(f"/api/v1/workflows/{NOMBRE_LARGO}")

        assert respuesta.status_code < 500, respuesta.text
