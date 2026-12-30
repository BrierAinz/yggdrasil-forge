"""Cliente WebSocket para recibir progreso de ComfyUI en tiempo real."""

from __future__ import annotations

import base64
import json
import os
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlparse

import websockets

from app.services.comfyui_client import FORJA_CLIENT_ID, ComfyUIUnavailable


class ComfyUIProgressClient:
    """Conexión al WebSocket de ComfyUI y normalización de eventos."""

    def __init__(self, base_url: str | None = None, client_id: str | None = None) -> None:
        configured_url = (
            base_url
            or os.getenv("FORJA_COMFYUI_URL", "http://127.0.0.1:8188")
            or "http://127.0.0.1:8188"
        )
        self.base_url = configured_url.rstrip("/")
        self.client_id = client_id or FORJA_CLIENT_ID

    def _ws_url(self) -> str:
        parsed = urlparse(self.base_url)
        scheme = "wss" if parsed.scheme in {"https", "wss"} else "ws"
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if scheme == "wss" else 80)
        if parsed.port:
            netloc = f"{host}:{port}"
        else:
            netloc = host
        return f"{scheme}://{netloc}/ws?clientId={self.client_id}"

    async def stream_progress(self, prompt_id: str) -> AsyncIterator[dict[str, Any]]:
        """Itera eventos normalizados del workflow indicado."""
        ws_url = self._ws_url()
        try:
            async with websockets.connect(ws_url) as websocket:
                async for raw in websocket:
                    if isinstance(raw, bytes):
                        # Preview binario: 4 bytes tipo evento + 4 bytes formato + imagen.
                        if len(raw) > 8 and int.from_bytes(raw[0:4], "big") == 1:
                            fmt = int.from_bytes(raw[4:8], "big")
                            mime = "image/jpeg" if fmt == 1 else "image/png"
                            b64 = base64.b64encode(raw[8:]).decode("ascii")
                            yield {
                                "type": "preview",
                                "node": None,
                                "value": f"data:{mime};base64,{b64}",
                                "max": None,
                            }
                        continue

                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue

                    event = self._normalize(data, prompt_id)
                    if event is not None:
                        yield event

                    if event is not None and event["type"] in {"executed", "error"}:
                        break
        except websockets.exceptions.ConnectionClosed:
            raise ComfyUIUnavailable(
                f"No se pudo conectar al WebSocket de ComfyUI en {ws_url}"
            ) from None
        except (OSError, websockets.exceptions.WebSocketException) as exc:
            raise ComfyUIUnavailable(
                f"No se pudo conectar al WebSocket de ComfyUI en {ws_url}"
            ) from exc

    def _normalize(self, data: dict[str, Any], prompt_id: str) -> dict[str, Any] | None:
        msg_type = data.get("type")
        if msg_type is None:
            return None

        # Mensaje de progreso de generación ( Sampling ).
        if msg_type == "progress":
            return {
                "type": "progress",
                "node": data.get("data", {}).get("node"),
                "value": data.get("data", {}).get("value"),
                "max": data.get("data", {}).get("max"),
            }

        # Ejecución de nodos.
        if msg_type == "executing":
            node = data.get("data", {}).get("node")
            if data.get("data", {}).get("prompt_id") != prompt_id:
                return None
            return {"type": "executing", "node": node, "value": None, "max": None}

        # Workflow encolado.
        if msg_type == "status":
            exec_info = data.get("data", {}).get("status", {}).get("exec_info", {})
            if exec_info.get("queue_remaining") is not None:
                return {
                    "type": "queued",
                    "node": None,
                    "value": exec_info.get("queue_remaining"),
                    "max": None,
                }
            return None

        # Nodo ejecutado completamente.
        if msg_type == "executed":
            if data.get("data", {}).get("prompt_id") != prompt_id:
                return None
            return {
                "type": "executed",
                "node": data.get("data", {}).get("node"),
                "value": None,
                "max": None,
            }

        # Errores de ejecución.
        if msg_type == "execution_error":
            if data.get("data", {}).get("prompt_id") != prompt_id:
                return None
            return {
                "type": "error",
                "node": data.get("data", {}).get("node_id"),
                "value": data.get("data", {}).get("error", {}).get("message"),
                "max": None,
            }

        if msg_type == "execution_interrupted":
            if data.get("data", {}).get("prompt_id") != prompt_id:
                return None
            return {"type": "error", "node": None, "value": "Generación interrumpida", "max": None}

        return None
