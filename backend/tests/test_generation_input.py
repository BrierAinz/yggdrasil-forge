"""Tests de borde HTTP para los endpoints ``Form()``/``File()`` de ``generation``.

Cubre el parsing custom donde Pydantic no llega:
    - ``_parse_loras_form``: JSON vs CSV, strength invalido, valores no finitos.
    - Validaciones manuales en el router (``clip_skip``, ``denoise``).
    - Validaciones de FastAPI/Form para tipos nativos (``steps``, ``cfg``, ``seed``).
    - Path-traversal y nombres raros en ``upload_control`` / ``img2img`` / ``inpaint``.

Los endpoints de generacion (POST /generate) usan JSON y Pydantic BaseModel;
la cobertura negativa (priority invalido, controls > 4) vive en ``test_controlnet``
y ``test_generation_errors``. Acá nos concentramos en el camino multipart/Form
donde la entrada es string crudo.
"""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient


# --- Mocks minimos (no tocan red ni disco) ---------------------------------


class _StubUploadClient:
    """``ComfyUIClient()`` fake: solo expone ``upload_image``."""

    def __init__(self, *, raise_unavailable: bool = False) -> None:
        self._raise_unavailable = raise_unavailable
        self.calls: list[tuple[bytes, str]] = []

    async def upload_image(self, image_bytes: bytes, filename: str) -> str:
        self.calls.append((image_bytes, filename))
        if self._raise_unavailable:
            from app.services.comfyui_client import ComfyUIUnavailable
            raise ComfyUIUnavailable("ComfyUI no responde")
        return "stub.png"


class _StubEngine:
    """Captura kwargs de las llamadas al engine para asercion en tests felices."""

    def __init__(self) -> None:
        self.img2img_calls: list[dict] = []
        self.inpaint_calls: list[dict] = []

    async def generate_img2img(self, **kwargs) -> str:
        self.img2img_calls.append(kwargs)
        return "pid-img2img"

    async def generate_inpaint(self, **kwargs) -> str:
        self.inpaint_calls.append(kwargs)
        return "pid-inpaint"


@pytest.fixture
def stubbed(monkeypatch):
    """Reemplaza ``ComfyUIClient`` y ``engine`` en el modulo del router."""
    from app.routers import generation as generation_router

    upload = _StubUploadClient()
    engine = _StubEngine()

    monkeypatch.setattr(generation_router, "ComfyUIClient", lambda: upload)
    monkeypatch.setattr(generation_router, "engine", engine)

    return {"upload": upload, "engine": engine}


def _png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\nfake-bytes"


def _img_field(filename: str = "a.png", payload: bytes | None = None) -> tuple:
    return ("image", (filename, io.BytesIO(payload if payload is not None else _png_bytes()), "image/png"))


def _mask_field(filename: str = "m.png") -> tuple:
    return ("mask", (filename, io.BytesIO(_png_bytes()), "image/png"))


# --- _parse_loras_form: shapes validos --------------------------------------


def test_parse_loras_csv_single_name_only(stubbed, client: TestClient):
    """CSV sin strength -> solo ``name``."""
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "loras": "my_lora"},
        files=[_img_field()],
    )
    assert response.status_code == 202, response.text
    assert stubbed["engine"].img2img_calls[-1]["loras"] == [{"name": "my_lora"}]


def test_parse_loras_csv_multiple_with_strength(stubbed, client: TestClient):
    """CSV multiple ``name:strength`` parsea cada par."""
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "loras": "a:0.7,b:1.2,c:0.0"},
        files=[_img_field()],
    )
    assert response.status_code == 202, response.text
    parsed = stubbed["engine"].img2img_calls[-1]["loras"]
    assert parsed == [
        {"name": "a", "strength": 0.7},
        {"name": "b", "strength": 1.2},
        {"name": "c", "strength": 0.0},
    ]


