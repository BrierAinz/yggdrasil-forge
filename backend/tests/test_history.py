"""Tests dedicados al servicio ``app/services/history.py``.

Aísla el archivo de historial en un ``tmp_path`` por test y cubre las
ramas internas del módulo que ``test_history_images.py`` (enfocado en
la capa HTTP + caché de ComfyUI) no ejercita:

- ``append_entry``: persistencia roundtrip, orden de inserción, campo
  ``group_id`` opcional (ausente vs presente), timestamp UTC.
- ``get_entry``: lookup por prompt_id, duplicados, prompt inexistente.
- ``list_entries``: orden más-reciente-primero, paginación con offset,
  límites en cero y fuera de rango, defaults.
- ``list_by_group``: filtra correctamente, preserva orden de creación,
  entradas sin ``group_id`` no aparecen.
- ``_load_entries``: archivo inexistente, JSON malformado, raíz no-lista.
- ``_ensure_data_dir``: crea directorios faltantes.
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from app.services import history


# ---------------------------------------------------------------------------
# Fixture: aísla el archivo de historial por test
# ---------------------------------------------------------------------------


@pytest.fixture
def history_file(monkeypatch, tmp_path):
    """Redirige ``_HISTORY_PATH`` a un archivo en tmp_path por test."""
    path = tmp_path / "data" / "history.json"
    monkeypatch.setattr(history, "_HISTORY_PATH", path)
    return path


def _seed(entries: list[tuple[str, dict, str | None]]) -> None:
    """Sembra entradas con la firma ``(prompt_id, params, group_id_or_None)``."""
    for pid, params, group in entries:
        history.append_entry(pid, params, group_id=group)


# ---------------------------------------------------------------------------
# append_entry
# ---------------------------------------------------------------------------


def test_append_entry_persiste_campos_basicos(history_file):
    history.append_entry("pid-1", {"prompt": "halo", "steps": 30})

    data = json.loads(history_file.read_text(encoding="utf-8"))

    assert len(data) == 1
    entry = data[0]
    assert entry["prompt_id"] == "pid-1"
    assert entry["params"] == {"prompt": "halo", "steps": 30}
    # created_iso es ISO-8601 con tz UTC; se parsea sin error.
    parsed = datetime.fromisoformat(entry["created_iso"])
    assert parsed.tzinfo is not None


def test_append_entry_sin_group_id_no_persiste_la_clave(history_file):
    history.append_entry("pid-1", {"prompt": "halo"})

    data = json.loads(history_file.read_text(encoding="utf-8"))

    assert "group_id" not in data[0]


def test_append_entry_con_group_id_lo_persiste(history_file):
    history.append_entry("pid-1", {"prompt": "halo"}, group_id="lote-A")

    data = json.loads(history_file.read_text(encoding="utf-8"))

    assert data[0]["group_id"] == "lote-A"


def test_append_entry_preserva_orden_de_insercion_en_disco(history_file):
    history.append_entry("pid-1", {"x": 1})
    history.append_entry("pid-2", {"x": 2})
    history.append_entry("pid-3", {"x": 3})

    data = json.loads(history_file.read_text(encoding="utf-8"))

    # FIFO en disco (list_entries luego invierte para "más recientes primero").
    assert [d["prompt_id"] for d in data] == ["pid-1", "pid-2", "pid-3"]


def test_append_entry_con_params_vacio_es_valido(history_file):
    history.append_entry("pid-1", {})

    data = json.loads(history_file.read_text(encoding="utf-8"))

    assert data[0]["prompt_id"] == "pid-1"
    assert data[0]["params"] == {}


def test_append_entry_crea_el_directorio_si_no_existe(history_file):
    # El fixture ya apunta a un path en tmp_path que NO existe aún.
    assert not history_file.exists()
    assert not history_file.parent.exists()

    history.append_entry("pid-1", {"prompt": "x"})

    assert history_file.parent.exists()
    assert history_file.exists()


def test_append_entry_roundtrip_via_get_entry(history_file):
    history.append_entry("pid-1", {"prompt": "halo"})

    entry = history.get_entry("pid-1")

    assert entry is not None
    assert entry["prompt_id"] == "pid-1"
    assert entry["params"] == {"prompt": "halo"}


# ---------------------------------------------------------------------------
# get_entry
# ---------------------------------------------------------------------------


def test_get_entry_devuelve_none_si_no_existe(history_file):
    history.append_entry("pid-1", {"x": 1})

    assert history.get_entry("no-existe") is None


def test_get_entry_con_prompt_id_duplicado_devuelve_el_primero(history_file):
    # Política observable: ``get_entry`` retorna el primero que matchea
    # (no el último). Un cambio a "último" debe ser decisión consciente.
    history.append_entry("dup", {"v": 1})
    history.append_entry("dup", {"v": 2})

    entry = history.get_entry("dup")

    assert entry["params"] == {"v": 1}


def test_get_entry_con_archivo_vacio_devuelve_none(history_file):
    # No se siembra nada; el archivo no existe.
    assert history.get_entry("cualquiera") is None


# ---------------------------------------------------------------------------
# list_entries
# ---------------------------------------------------------------------------


def test_list_entries_sin_archivo_devuelve_lista_vacia(history_file):
    assert history.list_entries() == []


def test_list_entries_orden_mas_recientes_primero(history_file):
    _seed([
        ("pid-1", {"i": 1}, None),
        ("pid-2", {"i": 2}, None),
        ("pid-3", {"i": 3}, None),
    ])

    entries = history.list_entries()

    # Más recientes primero: pid-3 primero.
    assert [e["prompt_id"] for e in entries] == ["pid-3", "pid-2", "pid-1"]


def test_list_entries_con_limit_recorta(history_file):
    _seed([(f"pid-{i}", {"i": i}, None) for i in range(5)])

    entries = history.list_entries(limit=2)

    # Los dos más recientes.
    assert [e["prompt_id"] for e in entries] == ["pid-4", "pid-3"]


def test_list_entries_con_offset_salta_los_mas_recientes(history_file):
    _seed([(f"pid-{i}", {"i": i}, None) for i in range(5)])

    # offset=2 sobre lista invertida (pid-4..pid-0) salta pid-4 y pid-3.
    entries = history.list_entries(offset=2)

    assert [e["prompt_id"] for e in entries] == ["pid-2", "pid-1", "pid-0"]


def test_list_entries_con_offset_y_limit_combinados(history_file):
    _seed([(f"pid-{i}", {"i": i}, None) for i in range(5)])

    entries = history.list_entries(offset=1, limit=2)

    # invertida: [pid-4, pid-3, pid-2, pid-1, pid-0]; offset=1 → [pid-3, pid-2, pid-1, pid-0]; limit=2 → [pid-3, pid-2].
    assert [e["prompt_id"] for e in entries] == ["pid-3", "pid-2"]


def test_list_entries_con_limit_cero_devuelve_vacio(history_file):
    _seed([(f"pid-{i}", {"i": i}, None) for i in range(3)])

    assert history.list_entries(limit=0) == []


def test_list_entries_con_offset_fuera_de_rango_devuelve_vacio(history_file):
    _seed([(f"pid-{i}", {"i": i}, None) for i in range(3)])

    assert history.list_entries(offset=10) == []


def test_list_entries_default_limit_50(history_file):
    _seed([(f"pid-{i}", {"i": i}, None) for i in range(60)])

    entries = history.list_entries()

    # 60 entradas; el default es 50 → devuelve las 50 más recientes.
    assert len(entries) == 50
    # La primera es la más reciente (pid-59).
    assert entries[0]["prompt_id"] == "pid-59"
    # La última de la página es pid-10 (50 elementos: 59..10).
    assert entries[-1]["prompt_id"] == "pid-10"


# ---------------------------------------------------------------------------
# list_by_group
# ---------------------------------------------------------------------------


def test_list_by_group_filtra_y_preserva_orden_de_creacion(history_file):
    _seed([
        ("pid-1", {}, "lote-A"),
        ("pid-2", {}, "lote-B"),
        ("pid-3", {}, "lote-A"),
        ("pid-4", {}, "lote-A"),
    ])

    grupo_a = history.list_by_group("lote-A")

    # Solo las del lote A, en orden de creación (no invertido).
    assert [e["prompt_id"] for e in grupo_a] == ["pid-1", "pid-3", "pid-4"]


def test_list_by_group_con_group_inexistente_devuelve_vacio(history_file):
    _seed([("pid-1", {}, "lote-A")])

    assert history.list_by_group("no-existe") == []


def test_list_by_group_no_incluye_entradas_sin_group_id(history_file):
    _seed([
        ("pid-1", {}, None),
        ("pid-2", {}, "lote-A"),
        ("pid-3", {}, None),
    ])

    grupo_a = history.list_by_group("lote-A")

    assert [e["prompt_id"] for e in grupo_a] == ["pid-2"]


def test_list_by_group_con_archivo_vacio_devuelve_vacio(history_file):
    assert history.list_by_group("cualquiera") == []


def test_list_by_group_distingue_string_vacio_de_ausente(history_file):
    # ``group_id=""`` cuenta como presente (truthy check usa ``is not None``
    # en append_entry). Verificamos que filtra correctamente cuando se
    # busca string vacío explícitamente.
    _seed([
        ("pid-1", {}, ""),       # group_id presente (cadena vacía)
        ("pid-2", {}, None),     # group_id ausente
    ])

    grupo_vacio = history.list_by_group("")

    assert [e["prompt_id"] for e in grupo_vacio] == ["pid-1"]


# ---------------------------------------------------------------------------
# _load_entries: robustez frente a archivos corruptos
# ---------------------------------------------------------------------------


def test_load_entries_archivo_inexistente_devuelve_lista_vacia(history_file):
    assert history._load_entries() == []


def test_load_entries_json_malformado_devuelve_lista_vacia(history_file):
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("{ esto no es json valido", encoding="utf-8")

    # No debe explotar: devuelve lista vacía y deja el archivo en paz.
    assert history._load_entries() == []


def test_load_entries_json_valido_pero_no_lista_devuelve_vacia(history_file):
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text(json.dumps({"clave": "valor"}), encoding="utf-8")

    assert history._load_entries() == []


def test_load_entries_raiz_es_null_devuelve_vacia(history_file):
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("null", encoding="utf-8")

    assert history._load_entries() == []


def test_save_entries_crea_padres_si_no_existen(history_file, tmp_path):
    # Apuntamos a un path con un directorio padre que aún no existe.
    nested = tmp_path / "nuevo" / "sub" / "history.json"
    # history_file fixture ya monkey-patcheó _HISTORY_PATH; lo reasignamos.
    history._HISTORY_PATH = nested
    assert not nested.parent.exists()

    history._save_entries([{"prompt_id": "x", "params": {}, "created_iso": "t"}])

    assert nested.parent.exists()
    assert nested.exists()
    data = json.loads(nested.read_text(encoding="utf-8"))
    assert data[0]["prompt_id"] == "x"
