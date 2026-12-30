"""Tests de la autenticación del token de agentes (``agent_auth``).

Cubre fail-closed, prioridad env>archivo, parsing de headers y —regresión— que
un token no-ASCII se rechace con 401/False en vez de tirar TypeError (500),
porque ``hmac.compare_digest`` con dos ``str`` no soporta caracteres no-ASCII.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from app.services import agent_auth


@pytest.fixture
def sin_token(monkeypatch, tmp_path):
    """No hay token configurado: env sin la var + archivo inexistente."""
    monkeypatch.delenv("FORJA_AGENT_TOKEN", raising=False)
    monkeypatch.setattr(agent_auth, "_TOKEN_PATH", tmp_path / "no_existe")


@pytest.fixture
def con_token(monkeypatch, tmp_path):
    """Token 'secreto-abc' configurado por entorno."""
    monkeypatch.setenv("FORJA_AGENT_TOKEN", "secreto-abc")
    monkeypatch.setattr(agent_auth, "_TOKEN_PATH", tmp_path / "no_existe")
    return "secreto-abc"


# get_agent_token / is_enabled -----------------------------------------------


def test_env_tiene_prioridad_sobre_archivo(monkeypatch, tmp_path):
    token_file = tmp_path / "agent_token"
    token_file.write_text("del-archivo", encoding="utf-8")
    monkeypatch.setattr(agent_auth, "_TOKEN_PATH", token_file)
    monkeypatch.setenv("FORJA_AGENT_TOKEN", "del-entorno")
    assert agent_auth.get_agent_token() == "del-entorno"


def test_fallback_al_archivo_si_no_hay_env(monkeypatch, tmp_path):
    token_file = tmp_path / "agent_token"
    token_file.write_text("  del-archivo  \n", encoding="utf-8")
    monkeypatch.setattr(agent_auth, "_TOKEN_PATH", token_file)
    monkeypatch.delenv("FORJA_AGENT_TOKEN", raising=False)
    assert agent_auth.get_agent_token() == "del-archivo"


def test_env_solo_espacios_cuenta_como_no_configurado(monkeypatch, tmp_path):
    monkeypatch.setenv("FORJA_AGENT_TOKEN", "   ")
    monkeypatch.setattr(agent_auth, "_TOKEN_PATH", tmp_path / "no_existe")
    assert agent_auth.get_agent_token() is None
    assert agent_auth.is_enabled() is False


def test_is_enabled_true_con_token(con_token):
    assert agent_auth.is_enabled() is True


# verify_token ---------------------------------------------------------------


def test_verify_token_correcto(con_token):
    assert agent_auth.verify_token("secreto-abc") is True


def test_verify_token_incorrecto(con_token):
    assert agent_auth.verify_token("otro-token") is False


def test_verify_token_none_o_vacio(con_token):
    assert agent_auth.verify_token(None) is False
    assert agent_auth.verify_token("") is False


def test_verify_token_sin_config_es_false(sin_token):
    assert agent_auth.verify_token("cualquiera") is False


def test_verify_token_no_ascii_no_rompe(con_token):
    """Regresión: token presentado con caracteres no-ASCII -> False, no TypeError."""
    assert agent_auth.verify_token("tökén-inválido-ñ") is False


# require_agent_token (dependencia async) ------------------------------------


def _require(authorization=None, x_forja_token=None):
    return asyncio.run(
        agent_auth.require_agent_token(
            authorization=authorization, x_forja_token=x_forja_token
        )
    )


def test_require_503_si_no_configurado(sin_token):
    with pytest.raises(HTTPException) as exc:
        _require()
    assert exc.value.status_code == 503


def test_require_401_sin_header(con_token):
    with pytest.raises(HTTPException) as exc:
        _require()
    assert exc.value.status_code == 401


def test_require_ok_con_bearer(con_token):
    assert _require(authorization="Bearer secreto-abc") is True


def test_require_bearer_case_insensitive(con_token):
    assert _require(authorization="bEaReR secreto-abc") is True


def test_require_ok_con_x_forja_token(con_token):
    assert _require(x_forja_token="secreto-abc") is True


def test_require_401_token_no_ascii_no_500(con_token):
    """Regresión: un Bearer con no-ASCII devuelve 401 limpio, no 500 por TypeError."""
    with pytest.raises(HTTPException) as exc:
        _require(authorization="Bearer tökén-ñ")
    assert exc.value.status_code == 401
