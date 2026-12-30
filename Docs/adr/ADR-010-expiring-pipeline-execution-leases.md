# ADR-010 — Leases expirables de ejecución de pipelines

**Estado:** aceptado
**Fecha:** 2026-08-09
**Ámbito:** `PipelineEngine`, `PipelineRepository`, startup recovery y API de runs

## Contexto

Desde R5 los runs de pipeline tenían un `lease_token` SQLite para impedir que dos
workers ejecutaran el mismo run. El token no tenía expiración ni heartbeat. Para
recuperar un proceso muerto, `recover_orphans()` asumía que todo run que figurara
`running` durante el arranque era huérfano.

Esa suposición sólo es correcta con un único proceso. Dos instancias de Forja que
comparten la misma base podían arrancar simultáneamente y una de ellas podía
pausar un run que seguía ejecutándose legítimamente en la otra. El token evitaba
la doble escritura durante una ejecución normal, pero el mecanismo de recovery
podía invalidar al propietario vivo.

## Decisión

### Lease con tiempo de vida

La migración `0012_pipeline_lease_expiry.sql` añade a `pipeline_runs`:

- `lease_heartbeat_iso`;
- `lease_expires_iso`.

Un claim nuevo fija `lease_started_iso`, heartbeat y expiración en una sola
transacción. El runtime usa por defecto:

- TTL: **120 s**;
- heartbeat: **30 s**.

El heartbeat siempre debe ser positivo y menor al TTL. Los TTL mayores de una
hora o no finitos se rechazan.

Los runs activos heredados de un esquema anterior se migran de forma
conservadora con `lease_expires_iso` igual a su último timestamp conocido. Por
lo tanto, después del upgrade se consideran recuperables en vez de inventar que
un proceso histórico sigue vivo.

### El propietario vencido pierde autoridad

Toda operación protegida por el lease valida dos condiciones:

1. el token sigue siendo exactamente el del propietario;
2. `lease_expires_iso` sigue en el futuro.

Un owner cuyo lease ya venció no puede:

- renovar el lease;
- iniciar una etapa;
- completar o fallar una etapa;
- cerrar el run mediante una escritura que exige el token.

`renew_run_lease()` sólo extiende leases todavía vivos. Nunca revive un lease
vencido.

### Heartbeat del engine

`PipelineEngine` mantiene el lease durante esperas potencialmente largas:

- ejecución del operador, incluido un operador GPU;
- persistencia/hashing de artefactos ejecutada fuera del event loop.

La renovación usa una operación SQLite corta desde un thread auxiliar. Si la
renovación falla, el awaitable activo se cancela y el engine deja de tener
autoridad durable. Un thread de terceros que no pueda interrumpirse de inmediato
puede terminar computación local, pero sus escrituras posteriores quedan
rechazadas por el lease vencido.

No se crea un heartbeat global en background: los tramos síncronos entre etapas
son deliberadamente pequeños frente al TTL y la vida del heartbeat queda ligada
a la operación que protege.

### Recovery process-safe

`recover_orphans()` abre primero una transacción SQLite de escritura y recupera
únicamente runs `running`/`retrying` cuyo lease:

- no tiene token;
- no tiene expiración; o
- ya venció.

Un run con lease vivo se deja intacto aunque el recovery provenga de otro
proceso. La misma transacción selecciona y marca los huérfanos, por lo que un
heartbeat concurrente no puede renovar el lease entre la decisión y el takeover.

Al recuperar:

- la etapa `running` queda `failed` con `error.code = "orphaned"`;
- el run queda `paused`;
- token, inicio, heartbeat y expiración se limpian;
- el evento `run_recovered` registra `execution lease expired`.

El flujo existente de `retry-safe`/`resume` conserva la recuperación explícita,
sin presentar el trabajo interrumpido como completado.

### Retry sin ventana intermedia

La transición de un run `failed` a un nuevo intento ya no escribe
`FAILED → RETRYING → QUEUED` en dos transacciones. `queue_retry()` hace el paso a
`queued` de forma atómica y conserva el evento `run_retrying`.

Esto evita que otro scheduler observe un estado `retrying` sin lease entre dos
transacciones y lo confunda con un huérfano.

### Observabilidad segura

`PipelineRunResponse` añade únicamente:

- `lease_active`;
- `lease_heartbeat_iso`;
- `lease_expires_iso`.

El `lease_token` sigue siendo secreto interno y nunca forma parte del contrato
HTTP ni del frontend. `lease_active` significa ahora "token presente y lease no
vencido", no solamente "existe un token en la fila".

El cambio OpenAPI es aditivo: conserva 92 paths, 108 operaciones y 71 esquemas.

## Verificación requerida

P1-C debe demostrar, sin GPU:

1. un segundo `PipelineEngine` no recupera un run cuyo heartbeat sigue vivo;
2. el heartbeat mantiene el run activo más allá de su TTL inicial;
3. un owner vencido no puede renovar ni escribir;
4. después de detener el heartbeat y vencer el TTL, otro proceso recupera el run;
5. recovery y retry no tienen una ventana de estado recuperable accidental;
6. migraciones, OpenAPI, Ruff, mypy, backend, frontend, build y budgets permanecen verdes.

El smoke reproducible está en `backend/scripts/smoke_pipeline_leases.py` y usa
una base SQLite temporal. No ejecuta operadores ni consume GPU.

## Límites

- El lease de ejecución de pipeline no reemplaza el fencing monotónico de
  `gpu:0`; protegen recursos distintos.
- Un proceso externo que ignore el repositorio de Forja no queda controlado por
  este contrato.
- La disponibilidad depende de un reloj UTC razonablemente coherente entre
  procesos de la misma máquina. El despliegue actual comparte host y SQLite.
- No se hace takeover antes del TTL sólo porque otro proceso parezca inactivo.
  La expiración durable es la autoridad.
