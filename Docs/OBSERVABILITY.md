# Observabilidad y recuperación R8

R8 hace visibles los fallos sin incluir prompts, inputs, tokens ni rutas
absolutas en la evidencia de soporte. La fuente de verdad sigue siendo SQLite:
los eventos y estados sobreviven a un reinicio y el panel **Operaciones → Vigía
del sistema** los consulta, no los reconstruye desde memoria.

## Probes

| Ruta | Propósito | Estado |
|---|---|---|
| `GET /api/v1/health` | Liveness: el proceso HTTP responde. | `200` si la API vive. |
| `GET /api/v1/readiness` | Base, scheduler, perímetro y almacenamiento. | `200` lista; `503` degradada. |
| `GET /api/v1/capabilities` | Operadores, timeouts, herramientas y proveedores. | `200`; la salud de cada proveedor va en el cuerpo. |
| `GET /api/v1/diagnostics/metrics` | Cola, capacidad/backpressure, GPU, duración, errores, disco, caché y eventos. | `200`. |

Que ComfyUI u otro proveedor esté desconectado no invalida por sí solo la
readiness de la API. Su estado aparece en `capabilities` y en el Vigía para no
confundir una Forja degradada con un proceso muerto.

Ejemplos desde PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/readiness
Invoke-RestMethod http://127.0.0.1:8000/api/v1/capabilities
Invoke-RestMethod http://127.0.0.1:8000/api/v1/diagnostics/metrics
```

La telemetría física de GPU es opcional. Si `nvidia-smi` no está disponible o
no responde en dos segundos, `telemetry_available` es `false`; el estado
durable de `gpu:0` sigue siendo válido. Las métricas exponen sólo propietario
lógico, actividad, timestamps y fencing token. La credencial del lease, los
workflows y los claims no aparecen en la respuesta ni en el bundle de soporte.

`queue.generation` separa jobs `queued`, `claimed`, `submitted`, `completed`,
`failed` y `cancelled` de los runs de pipelines. Esto permite distinguir una
API saludable con ComfyUI pendiente de un scheduler de pipelines bloqueado.

## Correlación y timeline

Los eventos estructurados se emiten como un objeto JSON por línea mediante el
logger `forja.events`. Todos conservan los campos `request_id`, `run_id`,
`stage_id` y `prompt_id`, aunque alguno sea `null`:

```json
{
  "event": "pipeline.stage.timed_out",
  "request_id": null,
  "run_id": "run-…",
  "stage_id": "render_master",
  "prompt_id": null,
  "operator": "apparel_master",
  "timeout_seconds": 300.0
}
```

La capa de logging redacta valores sensibles antes de serializar. El timeline
persistente se consulta con:

```text
GET /api/v1/pipelines/runs/{run_id}/events?limit=500
```

El Vigía permite expandirlo por ejecución. Los fallos muestran la etapa, el
operador y el evento responsable sin revelar el contenido creativo.

## Recuperación y timeouts

Al iniciar, el scheduler transforma en `paused` únicamente runs cuyo lease de
ejecución ya está ausente o vencido y marca su etapa interrumpida con
`error.code = "orphaned"`. Un run `running` con heartbeat vigente no se toca,
incluso si otro proceso inicia contra la misma base. La UI muestra cuántas
ejecuciones fueron recuperadas durante ese arranque.

El estado público del run expone `lease_active`, `lease_heartbeat_iso` y
`lease_expires_iso` para diagnosticar ownership y freshness sin revelar la
credencial. `lease_token` permanece exclusivamente en SQLite y se sigue
redactando de logs y bundles. El contrato completo está en
ADR-010.

El broker recupera claims de generación expirados tanto al iniciar como durante
la ejecución. Si ya existe `external_prompt_id`, continúa observando ese prompt
sin reenviar el workflow. Los eventos `job_recovered`, `job_submitted`,
`job_completed`, `job_failed` y `job_cancelled` permanecen en SQLite. Un worker
que perdió su fencing token no puede cerrar el job recuperado por otro.

Cada `OperatorSpec` declara `timeout_seconds`. El valor común es 300 s; los
operadores largos lo sobrescriben. La conversión Krita dispone de 7,260 s
porque ejecuta dos exportaciones secuenciales con guardas internas de hasta
3,600 s cada una. Un timeout queda persistido como `operator_timeout`, se marca
`safe_to_retry` y nunca se reporta como éxito.

El botón **Reintento seguro** usa:

```text
POST /api/v1/pipelines/runs/{run_id}/retry-safe
```

Sólo acepta runs `failed` o runs `paused` recuperadas como huérfanas. Esta ruta
es mutable y, en modo LAN, exige la autenticación definida en
[SECURITY.md](SECURITY.md).

## Panorama productivo read-only

`GET /api/v1/diagnostics/metrics` incluye `production`, una agregación de las
filas durables existentes para Operaciones:

```text
design identities / versions
candidate children / active / failed
durable failures
latest revisions pending human review
approval decisions / verified human approvals
latest designs blocked from commercial release / authorized releases
pipeline and generation recovery events
```

La misma pantalla conserva cola GPU, health de providers y uso del ArtifactStore.
El bloque declara `authority_scope = audit_only` y
`can_satisfy_human_gate = false`; no ofrece botones de aprobación, release ni
cancelación masiva. Sus conteos describen SQLite, no crean estado ni satisfacen un
gate.

## Bundle de soporte

`GET /api/v1/diagnostics/support-bundle` genera en memoria un ZIP con:

- `forja-support.json`: runtime, readiness, capabilities, métricas, postura de
  seguridad pública y hasta 50 fallos recientes ya redactados;
- `README.txt`: declaración del alcance de privacidad.

No contiene prompts, inputs, cuerpos HTTP, tokens, variables de entorno, rutas
absolutas ni archivos del usuario. La respuesta usa `Cache-Control: no-store`.
Para descargarlo sin la UI:

```powershell
Invoke-WebRequest `
  http://127.0.0.1:8000/api/v1/diagnostics/support-bundle `
  -OutFile .\forja-support.zip
```

Antes de compartir un bundle sigue siendo razonable inspeccionarlo: la
redacción automática reduce el riesgo, pero no sustituye el criterio del
operador ante mensajes de error producidos por herramientas externas.
