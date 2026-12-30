"""Tests dedicados al servicio ``app/services/model_manager.py``.

Aísla filesystem (tmp_path + monkeypatch de ``FORJA_COMFYUI_MODELS_DIR`` y
de la ruta de ``data/models.yaml``) y red (httpx mockeado). Cubre:

- ``_KNOWN_KINDS`` y ``_KIND_FOLDERS``
- ``start_download``: kind inválido, esquema no-HTTPS, derivación de
  filename, URL terminada en slash, registro en ``_DOWNLOADS`` y
  scheduling de la coroutine
- ``list_downloads`` y reset del store entre tests
- ``_run_download``: flujo OK (chunked, content-length, archivo final,
  registro en YAML), error de red (status='error', .part eliminado)
- ``_register_in_registry``: inserta entrada válida y suma a un YAML
  existente sin duplicar la lista ``models``
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import yaml

from app.services import model_manager


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_downloads():
    """Limpia el store global de descargas entre tests."""
    model_manager._DOWNLOADS.clear()
    yield
    model_manager._DOWNLOADS.clear()


@pytest.fixture
def isolated_models_dir(monkeypatch, tmp_path):
    """Redirige ``_models_dir()`` a un tmp_path y crea los subdirs."""
    base = tmp_path / "comfyui_models"
    base.mkdir()
    monkeypatch.setenv("FORJA_COMFYUI_MODELS_DIR", str(base))
    return base


@pytest.fixture
def isolated_models_yaml(monkeypatch, tmp_path):
    """Redirige ``_models_yaml_path()`` a un tmp_path.

    Stub del método que calcula la ruta para no depender del layout
    del repo (parents[3]).
    """
    fake_yaml = tmp_path / "data" / "models.yaml"
    fake_yaml.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        model_manager, "_models_yaml_path", lambda: fake_yaml
    )
    return fake_yaml


@pytest.fixture
def fixed_family(monkeypatch):
    """Stub de ``detectar_familia`` para no leer headers safetensors."""
    monkeypatch.setattr(
        model_manager, "detectar_familia", lambda path: "sdxl"
    )


# ---------------------------------------------------------------------------
# Constantes / helpers públicos
# ---------------------------------------------------------------------------


def test_known_kinds_contiene_los_cuatro_tipos_esperados():
    assert model_manager._KNOWN_KINDS == {"checkpoint", "lora", "vae", "controlnet"}


def test_kind_folders_mapea_cada_kind_a_subcarpeta_consistente():
    assert model_manager._KIND_FOLDERS == {
        "checkpoint": "checkpoints",
        "lora": "loras",
        "vae": "vae",
        "controlnet": "controlnet",
    }
    # Y todos los kinds del set están en el mapping (consistencia interna).
    assert model_manager._KNOWN_KINDS <= model_manager._KIND_FOLDERS.keys()


def test_models_dir_usa_env_var(monkeypatch, tmp_path):
    target = tmp_path / "custom_models"
    monkeypatch.setenv("FORJA_COMFYUI_MODELS_DIR", str(target))
    assert model_manager._models_dir() == target


def test_models_dir_usa_default_si_no_hay_env(monkeypatch):
    monkeypatch.delenv("FORJA_COMFYUI_MODELS_DIR", raising=False)
    # No pisamos: el default es una ruta absoluta en disco. Solo importa
    # que NO esté vacío y sea Path.
    assert isinstance(model_manager._models_dir(), Path)


# ---------------------------------------------------------------------------
# start_download: validación
# ---------------------------------------------------------------------------


def test_start_download_rechaza_kind_desconocido(isolated_models_dir):
    with pytest.raises(ValueError, match="kind must be one of"):
        asyncio.run(
            model_manager.start_download(
                "https://example.com/model.safetensors", kind="bogus"
            )
        )


def test_start_download_rechaza_url_sin_https(isolated_models_dir):
    with pytest.raises(ValueError, match="url must use HTTPS"):
        asyncio.run(
            model_manager.start_download(
                "http://example.com/model.safetensors", kind="lora"
            )
        )


def test_start_download_deriva_filename_del_ultimo_segmento_de_url(
    monkeypatch, isolated_models_dir
):
    # ``rstrip('/').split('/')[-1]`` siempre devuelve algo no vacío para
    # URLs que pasan el filtro HTTPS (al menos queda ``"https:"``), por
    # lo que la rama defensiva ``could not derive filename`` es
    # inalcanzable. Documentamos el comportamiento observable: se toma el
    # último segmento, sin importar los slashes finales.
    async def _noop(*args, **kwargs):
        return None
    monkeypatch.setattr(model_manager, "_run_download", _noop)

    r_trailing = asyncio.run(
        model_manager.start_download("https://example.com/", kind="lora")
    )
    r_no_trailing = asyncio.run(
        model_manager.start_download("https://example.com", kind="lora")
    )
    r_path = asyncio.run(
        model_manager.start_download(
            "https://example.com/a/b/foo.safetensors", kind="lora"
        )
    )

    # La rama defensiva de la rama URL-trimed NO se dispara: el último
    # segmento tras rstrip('/') siempre es no vacío si la URL empieza
    # con https.
    assert r_trailing["filename"] == "example.com"
    assert r_no_trailing["filename"] == "example.com"
    assert r_path["filename"] == "foo.safetensors"


# ---------------------------------------------------------------------------
# start_download: scheduling + record
# ---------------------------------------------------------------------------


def test_start_download_deriva_filename_de_la_url(
    monkeypatch, isolated_models_dir
):
    # Stub del background task como coroutine trivial; el Task creado
    # por asyncio.create_task termina al primer await (None).
    async def _noop(*args, **kwargs):
        return None
    monkeypatch.setattr(model_manager, "_run_download", _noop)

    record = asyncio.run(
        model_manager.start_download(
            "https://example.com/path/foo.safetensors", kind="lora"
        )
    )

    assert record["filename"] == "foo.safetensors"
    assert record["kind"] == "lora"
    assert record["status"] == "downloading"
    assert record["downloaded_bytes"] == 0
    assert record["total_bytes"] is None
    assert record["error"] is None
    # download_id es un hex de 8 chars.
    assert len(record["download_id"]) == 8
    int(record["download_id"], 16)  # debe parsear como hex


def test_start_download_respeta_filename_explicito(
    monkeypatch, isolated_models_dir
):
    async def _noop(*args, **kwargs):
        return None
    monkeypatch.setattr(model_manager, "_run_download", _noop)

    record = asyncio.run(
        model_manager.start_download(
            "https://example.com/path/foo.safetensors",
            kind="checkpoint",
            filename="renombrado.safetensors",
        )
    )

    assert record["filename"] == "renombrado.safetensors"


def test_start_download_registra_en_DOWNLOADs_y_schedulda_task(
    monkeypatch, isolated_models_dir
):
    async def _noop(*args, **kwargs):
        return None
    monkeypatch.setattr(model_manager, "_run_download", _noop)
    fake_create = MagicMock(return_value=MagicMock(name="task"))
    monkeypatch.setattr(model_manager.asyncio, "create_task", fake_create)

    record = asyncio.run(
        model_manager.start_download(
            "https://example.com/foo.safetensors", kind="lora"
        )
    )

    # El record quedó en el store global.
    assert model_manager._DOWNLOADS[record["download_id"]] is record
    # Y se programó el background task exactamente una vez.
    fake_create.assert_called_once()
    # Drenamos la coroutine que ``fake_create`` descartó para no dejar
    # warnings de ``coroutine never awaited``.
    coroutine_arg = fake_create.call_args[0][0]
    coroutine_arg.close()


# ---------------------------------------------------------------------------
# list_downloads
# ---------------------------------------------------------------------------


def test_list_downloads_vacio_sin_descargas():
    assert model_manager.list_downloads() == []


def test_list_downloads_devuelve_todas_las_registradas(
    monkeypatch, isolated_models_dir
):
    # Stub que retorna una coroutine trivial; ``asyncio.create_task`` real
    # la schedule y completa inmediatamente, sin coroutines pendientes.
    async def _noop(*args, **kwargs):
        return None
    monkeypatch.setattr(model_manager, "_run_download", _noop)

    asyncio.run(
        model_manager.start_download("https://e.com/a.safetensors", kind="lora")
    )
    asyncio.run(
        model_manager.start_download("https://e.com/b.safetensors", kind="vae")
    )

    downloads = model_manager.list_downloads()

    assert len(downloads) == 2
    kinds = {d["kind"] for d in downloads}
    assert kinds == {"lora", "vae"}


# ---------------------------------------------------------------------------
# _run_download: flujo OK
# ---------------------------------------------------------------------------


def _mock_stream_response(chunks: list[bytes], content_length: int | None):
    """Construye un fake response async-context-manager estilo httpx."""
    response = MagicMock()
    response.__aenter__ = AsyncMock(return_value=response)
    response.__aexit__ = AsyncMock(return_value=None)
    response.raise_for_status = MagicMock()
    if content_length is None:
        response.headers.get = MagicMock(return_value=None)
    else:
        response.headers.get = MagicMock(return_value=str(content_length))

    async def _aiter_bytes(chunk_size: int):
        for chunk in chunks:
            yield chunk

    response.aiter_bytes = _aiter_bytes
    return response


def test_run_download_escribe_archivo_y_registra(
    monkeypatch, tmp_path,
    isolated_models_dir, isolated_models_yaml, fixed_family,
):
    chunks = [b"hello ", b"world"]
    fake_response = _mock_stream_response(chunks, content_length=len(b"".join(chunks)))
    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.stream = MagicMock(return_value=fake_response)
    monkeypatch.setattr(
        model_manager.httpx, "AsyncClient", lambda **kw: fake_client
    )

    # Pre-registramos un download_id para que _run_download encuentre el record.
    download_id = "deadbeef"
    model_manager._DOWNLOADS[download_id] = {
        "download_id": download_id,
        "filename": "model.safetensors",
        "kind": "lora",
        "status": "downloading",
        "total_bytes": None,
        "downloaded_bytes": 0,
        "error": None,
    }

    asyncio.run(
        model_manager._run_download(
            download_id,
            "https://e.com/model.safetensors",
            "lora",
            "model.safetensors",
        )
    )

    final = isolated_models_dir / "loras" / "model.safetensors"
    part = isolated_models_dir / "loras" / "model.safetensors.part"
    assert final.exists()
    assert not part.exists()
    assert final.read_bytes() == b"hello world"

    record = model_manager._DOWNLOADS[download_id]
    assert record["status"] == "completed"
    assert record["downloaded_bytes"] == len(b"hello world")
    assert record["total_bytes"] == len(b"hello world")

    # Y el YAML de modelos tiene la entrada.
    assert isolated_models_yaml.exists()
    data = yaml.safe_load(isolated_models_yaml.read_text(encoding="utf-8"))
    assert "models" in data
    names = [m["name"] for m in data["models"]]
    assert "model" in names
    entry = next(m for m in data["models"] if m["name"] == "model")
    assert entry["kind"] == "lora"
    assert entry["path"] == "loras/model.safetensors"
    assert entry["quantization"] == "FP16"
    assert entry["vram_min_gb"] >= 4.0
    assert "descargado" in entry["tags"]


def test_run_download_sin_content_length_total_bytes_queda_none(
    monkeypatch, isolated_models_dir, isolated_models_yaml, fixed_family,
):
    fake_response = _mock_stream_response([b"abcd"], content_length=None)
    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.stream = MagicMock(return_value=fake_response)
    monkeypatch.setattr(
        model_manager.httpx, "AsyncClient", lambda **kw: fake_client
    )

    download_id = "abcdef01"
    model_manager._DOWNLOADS[download_id] = {
        "download_id": download_id,
        "filename": "x.safetensors",
        "kind": "checkpoint",
        "status": "downloading",
        "total_bytes": None,
        "downloaded_bytes": 0,
        "error": None,
    }

    asyncio.run(
        model_manager._run_download(
            download_id, "https://e.com/x.safetensors",
            "checkpoint", "x.safetensors",
        )
    )

    record = model_manager._DOWNLOADS[download_id]
    assert record["status"] == "completed"
    assert record["total_bytes"] is None
    assert record["downloaded_bytes"] == 4


# ---------------------------------------------------------------------------
# _run_download: error path
# ---------------------------------------------------------------------------


def test_run_download_en_error_limpia_part_y_marca_status(
    monkeypatch, isolated_models_dir, isolated_models_yaml, fixed_family,
):
    # ``client.stream(...)`` lanza HTTPStatusError directamente (sin entrar
    # al async-with interno). ``client.stream`` es awaited: lo modelamos
    # como AsyncMock que al await devuelve un Mock que al ``__aenter__``
    # lanza la excepción.
    boom = httpx.HTTPStatusError("404", request=MagicMock(), response=MagicMock())

    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.stream = MagicMock(side_effect=boom)
    monkeypatch.setattr(
        model_manager.httpx, "AsyncClient", lambda **kw: fake_client
    )

    download_id = "error0001"
    model_manager._DOWNLOADS[download_id] = {
        "download_id": download_id,
        "filename": "broken.safetensors",
        "kind": "lora",
        "status": "downloading",
        "total_bytes": None,
        "downloaded_bytes": 0,
        "error": None,
    }

    asyncio.run(
        model_manager._run_download(
            download_id, "https://e.com/broken.safetensors",
            "lora", "broken.safetensors",
        )
    )

    record = model_manager._DOWNLOADS[download_id]
    assert record["status"] == "error"
    assert record["error"]  # no quedó vacío
    # No hay .part ni archivo final en disco.
    assert not (isolated_models_dir / "loras" / "broken.safetensors").exists()
    assert not (isolated_models_dir / "loras" / "broken.safetensors.part").exists()


def test_run_download_si_falla_tras_escribir_parcial_borra_part(
    monkeypatch, isolated_models_dir, isolated_models_yaml, fixed_family,
):
    # Stream que entrega un chunk y luego rompe.
    fake_response = MagicMock()
    fake_response.__aenter__ = AsyncMock(return_value=fake_response)
    fake_response.__aexit__ = AsyncMock(return_value=None)
    fake_response.raise_for_status = MagicMock()
    fake_response.headers.get = MagicMock(return_value=None)

    async def _aiter_partial(chunk_size: int):
        yield b"chunk1"
        raise httpx.RemoteProtocolError("stream roto")

    fake_response.aiter_bytes = _aiter_partial
    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.stream = MagicMock(return_value=fake_response)
    monkeypatch.setattr(
        model_manager.httpx, "AsyncClient", lambda **kw: fake_client
    )

    download_id = "partial01"
    model_manager._DOWNLOADS[download_id] = {
        "download_id": download_id,
        "filename": "p.safetensors",
        "kind": "checkpoint",
        "status": "downloading",
        "total_bytes": None,
        "downloaded_bytes": 0,
        "error": None,
    }

    asyncio.run(
        model_manager._run_download(
            download_id, "https://e.com/p.safetensors",
            "checkpoint", "p.safetensors",
        )
    )

    record = model_manager._DOWNLOADS[download_id]
    assert record["status"] == "error"
    assert "stream roto" in record["error"]
    # El .part escrito parcialmente fue borrado por el except.
    assert not (isolated_models_dir / "checkpoints" / "p.safetensors.part").exists()


# ---------------------------------------------------------------------------
# _register_in_registry: robustez del YAML
# ---------------------------------------------------------------------------


def test_register_in_registry_crea_yaml_si_no_existe(
    isolated_models_dir, isolated_models_yaml, fixed_family,
):
    assert not isolated_models_yaml.exists()

    model_manager._register_in_registry("nuevo.safetensors", "checkpoint", 5_000_000_000)

    assert isolated_models_yaml.exists()
    data = yaml.safe_load(isolated_models_yaml.read_text(encoding="utf-8"))
    assert isinstance(data["models"], list)
    assert len(data["models"]) == 1
    entry = data["models"][0]
    assert entry["name"] == "nuevo"
    assert entry["kind"] == "checkpoint"
    assert entry["path"] == "checkpoints/nuevo.safetensors"
    assert entry["family"] == "sdxl"
    assert entry["quantization"] == "FP16"
    assert entry["vram_min_gb"] >= 4.0


def test_register_in_registry_suma_a_lista_existente(
    isolated_models_dir, isolated_models_yaml, fixed_family,
):
    # Sembramos un YAML con un modelo previo.
    pre_existente = {
        "models": [
            {
                "name": "viejo",
                "kind": "checkpoint",
                "path": "checkpoints/viejo.safetensors",
                "family": "sdxl",
                "quantization": "FP16",
                "vram_min_gb": 6.0,
                "tags": [],
            }
        ]
    }
    isolated_models_yaml.write_text(
        yaml.safe_dump(pre_existente, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    model_manager._register_in_registry("nuevo.safetensors", "lora", 2_000_000_000)

    data = yaml.safe_load(isolated_models_yaml.read_text(encoding="utf-8"))
    assert [m["name"] for m in data["models"]] == ["viejo", "nuevo"]
    # El previo mantiene sus campos intactos.
    assert data["models"][0]["vram_min_gb"] == 6.0


def test_register_in_registry_repara_yaml_sin_lista_models(
    isolated_models_dir, isolated_models_yaml, fixed_family,
):
    # YAML malformado (sin la clave 'models') debe normalizarse, no crashear.
    isolated_models_yaml.write_text(
        yaml.safe_dump({"otro_campo": 42}, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    model_manager._register_in_registry("x.safetensors", "vae", 1_000_000_000)

    data = yaml.safe_load(isolated_models_yaml.read_text(encoding="utf-8"))
    assert data["otro_campo"] == 42  # se preserva lo demás
    assert isinstance(data["models"], list)
    assert len(data["models"]) == 1


def test_register_in_registry_si_models_no_es_lista_lo_reemplaza(
    isolated_models_dir, isolated_models_yaml, fixed_family,
):
    # YAML corrupto donde 'models' es un dict en vez de lista. Debe
    # normalizarse para no romper el dump siguiente.
    isolated_models_yaml.write_text(
        yaml.safe_dump({"models": {"unexpected": "shape"}}, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    model_manager._register_in_registry("x.safetensors", "vae", 1_000_000_000)

    data = yaml.safe_load(isolated_models_yaml.read_text(encoding="utf-8"))
    assert isinstance(data["models"], list)
    assert len(data["models"]) == 1


def test_register_in_registry_vram_min_tiene_piso_de_4gb(
    isolated_models_dir, isolated_models_yaml, fixed_family,
):
    # size_bytes muy chico (1 MB) → 1e-3 GB, el piso max(4.0, ...) gana.
    model_manager._register_in_registry("tiny.safetensors", "lora", 1_000_000)

    data = yaml.safe_load(isolated_models_yaml.read_text(encoding="utf-8"))
    assert data["models"][0]["vram_min_gb"] == 4.0