def test_parse_loras_csv_handles_extra_colons(stubbed, client: TestClient):
    """``a:1:2`` -> ``split(':', 1)`` deja strength como ``"1:2"``, que falla
    como float y cae a ``{"name": "a"}``. Ancla la semantica actual: solo el
    primer ``:`` separa nombre de strength; el resto se descarta silenciosamente.
    """
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "loras": "a:1:2"},
        files=[_img_field()],
    )
    assert response.status_code == 202, response.text
    assert stubbed["engine"].img2img_calls[-1]["loras"] == [{"name": "a"}]


def test_parse_loras_csv_skips_empty_segments(stubbed, client: TestClient):
    """``a,,b`` -> los chunks vacios se ignoran."""
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "loras": "a,,b"},
        files=[_img_field()],
    )
    assert response.status_code == 202, response.text
    assert stubbed["engine"].img2img_calls[-1]["loras"] == [
        {"name": "a"},
        {"name": "b"},
    ]


def test_parse_loras_empty_string_returns_none(stubbed, client: TestClient):
    """``loras=''`` o solo whitespace -> el engine recibe ``None``."""
    for value in ("", "   "):
        response = client.post(
            "/api/v1/generate/img2img",
            data={"prompt": "x", "loras": value},
            files=[_img_field()],
        )
        assert response.status_code == 202, response.text
    assert stubbed["engine"].img2img_calls[-1]["loras"] is None


def test_parse_loras_json_valid(stubbed, client: TestClient):
    """JSON valido con lista de dicts -> pasa tal cual."""
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "loras": '[{"name": "a", "strength": 0.5}]'},
        files=[_img_field()],
    )
    assert response.status_code == 202, response.text
    assert stubbed["engine"].img2img_calls[-1]["loras"] == [
        {"name": "a", "strength": 0.5}
    ]


def test_parse_loras_json_filters_items_without_name(stubbed, client: TestClient):
    """JSON valido pero items sin ``name`` -> se filtran silenciosamente,
    resultando en lista vacia -> engine recibe ``None`` (por el ``or None``).
    """
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "loras": '[{"foo": "bar"}, {"strength": 1.0}]'},
        files=[_img_field()],
    )
    assert response.status_code == 202, response.text
    assert stubbed["engine"].img2img_calls[-1]["loras"] is None


# --- _parse_loras_form: bug de inf/nan --------------------------------------


@pytest.mark.parametrize("bad_strength", ["inf", "-inf", "nan", "INF", "Infinity", "1e400"])
def test_parse_loras_non_finite_strength_is_rejected(
    stubbed, client: TestClient, bad_strength: str
):
    """Strength infinito o NaN rompe ``json.dumps(allow_nan=False)`` en httpx
    y produce 500 sin control. Debe rechazarse con 422 explicito.

    ``1e400`` desborda a ``inf`` via ``float()`` y se detecta por ``math.isfinite``.
    """
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "loras": f"a:{bad_strength}"},
        files=[_img_field()],
    )
    assert response.status_code == 422, response.text
    detail = response.json().get("detail", "")
    assert "loras" in str(detail).lower() or "strength" in str(detail).lower()
    # El engine no debe haber sido invocado: el router corta antes.
    assert stubbed["engine"].img2img_calls == []


@pytest.mark.parametrize("bad_strength", ['"inf"', '"-inf"', '"nan"', '"Infinity"', '"NaN"'])
def test_parse_loras_non_finite_strength_in_json_is_rejected(
    stubbed, client: TestClient, bad_strength: str
):
    """Mismo bug via JSON: ``strength: "inf"`` (string) debe rechazarse con 422.

    Strength numerico JSON como ``Infinity`` no es JSON valido (json.loads lo
    rechaza), asi que el caller solo lo puede mandar como string entre comillas.
    """
    payload = f'[{{"name": "a", "strength": {bad_strength}}}]'
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "loras": payload},
        files=[_img_field()],
    )
    assert response.status_code == 422, response.text
    detail = str(response.json().get("detail"))
    assert "loras" in detail.lower() or "strength" in detail.lower()
    assert stubbed["engine"].img2img_calls == []


def test_parse_loras_unparseable_strength_in_json_degrades_to_name_only(
    stubbed, client: TestClient
):
    """JSON con ``strength: ""`` o no numerico -> degrada a ``{name}`` (no 500)."""
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "loras": '[{"name": "a", "strength": ""}]'},
        files=[_img_field()],
    )
    assert response.status_code == 202, response.text
    assert stubbed["engine"].img2img_calls[-1]["loras"] == [{"name": "a"}]


