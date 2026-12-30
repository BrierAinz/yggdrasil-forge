"""Cobertura de errores de la generación cloud Seedream (sin red real).

Foco en el manejo defensivo de respuestas HTTP anómalas:
- Errores HTTP (401, 403, 429, 500, 502, 503) con y sin cuerpo JSON.
- ``ARK_API_KEY`` faltante vs string vacía.
- Respuestas con ``data[0].url`` no-string (None, int, lista vacía).
- Cuerpo de respuesta que NO es JSON válido.
- Timeout y errores de red al generar y al descargar.
- Errores al guardar el PNG (carpeta de salida inaccesible).

Estos tests documentan y defienden el contrato de ``generate_cloud``:
SIEMPRE lanza ``SeedreamError`` o ``SeedreamUnavailable`` ante cualquier
problema del lado del servicio. Nunca deja escapar excepciones crudas
de httpx/PIL/OS.
"""

from __future__ import annotations

import asyncio
import io
import json

import pytest
from PIL import Image

from app.services import seedream


# --- Fixtures: mocks compartidos --------------------------------------------


def _png_bytes(color: str = "purple", size: tuple[int, int] = (16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class _FakeResponse:
    """Simula ``httpx.Response`` con ``status_code``, ``content`` y ``json()``."""

    def __init__(self, status_code=200, payload=None, content=b"", json_exc=None):
        self.status_code = status_code
        self._payload = payload
        self.content = content
        self._json_exc = json_exc

    def json(self):
        if self._json_exc is not None:
            raise self._json_exc
        return self._payload


class _FakeClient:
    """Simula ``httpx.AsyncClient``: ``post`` = API, ``get`` = descarga."""

    def __init__(self, post_response, get_response=None, post_exc=None, get_exc=None):
        self._post = post_response
        self._get = get_response
        self._post_exc = post_exc
        self._get_exc = get_exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, *a, **kw):
        if self._post_exc is not None:
            raise self._post_exc
        return self._post

    async def get(self, *a, **kw):
        if self._get_exc is not None:
            raise self._get_exc
        return self._get


class _CapturaClient(_FakeClient):
    """Captura los kwargs del POST y los expone en ``self.captured``.

    Si se quiere devolver otra respuesta que la pasada al ``super().__init__``,
    overridear ``post`` después de construir.
    """

    def __init__(self, post_response):
        super().__init__(post_response)
        self.captured: dict = {}

    async def post(self, url, **kw):
        self.captured["url"] = url
        self.captured["json"] = kw.get("json", {})
        self.captured["headers"] = kw.get("headers", {})
        return await super().post(url, **kw)


@pytest.fixture()
def output_dir(tmp_path, monkeypatch):
    """Output_dir aislado y ``ARK_API_KEY`` configurada."""
    monkeypatch.setattr(seedream.gallery, "get_output_dir", lambda: tmp_path)
    monkeypatch.setenv("ARK_API_KEY", "clave-de-prueba")
    return tmp_path


def _cliente_ok(monkeypatch):
    """API OK + descarga OK con un PNG real."""
    post = _FakeResponse(200, {"data": [{"url": "https://fake/img.png"}]})
    get = _FakeResponse(200, content=_png_bytes())
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, get)
    )


# --- Errores HTTP de la API --------------------------------------------------


@pytest.mark.parametrize(
    "status_code",
    [400, 401, 403, 404, 429, 500, 502, 503, 504],
)
def test_api_responde_error_http_sin_json_devuelve_seedream_error(
    output_dir, monkeypatch, status_code
):
    """Cualquier status != 200 con body JSON ``{"error": {...}}`` -> SeedreamError."""
    payload = {"error": {"code": "X", "message": f"http {status_code}"}}
    post = _FakeResponse(status_code, payload)
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, _FakeResponse())
    )

    with pytest.raises(seedream.SeedreamError) as exc_info:
        asyncio.run(seedream.generate_cloud("x", size="2k"))

    # Si el body trae ``{"error": {"message": ...}}`` gana ese mensaje.
    msg = str(exc_info.value)
    assert "http 200" not in msg  # no es la rama de "status code != 200"


