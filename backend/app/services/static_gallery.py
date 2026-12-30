"""Export de la galería como sitio estático compartible sin backend.

Genera una carpeta autocontenida con las imágenes originales, thumbnails
JPEG, un ``metadata.json`` con los parámetros de generación y un
``index.html`` (SPA vanilla, sin dependencias externas) que funciona tanto
servida por HTTP como abierta con ``file://`` (los datos también quedan
embebidos inline en ``window.__GALLERY_DATA__``).
"""

from __future__ import annotations

import html
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image

from app.persistence.atomic import atomic_write_text
from app.services import gallery
from app.services.image_metadata import extraer_metadata


class ExportError(Exception):
    """Error de validación del destino del export."""


def _resolver_destino(dest: str | Path | None, output_dir: Path) -> Path:
    """Resuelve la carpeta de destino y valida que no esté dentro del output."""
    if dest is None:
        dest_path = Path(__file__).resolve().parents[3] / "exports" / "gallery"
    else:
        # NUL byte: ``Path.resolve()`` lanza ``ValueError: embedded null
        # character in path``, que el router no captura -> 500 con traceback en
        # vez del 400 que corresponde a un destino inválido. Mismo caso que
        # gallery.resolve_image (e19a669) y sequences.resolve_video.
        if "\x00" in str(dest):
            raise ExportError("El destino contiene caracteres inválidos")
        dest_path = Path(dest)

    dest_r = dest_path.resolve()
    out_r = output_dir.resolve()
    if dest_r == out_r or out_r in dest_r.parents:
        raise ExportError(
            "El destino no puede estar dentro del directorio de salida de la galería"
        )
    return dest_path


def _limpiar_subcarpeta(carpeta: Path) -> None:
    """Crea la subcarpeta si falta y borra los archivos que contenga (idempotente)."""
    carpeta.mkdir(parents=True, exist_ok=True)
    for item in carpeta.iterdir():
        if item.is_file():
            item.unlink()


def build_static_gallery(
    dest: str | Path | None = None,
    title: str = "Yggdrasil Forge — Galería",
    thumb_width: int = 400,
    quality: int = 80,
) -> dict[str, Any]:
    """Exporta la galería completa como sitio estático autocontenido.

    Devuelve un resumen con el destino, la cantidad de imágenes exportadas,
    las salteadas por error y el tamaño total en bytes de las exportadas.
    """
    output_dir = gallery.get_output_dir()
    entries = gallery.list_images(limit=100000)

    dest_path = _resolver_destino(dest, output_dir)
    dest_path.mkdir(parents=True, exist_ok=True)
    images_dir = dest_path / "images"
    thumbs_dir = dest_path / "thumbs"
    _limpiar_subcarpeta(images_dir)
    _limpiar_subcarpeta(thumbs_dir)

    images_ok: list[dict[str, Any]] = []
    skipped = 0

    for entry in entries:
        filename = str(entry["filename"])
        src = output_dir / filename
        if not src.is_file():
            skipped += 1
            continue

        thumb_name = f"{src.stem}.jpg"
        thumb_path = thumbs_dir / thumb_name

        # El thumb se genera ANTES de copiar la imagen completa: si la imagen
        # está corrupta o PIL no la puede decodificar, el skip no deja basura.
        try:
            with Image.open(src) as img:
                img.thumbnail((thumb_width, thumb_width * 4), Image.Resampling.LANCZOS)
                img.convert("RGB").save(thumb_path, format="JPEG", quality=quality)
        except Exception:
            thumb_path.unlink(missing_ok=True)
            skipped += 1
            continue

        try:
            shutil.copy2(src, images_dir / filename)
        except OSError:
            thumb_path.unlink(missing_ok=True)
            skipped += 1
            continue

        params = extraer_metadata(src)
        images_ok.append({
            "filename": filename,
            "image": f"images/{filename}",
            "thumb": f"thumbs/{thumb_name}",
            "size_bytes": entry["size_bytes"],
            "modified_iso": entry["modified_iso"],
            "params": params,
        })

    manifest = {
        "title": title,
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "count": len(images_ok),
        "images": images_ok,
    }
    manifest_json = json.dumps(manifest, ensure_ascii=False, indent=2)
    atomic_write_text(dest_path / "metadata.json", manifest_json)

    # En el JSON embebido inline se escapa "</" para no romper el <script>.
    data_json_inline = manifest_json.replace("</", "<\\/")
    index_html = _INDEX_HTML.replace("__TITLE__", html.escape(title))
    index_html = index_html.replace("__DATA_JSON__", data_json_inline)
    atomic_write_text(dest_path / "index.html", index_html)

    return {
        "dest": str(dest_path),
        "title": title,
        "images": len(images_ok),
        "skipped": skipped,
        "size_bytes": sum(int(img["size_bytes"]) for img in images_ok),
    }


