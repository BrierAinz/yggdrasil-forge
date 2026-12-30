"""Tests de F15: export de la galería como sitio estático."""

import json

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from app.services import gallery, static_gallery


@pytest.fixture
def fake_output(monkeypatch, tmp_path):
    """Directorio de salida temporal con 2 PNGs: uno con chunk forja, otro sin metadata."""
    out = tmp_path / "output"
    out.mkdir()

    info = PngInfo()
    # El prompt lleva markup malicioso a propósito: el index.html no debe
    # contenerlo sin escapar.
    info.add_text("forja", json.dumps({"prompt": "gato <script>alert(1)</script>"}))
    img1 = Image.new("RGB", (64, 64), color=(200, 40, 40))
    img1.save(out / "Forja_00001_.png", pnginfo=info)

    img2 = Image.new("RGB", (64, 64), color=(40, 200, 40))
    img2.save(out / "Forja_00002_.png")

    monkeypatch.setattr(gallery, "get_output_dir", lambda: out)
    return out


def test_export_copia_imagenes_thumbs_y_manifest(fake_output, tmp_path):
    dest = tmp_path / "export"
    result = static_gallery.build_static_gallery(dest=dest)

    assert result["images"] == 2
    assert result["skipped"] == 0
    assert (dest / "images" / "Forja_00001_.png").is_file()
    assert (dest / "images" / "Forja_00002_.png").is_file()
    assert (dest / "thumbs" / "Forja_00001_.jpg").is_file()
    assert (dest / "index.html").is_file()

    manifest = json.loads((dest / "metadata.json").read_text(encoding="utf-8"))
    assert manifest["count"] == 2
    por_nombre = {img["filename"]: img for img in manifest["images"]}
    assert por_nombre["Forja_00001_.png"]["params"]["prompt"].startswith("gato")
    assert por_nombre["Forja_00002_.png"]["params"] is None


def test_index_html_escapa_json_inline_y_title(fake_output, tmp_path):
    dest = tmp_path / "export"
    title = '<Forja & "Galería">'
    static_gallery.build_static_gallery(dest=dest, title=title)

    html_text = (dest / "index.html").read_text(encoding="utf-8")
    # El JSON embebido escapa "</" (rompería el <script> y habilitaría
    # inyección); el texto malicioso solo puede aparecer en su forma escapada.
    assert "alert(1)</script>" not in html_text
    assert "alert(1)<\\/script>" in html_text
    assert "<title>&lt;Forja &amp; &quot;Galería&quot;&gt;</title>" in html_text
    assert "<h1>&lt;Forja &amp; &quot;Galería&quot;&gt;</h1>" in html_text
    # El render del lado JS usa textContent (no innerHTML): verificado por diseño.


def test_dest_dentro_del_output_es_error(fake_output):
    with pytest.raises(static_gallery.ExportError):
        static_gallery.build_static_gallery(dest=fake_output / "sub")


def test_dest_con_nul_byte_es_error_no_valueerror(fake_output):
    """Path.resolve() explota con NUL y el router respondía 500 en vez de 400.

    Mismo caso corregido en gallery.resolve_image (e19a669) y
    sequences.resolve_video.
    """
    with pytest.raises(static_gallery.ExportError):
        static_gallery.build_static_gallery(dest="salida" + chr(0) + "mala")


def test_dest_con_nul_llega_como_400_por_http(fake_output):
    from fastapi.testclient import TestClient

    from app.main import app

    resp = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/images/export-static", json={"dest": "salida" + chr(0) + "mala"}
    )
    assert resp.status_code == 400, resp.text


def test_export_es_idempotente(fake_output, tmp_path):
    dest = tmp_path / "export"
    static_gallery.build_static_gallery(dest=dest)
    # Segundo export: no debe duplicar ni fallar por archivos existentes.
    result = static_gallery.build_static_gallery(dest=dest)
    assert result["images"] == 2
    assert len(list((dest / "images").iterdir())) == 2


def test_export_crea_destino_inexistente_y_respeta_thumbnail(fake_output, tmp_path):
    dest = tmp_path / "padre-inexistente" / "export"

    result = static_gallery.build_static_gallery(dest=dest, thumb_width=17, quality=63)

    assert result["dest"] == str(dest)
    assert result["size_bytes"] == sum(
        (fake_output / filename).stat().st_size
        for filename in ("Forja_00001_.png", "Forja_00002_.png")
    )
    with Image.open(dest / "thumbs" / "Forja_00001_.jpg") as thumb:
        assert thumb.format == "JPEG"
        assert thumb.size == (17, 17)


def test_export_salta_imagen_faltante_y_corrupta(fake_output, tmp_path, monkeypatch):
    corrupta = fake_output / "corrupta.png"
    corrupta.write_bytes(b"no es una imagen")
    entries = gallery.list_images(limit=100000)
    entries.append({
        "filename": "fantasma.png",
        "size_bytes": 123,
        "modified_iso": "2026-01-01T00:00:00+00:00",
    })
    monkeypatch.setattr(gallery, "list_images", lambda limit: entries)
    dest = tmp_path / "export"

    result = static_gallery.build_static_gallery(dest=dest)

    assert result["images"] == 2
    assert result["skipped"] == 2
    assert not (dest / "images" / "corrupta.png").exists()
    assert not (dest / "thumbs" / "corrupta.jpg").exists()


def test_export_sin_imagenes_genera_manifest_vacio(tmp_path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    monkeypatch.setattr(gallery, "get_output_dir", lambda: output)
    monkeypatch.setattr(gallery, "list_images", lambda limit: [])
    dest = tmp_path / "export"

    result = static_gallery.build_static_gallery(dest=dest)
    manifest = json.loads((dest / "metadata.json").read_text(encoding="utf-8"))

    assert result["images"] == 0
    assert result["skipped"] == 0
    assert result["size_bytes"] == 0
    assert manifest["count"] == 0
    assert manifest["images"] == []