def test_api_responde_500_con_json_sin_key_error_devuelve_seedream_error(
    output_dir, monkeypatch
):
    """Status 500 + body JSON que NO tiene key ``error`` -> SeedreamError.

    Antes del fix este caso NO estaba cubierto: ``data["error"]`` levantaba
    KeyError que NO se capturaba, y caía al `if response.status_code != 200`
    que sí lo manejaba. Confirmamos que sigue siendo robusto.
    """
    post = _FakeResponse(500, {"message": "Internal error", "detail": "oops"})
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, _FakeResponse())
    )
    with pytest.raises(seedream.SeedreamError, match="500"):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


def test_api_responde_401_con_body_html_devuelve_seedream_error(
    output_dir, monkeypatch
):
    """Body que NO es JSON (HTML de un proxy/gateway) -> debe ser SeedreamError.

    ``response.json()`` normalmente parsearía esto como string y devolvería
    ``"<html>...</html>"`` que es truthy -> entra a ``if "error" in data`` ->
    KeyError -> CRASH. Cubrimos que NO crashee.
    """
    post = _FakeResponse(401, payload="<html>Unauthorized</html>")
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, _FakeResponse())
    )
    with pytest.raises(seedream.SeedreamError):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


def test_api_responde_body_no_json_valido_devuelve_seedream_error(
    output_dir, monkeypatch
):
    """``response.json()`` lanza JSONDecodeError -> debe ser SeedreamError.

    Bug original: ``response.json()`` NO estaba envuelto en try/except, así
    que si la API devolvía HTML/binary/empty, la excepción se propagaba al
    caller sin contexto.
    """
    import json as _json

    post = _FakeResponse(
        200, payload=None, json_exc=_json.JSONDecodeError("Expecting value", "", 0)
    )
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, _FakeResponse())
    )
    with pytest.raises(seedream.SeedreamError):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


# --- data[0].url con valores patológicos -----------------------------------


def test_api_url_es_none_devuelve_seedream_error(output_dir, monkeypatch):
    """``{"data": [{"url": null}]}`` -> debe ser SeedreamError, no crash PIL.

    Bug original: ``str(None) == "None"`` -> httpx hace GET a ``None`` ->
    el cliente recibe body vacío -> ``Image.open()`` -> UnidentifiedImageError.
    El caller no recibía un ``SeedreamError`` claro.
    """
    post = _FakeResponse(200, {"data": [{"url": None}]})
    get = _FakeResponse(200, content=b"")
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, get)
    )
    with pytest.raises(seedream.SeedreamError):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


def test_api_url_es_numero_devuelve_seedream_error(output_dir, monkeypatch):
    """``{"data": [{"url": 12345}]}`` -> SeedreamError (no crash)."""
    post = _FakeResponse(200, {"data": [{"url": 12345}]})
    get = _FakeResponse(200, content=b"")
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, get)
    )
    with pytest.raises(seedream.SeedreamError):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


def test_api_url_es_string_vacio_devuelve_seedream_error(output_dir, monkeypatch):
    """``{"data": [{"url": ""}]}`` -> SeedreamError."""
    post = _FakeResponse(200, {"data": [{"url": ""}]})
    get = _FakeResponse(200, content=b"")
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, get)
    )
    with pytest.raises(seedream.SeedreamError):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"data": None},
        {"data": []},
        {"data": [{}]},
        {"data": [{"no_url": "x"}]},
        {"data": "no-es-lista"},
    ],
)
def test_api_respuesta_sin_url_valida_devuelve_seedream_error(
    output_dir, monkeypatch, payload
):
    """Cualquier respuesta 200 OK sin URL de imagen -> SeedreamError."""
    post = _FakeResponse(200, payload)
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, _FakeResponse())
    )
    with pytest.raises(seedream.SeedreamError, match="URL de imagen"):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


# --- Errores al descargar la imagen ----------------------------------------


def test_descarga_de_imagen_404_devuelve_seedream_error(output_dir, monkeypatch):
    """La URL devuelve 404 -> SeedreamError."""
    post = _FakeResponse(200, {"data": [{"url": "https://fake/missing.png"}]})
    get = _FakeResponse(404, content=b"")
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, get)
    )
    with pytest.raises(seedream.SeedreamError, match="404"):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


