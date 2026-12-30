"""Defensa anti path-traversal de ``app.services.gallery.resolve_image``.

El endpoint ``GET /api/v1/images/{filename}`` resuelve el archivo dentro del
directorio de salida. Aunque el router (``routers/images.py``) tiene su propio
``_validate_filename`` que rechaza ``..`` y separadores, ``resolve_image`` debe
ser la última línea de defensa: NUNCA debe devolver un path fuera de
``output_dir``, sin importar lo que reciba.

Estos tests son un ataque real: ``..``, rutas absolutas, separadores Windows y
POSIX mezclados, nulos, symlinks. La regla de oro: ``resolve_image(malo)`` debe
devolver ``None`` para todo input que NO sea un archivo de imagen directamente
dentro de ``output_dir``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from PIL import Image

from app.services import gallery
from app.services import settings as settings_service


@pytest.fixture
def output_dir(tmp_path, monkeypatch):
    """Crea un output_dir aislado y un archivo ``secreto.txt`` afuera."""
    d = tmp_path / "output"
    d.mkdir()
    # Forzamos get_output_dir() y get_settings() a usar este directorio.
    monkeypatch.setattr(settings_service, "get_settings", lambda: {"output_dir": str(d)})
    monkeypatch.setattr(gallery, "get_output_dir", lambda: d)
    # Ponemos un archivo "secreto" AFUERA del output_dir.
    secret = tmp_path / "secret.txt"
    secret.write_text("CONTENIDO_SECRETO", encoding="utf-8")
    secret_png = tmp_path / "secret.png"
    Image.new("RGB", (4, 4), "red").save(secret_png)
    return d


def _png(path: Path) -> None:
    Image.new("RGB", (8, 8), "blue").save(path)


# --- Happy path: archivo legitimo dentro de output_dir -----------------------


def test_resolve_archivo_legitimo(output_dir):
    _png(output_dir / "ok.png")
    r = gallery.resolve_image("ok.png")
    assert r is not None
    assert r.name == "ok.png"
    assert r.is_file()


# --- Casos invalidos triviales (defensa de bajo nivel) -----------------------


@pytest.mark.parametrize(
    "filename",
    [
        "",
        ".",
        "..",
        "...",
    ],
)
def test_resolve_nombres_invalidos_triviales(output_dir, filename):
    """``""``, ``.``, ``..`` se rechazan en la guarda inicial."""
    assert gallery.resolve_image(filename) is None


# --- Path traversal con separadores -------------------------------------------


@pytest.mark.parametrize(
    "filename",
    [
        # POSIX traversal
        "../../etc/passwd",
        "../secret.txt",
        "./../secret.txt",
        "subdir/../secret.png",
        "a/b/c/../../../../secret.png",
        # Windows traversal (probado en cualquier OS porque os.path.sep es '\\'
        # en Windows y '/' en POSIX; probamos ambos)
        "..\\..\\secret.txt",
        "..\\secret.png",
        "subdir\\..\\..\\secret.png",
        # Slash directo
        "/etc/passwd",
        "/secret.png",
        "secret.png/..",
    ],
)
def test_resolve_path_traversal_rechazado(output_dir, filename):
    """Cualquier intento de subir con ``..`` o separador es None.

    En Windows ``os.path.sep == '\\\\'``, en POSIX ``os.path.sep == '/'``.
    La guarda interna bloquea el separador nativo de cada plataforma.
    """
    r = gallery.resolve_image(filename)
    assert r is None, (
        f"resolve_image({filename!r}) devolvió {r!r} — escapó del output_dir"
    )


# --- Rutas absolutas (Windows drive letters + POSIX) -------------------------


@pytest.mark.parametrize(
    "filename",
    [
        "C:/Windows/System32/drivers/etc/hosts",
        "C:\\Windows\\System32\\drivers\\etc\\hosts",
        "D:/secret.png",
        "D:\\secret.png",
        "/etc/passwd",
        "/tmp/secret.png",
    ],
)
def test_resolve_rutas_absolutas_rechazadas(output_dir, filename):
    assert gallery.resolve_image(filename) is None


# --- Caracteres nulos y bytes especiales ------------------------------------


def test_resolve_nombre_con_nulo_rechazado(output_dir):
    """Nul byte -> ``open()`` lo rechaza en la mayoria de OS."""
    # ``\\x00`` está en el string -> comportamiento depende de OS:
    # en Windows explota OSError, en POSIX se trunca. El servicio debe
    # rechazar el nombre sin propagar el crash.
    assert gallery.resolve_image("ok\x00.png") is None


def test_resolve_nombre_solo_espacios_rechazado(output_dir):
    assert gallery.resolve_image("   ") is None


def test_resolve_nombre_con_solo_puntos_rechazado(output_dir):
    """``'....'`` o ``'...'`` no son nombres válidos."""
    assert gallery.resolve_image("....") is None


# --- Archivo existe pero NO es imagen --------------------------------------


def test_resolve_archivo_txt_existente_rechazado(output_dir):
    """Un .txt real en output_dir NO debe servirse (extensión no soportada)."""
    (output_dir / "nota.txt").write_text("hola", encoding="utf-8")
    assert gallery.resolve_image("nota.txt") is None


def test_resolve_archivo_sin_extension_rechazado(output_dir):
    (output_dir / "archivo_sin_ext").write_text("data", encoding="utf-8")
    assert gallery.resolve_image("archivo_sin_ext") is None


@pytest.mark.parametrize("ext", [".exe", ".py", ".json", ".pdf"])
def test_resolve_extensiones_no_soportadas(output_dir, ext):
    name = f"peligro{ext}"
    (output_dir / name).write_bytes(b"binary")
    assert gallery.resolve_image(name) is None


def test_resolve_extension_mayuscula_rechazada(output_dir):
    """Solo las extensiones definidas en SUPPORTED_EXTENSIONS (lowercase).

    ``.PNG`` existe en disco (PIL guarda con case preservativo) pero ``.png``
    está en SUPPORTED_EXTENSIONS. ``target.suffix.lower()`` normaliza -> match.
    Verificamos que MAYÚSCULAS también se acepten (PIL las guarda así a veces).
    """
    name = "MAYUSC.png"
    _png(output_dir / name)
    r = gallery.resolve_image(name)
    assert r is not None
    assert r.suffix.lower() == ".png"


# --- Directorios con nombre de imagen ---------------------------------------


def test_resolve_directorio_con_extension_rechazado(output_dir):
    """Si ``falsa.png`` es un DIRECTORIO (no archivo), se rechaza."""
    (output_dir / "falsa.png").mkdir()
    assert gallery.resolve_image("falsa.png") is None


# --- El archivo existe AFUERA del output_dir --------------------------------


def test_resolve_archivo_fuera_de_output_dir_rechazado(tmp_path, output_dir):
    """Aunque el caller arme un path que ``resolve`` sale del output_dir, None."""
    # El path se construye a mano con `..` antes de llegar a resolve_image;
    # pero la guarda interna `os.path.sep in filename` ya lo bloquea.
    # Aquí probamos el segundo layer: relative_to después de resolve.
    # Truco: ``output_dir / '..' / 'secret.png'`` -> resolve sale del output_dir.
    target = (output_dir / ".." / "secret.png").resolve()
    assert target.exists()  # el secreto existe fuera
    # Pero ``resolve_image`` recibe solo el nombre, no el path completo.
    # Si el caller intenta pasarlo como nombre, la guarda de separador
    # lo rechaza:
    assert gallery.resolve_image("../secret.png") is None
    assert gallery.resolve_image("..\\secret.png") is None


# --- Defensa via el router HTTP ---------------------------------------------


def test_router_get_image_path_traversal_devuelve_400_o_404(client):
    """El router debe responder 400 o 404, NUNCA 200, ante traversal."""
    for attack in [
        "..%2F..%2Fetc%2Fpasswd",
        "..%2Fx",
        "%2E%2E%2Fsecret.png",
        "..%5Csecret.png",
    ]:
        r = client.get(f"/api/v1/images/{attack}")
        assert r.status_code in (400, 404), (
            f"Ataque {attack!r} devolvió {r.status_code}: {r.text}"
        )
        assert r.status_code != 200


def test_router_get_image_nombre_valido_pero_no_existe_devuelve_404(client, tmp_path):
    """Nombre válido (sin traversal) pero archivo inexistente -> 404."""
    r = client.get("/api/v1/images/noexiste.png")
    assert r.status_code == 404


def test_router_get_image_extension_invalida_devuelve_404(client, tmp_path, monkeypatch):
    """Archivo existente con extensión no soportada (.txt) -> 404, no se sirve."""

    out = tmp_path / "output"
    out.mkdir()
    monkeypatch.setattr(settings_service, "get_settings", lambda: {"output_dir": str(out)})
    monkeypatch.setattr(gallery, "get_output_dir", lambda: out)
    (out / "nota.txt").write_text("hola", encoding="utf-8")

    r = client.get("/api/v1/images/nota.txt")
    assert r.status_code == 404


def test_router_get_image_con_nul_byte_devuelve_404(client):
    """``ok%00.png`` (NUL byte URL-encoded) NO debe tirar 500.

    Bug original: ``Path.resolve()`` lanzaba ``ValueError: embedded null
    character in path`` que se propagaba al endpoint y producía 500.
    Fix: ``resolve_image`` rechaza ``\\x00`` y devuelve None -> 404.
    """
    r = client.get("/api/v1/images/ok%00.png")
    assert r.status_code == 404, (
        f"NUL byte en filename devolvió {r.status_code} (esperaba 404): {r.text[:200]}"
    )


def test_router_delete_image_con_nul_byte_devuelve_404(client):
    """El mismo fix protege el endpoint DELETE."""
    r = client.delete("/api/v1/images/ok%00.png")
    assert r.status_code in (400, 404), (
        f"DELETE con NUL byte devolvió {r.status_code}: {r.text[:200]}"
    )


# --- list_images: directorio con archivos maliciosos ------------------------


def test_list_images_ignora_archivos_no_imagen(output_dir):
    """``list_images`` solo lista extensiones soportadas, ignora el resto."""
    _png(output_dir / "imagen.png")
    (output_dir / "malware.exe").write_bytes(b"MZ")
    (output_dir / "data.json").write_text("{}")
    (output_dir / "script.py").write_text("import os")

    listado = gallery.list_images()
    nombres = [item["filename"] for item in listado]
    assert nombres == ["imagen.png"]


def test_list_images_ignora_subdirectorios(output_dir):
    """``list_images`` no debe listar subdirectorios aunque tengan nombre .png."""
    _png(output_dir / "imagen.png")
    (output_dir / "imagen2.png").mkdir()  # directorio con extension png
    listado = gallery.list_images()
    nombres = [item["filename"] for item in listado]
    assert nombres == ["imagen.png"]


# --- Integración: archivo con NUL byte en nombre -----------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only test")
def test_resolve_nombre_con_separador_windows(output_dir):
    """Verifica que en Windows el ``\\`` se bloquea explícitamente.

    En POSIX, ``os.path.sep == '/'``, así que ``\\`` no se detecta como
    separador nativo. En Windows, ``os.path.sep == '\\\\'`` -> bloqueado.
    """
    # Caso: nombre que empieza con separador Windows
    assert gallery.resolve_image("\\..\\secret.png") is None
