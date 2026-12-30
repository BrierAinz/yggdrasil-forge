# API de agentes — generación síncrona con token local

La API de agentes expone la generación txt2img como **una llamada HTTP
bloqueante**: encola el workflow en ComfyUI, espera a que termine y devuelve
las imágenes ya generadas. Está pensada para pipelines de contenido
automatizado (Shorts Forge, Mist) y agentes (Client/SDK) que no quieren
manejar el flujo fire-and-forget + WebSocket de `/api/v1/generate`.

**Solo-LAN**: la API bindea local y la autenticación es un token compartido,
no una capa de seguridad para internet. **No exponer a internet.**

## Configuración del token

Fail-closed: sin token configurado, los endpoints autenticados responden
`503` (nunca quedan abiertos por defecto). El token se define de una de
estas dos formas (prioridad: entorno > archivo):

1. **Variable de entorno `FORJA_AGENT_TOKEN`** (User-scope en Windows):

   ```powershell
   [Environment]::SetEnvironmentVariable('FORJA_AGENT_TOKEN', 'REEMPLAZA_CON_TOKEN_ALEATORIO', 'User')
   ```

2. **Archivo `data/agent_token`**: una sola línea con el token. `data/` ya
   está en `.gitignore`, así que **nunca se commitea**.

Un agente puede descubrir si hace falta token (y cómo presentarlo) llamando
a `GET /api/v1/agent/capabilities`, que es el único endpoint sin auth.

El token se acepta en cualquiera de estos dos headers:

- `Authorization: Bearer <token>` (el esquema es case-insensitive)
- `X-Forja-Token: <token>`

## Endpoints

Base: `/api/v1/agent`

| Método y ruta | Auth | Descripción |
|---|---|---|
| `POST /design-batches` | sí | Brief → lote persistente de candidatos apparel |
| `GET /design-batches/{run_id}` | sí | Estado, tablero y entregables del lote |
| `POST /generate` | sí | Generación txt2img síncrona (bloqueante) |
| `POST /sequence` | sí | Secuencia visual: escena + duración → clip montado |
| `GET /health` | sí | Salud autenticada |
| `GET /capabilities` | no | Documento self-descriptivo (este contrato) |

### `POST /api/v1/agent/design-batches`

Es el contrato de alto nivel para Client. La implementación actual ejecuta la
receta `design-batch-v1@8`: una sola orden crea entre 1 y 20 candidatos
distintos y continúa en el scheduler persistente de Forja aunque el cliente se
desconecte. Cada candidato vive en un child run durable
`design-candidate-v1@2`; sus stage attempts son el historial de reintentos y no
se mezclan con los de los demás candidatos. Cada salida conserva fuente,
transparencia por fondo conectado, lienzo técnico normalizado, seed y métricas
QA. Al completar también produce un review board y un manifiesto verificable.

```json
{
  "brief": "original frost wolf insignia, premium dark streetwear",
  "count": 10,
  "product": "black t-shirt",
  "steps": 30,
  "retries": 5
}
```

El endpoint de agente permanece deliberadamente limitado a generación nativa. El
modo importado de `design-batch-v1@8` es una ruta administrativa interna hasta que
exista un request API separado que no permita al cliente ampliar
`FORJA_IMPORT_ROOTS` ni elegir raíces de confianza.

`retries` mantiene `5` por defecto (seis intentos totales por candidato), pero
v8 conserva la taxonomía: no reintenta cualquier excepción. QA nativa, timeout,
indisponibilidad y fallos
de ejecución clasificados como seguros pueden consumir otro attempt; una
validación inválida o una cancelación terminan el child inmediatamente. El
estado persiste `retry_class` y `safe_to_retry`, por lo que un reinicio no tiene
que inferir la política desde texto de errores.

La respuesta `202` incluye `run_id`, `status_url`, `recipe_id` y
`recipe_version`. Consultar esa URL devuelve los mismos identificadores, el
progreso y, al terminar, URLs autenticadas para cada `candidate-normalized.png`,
las fuentes, el tablero y el manifiesto `forja-design-batch/8`. El status añade
`child_runs` (run, índice, estado, attempts y error) y `failures`, sin retirar
campos anteriores. Repetir exactamente la misma orden deduplica el lote dentro
de la misma versión de receta, salvo que se mande `force: true`; cada child se
deduplica sólo dentro de su parent para no mezclar lineages de lotes distintos.

La compuerta visual v5 exige arte aislado con al menos 4 % de margen —6 % cuando
el brief prohíbe formas envolventes— y rechaza marcos rectangulares densos,
mockups o escenas de producto, medallones, varios motivos grandes desconectados
y formas contextuales alrededor del sujeto. Las exclusiones escritas en el
brief se mueven al negative prompt para no reforzarlas por accidente. Si una
parte del lote agota reintentos, los candidatos que sí pasaron QA permanecen
utilizables y el manifiesto conserva los fallos.