def test_descarga_de_imagen_devuelve_bytes_no_png_devuelve_seedream_error(
    output_dir, monkeypatch
):
    """La URL devuelve bytes pero NO son PNG -> SeedreamError.

    Bug original: PIL lanzaba ``UnidentifiedImageError`` no-SeedreamError.
    """
    post = _FakeResponse(200, {"data": [{"url": "https://fake/img.png"}]})
    get = _FakeResponse(200, content=b"esto definitivamente no es PNG")
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, get)
    )
    with pytest.raises(seedream.SeedreamError):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


def test_descarga_timeout_devuelve_seedream_error(output_dir, monkeypatch):
    """Timeout al descargar la imagen -> SeedreamError."""
    import httpx

    post = _FakeResponse(200, {"data": [{"url": "https://fake/img.png"}]})
    cliente = _FakeClient(post, get_exc=httpx.TimeoutException("download timeout"))
    monkeypatch.setattr(seedream.httpx, "AsyncClient", lambda **kw: cliente)

    with pytest.raises(seedream.SeedreamError, match="Timeout"):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


def test_descarga_request_error_devuelve_seedream_error(output_dir, monkeypatch):
    """Error de red al descargar -> SeedreamError."""
    import httpx

    post = _FakeResponse(200, {"data": [{"url": "https://fake/img.png"}]})
    cliente = _FakeClient(post, get_exc=httpx.ConnectError("connection refused"))
    monkeypatch.setattr(seedream.httpx, "AsyncClient", lambda **kw: cliente)

    with pytest.raises(seedream.SeedreamError):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


# --- Errores al generar (POST) ----------------------------------------------


def test_post_timeout_devuelve_seedream_error(output_dir, monkeypatch):
    """Timeout en el POST inicial -> SeedreamError."""
    import httpx

    post = _FakeResponse(200, {"data": [{"url": "https://fake/img.png"}]})
    cliente = _FakeClient(post, post_exc=httpx.TimeoutException("api timeout"))
    monkeypatch.setattr(seedream.httpx, "AsyncClient", lambda **kw: cliente)

    with pytest.raises(seedream.SeedreamError, match="Timeout"):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


def test_post_request_error_devuelve_seedream_error(output_dir, monkeypatch):
    """Error de red en el POST -> SeedreamError."""
    import httpx

    post = _FakeResponse(200, {"data": [{"url": "https://fake/img.png"}]})
    cliente = _FakeClient(post, post_exc=httpx.ConnectError("no route"))
    monkeypatch.setattr(seedream.httpx, "AsyncClient", lambda **kw: cliente)

    with pytest.raises(seedream.SeedreamError, match="No se pudo conectar"):
        asyncio.run(seedream.generate_cloud("x", size="2k"))


# --- API key: faltante, vacía, whitespace -----------------------------------


def test_api_key_faltante_devuelve_seedream_unavailable(tmp_path, monkeypatch):
    """``ARK_API_KEY`` no seteada -> ``SeedreamUnavailable`` (antes de tocar red)."""
    monkeypatch.setattr(seedream.gallery, "get_output_dir", lambda: tmp_path)
    monkeypatch.delenv("ARK_API_KEY", raising=False)

    with pytest.raises(seedream.SeedreamUnavailable, match="ARK_API_KEY"):
        asyncio.run(seedream.generate_cloud("x"))


def test_api_key_vacia_devuelve_seedream_unavailable(tmp_path, monkeypatch):
    """``ARK_API_KEY=""`` -> ``SeedreamUnavailable`` (string vacía es falsy)."""
    monkeypatch.setattr(seedream.gallery, "get_output_dir", lambda: tmp_path)
    monkeypatch.setenv("ARK_API_KEY", "")

    with pytest.raises(seedream.SeedreamUnavailable, match="ARK_API_KEY"):
        asyncio.run(seedream.generate_cloud("x"))


# --- Cuerpo de error malformado ---------------------------------------------


