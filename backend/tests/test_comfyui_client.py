"""Tests dedicados al cliente HTTP de ComfyUI ``app/services/comfyui_client.py``.

Aísla ``httpx.AsyncClient`` con un fake por test (sin red real). Cubre:

- ``submit_workflow``: happy path, mapeo de errores (400 validación,
  500, 502, 404, timeout, connection error, JSON inválido en respuesta),
  extracción del ``prompt_id``, parsing del cuerpo de error de ComfyUI
  (incluido el caso especial ``ckpt_name`` faltante).
- ``get_history``: 200 devuelve el JSON, 404/500 lanzan ``ComfyUIUnavailable``
  con ``status_code`` correcto, timeouts/connection errors.
- ``upload_image``: archivos multipart, status != 200, ausencia de ``name``.
- ``download_image``: descarga binaria portable desde ``/view``.
- ``cancel_pending`` y ``cancel_pending_many``: lista vacía es no-op,
  status != 200 con ``status_code``.
- ``interrupt`` y ``get_queue``: happy path y errores.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable
from unittest.mock import MagicMock

import httpx
import pytest

from app.services import comfyui_client
from app.services.comfyui_client import (
    FORJA_CLIENT_ID,
    ComfyUIClient,
    ComfyUIUnavailable,
    ComfyUIValidationError,
)


# ---------------------------------------------------------------------------
# Helpers: fake httpx.AsyncClient
# ---------------------------------------------------------------------------


def _make_response(status_code: int, json_data: Any = None) -> MagicMock:
    """Construye un response mock estilo httpx para ``client.post/get``."""
    response = MagicMock()
    response.status_code = status_code

    if json_data is _RAISE:
        response.json = MagicMock(side_effect=ValueError("no es JSON"))
    else:
        response.json = MagicMock(return_value=json_data)

    return response


# Sentinel para forzar a ``response.json()`` a lanzar.
_RAISE = object()


class FakeAsyncClient:
    """Sustituto de ``httpx.AsyncClient`` configurable por test.

    - ``post_handler`` / ``get_handler``: funciones ``(url, **kwargs) -> response``.
      Si devuelven una ``Exception`` (httpx.*), el caller la verá propagada
      exactamente como en producción.
    - Ambos handlers deben devolver objetos response ya construidos con
      ``status_code`` y ``json()``.
    """

    def __init__(
        self,
        post_handler: Callable[..., Any],
        get_handler: Callable[..., Any] | None = None,
    ) -> None:
        self._post_handler = post_handler
        self._get_handler = get_handler or (lambda *a, **kw: _default_response)
        self.calls: list[dict[str, Any]] = []

    async def __aenter__(self) -> "FakeAsyncClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def post(self, url: str, **kwargs: Any) -> Any:
        self.calls.append({"method": "POST", "url": url, "kwargs": kwargs})
        result = self._post_handler(url, **kwargs)
        if isinstance(result, BaseException):
            raise result
        return result

    async def get(self, url: str, **kwargs: Any) -> Any:
        self.calls.append({"method": "GET", "url": url, "kwargs": kwargs})
        result = self._get_handler(url, **kwargs)
        if isinstance(result, BaseException):
            raise result
        return result


_default_response = _make_response(500, {"error": "default"})


def _patch_client(monkeypatch, post_handler, get_handler=None):
    """Inyecta un ``FakeAsyncClient`` en el módulo objetivo."""
    fake = FakeAsyncClient(post_handler, get_handler)
    monkeypatch.setattr(comfyui_client.httpx, "AsyncClient", lambda **kw: fake)
    return fake


@pytest.fixture
def client() -> ComfyUIClient:
    return ComfyUIClient(base_url="http://comfy.test:8188")


# ---------------------------------------------------------------------------
# submit_workflow — happy path
# ---------------------------------------------------------------------------


def test_submit_workflow_devuelve_prompt_id(client, monkeypatch):
    response = _make_response(200, {"prompt_id": "abc-123"})
    fake = _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    prompt_id = asyncio.run(client.submit_workflow({"foo": "bar"}))

    assert prompt_id == "abc-123"
    # URL bien formada (sin doble slash, con base_url del fixture).
    assert fake.calls[0]["url"] == "http://comfy.test:8188/prompt"
    body = fake.calls[0]["kwargs"]["json"]
    assert body["prompt"] == {"foo": "bar"}
    assert body["client_id"] == FORJA_CLIENT_ID


def test_submit_workflow_front_true_incluye_bandera_front(client, monkeypatch):
    response = _make_response(200, {"prompt_id": "abc"})
    fake = _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    asyncio.run(client.submit_workflow({"x": 1}, front=True))

    body = fake.calls[0]["kwargs"]["json"]
    assert body["front"] is True
    # Aún con front=True el client_id sigue presente.
    assert body["client_id"] == FORJA_CLIENT_ID


def test_submit_workflow_front_false_omite_bandera_front(client, monkeypatch):
    response = _make_response(200, {"prompt_id": "abc"})
    fake = _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    asyncio.run(client.submit_workflow({"x": 1}, front=False))

    body = fake.calls[0]["kwargs"]["json"]
    assert "front" not in body


def test_submit_workflow_coerce_prompt_id_a_string(client, monkeypatch):
    # ComfyUI devuelve prompt_id como str, pero si por algún motivo viniera
    # un int, el contrato es devolver siempre str.
    response = _make_response(200, {"prompt_id": 42})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    prompt_id = asyncio.run(client.submit_workflow({}))

    assert prompt_id == "42"
    assert isinstance(prompt_id, str)


def test_submit_workflow_sin_prompt_id_en_respuesta_lanza_unavailable(client, monkeypatch):
    response = _make_response(200, {"error": "algo"})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.submit_workflow({}))

    # Sin status_code: la respuesta HTTP fue 200, "solo" faltó el campo.
    assert exc.value.status_code is None
    assert "prompt_id" in str(exc.value)


# ---------------------------------------------------------------------------
# submit_workflow — error 400 → ComfyUIValidationError
# ---------------------------------------------------------------------------


def test_submit_workflow_400_generico_es_validation_error(client, monkeypatch):
    """400 sin cuerpo útil debe ser ComfyUIValidationError, NO Unavailable."""
    response = _make_response(400, {"node_errors": {}, "type": "validation_error"})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIValidationError) as exc:
        asyncio.run(client.submit_workflow({}))

    # El mensaje por defecto.
    assert "ComfyUI rechazó el workflow (400)" in str(exc.value)


def test_submit_workflow_400_con_mensaje_se_propagan_separados_por_punto_y_coma(
    client, monkeypatch,
):
    body = {
        "node_errors": {
            "5": {
                "errors": [
                    {"message": "Value not in range", "details": "steps=999"},
                    {"message": "missing field", "details": ""},
                ],
            },
        },
    }
    response = _make_response(400, body)
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIValidationError) as exc:
        asyncio.run(client.submit_workflow({}))

    msg = str(exc.value)
    # Mensajes concatenados, no superpuestos ni mezclados con keys.
    assert "Value not in range" in msg
    assert "steps=999" in msg
    assert "missing field" in msg
    # Separador visible.
    assert "; " in msg


def test_submit_workflow_400_ckpt_name_faltante_da_mensaje_amigable(client, monkeypatch):
    """Cuando el input rechazado es ckpt_name, el mensaje debe apuntar a la pestaña Modelos."""
    body = {
        "node_errors": {
            "10": {
                "errors": [
                    {
                        "message": "CheckpointLoaderSimple",
                        "details": "Value not in: 'foooolos_v2.safetensors'",
                        "extra_info": {"input_name": "ckpt_name"},
                    },
                ],
            },
        },
    }
    response = _make_response(400, body)
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIValidationError) as exc:
        asyncio.run(client.submit_workflow({}))

    msg = str(exc.value)
    assert "foooolos_v2.safetensors" in msg
    assert "Modelos" in msg
    # Y NO es Unavailable.
    assert not isinstance(exc.value, ComfyUIUnavailable)


def test_submit_workflow_400_ckpt_name_sin_match_en_details_cae_al_mensaje(
    client, monkeypatch,
):
    """Si extra_info.input_name=='ckpt_name' pero el regex no encuentra comillas,
    debe caer al message original."""
    body = {
        "node_errors": {
            "1": {
                "errors": [
                    {
                        "message": "ckpt desconocido",
                        "details": "sin comillas",
                        "extra_info": {"input_name": "ckpt_name"},
                    },
                ],
            },
        },
    }
    response = _make_response(400, body)
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIValidationError) as exc:
        asyncio.run(client.submit_workflow({}))

    assert "ckpt desconocido" in str(exc.value)


def test_submit_workflow_400_node_errors_no_es_dict_se_trata_como_vacio(
    client, monkeypatch,
):
    """Si ComfyUI devuelve ``node_errors`` con un tipo inesperado, no debe explotar."""
    response = _make_response(400, {"node_errors": "esto no es un dict"})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIValidationError) as exc:
        asyncio.run(client.submit_workflow({}))

    assert "ComfyUI rechazó el workflow (400)" in str(exc.value)


def test_submit_workflow_400_errors_no_es_lista_se_envuelve(client, monkeypatch):
    """``node_error['errors']`` puede venir como escalar; el código lo envuelve
    en lista y luego saltea los no-dict."""
    body = {
        "node_errors": {
            "1": {
                "errors": "un solo error como string",
            },
        },
    }
    response = _make_response(400, body)
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    # No debe explotar: el ``errors`` no-dict se filtra con ``continue``.
    with pytest.raises(ComfyUIValidationError) as exc:
        asyncio.run(client.submit_workflow({}))

    # Cae al fallback (no había errores procesables).
    assert "ComfyUI rechazó el workflow (400)" in str(exc.value)


def test_submit_workflow_400_sin_body_json_es_validation_error(client, monkeypatch):
    """400 con cuerpo no parseable como JSON no debe lanzar Unavailable."""
    response = _make_response(400, _RAISE)
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIValidationError) as exc:
        asyncio.run(client.submit_workflow({}))

    assert "ComfyUI rechazó el workflow (400)" in str(exc.value)


# ---------------------------------------------------------------------------
# submit_workflow — errores de transporte / status != 200 y != 400
# ---------------------------------------------------------------------------


def test_submit_workflow_timeout_es_unavailable_sin_status(client, monkeypatch):
    boom = httpx.TimeoutException("se acabó el tiempo")
    _patch_client(monkeypatch, post_handler=lambda url, **kw: boom)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.submit_workflow({}))

    # Sin status_code: nunca llegó respuesta HTTP.
    assert exc.value.status_code is None
    assert "Timeout" in str(exc.value)


def test_submit_workflow_connect_error_es_unavailable_sin_status(client, monkeypatch):
    boom = httpx.ConnectError("no se pudo conectar")
    _patch_client(monkeypatch, post_handler=lambda url, **kw: boom)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.submit_workflow({}))

    assert exc.value.status_code is None
    assert "No se pudo conectar" in str(exc.value)


def test_submit_workflow_500_es_unavailable_con_status_code(client, monkeypatch):
    response = _make_response(500, {"error": "boom"})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.submit_workflow({}))

    assert exc.value.status_code == 500
    assert "500" in str(exc.value)


def test_submit_workflow_404_es_unavailable_con_status_code(client, monkeypatch):
    """404 NO es 400 → debe ser Unavailable con status_code, no ValidationError."""
    response = _make_response(404, {})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.submit_workflow({}))

    assert exc.value.status_code == 404
    assert not isinstance(exc.value, ComfyUIValidationError)


# ---------------------------------------------------------------------------
# get_history
# ---------------------------------------------------------------------------


def test_get_history_ok_devuelve_json(client, monkeypatch):
    payload = {"abc-123": {"outputs": {}}}
    response = _make_response(200, payload)
    fake = _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: response,
    )

    out = asyncio.run(client.get_history("abc-123"))

    assert out == payload
    # URL exacta.
    assert fake.calls[0]["method"] == "GET"
    assert fake.calls[0]["url"] == "http://comfy.test:8188/history/abc-123"


def test_get_history_404_es_unavailable_con_status_code(client, monkeypatch):
    response = _make_response(404, {})
    _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: response,
    )

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.get_history("nope"))

    assert exc.value.status_code == 404


def test_get_history_500_es_unavailable_con_status_code(client, monkeypatch):
    response = _make_response(500, {})
    _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: response,
    )

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.get_history("nope"))

    assert exc.value.status_code == 500


def test_get_history_url_invalida_es_validation_error(client, monkeypatch):
    """El prompt_id se interpola en la URL: httpx ni llega a emitir la request.

    Es input inválido del cliente, no ComfyUI caído. Antes escapaba como 500
    en GET /api/v1/generate/{prompt_id} (reproducible con %00).
    """
    boom = httpx.InvalidURL("Invalid non-printable ASCII character in URL")
    _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: boom,
    )

    with pytest.raises(ComfyUIValidationError) as exc:
        asyncio.run(client.get_history("x\x00y"))

    assert "prompt_id" in str(exc.value)


def test_get_history_timeout_es_unavailable_sin_status(client, monkeypatch):
    boom = httpx.TimeoutException("read timeout")
    _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: boom,
    )

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.get_history("x"))

    assert exc.value.status_code is None


def test_get_history_connect_error_es_unavailable_sin_status(client, monkeypatch):
    boom = httpx.ConnectError("conn refused")
    _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: boom,
    )

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.get_history("x"))

    assert exc.value.status_code is None


# ---------------------------------------------------------------------------
# upload_image
# ---------------------------------------------------------------------------


def test_upload_image_envia_multipart_correcto(client, monkeypatch):
    response = _make_response(200, {"name": "forja-12345.png"})
    fake = _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    name = asyncio.run(client.upload_image(b"\x89PNG\r\nfake", "input.png"))

    assert name == "forja-12345.png"
    kwargs = fake.calls[0]["kwargs"]
    # Verifica que se mandan como multipart (files=...) con mimetype png.
    files = kwargs["files"]
    assert files["image"][0] == "input.png"
    assert files["image"][1] == b"\x89PNG\r\nfake"
    assert files["image"][2] == "image/png"
    assert kwargs["data"] == {"overwrite": "true"}
    assert fake.calls[0]["url"] == "http://comfy.test:8188/upload/image"


def test_upload_image_status_500_es_unavailable_con_status_code(client, monkeypatch):
    response = _make_response(500, {"error": "fail"})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.upload_image(b"x", "x.png"))

    assert exc.value.status_code == 500


def test_upload_image_sin_name_es_unavailable_sin_status(client, monkeypatch):
    """Si el 200 viene sin ``name``, debe lanzar Unavailable (no devolver None)."""
    response = _make_response(200, {"error": "no name"})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.upload_image(b"x", "x.png"))

    assert exc.value.status_code is None
    assert "name" in str(exc.value)


def test_upload_image_timeout_es_unavailable_sin_status(client, monkeypatch):
    boom = httpx.TimeoutException("write timeout")
    _patch_client(monkeypatch, post_handler=lambda url, **kw: boom)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.upload_image(b"x", "x.png"))

    assert exc.value.status_code is None


# ---------------------------------------------------------------------------
# download_image
# ---------------------------------------------------------------------------


def test_download_image_usa_view_y_devuelve_bytes(client, monkeypatch):
    response = _make_response(200, None)
    response.content = b"\x89PNG\r\nportable"
    fake = _patch_client(
        monkeypatch,
        post_handler=lambda url, **kw: _default_response,
        get_handler=lambda url, **kw: response,
    )

    content = asyncio.run(client.download_image("Forja_00139_.png"))

    assert content == b"\x89PNG\r\nportable"
    assert fake.calls[0]["url"] == "http://comfy.test:8188/view"
    assert fake.calls[0]["kwargs"]["params"] == {
        "filename": "Forja_00139_.png",
        "type": "output",
    }


@pytest.mark.parametrize("filename", ["", "../x.png", "folder/x.png", "folder\\x.png", "x\x00.png"])
def test_download_image_rechaza_filename_invalido(client, filename):
    with pytest.raises(ComfyUIValidationError, match="filename"):
        asyncio.run(client.download_image(filename))


def test_download_image_status_404_es_unavailable(client, monkeypatch):
    response = _make_response(404, None)
    _patch_client(
        monkeypatch,
        post_handler=lambda url, **kw: _default_response,
        get_handler=lambda url, **kw: response,
    )
    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.download_image("missing.png"))
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# cancel_pending / cancel_pending_many
# ---------------------------------------------------------------------------


def test_cancel_pending_envia_delete_en_cola(client, monkeypatch):
    response = _make_response(200, {})
    fake = _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    asyncio.run(client.cancel_pending("pid-1"))

    kwargs = fake.calls[0]["kwargs"]
    assert kwargs["json"] == {"delete": ["pid-1"]}
    assert fake.calls[0]["url"] == "http://comfy.test:8188/queue"


def test_cancel_pending_status_500_es_unavailable_con_status_code(client, monkeypatch):
    response = _make_response(500, {})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.cancel_pending("pid-1"))

    assert exc.value.status_code == 500


def test_cancel_pending_many_envia_todos_los_ids(client, monkeypatch):
    response = _make_response(200, {})
    fake = _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    asyncio.run(client.cancel_pending_many(["a", "b", "c"]))

    kwargs = fake.calls[0]["kwargs"]
    assert kwargs["json"] == {"delete": ["a", "b", "c"]}


def test_cancel_pending_many_lista_vacia_no_hace_http(client, monkeypatch):
    """Lista vacía es un no-op explícito; no debe invocar al cliente."""
    fake = _patch_client(monkeypatch, post_handler=lambda url, **kw: _default_response)

    asyncio.run(client.cancel_pending_many([]))

    assert fake.calls == []


def test_cancel_pending_many_status_500_es_unavailable_con_status_code(client, monkeypatch):
    response = _make_response(500, {})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.cancel_pending_many(["a", "b"]))

    assert exc.value.status_code == 500


def test_cancel_pending_many_timeout_es_unavailable_sin_status(client, monkeypatch):
    boom = httpx.ConnectError("conn refused")
    _patch_client(monkeypatch, post_handler=lambda url, **kw: boom)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.cancel_pending_many(["a"]))

    assert exc.value.status_code is None


# ---------------------------------------------------------------------------
# interrupt
# ---------------------------------------------------------------------------


def test_interrupt_ok(client, monkeypatch):
    response = _make_response(200, {})
    fake = _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    asyncio.run(client.interrupt())

    assert fake.calls[0]["url"] == "http://comfy.test:8188/interrupt"


def test_interrupt_500_es_unavailable_con_status_code(client, monkeypatch):
    response = _make_response(500, {})
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.interrupt())

    assert exc.value.status_code == 500


# ---------------------------------------------------------------------------
# get_queue
# ---------------------------------------------------------------------------


def test_get_queue_ok_devuelve_json(client, monkeypatch):
    payload = {"queue_running": [], "queue_pending": []}
    response = _make_response(200, payload)
    fake = _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: response,
    )

    out = asyncio.run(client.get_queue())

    assert out == payload
    assert fake.calls[0]["url"] == "http://comfy.test:8188/queue"


def test_get_queue_503_es_unavailable_con_status_code(client, monkeypatch):
    response = _make_response(503, {})
    _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: response,
    )

    with pytest.raises(ComfyUIUnavailable) as exc:
        asyncio.run(client.get_queue())

    assert exc.value.status_code == 503


# ---------------------------------------------------------------------------
# Robustez: body 200 no-JSON o no-dict → ComfyUIUnavailable (no 500 crudo)
# ---------------------------------------------------------------------------


def test_submit_workflow_200_no_json_es_unavailable(client, monkeypatch):
    response = _make_response(200, _RAISE)  # response.json() lanza ValueError
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable, match="no-JSON"):
        asyncio.run(client.submit_workflow({}))


@pytest.mark.parametrize("body", [[], None, 42, "texto"])
def test_submit_workflow_200_body_no_dict_es_unavailable(client, monkeypatch, body):
    response = _make_response(200, body)
    _patch_client(monkeypatch, post_handler=lambda url, **kw: response)

    with pytest.raises(ComfyUIUnavailable, match="inesperada"):
        asyncio.run(client.submit_workflow({}))


def test_get_history_200_no_json_es_unavailable(client, monkeypatch):
    response = _make_response(200, _RAISE)
    _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: response,
    )

    with pytest.raises(ComfyUIUnavailable, match="no-JSON"):
        asyncio.run(client.get_history("abc-123"))


@pytest.mark.parametrize("body", [None, [], 7])
def test_get_history_200_body_no_dict_es_unavailable(client, monkeypatch, body):
    # Con body null/lista, wait_result hacía ``prompt_id in data`` → TypeError.
    response = _make_response(200, body)
    _patch_client(
        monkeypatch,
        post_handler=lambda *a, **kw: _default_response,
        get_handler=lambda url, **kw: response,
    )

    with pytest.raises(ComfyUIUnavailable, match="inesperada"):
        asyncio.run(client.get_history("abc-123"))