_INDEX_HTML = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root {
    --bg: #0d1117;
    --bg-alt: #161b22;
    --border: #30363d;
    --text: #e6edf3;
    --text-dim: #8b949e;
    --accent: #58a6ff;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg);
    color: var(--text);
    font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    min-height: 100vh;
  }
  header {
    position: sticky;
    top: 0;
    z-index: 10;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
    padding: 14px 20px;
    background: rgba(13, 17, 23, 0.95);
    border-bottom: 1px solid var(--border);
    backdrop-filter: blur(6px);
  }
  header h1 {
    font-size: 1.15rem;
    font-weight: 600;
    color: var(--accent);
    white-space: nowrap;
  }
  header .spacer { flex: 1; }
  #search {
    width: min(320px, 100%);
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--bg-alt);
    color: var(--text);
    font-size: 0.9rem;
    outline: none;
  }
  #search:focus { border-color: var(--accent); }
  #status {
    padding: 8px 20px;
    color: var(--text-dim);
    font-size: 0.85rem;
  }
  #status.error { color: #f0a35e; }
  #grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
    gap: 14px;
    padding: 16px 20px 40px;
  }
  .card {
    background: var(--bg-alt);
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
    cursor: pointer;
    transition: border-color 0.15s ease, transform 0.15s ease;
  }
  .card:hover {
    border-color: var(--accent);
    transform: translateY(-2px);
  }
  .card.hidden { display: none; }
  .card img {
    display: block;
    width: 100%;
    aspect-ratio: 1 / 1;
    object-fit: cover;
    background: #000;
  }
  .card .info {
    padding: 8px 10px;
    font-size: 0.75rem;
    color: var(--text-dim);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  #lightbox {
    position: fixed;
    inset: 0;
    z-index: 100;
    display: none;
    background: rgba(1, 4, 9, 0.92);
  }
  #lightbox.open {
    display: flex;
    align-items: stretch;
    justify-content: center;
  }
  #lb-figure {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px;
  }
  #lb-img {
    max-width: 100%;
    max-height: 100%;
    border-radius: 6px;
    box-shadow: 0 8px 40px rgba(0, 0, 0, 0.6);
  }
  #lb-panel {
    width: 340px;
    max-width: 90vw;
    overflow-y: auto;
    padding: 20px;
    background: var(--bg-alt);
    border-left: 1px solid var(--border);
  }
  #lb-panel h2 {
    font-size: 0.95rem;
    color: var(--accent);
    margin-bottom: 12px;
  }
  .param { margin-bottom: 10px; font-size: 0.82rem; }
  .param .label {
    display: block;
    color: var(--text-dim);
    font-size: 0.7rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    margin-bottom: 2px;
  }
  .param .value { white-space: pre-wrap; word-break: break-word; }
  .param .value ul { list-style: none; }
  #lb-download {
    display: inline-block;
    margin-top: 14px;
    padding: 8px 14px;
    border: 1px solid var(--accent);
    border-radius: 8px;
    color: var(--accent);
    text-decoration: none;
    font-size: 0.85rem;
  }
  #lb-download:hover { background: rgba(88, 166, 255, 0.12); }
  #lb-close {
    position: absolute;
    top: 14px;
    right: 16px;
    z-index: 110;
    width: 38px;
    height: 38px;
    border: 1px solid var(--border);
    border-radius: 50%;
    background: var(--bg-alt);
    color: var(--text);
    font-size: 1.2rem;
    cursor: pointer;
  }
  #lb-close:hover { border-color: var(--accent); color: var(--accent); }
  @media (max-width: 720px) {
    #lightbox.open { flex-direction: column; overflow-y: auto; }
    #lb-figure { flex: none; padding: 12px; }
    #lb-img { max-height: 55vh; }
    #lb-panel { width: 100%; border-left: none; border-top: 1px solid var(--border); }
  }
