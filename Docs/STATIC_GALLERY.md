# Galería estática — export compartible sin backend

> Ítem 10 del backlog (Modo galería pública). Endpoint implementado en F15
> (commit `37f0ea3`); script CLI + doc en F15-3.

La Forja puede exportar **toda la galería** como un sitio estático
autocontenido: una carpeta que se abre con doble-click (vía `file://`) o se
sube tal cual a cualquier hosting (GitHub Pages, Netlify, S3 estático,
`python -m http.server`, etc.) **sin depender de la API ni de ComfyUI**.

## Qué genera

En la carpeta destino:

- Las imágenes originales tal cual están en la galería de la Forja.
- Thumbnails JPEG (ancho configurable, default 400 px, calidad 80).
- Un `metadata.json` con los parámetros de generación de cada imagen
  (prompt, modelo, seed, LoRAs, etc.).
- Un `index.html` autocontenido (SPA vanilla, sin dependencias externas)
  que funciona tanto servido por HTTP como abierto directamente con
  `file://`. Los datos también quedan embebidos inline en
  `window.__GALLERY_DATA__`.

El export es **idempotente**: si la carpeta ya existe, la limpia antes de
escribir. La API rechaza destinos que caigan dentro del directorio de
salida de la galería (export recursivo), devolviendo `400`.

## Endpoint

`POST /api/v1/images/export-static`

**Auth**: no requerida (es la galería pública de la Forja, accesible desde
la red local).

### Request body

| Campo | Tipo | Default | Descripción |
|---|---|---|---|
| `dest` | string \| null | `null` | Carpeta de destino (ruta del **servidor**). Si se omite, el backend usa `<raíz-proyecto>/exports/gallery`. |
| `title` | string | `"Yggdrasil Forge — Galería"` | Título visible en el `index.html` (1-200 chars). |
| `thumb_width` | int | `400` | Ancho (px) de los thumbnails JPEG (100-1200). |
| `quality` | int | `80` | Calidad JPEG (1-100). |

### Respuesta `200`

```json
{
  "dest": "exports/gallery",
  "title": "Yggdrasil Forge — Galería",
  "images": 142,
  "skipped": 0,
  "size_bytes": 48732144
}
```

### Errores

- `400` destino inválido (cae dentro del output de la galería u otra
  validación de ruta).
- `422` parámetros fuera de rango (ancho/calidad/título).
- `5xx` problema interno del backend.

### Ejemplo con curl

```bash
curl -X POST http://127.0.0.1:8000/api/v1/images/export-static \
  -H "Content-Type: application/json" \
  -d '{"title": "Mi galería", "thumb_width": 600, "quality": 90}'
```

## Script CLI: `scripts/export_gallery.py`

Wrapper de Python stdlib sobre el endpoint, pensado para pipelines (CI,
cron, scripts de deploy). Sin dependencias externas: usa `urllib`.

### Uso

```text
python scripts/export_gallery.py --help
python scripts/export_gallery.py --dest ./public/galeria
python scripts/export_gallery.py --title "Mi galería" --thumb-width 600 --quality 90
FORJA_API_URL=http://127.0.0.1:8000 python scripts/export_gallery.py
python scripts/export_gallery.py --json > export_result.json
```

### Flags

| Flag | Default | Descripción |
|---|---|---|
| `--api-url` | `$FORJA_API_URL` o `http://127.0.0.1:8000` | Base URL de la API de la Forja. |
| `--dest` | `null` (default del backend) | Carpeta destino del export (ruta del servidor). |
| `--title` | `Yggdrasil Forge — Galería` | Título del `index.html`. |
| `--thumb-width` | `400` | Ancho (px) de los thumbnails (100-1200). |
| `--quality` | `80` | Calidad JPEG (1-100). |
| `--timeout` | `300` | Timeout HTTP en segundos. |
| `--json` | off | Imprime la respuesta del backend como JSON (útil en pipelines). |

### Configuración del host

El script lee la URL de la API en este orden:

1. `--api-url` (flag).
2. Variable de entorno `FORJA_API_URL` (misma convención que el resto de
   integraciones de la API local: ver `Docs/AGENT_API.md`).
3. `http://127.0.0.1:8000`.

El endpoint no requiere token, así que el script **no** lee
`FORJA_AGENT_TOKEN`. Si en el futuro se cierra el endpoint con auth, el
script se extenderá para aceptar `--token` o leer el mismo env var que el
resto.

### Códigos de salida

- `0`: export OK.
- `2`: error HTTP del backend (`4xx`/`5xx`).
- `3`: error de red (API caída, host inalcanzable).
- `4`: respuesta no es JSON parseable.

### Salida legible (default)

```
Galería exportada OK
  destino  : exports/gallery
  título   : Yggdrasil Forge — Galería
  imágenes : 142 exportadas, 0 omitidas
  tamaño   : 46.48 MB (48732144 bytes)
```

### Salida `--json` (para pipelines)

```json
{
  "dest": "exports/gallery",
  "title": "Yggdrasil Forge — Galería",
  "images": 142,
  "skipped": 0,
  "size_bytes": 48732144
}
```

## Cómo abrir el resultado

Después del export:

```bash
# Linux / macOS
xdg-open exports/gallery/index.html

# Windows
start exports\gallery\index.html

# O servirla localmente
python -m http.server --directory exports/gallery 8080
# → http://localhost:8080
```

Como los datos están embebidos inline en el HTML, abrir el archivo con
doble-click (`file://`) funciona sin servidor.