def test_parse_loras_non_finite_rejected_in_inpaint_too(
    stubbed, client: TestClient
):
    """El bug tambien existe en /inpaint: misma validacion."""
    response = client.post(
        "/api/v1/generate/inpaint",
        data={"prompt": "x", "loras": "a:inf"},
        files=[_img_field(), _mask_field()],
    )
    assert response.status_code == 422, response.text
    assert stubbed["engine"].inpaint_calls == []


# --- denoise / clip_skip (validacion manual del router) --------------------


@pytest.mark.parametrize("bad_denoise", ["0.0", "-0.1", "0.049", "1.01", "1.5", "2"])
def test_img2img_denoise_out_of_range(stubbed, client: TestClient, bad_denoise: str):
    """denoise debe estar en [0.05, 1.0]; cualquier valor fuera -> 422."""
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "denoise": bad_denoise},
        files=[_img_field()],
    )
    assert response.status_code == 422, response.text
    assert "denoise" in response.text
    assert stubbed["engine"].img2img_calls == []


@pytest.mark.parametrize("bad_denoise", ["0.0", "1.01"])
def test_inpaint_denoise_out_of_range(stubbed, client: TestClient, bad_denoise: str):
    """Mismo check en /inpaint (defaults distintos, validacion igual)."""
    response = client.post(
        "/api/v1/generate/inpaint",
        data={"prompt": "x", "denoise": bad_denoise},
        files=[_img_field(), _mask_field()],
    )
    assert response.status_code == 422, response.text
    assert stubbed["engine"].inpaint_calls == []


@pytest.mark.parametrize("bad_clip", ["0", "-1", "13", "999"])
def test_img2img_clip_skip_out_of_range(stubbed, client: TestClient, bad_clip: str):
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "x", "clip_skip": bad_clip},
        files=[_img_field()],
    )
    assert response.status_code == 422, response.text
    assert "clip_skip" in response.text
    assert stubbed["engine"].img2img_calls == []


def test_img2img_clip_skip_boundary_values_accepted(stubbed, client: TestClient):
    """Los extremos 1 y 12 son validos."""
    for clip in ("1", "12"):
        response = client.post(
            "/api/v1/generate/img2img",
            data={"prompt": "x", "clip_skip": clip},
            files=[_img_field()],
        )
        assert response.status_code == 202, response.text


# --- Form() tipos nativos: pasos/cfg/seed invalidos -------------------------


@pytest.mark.parametrize(
    "field,bad_value,expected_type",
    [
        ("steps", "abc", "int_parsing"),
        ("steps", "1.5", "int_parsing"),
        ("cfg", "xyz", "float_parsing"),
        ("seed", "forty-two", "int_parsing"),
    ],
)
def test_img2img_rejects_non_numeric_native_form_fields(
    stubbed, client: TestClient, field: str, bad_value: str, expected_type: str
):
    """FastAPI debe rechazar tipos no parseables ANTES de tocar el router."""
    payload = {"prompt": "x", field: bad_value}
    response = client.post(
        "/api/v1/generate/img2img",
        data=payload,
        files=[_img_field()],
    )
    assert response.status_code == 422, response.text
    body = response.json()
    # El detail debe nombrar el campo ofensor.
    detail_blob = str(body.get("detail"))
    assert field in detail_blob
    # Y el tipo de error debe ser el esperado (no uno custom nuestro).
    assert expected_type in detail_blob


# --- Upload control: filename extension y path-traversal --------------------


def test_upload_control_extension_outside_whitelist_is_png(
    stubbed, client: TestClient
):
    """Si la extension no esta en el whitelist, el archivo se sube como .png."""
    response = client.post(
        "/api/v1/generate/upload-control",
        files={"image": ("evil.exe", io.BytesIO(b"fake"), "application/octet-stream")},
    )
    assert response.status_code == 202, response.text
    sent_filename = stubbed["upload"].calls[-1][1]
    assert sent_filename.endswith(".png")
    # No debe contener la extension original.
    assert ".exe" not in sent_filename