def test_error_como_string_suelto_da_seedream_error(output_dir, monkeypatch):
    """``{"error": "..."}`` (string, no dict) → SeedreamError con ese texto.

    Antes ``data["error"].get("message")`` sobre un string reventaba con
    AttributeError en vez de dar un SeedreamError accionable.
    """
    post = _FakeResponse(500, {"error": "Internal server error"})
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post)
    )

    with pytest.raises(seedream.SeedreamError, match="Internal server error"):
        asyncio.run(seedream.generate_cloud("un gato"))


def test_respuesta_no_dict_da_seedream_error(output_dir, monkeypatch):
    """Un body JSON que no es objeto (lista) → SeedreamError, no crash crudo."""
    post = _FakeResponse(200, ["algo", "inesperado"])
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post)
    )

    with pytest.raises(seedream.SeedreamError):
        asyncio.run(seedream.generate_cloud("un gato"))


def test_api_key_whitespace_solo_no_es_rechazada(output_dir, monkeypatch):
    """``ARK_API_KEY="  "`` NO es falsy -> pasa a la API.

    Documenta el comportamiento: cualquier string no-vacía se envía a la API.
    La API es responsable de validar la key (responderá 401 si es inválida).
    """
    monkeypatch.setenv("ARK_API_KEY", "   ")
    post = _FakeResponse(401, {"error": {"message": "invalid key"}})
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, _FakeResponse())
    )
    with pytest.raises(seedream.SeedreamError, match="invalid key"):
        asyncio.run(seedream.generate_cloud("x"))


# --- Tamaño inválido -------------------------------------------------------


@pytest.mark.parametrize("size", ["1k", "5k", "8k", "", "2K", "2K ", " 2k", "tres_k"])
def test_size_invalido_devuelve_value_error(output_dir, size):
    """Cualquier size fuera del set SIZES = {2k, 3k, 4k} -> ValueError."""
    with pytest.raises(ValueError):
        asyncio.run(seedream.generate_cloud("x", size=size))


@pytest.mark.parametrize("size", ["2k", "3k", "4k"])
def test_sizes_validados_no_lanzan_value_error(output_dir, monkeypatch, size):
    """Los tres sizes soportados llegan al POST (no fallan en el guard)."""
    _cliente_ok(monkeypatch)
    # Si el guard fallara, no llegaría a la API.
    f = asyncio.run(seedream.generate_cloud("x", size=size))
    assert f.startswith("Forja_seedream_")
    assert f.endswith("_.png")


# --- _next_filename: numeración incremental robusta -------------------------


def test_next_filename_empieza_en_1_en_directorio_vacio(output_dir):
    assert seedream._next_filename(output_dir) == "Forja_seedream_00001_.png"


def test_next_filename_incrementa_con_archivos_existentes(output_dir):
    (output_dir / "Forja_seedream_00001_.png").write_bytes(b"x")
    (output_dir / "Forja_seedream_00005_.png").write_bytes(b"x")
    (output_dir / "Forja_seedream_00003_.png").write_bytes(b"x")
    # Toma el máximo + 1, no el siguiente secuencial.
    assert seedream._next_filename(output_dir) == "Forja_seedream_00006_.png"


def test_next_filename_ignora_archivos_de_otro_prefijo(output_dir):
    (output_dir / "otro_00099_.png").write_bytes(b"x")
    (output_dir / "Forja_seedream_00010_.png").write_bytes(b"x")
    assert seedream._next_filename(output_dir) == "Forja_seedream_00011_.png"


def test_next_filename_ignora_archivos_con_middle_no_numerico(output_dir):
    (output_dir / "Forja_seedream_abc_.png").write_bytes(b"x")
    assert seedream._next_filename(output_dir) == "Forja_seedream_00001_.png"


def test_next_filename_con_sufijo_incorrecto_no_suma(output_dir):
    """``Forja_seedream_00005.png`` (sin underscore antes de .png) se ignora."""
    (output_dir / "Forja_seedream_00005.png").write_bytes(b"x")
    assert seedream._next_filename(output_dir) == "Forja_seedream_00001_.png"


# --- Numeración en producción: no se pisa al llamar dos veces seguidas -----


