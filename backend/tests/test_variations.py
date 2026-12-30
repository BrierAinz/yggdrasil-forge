"""Tests de ``group_id`` en variaciones (base de la grilla comparativa).

Cubre:
- ``history.append_entry`` con/sin ``group_id`` y ``history.list_by_group``.
- ``POST /generate`` persiste el ``group_id`` en el historial.
- Validación del campo (trim, vacío -> None, >64 -> 422).
- ``GET /history?group_id=...`` filtra por lote.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.services import history


@pytest.fixture
def history_file(monkeypatch, tmp_path):
    """Aísla data/history.json en un directorio temporal por test."""
    path = tmp_path / "data" / "history.json"
    monkeypatch.setattr(history, "_HISTORY_PATH", path)
    return path


# --- Servicio de historial -------------------------------------------------


def test_append_entry_con_group_id_persiste_campo_toplevel(history_file):
    history.append_entry("pid-a", {"prompt": "un lobo"}, group_id="lote-1")

    data = json.loads(history_file.read_text(encoding="utf-8"))
    assert data[0]["group_id"] == "lote-1"
    assert history.get_entry("pid-a")["group_id"] == "lote-1"


def test_append_entry_sin_group_id_no_agrega_campo(history_file):
    history.append_entry("pid-a", {"prompt": "un lobo"})

    entry = history.get_entry("pid-a")
    assert entry is not None
    assert "group_id" not in entry


def test_list_by_group_devuelve_solo_el_grupo_en_orden_de_creacion(history_file):
    history.append_entry("pid-1", {"prompt": "a"}, group_id="lote-1")
    history.append_entry("pid-2", {"prompt": "b"})  # sin grupo
    history.append_entry("pid-3", {"prompt": "c"}, group_id="lote-2")
    history.append_entry("pid-4", {"prompt": "d"}, group_id="lote-1")

    grupo = history.list_by_group("lote-1")
    assert [e["prompt_id"] for e in grupo] == ["pid-1", "pid-4"]

    assert history.list_by_group("lote-2")[0]["prompt_id"] == "pid-3"
    assert history.list_by_group("no-existe") == []


# --- API: POST /generate ---------------------------------------------------


def test_generate_acepta_y_persiste_group_id(
    client: TestClient, history_file
):
    response = client.post(
        "/api/v1/generate",
        json={"prompt": "variacion uno", "group_id": "lote-42"},
    )

    assert response.status_code == 202, response.text
    prompt_id = response.json()["prompt_id"]
    assert len(prompt_id) == 32

    entry = history.get_entry(prompt_id)
    assert entry is not None
    assert entry["group_id"] == "lote-42"


def test_generate_sin_group_id_no_persiste_campo(
    client: TestClient, history_file
):
    response = client.post("/api/v1/generate", json={"prompt": "sin lote"})

    assert response.status_code == 202, response.text
    entry = history.get_entry(response.json()["prompt_id"])
    assert entry is not None
    assert "group_id" not in entry


def test_generate_group_id_con_espacios_se_normaliza(
    client: TestClient, history_file
):
    response = client.post(
        "/api/v1/generate",
        json={"prompt": "con espacios", "group_id": "  lote-7  "},
    )

    assert response.status_code == 202, response.text
    entry = history.get_entry(response.json()["prompt_id"])
    assert entry is not None
    assert entry["group_id"] == "lote-7"


def test_generate_rechaza_group_id_vacio(
    client: TestClient, history_file
):
    """Un group_id vacío o solo espacios es un bug del cliente: 422 explícito."""
    response = client.post(
        "/api/v1/generate",
        json={"prompt": "vacio", "group_id": "   "},
    )

    assert response.status_code == 422, response.text
    assert history.list_entries() == []


def test_generate_rechaza_group_id_mayor_a_64(
    client: TestClient, history_file
):
    response = client.post(
        "/api/v1/generate",
        json={"prompt": "demasiado largo", "group_id": "x" * 65},
    )

    assert response.status_code == 422, response.text
    assert "group_id" in json.dumps(response.json())


# --- API: GET /history?group_id= -------------------------------------------


def test_get_history_filtra_por_group_id(client: TestClient, history_file):
    history.append_entry("pid-1", {"prompt": "a"}, group_id="lote-1")
    history.append_entry("pid-2", {"prompt": "b"})
    history.append_entry("pid-3", {"prompt": "c"}, group_id="lote-1")

    response = client.get("/api/v1/history", params={"group_id": "lote-1"})

    assert response.status_code == 200
    entries = response.json()
    assert [e["prompt_id"] for e in entries] == ["pid-1", "pid-3"]


def test_get_history_group_inexistente_devuelve_lista_vacia(
    client: TestClient, history_file
):
    history.append_entry("pid-1", {"prompt": "a"}, group_id="lote-1")

    response = client.get("/api/v1/history", params={"group_id": "no-existe"})

    assert response.status_code == 200
    assert response.json() == []


def test_get_history_sin_filtro_sigue_devolviendo_recientes(
    client: TestClient, history_file
):
    """Retrocompat: sin ``group_id`` el endpoint se comporta como antes."""
    history.append_entry("pid-1", {"prompt": "a"}, group_id="lote-1")
    history.append_entry("pid-2", {"prompt": "b"})

    response = client.get("/api/v1/history")

    assert response.status_code == 200
    entries = response.json()
    # Más recientes primero; el campo group_id viaja en la entrada que lo tiene.
    assert [e["prompt_id"] for e in entries] == ["pid-2", "pid-1"]
    assert entries[1]["group_id"] == "lote-1"