Cancelar el parent propaga `cancel_requested` al child activo. Para ComfyUI,
el child traduce esa señal a `broker.cancel()` sobre su job durable exacto: si
ese prompt sigue pendiente se elimina y si es el prompt running poseído se
solicita interrupción. La misma política no se asume para otros providers; la
taxonomía marca `hard_cancel` sólo donde existe ese contrato.

Esta automatización entrega candidatos raster con QA técnica; no inventa una
aprobación humana ni libera mercancía. Los derechos comerciales, la ficha del
proveedor y la muestra física siguen siendo compuertas auditables de
`apparel-v1`.

En `client-tools`, `forja_design_batch_status` recupera el lote. El endpoint de
Studio `select` fija el candidato elegido e inicia `apparel-v1` bloqueado. Un
agente puede crear el desafío de revisión, pero loopback y `FORJA_AGENT_TOKEN`
continúan siendo principals de servicio: no pueden satisfacer `reviewer_*`. Los
endpoints humanos consumen un receipt de Local Relay aprobado explícitamente y
ligado al gate, versión, SHA-256, decisión, comentario, run y nonce. Véase
ADR-007.

### `POST /api/v1/agent/sequence`

Para pipelines de **video**: una llamada devuelve un clip vertical ya montado.
El consumidor dice QUÉ quiere ver; el cómo (prompting SDXL, encuadres, Ken
Burns, fundidos) es especialidad de la Forja y se mejora en un solo lugar.

```json
{
  "scene": "abandoned school cafeteria, long tables and plastic trays",
  "beats": ["empty tables under flickering lights", "grey food on trays"],
  "duration_s": 48,
  "seconds_per_image": 6,
  "crossfade_s": 0.6,
  "dim": 0.15,
  "cache_key": "short_002",
  "force": false
}
```

- **`scene` va EN INGLÉS y es lo que manda**: con la descripción en español el
  modelo la ignora y todo degrada a un pasillo genérico.
- `beats` son los planos que ya escribió el consumidor (p. ej. los que el
  guionista redactó para ese capítulo). Sin ellos la Forja cicla encuadres de
  cámara propios.
- `cache_key` reusa las imágenes de la misma escena entre llamadas; la huella
  incluye escena + beats, así que cambiar la historia regenera sola. `force`
  ignora la caché.
- Respuesta: `video`, `video_url` (`GET /api/v1/videos/{nombre}`), `images`,
  `image_urls`, `n_images`, `reused`, `elapsed_s`.

**Operación**: una secuencia son varios minutos de GPU. Si el cliente corta la
conexión, la Forja lo detecta entre imágenes y aborta con **499** en vez de
seguir gastando GPU. Aun así, dale al cliente un timeout holgado: abortar y
reintentar cuesta más que esperar.

#### Campo `character` (clip con un personaje consistente)

`character` acepta el id de un personaje de la biblioteca
(ver [CHARACTERS.md](CHARACTERS.md)) y la Forja resuelve sola su trigger, su
checkpoint, sus LoRAs y su negativo para **todas** las imágenes del clip:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/agent/sequence \
  -H "Authorization: Bearer $FORJA_AGENT_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"scene": "walking through an ancient rune forest", "duration_s": 15, "character": "lobo-de-runas"}'
```

Qué se aplica y qué no:

- **Sí**: `trigger` (se antepone a la escena), `model`, `loras`, `negative`, y
  el `steps` de sus `defaults` si no mandaste uno propio.
- **No**: el `width`/`height` de sus `defaults`. Acá esos campos son el
  **formato del clip** (vertical, 768×1344 por defecto), no una preferencia del
  personaje: dejar que uno de 1024×1024 los pise rompería el video.

Las LoRAs del personaje viajan de verdad hasta ComfyUI. Es lo que hace que el
personaje se parezca a sí mismo: un trigger sin su LoRA no hace nada, y el clip
saldría plausible pero equivocado.

La caché lo tiene en cuenta: la huella de la escena incluye las LoRAs, el
negativo, el modelo y los pasos, así que dos personajes distintos sobre la misma
escena **no** se reusan las imágenes entre sí.

Un `character` inexistente → **422** con la lista de ids disponibles, igual que
en `/agent/generate`.

### `POST /api/v1/agent/generate`

Mismos campos que `/api/v1/generate` (`prompt`, `negative_prompt`, `model`,
`width`, `height`, `steps`, `cfg`, `seed`, `sampler`, `scheduler`,
`clip_skip`, `vae`, `loras`, `control`, `controls`, `group_id`) **salvo
`priority`** (no tiene sentido en una llamada bloqueante), más:

- `timeout` (float, default `600`, 0 < timeout ≤ 3600): segundos máximos de
  espera por el resultado.

Cada señal de `control`/`controls` acepta además `type` (F18): `canny`,
`depth`, `openpose`, `scribble`, `lineart`, `softedge`, `normal`, `seg`,
`tile`, `mlsd` (y alias habituales como `pose`, `dwpose`, `midas`, `hed`).
Sin `type` **todas** las señales cargan el primer ControlNet del registry, lo
cual solo es correcto si hay uno solo instalado: un agente que encadene
señales de distinto tipo **debe** mandarlo. Pedir un tipo que no está
instalado devuelve `422` con el detalle, no una generación equivocada.
`GET /api/v1/models/controlnets` lista los instalados con su tipo inferido.

La llamada crea primero un job durable en SQLite y después espera su resultado.
`prompt_id` identifica ese job de Forja; el ID asignado por ComfyUI queda como
correlación interna. Si el cliente se desconecta, el job conserva estado,
resultado y error. Al agotar `timeout`, Forja registra la solicitud de
cancelación y responde `504`; no pierde la orden ni cancela prompts ajenos.

Respuesta `200`:

```json
{
  "prompt_id": "f3c1...",
  "images": ["ComfyUI_00042_.png"],
  "image_urls": ["/api/v1/images/ComfyUI_00042_.png"],
  "seed": 123456789,
  "elapsed_s": 12.4
}
```

`image_urls` son rutas de la API de imágenes (`GET /api/v1/images/{name}`),
servidas por el propio backend.

Errores: `401` token inválido/ausente · `422` parámetros inválidos o
rechazo de ComfyUI · `503` API no configurada o ComfyUI no disponible ·
`504` timeout esperando la generación.

Ejemplo con curl:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/agent/generate \
  -H "Authorization: Bearer $FORJA_AGENT_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "un lobo de runas bajo la luna", "steps": 25, "timeout": 300}'
```