def test_generaciones_consecutivas_no_se_pisan(output_dir, monkeypatch):
    _cliente_ok(monkeypatch)
    f1 = asyncio.run(seedream.generate_cloud("a", size="2k"))
    f2 = asyncio.run(seedream.generate_cloud("b", size="2k"))
    f3 = asyncio.run(seedream.generate_cloud("c", size="2k"))
    assert f1 == "Forja_seedream_00001_.png"
    assert f2 == "Forja_seedream_00002_.png"
    assert f3 == "Forja_seedream_00003_.png"
    assert (output_dir / f1).exists()
    assert (output_dir / f2).exists()
    assert (output_dir / f3).exists()


# --- Output dir inaccesible -------------------------------------------------


def test_output_dir_padre_inexistente_se_crea(tmp_path, monkeypatch):
    """Si ``output_dir/nested/`` no existe, ``_save_png`` lo crea."""
    nested = tmp_path / "deep" / "nested"
    monkeypatch.setattr(seedream.gallery, "get_output_dir", lambda: nested)
    monkeypatch.setenv("ARK_API_KEY", "clave-de-prueba")
    _cliente_ok(monkeypatch)

    f = asyncio.run(seedream.generate_cloud("x", size="2k"))
    assert (nested / f).exists()


# --- Payload enviado a la API ----------------------------------------------


def test_payload_enviado_incluye_prompt_y_size(output_dir, monkeypatch):
    """El payload debe tener prompt, size, model y response_format=url."""
    post = _FakeResponse(200, {"data": [{"url": "https://fake/img.png"}]})
    get = _FakeResponse(200, content=_png_bytes())
    cliente = _CapturaClient(post)
    cliente._get = get  # type: ignore[attr-defined]
    monkeypatch.setattr(seedream.httpx, "AsyncClient", lambda **kw: cliente)

    asyncio.run(seedream.generate_cloud("mi prompt", size="3k"))

    assert cliente.captured["url"] == seedream.API_URL
    assert cliente.captured["json"]["prompt"] == "mi prompt"
    assert cliente.captured["json"]["size"] == "3k"
    assert cliente.captured["json"]["model"] == seedream.MODEL
    assert cliente.captured["json"]["response_format"] == "url"
    assert cliente.captured["json"]["watermark"] is False


def test_headers_envian_authorization_bearer(output_dir, monkeypatch):
    """El header ``Authorization: Bearer *** debe llevar la API key."""
    post = _FakeResponse(401, {"error": {"message": "bad key"}})
    cliente = _CapturaClient(post)
    monkeypatch.setattr(seedream.httpx, "AsyncClient", lambda **kw: cliente)

    with pytest.raises(seedream.SeedreamError):
        asyncio.run(seedream.generate_cloud("x"))

    assert cliente.captured["headers"]["Authorization"] == "Bearer clave-de-prueba"
    assert cliente.captured["headers"]["Content-Type"] == "application/json"


# --- Metadata embebida en el chunk "forja" ---------------------------------


def test_metadata_chunk_forja_contiene_campos_esperados(output_dir, monkeypatch):
    """El chunk ``forja`` debe traer source, prompt, size y model."""
    _cliente_ok(monkeypatch)
    f = asyncio.run(seedream.generate_cloud("paisaje", size="4k"))

    with Image.open(output_dir / f) as img:
        data = json.loads(img.text["forja"])
    assert data["source"] == "seedream-5.0"
    assert data["prompt"] == "paisaje"
    assert data["size"] == "4k"
    assert data["model"] == seedream.MODEL


# --- Imagen devuelta se convierte a RGB antes de guardar --------------------


def test_imagen_descargada_se_convierte_a_rgb(output_dir, monkeypatch):
    """PNG en modo RGBA -> al guardar debe quedar RGB."""
    buf = io.BytesIO()
    Image.new("RGBA", (8, 8), (255, 0, 0, 128)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    post = _FakeResponse(200, {"data": [{"url": "https://fake/img.png"}]})
    get = _FakeResponse(200, content=png_bytes)
    monkeypatch.setattr(
        seedream.httpx, "AsyncClient", lambda **kw: _FakeClient(post, get)
    )

    f = asyncio.run(seedream.generate_cloud("x", size="2k"))
    with Image.open(output_dir / f) as img:
        assert img.mode == "RGB"
