"""Autenticación de token local para la API de agentes.

La API de agentes (``/api/v1/agent/*``) está pensada solo-LAN: los agentes
(Client/SDK) y pipelines (Shorts Forge, Mist) viven en la misma máquina o
red local. El token se configura por variable de entorno ``FORJA_AGENT_TOKEN``
o, como fallback, en el archivo ``data/agent_token`` (misma carpeta que
``settings.json`` / ``history.json``; ``data/`` ya está en .gitignore).

Fail-closed: sin token configurado la API responde 503, nunca queda abierta.
"""

from __future__ import annotations

import hmac
import os
from pathlib import Path

from fastapi import Header, HTTPException

_TOKEN_PATH = Path(__file__).resolve().parents[3] / "data" / "agent_token"


def get_agent_token() -> str | None:
    """Devuelve el token de agente configurado, o None si no hay ninguno.

    Prioridad: ``FORJA_AGENT_TOKEN`` (entorno) > ``data/agent_token``.
    Strings vacíos o solo-espacios cuentan como "no configurado".
    """
    env_token = os.getenv("FORJA_AGENT_TOKEN")
    if env_token and env_token.strip():
        return env_token.strip()

    try:
        if _TOKEN_PATH.exists():
            file_token = _TOKEN_PATH.read_text(encoding="utf-8").strip()
            if file_token:
                return file_token
    except OSError:
        pass
    return None


def is_enabled() -> bool:
    """True si hay un token de agente configurado (la API puede autenticar)."""
    return get_agent_token() is not None


def verify_token(presented: str | None) -> bool:
    """Compara el token presentado con el configurado en tiempo constante."""
    configured = get_agent_token()
    if configured is None:
        return False
    if not presented:
        return False
    # Comparar como bytes: hmac.compare_digest con dos ``str`` lanza TypeError si
    # el presentado trae caracteres no-ASCII; encodear a UTF-8 lo maneja (un token
    # invalido no-ASCII devuelve False en vez de tumbar el handler con un 500) y
    # sigue siendo comparacion en tiempo constante.
    return hmac.compare_digest(presented.encode("utf-8"), configured.encode("utf-8"))


async def require_agent_token(
    authorization: str | None = Header(default=None),
    x_forja_token: str | None = Header(default=None),
) -> bool:
    """Dependencia FastAPI: exige un token de agente válido.

    Acepta ``Authorization: Bearer <tok>`` (esquema case-insensitive) o el
    header crudo ``X-Forja-Token: <tok>``.
    """
    if not is_enabled():
        raise HTTPException(
            status_code=503,
            detail="API de agentes no configurada: definí FORJA_AGENT_TOKEN (entorno) o data/agent_token",
        )

    presented: str | None = None
    if authorization:
        parts = authorization.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            presented = parts[1].strip()
    if presented is None and x_forja_token:
        presented = x_forja_token.strip() or None

    if not verify_token(presented):
        raise HTTPException(
            status_code=401,
            detail="Token de agente inválido o ausente",
        )
    return True
