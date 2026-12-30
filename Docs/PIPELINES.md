# Motor de pipelines persistentes

R3 añade un orquestador local-first independiente de la cola efímera de
ComfyUI. Una receta describe un DAG versionado; una ejecución conserva estado,
intentos, checkpoints, artefactos y eventos en SQLite.

## Receta

```json
{
  "id": "brief-to-checkpoint",
  "version": 1,
  "description": "Ejemplo mínimo",
  "stages": [
    {
      "id": "prepare",
      "operator": "core_echo",
      "operator_version": "1"
    },
    {
      "id": "freeze",
      "operator": "core_write_json",
      "operator_version": "1",
      "needs": ["prepare"],
      "config": {"path": "artifacts/result.json"},
      "gates": ["direction_approved"]
    }
  ]
}
```

- `id` y `version` identifican una definición inmutable. Reutilizar la misma
  versión con otro contenido devuelve conflicto.
- `needs` forma el DAG. Dependencias ausentes, ids duplicados y ciclos se
  rechazan antes de guardar.
- `operator_version` queda fijada en la receta para que un reintento no cambie
  de implementación silenciosamente.
- `config` se mezcla con inputs y salidas de dependencias; la configuración de
  etapa tiene precedencia.
- `gates` detiene el run en `blocked` si falta una aprobación declarada.

## API

Todas las rutas viven bajo `/api/v1/pipelines`:

- `GET /operators`
- `POST|GET /recipes`
- `GET /recipes/{id}/{version}`
- `POST /plan`
- `POST|GET /runs`
- `GET /runs/{run_id}`
- `POST /runs/{run_id}/pause`
- `POST /runs/{run_id}/resume`
- `POST /runs/{run_id}/retry`
- `POST /runs/{run_id}/cancel`
- `POST /runs/{run_id}/rollback`
- `GET|POST /runs/{run_id}/gates`
- `GET /runs/{run_id}/events`
- `GET /runs/{run_id}/stream`

`plan` es dry-run: valida operadores, inputs, herramientas, gates y workspace;
reporta tiempo, disco y etapas GPU estimadas sin crear un run.

`POST /runs` deduplica por huella de receta, inputs y gates. Repetir la misma
solicitud devuelve el mismo run; `force=true` crea uno nuevo de forma explícita.

## Checkpoints y control

Cada intento de etapa se inserta antes de ejecutar el operador. Al terminar se
guardan outputs y referencias SHA-256 en una sola transacción. Un reintento
omite etapas ya completadas y crea un intento nuevo únicamente para lo pendiente
o fallido.

- `pause` es cooperativo y se aplica entre etapas.
- `cancel` se consulta dentro de operadores cooperativos y entre etapas.
- `retry` sólo parte de `failed`.
- `resume` parte de `paused` o `blocked`.
- `rollback` es lógico: marca el run, pero no borra checkpoints ni artefactos.

Las decisiones de gate posteriores a la creación son append-only. Cada una
conserva autoridad y evidencia; el estado más reciente prevalece sin reescribir
los inputs originales. Después de registrar la decisión se usa `resume` de
forma explícita para volver a encolar el run.

Al arrancar, el scheduler recupera sólo ejecuciones cuyo lease durable está
ausente o ya venció. Un run `running` con `lease_expires_iso` futuro permanece
intacto aunque otro proceso abra la misma base. Si el lease expiró, la etapa
interrumpida queda `failed` con `error.code = "orphaned"`, el run pasa a `paused`
y el ownership se limpia. Los runs que sí estaban `queued` vuelven a la cola por
prioridad. Véase ADR-010.

P1-B usa `parent_run_id` como lineage de ejecución: `design-batch-v1@8` mantiene
la UX agregada del lote, pero cada candidato es un `design-candidate-v1@2`
independiente. Reintentar no crea otro child: crea otro stage attempt dentro del
mismo run. La huella de dedupe sólo incorpora `parent_run_id` para children, por
lo que las huellas top-level históricas siguen siendo compatibles.

`safe_retry` exige ahora `safe_to_retry=true` en el error durable. Los operadores
pueden lanzar un fallo clasificado con `retry_class`, provider y semántica de
cancelación; los fallos desconocidos quedan fail-closed y no se reintentan por
accidente. La excepción sigue siendo la recuperación explícita de stages
huérfanos pausados. Véase ADR-009.

Antes de ejecutar, cada worker reclama un lease persistente en SQLite. P1-C le
añade TTL y heartbeat: 120 s y 30 s por defecto. El engine renueva el lease
mientras espera operadores y hashing/persistencia de artefactos. Sólo el
propietario con token coincidente **y lease no vencido** puede iniciar o cerrar
etapas; un owner vencido no puede renovar ni escribir. Una entrega duplicada de
la cola observa el run activo y no ejecuta el operador por segunda vez.

`retry` también evita una ventana entre procesos: el paso `failed → queued` se
hace atómicamente en SQLite y conserva el evento `run_retrying`, en lugar de
persistir un estado `retrying` intermedio que otro scheduler pudiera confundir
con un huérfano.

## Eventos

Los eventos tienen secuencia monotónica por base y pueden reconstruirse con
`events?after=<sequence>`. `stream` entrega los mismos registros mediante SSE;
si un cliente se desconecta, el historial no se pierde porque la fuente sigue
siendo SQLite.

## Recursos y workspaces

El scheduler ejecuta CPU en paralelo y respeta prioridad para trabajos
pendientes. Los operadores que declaran `gpu=true` adquieren el recurso durable
`gpu:0` en SQLite, compartido con el broker de generación. El lease tiene
heartbeat, expiración y fencing token monotónico, por lo que dos procesos o dos
engines que comparten la base no pueden aceptar trabajo GPU simultáneo. Perder
el fence invalida el resultado del propietario obsoleto.

Los operadores que delegan la difusión al broker no declaran GPU exterior. En
P1-B el parent `DesignBatchOperator` orquesta children y
`DesignCandidateOperator` somete cada difusión al broker; cada generación
adquiere su propio lease y lo libera antes de QA o composición CPU. Cancelar el
parent se propaga al child por SQLite y el child ComfyUI solicita cancelación de
su broker job exacto. Ownership GPU sigue definido por
ADR-008 y la
semántica de retries/cancelación por
ADR-009.

Un operador que declara `blocking=true` se ejecuta en un hilo de trabajo y no
retiene el event loop de FastAPI. El almacenamiento y hashing de cada artefacto
también se desplaza fuera del hilo principal. `apparel-v1` usa esta marca en la
composición de maestros, OpenRaster, roundtrip, review board y delivery, por lo
que el Taller conserva health, polling y controles mientras procesa lienzos de
producción.

Los operadores bloqueantes que declaran `process_isolated=true` se ejecutan en
un proceso hijo `spawn` terminable. El padre mantiene el lease y valida los
resultados; timeout, cancelación o pérdida de ownership terminan el hijo antes
de persistir el estado durable. Esta frontera se aplica inicialmente al flujo
`apparel-v1`; los demás operadores continúan con cancelación cooperativa. Véase
ADR-011.

Los workspaces viven por defecto en `data/workspaces/` o en
`FORJA_WORKSPACES_DIR`. Sólo se admiten rutas relativas que, una vez resueltas,
permanezcan bajo esa raíz. Cada artefacto devuelto por un operador se valida de
nuevo antes de registrarlo.