</style>
</head>
<body>
<header>
  <h1>__TITLE__</h1>
  <div class="spacer"></div>
  <input id="search" type="search" placeholder="Buscar por prompt, modelo, sampler&hellip;" aria-label="Buscar">
</header>
<div id="status">Cargando&hellip;</div>
<main id="grid"></main>

<div id="lightbox" role="dialog" aria-modal="true">
  <button id="lb-close" title="Cerrar (Esc)">&times;</button>
  <div id="lb-figure"><img id="lb-img" alt=""></div>
  <aside id="lb-panel">
    <h2>Par&aacute;metros</h2>
    <div id="lb-params"></div>
    <a id="lb-download" href="#" download>Descargar original</a>
  </aside>
</div>

<script>window.__GALLERY_DATA__ = __DATA_JSON__;</script>
<script>
(function () {
  "use strict";
  var grid = document.getElementById("grid");
  var statusEl = document.getElementById("status");
  var searchEl = document.getElementById("search");
  var lightbox = document.getElementById("lightbox");
  var lbImg = document.getElementById("lb-img");
  var lbParams = document.getElementById("lb-params");
  var lbDownload = document.getElementById("lb-download");
  var lbClose = document.getElementById("lb-close");

  var images = [];

  function escapeText(value) {
    return String(value);
  }

  function addParam(container, label, value) {
    if (value === null || value === undefined || value === "") return;
    var div = document.createElement("div");
    div.className = "param";
    var labelEl = document.createElement("span");
    labelEl.className = "label";
    labelEl.textContent = label;
    var valueEl = document.createElement("span");
    valueEl.className = "value";
    valueEl.textContent = escapeText(value);
    div.appendChild(labelEl);
    div.appendChild(valueEl);
    container.appendChild(div);
  }

  function addLoras(container, loras) {
    if (!Array.isArray(loras) || loras.length === 0) return;
    var div = document.createElement("div");
    div.className = "param";
    var labelEl = document.createElement("span");
    labelEl.className = "label";
    labelEl.textContent = "LoRAs";
    var ul = document.createElement("ul");
    ul.className = "value";
    loras.forEach(function (lora) {
      if (!lora) return;
      var li = document.createElement("li");
      var name = lora.name !== null && lora.name !== undefined ? String(lora.name) : "?";
      if (lora.strength !== null && lora.strength !== undefined && lora.strength !== "") {
        li.textContent = name + " (" + String(lora.strength) + ")";
      } else {
        li.textContent = name;
      }
      ul.appendChild(li);
    });
    if (ul.childNodes.length === 0) return;
    div.appendChild(labelEl);
    div.appendChild(ul);
    container.appendChild(div);
  }

  function openLightbox(entry) {
    lbImg.src = entry.image;
    lbImg.alt = entry.filename;
    lbDownload.href = entry.image;
    lbDownload.setAttribute("download", entry.filename);
    lbParams.textContent = "";
    var p = entry.params;
    if (p) {
      addParam(lbParams, "Prompt", p.prompt);
      addParam(lbParams, "Negative prompt", p.negative_prompt);
      addParam(lbParams, "Modelo", p.model);
      addParam(lbParams, "Seed", p.seed);
      addParam(lbParams, "Steps", p.steps);
      addParam(lbParams, "CFG", p.cfg);
      addParam(lbParams, "Sampler", p.sampler_name);
      addParam(lbParams, "Scheduler", p.scheduler);
      if (p.width && p.height) {
        addParam(lbParams, "Tama\u00f1o", String(p.width) + "\u00d7" + String(p.height));
      }
      addLoras(lbParams, p.loras);
    }
    if (lbParams.childNodes.length === 0) {
      var empty = document.createElement("p");
      empty.style.color = "#8b949e";
      empty.style.fontSize = "0.82rem";
      empty.textContent = "Sin par\u00e1metros embebidos.";
      lbParams.appendChild(empty);
    }
    lightbox.classList.add("open");
    document.body.style.overflow = "hidden";
  }

  function closeLightbox() {
    lightbox.classList.remove("open");
    lbImg.src = "";
    document.body.style.overflow = "";
  }

  lbClose.addEventListener("click", closeLightbox);
  lightbox.addEventListener("click", function (ev) {
    if (ev.target === lightbox || ev.target.id === "lb-figure") closeLightbox();
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && lightbox.classList.contains("open")) closeLightbox();
  });

  function matches(entry, query) {
    if (!query) return true;
    var p = entry.params;
    if (!p) return false;
    var fields = [p.prompt, p.negative_prompt, p.model, p.sampler_name];
    for (var i = 0; i < fields.length; i++) {
      var value = fields[i];
      if (value !== null && value !== undefined && String(value).toLowerCase().indexOf(query) !== -1) {
        return true;
      }
    }
    return false;
  }

  function applyFilter() {
    var query = searchEl.value.trim().toLowerCase();
    var visible = 0;
    images.forEach(function (entry, idx) {
      var card = grid.childNodes[idx];
      if (!card) return;
      var show = matches(entry, query);
      card.classList.toggle("hidden", !show);
      if (show) visible++;
    });
    if (images.length > 0) {
      statusEl.textContent = visible + " / " + images.length + " im\u00e1genes";
    }
  }

  searchEl.addEventListener("input", applyFilter);

  function render(data) {
    images = (data && Array.isArray(data.images)) ? data.images : [];
    grid.textContent = "";
    images.forEach(function (entry) {
      var card = document.createElement("div");
      card.className = "card";
      var img = document.createElement("img");
      img.src = entry.thumb;
      img.alt = entry.filename;
      img.loading = "lazy";
      var info = document.createElement("div");
      info.className = "info";
      info.textContent = entry.filename;
      card.appendChild(img);
      card.appendChild(info);
      card.addEventListener("click", function () { openLightbox(entry); });
      grid.appendChild(card);
    });
    applyFilter();
  }

  fetch("metadata.json")
    .then(function (res) {
      if (!res.ok) throw new Error("HTTP " + res.status);
      return res.json();
    })
    .then(function (data) {
      statusEl.classList.remove("error");
      render(data);
    })
    .catch(function () {
      var fallback = window.__GALLERY_DATA__;
      if (fallback && Array.isArray(fallback.images)) {
        render(fallback);
        statusEl.classList.add("error");
        statusEl.textContent =
          "Mostrando datos embebidos. Para la mejor experiencia, serv\u00ed esta carpeta " +
          "con cualquier servidor est\u00e1tico, p.ej. python -m http.server";
      } else {
        statusEl.classList.add("error");
        statusEl.textContent =
          "Serv\u00ed esta carpeta con cualquier servidor est\u00e1tico, p.ej. python -m http.server";
      }
    });
})();
</script>
</body>
</html>
"""
