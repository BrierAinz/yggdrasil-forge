"""Regresión: una entrada del historial con un float no-finito no debe tumbar
el endpoint /history entero.

json.loads acepta Infinity/NaN al leer el history.json, pero el JSONResponse de
FastAPI los rechaza al serializar → una sola entrada vieja con cfg=inf (guardada
antes de la validación de floats) daba 500 en GET /history y el historial no
cargaba. Se detectó mirando la app. Ahora list_entries sanea inf/nan → None.
"""

from __future__ import annotations

import math

from fastapi.testclient import TestClient

from app.services import history


def test_history_con_cfg_infinito_no_da_500(client: TestClient):
    history.append_entry("p1", {"prompt": "x", "cfg": float("inf"), "steps": 30})
    history.append_entry("p2", {"prompt": "y", "cfg": 7.0})

    r = client.get("/api/v1/history?limit=10")

    assert r.status_code == 200
    entradas = r.json()
    assert len(entradas) == 2
    # La entrada con cfg inf se sanea a None; la buena conserva su valor.
    por_prompt = {e["params"]["prompt"]: e["params"] for e in entradas}
    assert por_prompt["x"]["cfg"] is None
    assert por_prompt["y"]["cfg"] == 7.0


def test_list_entries_sanea_nan_y_menos_infinito(client: TestClient):
    history.append_entry("p1", {"prompt": "x", "cfg": float("nan"), "width": float("-inf")})

    entradas = history.list_entries(limit=5)

    params = entradas[0]["params"]
    assert params["cfg"] is None
    assert params["width"] is None
    # Un valor finito no se toca.
    assert entradas[0]["params"]["prompt"] == "x"


def test_list_by_group_tambien_sanea(client: TestClient):
    history.append_entry("p1", {"prompt": "x", "cfg": float("inf")}, group_id="g1")

    entradas = history.list_by_group("g1")

    assert entradas[0]["params"]["cfg"] is None
    # sanity: no quedó ningún float no-finito
    assert math.isfinite(entradas[0]["params"].get("cfg") or 0.0)