def test_upload_control_path_traversal_in_filename_is_ignored(
    stubbed, client: TestClient
):
    """``../../etc/passwd.png``: ``Path.suffix`` devuelve ``.png`` por estar al
    final, asi que termina como ``<uuid>.png``. El nombre NO debe contener
    barras ni ``..`` (eso lo garantiza el ``uuid4().hex``).
    """
    response = client.post(
        "/api/v1/generate/upload-control",
        files={"image": ("../../etc/passwd.png", io.BytesIO(b"fake"), "image/png")},
    )
    assert response.status_code == 202, response.text
    sent_filename = stubbed["upload"].calls[-1][1]
    assert "/" not in sent_filename
    assert "\\" not in sent_filename
    assert ".." not in sent_filename


@pytest.mark.parametrize("ext", [".jpg", ".jpeg", ".webp", ".gif"])
def test_upload_control_accepts_all_whitelisted_extensions(
    stubbed, client: TestClient, ext: str
):
    """Verifica que las cuatro extensiones whitelisted se preservan."""
    response = client.post(
        "/api/v1/generate/upload-control",
        files={"image": (f"ref{ext}", io.BytesIO(b"fake"), "image/png")},
    )
    assert response.status_code == 202, response.text
    sent_filename = stubbed["upload"].calls[-1][1]
    assert sent_filename.lower().endswith(ext.lower())


def test_upload_control_503_when_comfyui_down(client: TestClient, monkeypatch):
    """Si ComfyUI no responde, /upload-control debe responder 503."""
    from app.routers import generation as generation_router

    fake = _StubUploadClient(raise_unavailable=True)
    monkeypatch.setattr(generation_router, "ComfyUIClient", lambda: fake)

    response = client.post(
        "/api/v1/generate/upload-control",
        files={"image": ("ref.png", io.BytesIO(b"fake"), "image/png")},
    )
    assert response.status_code == 503
    assert "ComfyUI" in response.json()["detail"]


# --- Content-type / multipart faltante --------------------------------------


def test_img2img_with_json_content_type_returns_422(client: TestClient):
    """Si el cliente envia ``Content-Type: application/json`` a un endpoint
    multipart, FastAPI debe responder 422 con detalle de campos faltantes.
    """
    response = client.post("/api/v1/generate/img2img", json={"prompt": "x"})
    assert response.status_code == 422, response.text
    body = response.json()
    detail_blob = str(body.get("detail"))
    assert "image" in detail_blob
    assert "prompt" in detail_blob


def test_inpaint_missing_mask_returns_422(client: TestClient):
    """Inpaint requiere ``image`` Y ``mask``; enviar solo uno -> 422."""
    response = client.post(
        "/api/v1/generate/inpaint",
        data={"prompt": "x"},
        files=[_img_field()],  # sin mask
    )
    assert response.status_code == 422, response.text
    assert "mask" in str(response.json().get("detail"))


# --- Happy paths finales (anclan que los mocks funcionan) -------------------


def test_img2img_happy_path(stubbed, client: TestClient):
    response = client.post(
        "/api/v1/generate/img2img",
        data={"prompt": "hello", "steps": "20", "cfg": "6.5", "seed": "42"},
        files=[_img_field()],
    )
    assert response.status_code == 202, response.text
    assert response.json() == {"prompt_id": "pid-img2img"}
    call = stubbed["engine"].img2img_calls[-1]
    assert call["prompt"] == "hello"
    assert call["steps"] == 20
    assert call["cfg"] == 6.5
    assert call["seed"] == 42


def test_inpaint_happy_path(stubbed, client: TestClient):
    response = client.post(
        "/api/v1/generate/inpaint",
        data={"prompt": "fix"},
        files=[_img_field("photo.png"), _mask_field("m.png")],
    )
    assert response.status_code == 202, response.text
    assert response.json() == {"prompt_id": "pid-inpaint"}
    assert stubbed["upload"].calls  # image + mask subidos
    assert len(stubbed["upload"].calls) == 2