#### Campo `character`

Acepta el `id` de un personaje de la biblioteca. La Forja rellena `model`,
`loras`, `trigger`, `negative` y cada clave de `defaults` que el cliente NO
haya mandado explícitamente — lo explícito del cliente siempre gana. Ver la
regla completa y los rangos de validación en [`Docs/CHARACTERS.md`](CHARACTERS.md).

Body mínimo (todos los campos de `prompt` y `character` son los únicos
requeridos; el resto cae del personaje):

```bash
curl -X POST http://127.0.0.1:8000/api/v1/agent/generate \
  -H "Authorization: Bearer $FORJA_AGENT_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "camina por un bosque de runas antiguas", "character": "lobo-de-runas"}'
```

Si el `character` no existe, `422 Unprocessable Content` con la lista de
ids disponibles:

```json
{
  "detail": "character 'lobo-de-runas' no existe. Disponibles: ash-ketchum, ..."
}
```

(Si la biblioteca está vacía, el detalle es `"character 'X' no existe. Biblioteca vacia"`.)
La resolución es idéntica a la de `POST /api/v1/generate`: mismo orden de
precedencia, mismos códigos.

### Snippet Python para pipelines (Shorts Forge y cía.)

```python
import os

import httpx

FORJA_URL = "http://127.0.0.1:8000"
TOKEN = os.environ["FORJA_AGENT_TOKEN"]

def generar_imagen(prompt: str, **params) -> list[str]:
    """Devuelve las URLs de las imágenes generadas (bloqueante)."""
    with httpx.Client(timeout=660.0) as client:  # > timeout del servidor
        response = client.post(
            f"{FORJA_URL}/api/v1/agent/generate",
            headers={"Authorization": f"Bearer {TOKEN}"},
            json={"prompt": prompt, "timeout": 600, **params},
        )
        response.raise_for_status()
        data = response.json()
    return [f"{FORJA_URL}{url}" for url in data["image_urls"]]

# Uso: una portada para un short
urls = generar_imagen("un cuervo sobre un bosque, estilo dark fantasy", width=768, height=1344)
print(urls[0])
```

### `GET /api/v1/agent/health`

Con token, devuelve:

```json
{"ok": true, "agent_api": true, "comfyui_url": "http://127.0.0.1:8188"}
```

### `GET /api/v1/agent/capabilities`

Sin auth. Sirve para que un agente descubra el contrato antes de configurar
nada:

```json
{
  "service": "forja-agent-api",
  "version": "1",
  "auth": {
    "required": true,
    "schemes": ["Authorization: Bearer <token>", "X-Forja-Token: <token>"]
  },
  "endpoints": {
    "POST /api/v1/agent/generate": "generación txt2img síncrona (bloqueante)",
    "GET /api/v1/agent/health": "salud autenticada",
    "GET /api/v1/agent/capabilities": "este documento"
  }
}
```

`auth.required` es `false` cuando no hay token configurado (en ese caso los
endpoints autenticados responden `503` hasta que se configure uno).

## CPU landscape provider

Run python forge.py demo or explicitly set FORJA_CPU_DEMO=1 for the worker. Host, Origin and authorization checks apply.

| Method | Path | Behavior |
|---|---|---|
| GET | /api/v1/landscapes | List jobs and palettes |
| POST | /api/v1/landscapes | Submit [the sample job](../examples/job.json) |
| POST | /api/v1/landscapes/{key}/{action} | Cancel or resume. Invalid transitions return 409 |
| GET | /api/v1/landscapes/{key}/image | Download the PNG. Add ?preview=true for committed strips |

Each strip produces a provider execution record and an artifact. Pixels and credits commit together. Cancel invalidates the running attempt before it can commit.
