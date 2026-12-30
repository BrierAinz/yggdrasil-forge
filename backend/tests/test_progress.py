"""Tests dedicados al cliente WS de progreso ``app/services/progress.py``.

Mockea ``websockets.connect`` y la conexión WS resultante con un fake async
iterator (sin red real). Cubre:

- ``_ws_url``: mapeo de schemes http/https/ws/wss, puertos custom, default
  port, propagación del ``client_id`` en el query string.
- ``stream_progress`` happy path: parseo de eventos ``progress``, ``executing``,
  ``executed``, ``status`` (queued), ``execution_error``, ``execution_interrupted``.
- ``stream_progress`` con frames binarios (preview): tipo == 1 → emite data URL
  en base64 con mimetype correcto (jpeg/según formato), frames cortos o de
  otro tipo → ignorados.
- ``stream_progress`` con filtrado por ``prompt_id``: eventos de OTRO prompt
  no se emiten.
- ``stream_progress`` con JSON malformado y ``type`` desconocido: skip sin
  romper.
- ``stream_progress`` corta el stream al recibir ``executed`` / ``error`` /
  ``execution_interrupted`` del prompt correcto.
- Errores de conexión: ``ConnectionClosed``, ``InvalidStatusCode``, ``OSError``
  → ``ComfyUIUnavailable``.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any, AsyncIterator
from unittest.mock import MagicMock

import pytest
import websockets
import websockets.exceptions
from websockets.datastructures import Headers
from websockets.legacy.exceptions import InvalidStatusCode as LegacyInvalidStatusCode

from app.services import progress
from app.services.comfyui_client import FORJA_CLIENT_ID, ComfyUIUnavailable
from app.services.progress import ComfyUIProgressClient


# ---------------------------------------------------------------------------
# Fake WebSocket: async context manager + async iterator
# ---------------------------------------------------------------------------


class FakeWebSocket:
    """Implementa ``async with`` + ``async for raw in websocket``.

    - ``messages``: lista mixta de ``str``/``bytes`` que se entregan en orden.
    - ``raise_on_connect``: si se setea, lanzar al entrar al ``__aenter__``
      (simula fallo de handshake).
    """

    def __init__(
        self,
        messages: list[Any] | None = None,
        raise_on_connect: BaseException | None = None,
    ) -> None:
        self._messages = list(messages or [])
        self._raise_on_connect = raise_on_connect
        self._closed = False
        self.close_calls = 0
        self.sent: list[Any] = []

    async def __aenter__(self) -> "FakeWebSocket":
        if self._raise_on_connect is not None:
            raise self._raise_on_connect
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self._closed = True

    def __aiter__(self) -> AsyncIterator[Any]:
        return self

    async def __anext__(self) -> Any:
        if not self._messages:
            raise StopAsyncIteration
        return self._messages.pop(0)

    async def close(self) -> None:
        self.close_calls += 1
        self._closed = True

    async def send(self, data: Any) -> None:
        self.sent.append(data)

    @property
    def closed(self) -> bool:
        return self._closed


# ---------------------------------------------------------------------------
# Fixture: inyecta un FakeWebSocket en ``websockets.connect``
# ---------------------------------------------------------------------------


@pytest.fixture
def ws_spy(monkeypatch):
    """Retorna ``(fake_ws, connect_mock)``. El test popula ``fake_ws`` y
    ``connect_mock`` recibe la llamada con la URL."""
    fake_ws = FakeWebSocket()
    connect_mock = MagicMock(return_value=fake_ws)

    def _fake_connect(*args, **kwargs):
        # ``websockets.connect`` se invoca como ``websockets.connect(url)`` en
        # el código; el ``MagicMock`` con side_effect devuelve el fake_ws.
        return connect_mock(url=args[0] if args else kwargs.get("uri", ""))

    # Reemplazamos ``websockets.connect`` directamente en el módulo.
    monkeypatch.setattr(progress.websockets, "connect", _fake_connect)
    return fake_ws, connect_mock


@pytest.fixture
def progress_client() -> ComfyUIProgressClient:
    return ComfyUIProgressClient(
        base_url="http://comfy.test:8188", client_id="test-client-id"
    )


# ---------------------------------------------------------------------------
# _ws_url
# ---------------------------------------------------------------------------


class TestWSUrl:
    def test_http_sin_puerto_devuelve_ws_sin_puerto(self):
        c = ComfyUIProgressClient(base_url="http://127.0.0.1", client_id="c1")
        assert c._ws_url() == "ws://127.0.0.1/ws?clientId=c1"

    def test_http_con_puerto_devuelve_ws_con_puerto(self):
        c = ComfyUIProgressClient(base_url="http://127.0.0.1:8188", client_id="c1")
        assert c._ws_url() == "ws://127.0.0.1:8188/ws?clientId=c1"

    def test_https_con_puerto_devuelve_wss_con_puerto(self):
        c = ComfyUIProgressClient(base_url="https://comfy.example.com:443", client_id="c2")
        assert c._ws_url() == "wss://comfy.example.com:443/ws?clientId=c2"

    def test_https_sin_puerto_devuelve_wss_sin_puerto(self):
        c = ComfyUIProgressClient(base_url="https://comfy.example.com", client_id="c2")
        assert c._ws_url() == "wss://comfy.example.com/ws?clientId=c2"

    def test_wss_scheme_passthrough(self):
        c = ComfyUIProgressClient(base_url="wss://host:1234", client_id="c3")
        assert c._ws_url() == "wss://host:1234/ws?clientId=c3"

    def test_client_id_default_es_forja(self, monkeypatch):
        # Sin setear env ni client_id debe usar FORJA_CLIENT_ID.
        monkeypatch.delenv("FORJA_COMFYUI_URL", raising=False)
        c = ComfyUIProgressClient(base_url="http://h:1")
        assert "clientId=" + FORJA_CLIENT_ID in c._ws_url()

    def test_trailing_slash_en_base_url_se_normaliza(self):
        c = ComfyUIProgressClient(base_url="http://h:8188/", client_id="c1")
        # rstrip("/") evita doble slash antes de /ws.
        assert c._ws_url() == "ws://h:8188/ws?clientId=c1"


# ---------------------------------------------------------------------------
# stream_progress — happy path y filtrado
# ---------------------------------------------------------------------------


def _collect(coro) -> list[dict]:
    """Helper: corre una coroutine generadora y junta todos los yield."""

    async def _runner():
        out = []
        async for ev in coro:
            out.append(ev)
        return out

    return asyncio.run(_runner())


def test_stream_progress_emite_progress_executing_executed_y_termina(
    progress_client, ws_spy,
):
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        json_msg("progress", {"node": "5", "value": 10, "max": 20}),
        json_msg("executing", {"node": "5", "prompt_id": "pid-A"}),
        json_msg("progress", {"node": "5", "value": 20, "max": 20}),
        json_msg("executed", {"node": "5", "prompt_id": "pid-A"}),
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    assert events == [
        {"type": "progress", "node": "5", "value": 10, "max": 20},
        {"type": "executing", "node": "5", "value": None, "max": None},
        {"type": "progress", "node": "5", "value": 20, "max": 20},
        {"type": "executed", "node": "5", "value": None, "max": None},
    ]
    # Cierre limpio del context manager (no quedan mensajes sin consumir).
    assert fake_ws._closed is True


def test_stream_progress_no_emite_eventos_de_otro_prompt_id(
    progress_client, ws_spy,
):
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        json_msg("executing", {"node": "9", "prompt_id": "OTRO"}),
        json_msg("progress", {"node": "5", "value": 5, "max": 10}),
        json_msg("executed", {"node": "9", "prompt_id": "OTRO"}),  # NO breakea
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    # Solo el progress sin prompt_id es emitido (progress no filtra por prompt_id).
    assert events == [{"type": "progress", "node": "5", "value": 5, "max": 10}]
    # El executed de otro prompt NO rompe el loop.
    assert fake_ws._closed is True


def test_stream_progress_execution_interrupted_emite_error_y_termina(
    progress_client, ws_spy,
):
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        json_msg("executing", {"node": "5", "prompt_id": "pid-A"}),
        json_msg("execution_interrupted", {"prompt_id": "pid-A"}),
        json_msg("executed", {"node": "5", "prompt_id": "pid-A"}),  # ignorado
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    assert events == [
        {"type": "executing", "node": "5", "value": None, "max": None},
        {"type": "error", "node": None, "value": "Generación interrumpida", "max": None},
    ]


def test_stream_progress_execution_error_emite_error_y_termina(
    progress_client, ws_spy,
):
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        json_msg(
            "execution_error",
            {
                "prompt_id": "pid-A",
                "node_id": "12",
                "error": {"message": "out of memory"},
            },
        ),
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    assert events == [
        {"type": "error", "node": "12", "value": "out of memory", "max": None},
    ]


def test_stream_progress_status_con_queue_remaining_emite_queued(
    progress_client, ws_spy,
):
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        '{"type": "status", "data": {"status": {"exec_info": {"queue_remaining": 3}}}}',
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    assert events == [{"type": "queued", "node": None, "value": 3, "max": None}]


def test_stream_progress_status_sin_queue_remaining_se_ignora(
    progress_client, ws_spy,
):
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        '{"type": "status", "data": {"status": {"exec_info": {}}}}',
        '{"type": "status", "data": {}}',
        '{"type": "status"}',
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    assert events == []


def test_stream_progress_type_none_se_ignora(progress_client, ws_spy):
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        '{"type": null, "data": {}}',  # type explícitamente null
        '{"data": {}}',                # sin "type" en absoluto
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    assert events == []


def test_stream_progress_type_desconocido_se_ignora(progress_client, ws_spy):
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        json_msg("foo_bar_baz", {"data": {"whatever": 1}}),
        json_msg("crystools.monitor", {"data": {"whatever": 2}}),
        json_msg("executed", {"node": "5", "prompt_id": "pid-A"}),
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    # Solo el executed final se emite (los type desconocidos se filtran).
    assert events == [{"type": "executed", "node": "5", "value": None, "max": None}]


def test_stream_progress_json_malformado_se_ignora_y_sigue(
    progress_client, ws_spy,
):
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        "esto definitivamente no es JSON",
        "{ broken: ,",
        "",
        json_msg("progress", {"node": "5", "value": 1, "max": 2}),
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    assert events == [{"type": "progress", "node": "5", "value": 1, "max": 2}]


def test_stream_progress_usa_url_con_clientid_correcto(
    progress_client, ws_spy,
):
    fake_ws, connect_mock = ws_spy
    fake_ws._messages = []

    _collect(progress_client.stream_progress("pid-A"))

    # La URL recibida por ``websockets.connect`` debe tener el clientId.
    assert connect_mock.call_count == 1
    # Puede ser llamada con arg posicional o kwarg ``uri`` según la versión
    # de websockets; aceptamos ambas formas.
    call = connect_mock.call_args
    url = call.args[0] if call.args else call.kwargs.get("uri", call.kwargs.get("url", ""))
    assert url == "ws://comfy.test:8188/ws?clientId=test-client-id"


# ---------------------------------------------------------------------------
# stream_progress — frames binarios (previews)
# ---------------------------------------------------------------------------


def _preview_frame(fmt: int, payload: bytes) -> bytes:
    """Construye un frame binario estilo ComfyUI: tipo=1 + formato + payload."""
    import struct
    return struct.pack(">II", 1, fmt) + payload


def test_stream_progress_preview_jpeg_emite_data_url(progress_client, ws_spy):
    fake_ws, _ = ws_spy
    payload = b"\xff\xd8\xff\xe0fakejpeg"
    fake_ws._messages = [
        _preview_frame(1, payload),
        json_msg("executed", {"node": "5", "prompt_id": "pid-A"}),
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    # El primer evento es el preview; el segundo es executed.
    assert events[0]["type"] == "preview"
    assert events[0]["node"] is None
    assert events[0]["value"].startswith("data:image/jpeg;base64,")
    # Decodificamos y comparamos con el payload original.
    b64 = events[0]["value"].split(",", 1)[1]
    assert base64.b64decode(b64) == payload


def test_stream_progress_preview_png_emite_data_url_png(progress_client, ws_spy):
    fake_ws, _ = ws_spy
    payload = b"\x89PNG\r\n\x1a\nfakepng"
    fake_ws._messages = [
        _preview_frame(2, payload),
        json_msg("executed", {"node": "5", "prompt_id": "pid-A"}),
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    assert events[0]["value"].startswith("data:image/png;base64,")
    b64 = events[0]["value"].split(",", 1)[1]
    assert base64.b64decode(b64) == payload


def test_stream_progress_preview_corto_se_ignora(progress_client, ws_spy):
    fake_ws, _ = ws_spy
    # Solo 8 bytes: el header completo pero sin payload → se ignora.
    import struct
    fake_ws._messages = [
        struct.pack(">II", 1, 1),  # len == 8
        json_msg("executed", {"node": "5", "prompt_id": "pid-A"}),
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    # El binario corto NO emite preview; el executed sí.
    assert events == [{"type": "executed", "node": "5", "value": None, "max": None}]


def test_stream_progress_binario_tipo_distinto_a_uno_se_ignora(
    progress_client, ws_spy,
):
    fake_ws, _ = ws_spy
    import struct
    # Tipo 2 (no-preview) con payload arbitrario.
    fake_ws._messages = [
        struct.pack(">II", 2, 1) + b"some other binary frame",
        json_msg("executed", {"node": "5", "prompt_id": "pid-A"}),
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    assert events == [{"type": "executed", "node": "5", "value": None, "max": None}]


def test_stream_progress_preview_y_eventos_se_entrelazan(progress_client, ws_spy):
    """Los previews NO cortan el loop: solo ``executed``/``error`` lo cierran."""
    fake_ws, _ = ws_spy
    fake_ws._messages = [
        _preview_frame(1, b"jpeg1"),
        json_msg("progress", {"node": "5", "value": 1, "max": 10}),
        _preview_frame(2, b"png1"),
        _preview_frame(1, b"jpeg2"),
        json_msg("executed", {"node": "5", "prompt_id": "pid-A"}),
    ]

    events = _collect(progress_client.stream_progress("pid-A"))

    types = [e["type"] for e in events]
    assert types == ["preview", "progress", "preview", "preview", "executed"]
    # Los 3 previews tienen data URLs válidos.
    previews = [e for e in events if e["type"] == "preview"]
    assert all(e["value"].startswith("data:image/") for e in previews)


# ---------------------------------------------------------------------------
# stream_progress — errores de conexión
# ---------------------------------------------------------------------------


def test_stream_progress_connection_closed_al_conectar_es_unavailable(
    progress_client, monkeypatch,
):
    boom = websockets.exceptions.ConnectionClosed(None, None)
    fake_ws = FakeWebSocket(raise_on_connect=boom)
    monkeypatch.setattr(
        progress.websockets, "connect", lambda *a, **kw: fake_ws,
    )

    with pytest.raises(ComfyUIUnavailable) as exc:
        _collect(progress_client.stream_progress("pid-A"))

    assert "WebSocket" in str(exc.value)


def test_stream_progress_invalid_status_code_es_unavailable(
    progress_client, monkeypatch,
):
    # ``InvalidStatusCode`` en websockets 16.x es la clase legacy y requiere
    # ``(status_code, headers)`` (Headers puede ir vacío para el test).
    boom = LegacyInvalidStatusCode(404, Headers([]))
    fake_ws = FakeWebSocket(raise_on_connect=boom)
    monkeypatch.setattr(
        progress.websockets, "connect", lambda *a, **kw: fake_ws,
    )

    with pytest.raises(ComfyUIUnavailable):
        _collect(progress_client.stream_progress("pid-A"))


def test_stream_progress_oserror_es_unavailable(progress_client, monkeypatch):
    """Cualquier ``OSError`` (DNS, red caída, etc.) se mapea a Unavailable."""
    boom = OSError("Name or service not known")
    fake_ws = FakeWebSocket(raise_on_connect=boom)
    monkeypatch.setattr(
        progress.websockets, "connect", lambda *a, **kw: fake_ws,
    )

    with pytest.raises(ComfyUIUnavailable):
        _collect(progress_client.stream_progress("pid-A"))


def test_stream_progress_websocket_exception_es_unavailable(
    progress_client, monkeypatch,
):
    """Otra excepción del stack websockets → Unavailable."""
    boom = websockets.exceptions.WebSocketException("protocol mismatch")
    fake_ws = FakeWebSocket(raise_on_connect=boom)
    monkeypatch.setattr(
        progress.websockets, "connect", lambda *a, **kw: fake_ws,
    )

    with pytest.raises(ComfyUIUnavailable):
        _collect(progress_client.stream_progress("pid-A"))


def test_stream_progress_connection_closed_durante_iteracion_es_unavailable(
    progress_client, monkeypatch,
):
    """Si la conexión se cae mientras iteramos, también es Unavailable."""

    class CrashingWS(FakeWebSocket):
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise websockets.exceptions.ConnectionClosed(None, None)

    monkeypatch.setattr(
        progress.websockets, "connect", lambda *a, **kw: CrashingWS(),
    )

    with pytest.raises(ComfyUIUnavailable):
        _collect(progress_client.stream_progress("pid-A"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def json_msg(msg_type: str | None, data: dict | None) -> str:
    """Construye un mensaje JSON estilo ComfyUI WS."""
    import json as _json
    return _json.dumps({"type": msg_type, "data": data or {}})
