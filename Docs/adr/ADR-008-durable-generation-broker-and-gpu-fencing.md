# ADR-008: broker durable de generación y fencing de GPU

- Estado: aceptado
- Fecha: 2026-08-10
- Sustituye la exclusión GPU in-process descrita en ADR-003

## Contexto

Forja tenía tres caminos capaces de alcanzar ComfyUI o consumir GPU:

1. `GenerationEngine`, usado por `/generate`, agentes y secuencias;
2. ejecución directa de workflows y del provider ComfyUI;
3. operadores de pipelines protegidos por un `asyncio.Semaphore(1)`.

El semáforo sólo coordinaba un proceso. Dos instancias de Uvicorn, una ejecución
nativa junto a Docker o dos workers podían enviar trabajo simultáneo. Además,
el estado durable de Forja no distinguía el identificador público del trabajo
del `prompt_id` efímero asignado por ComfyUI. Un reinicio podía perder la
relación, y las rutas de cancelación actuaban sobre la cola global de ComfyUI,
incluyendo trabajo no creado por Forja.

## Decisión

SQLite sigue siendo la autoridad local. La migración
`0011_generation_broker.sql` añade:

- `generation_jobs`: orden durable, workflow, prioridad, estado, timeout,
  claim, resultado y error;
- `generation_job_events`: journal append-only de transiciones;
- `gpu_resource_leases`: propietario actual de `gpu:0`, heartbeat, expiración y
  fencing token monotónico.

### Identificadores

La API devuelve un `prompt_id` opaco de 32 caracteres que identifica el job de
Forja. El `prompt_id` externo de ComfyUI se persiste aparte como
`external_prompt_id`. Los clientes no necesitan conocerlo. Los identificadores
históricos de ComfyUI continúan siendo legibles mediante fallback directo.

### Claims y recuperación

Cada worker reclama un job con:

- owner;
- credencial de claim;
- expiración;
- heartbeat;
- `claim_fence` monotónico.

Una mutación terminal exige la credencial y el fence vigentes. Un worker
obsoleto no puede completar, fallar ni cancelar un job recuperado por otro.
Los claims expirados se recuperan al arrancar y también periódicamente mientras
el proceso permanece activo.

Si un job ya tiene `external_prompt_id`, la recuperación observa ese prompt y
no vuelve a enviarlo. El resultado y el historial terminal quedan persistidos,
por lo que una consulta posterior no depende de que ComfyUI conserve siempre su
historial.

### Ownership de GPU

Antes de enviar o ejecutar trabajo GPU, el propietario adquiere `gpu:0` en
SQLite. Cada adquisición incrementa `fencing_token`. El lease se renueva por
heartbeat y se comprueba antes de aceptar resultados. Perder el fence invalida
al propietario anterior, aunque su coroutine o thread todavía exista.

`PipelineEngine` usa el mismo recurso y ya no contiene un semáforo local.
`DesignBatchOperator` no adquiere un lease exterior: cada difusión que solicita
es un job del broker y posee `gpu:0` individualmente. Esto evita deadlock por
lease anidado y permite liberar GPU durante QA, hashing y composición CPU.

### Relación con la cola de ComfyUI

Antes de un submit nuevo, el broker comprueba que la cola de ComfyUI esté vacía.
Un prompt ajeno no se adopta ni se cancela; Forja espera mientras conserva el
fence local para impedir que otro camino suyo compita con ese trabajo físico.

La cancelación sólo opera sobre jobs de Forja:

- un job `queued` termina localmente sin contactar ComfyUI;
- un prompt pendiente se elimina por su ID exacto;
- un prompt activo se interrumpe únicamente cuando es el único prompt `running`,
  su ID coincide con el job y el worker conserva el fence de `gpu:0`;
- `cancel-all` no limpia ni interrumpe prompts extranjeros.

### Compatibilidad HTTP

No se añade Redis, PostgreSQL ni un servicio externo. `/generate`, agentes,
workflows guardados y providers conservan sus contratos de alto nivel; el
`prompt_id` cambia de procedencia, no de tipo. `/queue` muestra IDs públicos del
broker y sus cancelaciones son solicitudes durables de ownership restringido.

El status compatible con historial nunca expone workflow, credenciales de
claim ni credenciales del lease. Diagnósticos sólo publican conteos, propietario
lógico, expiración y fencing token.

## Invariantes

- Como máximo un propietario vigente puede poseer `gpu:0`.
- Cada nueva adquisición usa un fencing token mayor que la anterior.
- Un claim o lease vencido no puede cerrar trabajo después de un takeover.
- Recuperar un job con `external_prompt_id` no reenvía el workflow.
- Una entrada de history con estado de ejecución fallido nunca se proyecta como
  `completed` en el broker.
- Un ID externo no puede pertenecer a dos jobs.
- Cancelar desde Forja no afecta prompts que Forja no posee.
- `DesignBatchOperator` nunca mantiene un lease GPU mientras espera a su propio
  job del broker.
- Resultados terminales quedan persistidos antes de liberar ownership.

## Consecuencias

- Varias instancias que compartan la misma base SQLite coordinan jobs y GPU.
- Las generaciones aceptadas sobreviven a desconexiones del cliente y a
  reinicios recuperables.
- Los fallos de submit son asíncronos: la API puede aceptar el job y el error se
  registra después en su estado durable.
- Prioridad y cancelación pertenecen a Forja, no a una mutación global de la
  cola de ComfyUI.
- Las métricas pueden diferenciar pipeline runs y generation jobs.

## Límites explícitos

Existe una ventana inevitable entre que ComfyUI acepta `/prompt` y que Forja
persiste el ID devuelto. Un crash duro exactamente en esa ventana puede dejar
un prompt sin correlación y provocar un reenvío al recuperar. Cerrar ese último
caso requiere soporte idempotente del proveedor o un identificador impuesto por
el cliente que ComfyUI reconozca como clave única.

Cancelar un `asyncio.to_thread` no mata el thread subyacente. Por ello los
operadores GPU reales deben usar el broker o un subprocess terminable; el fence
impide aceptar un resultado obsoleto, pero no sustituye la terminación del
proceso externo.

El lease protege a instancias que respetan el contrato de Forja. Un programa
externo que invoque ComfyUI directamente sólo puede detectarse observando su
cola; no puede ser cercado desde SQLite.

Este corte fue validado con clientes ComfyUI deterministas y pruebas de
concurrencia sobre SQLite. No se inició generación ni trabajo GPU real.
