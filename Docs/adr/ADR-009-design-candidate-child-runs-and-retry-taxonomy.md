# ADR-009: child runs de candidato, taxonomía de retries y cancelación provider-aware

- Estado: aceptado
- Fecha: 2026-08-10
- Depende de: ADR-008

## Contexto

`design-batch-v1@6` conservaba todos los candidatos y sus reintentos dentro de
un solo stage. El manifiesto permitía recuperar candidatos terminados, pero la
base durable no podía responder de forma independiente qué intento pertenecía a
qué candidato ni si un fallo era realmente seguro para reintentar.

Además, el loop del operador trataba prácticamente cualquier excepción como
motivo para intentar otra generación. Eso mezcla fallos transitorios, QA,
requests inválidos y cancelaciones bajo una misma política. La cancelación del
parent tampoco expresaba de manera explícita qué provider podía detener trabajo
en vuelo.

## Decisión

### Un child run por candidato

`design-batch-v1@7` crea un `design-candidate-v1@1` por `candidate_index`. El
child usa `parent_run_id` del batch y su workspace vive bajo:

```text
<parent-workspace>/artifacts/design-batch/<index>/
```

Los retries reutilizan el mismo child. Cada nueva ejecución del stage
`candidate` incrementa `attempt`, por lo que SQLite es la autoridad del historial
de intentos. El parent sólo compone el manifiesto, el review board y la vista
agregada.

La deduplicación de un child incluye `parent_run_id`; candidatos con los mismos
inputs en dos batches distintos no comparten run. Para no romper compatibilidad,
los runs top-level conservan exactamente la huella de dedupe anterior.

### Retry taxonomy explícita

Los fallos clasificados persisten:

- `retry_class`;
- `retryable` / `safe_to_retry`;
- `provider`;
- `hard_cancel`;
- tipo y mensaje saneados.

Clases iniciales:

- `invalid_request`: permanente;
- `transient_provider`: retryable;
- `timeout`: retryable;
- `resource_lost`: retryable;
- `qa_rejected`: retryable porque otro candidato puede corregirlo;
- `invalid_output`: retryable;
- `execution_failure`: retryable cuando el provider aceptó el trabajo pero no
  produjo una ejecución válida;
- `cancelled`: terminal y no retryable;
- `unknown`: no retryable por defecto.

`safe_retry` ya no acepta cualquier run `failed`: exige que el error persistido
declare `safe_to_retry=true`. Un proceso recuperado desde un stage huérfano
continúa usando la ruta especial de recuperación existente.

### Cancelación provider-aware

El parent propaga `cancel_requested` al child incluso cuando otro worker posee el
child. El operador de candidato consulta esa señal mientras espera el broker.

Para ComfyUI, el identificador externo del trabajo creativo es el job durable del
broker de ADR-008. La cancelación llama `broker.cancel(job_id)`, que sólo puede
eliminar/interrumpir el prompt exacto que Forja posee. La decisión se registra
con `provider=comfyui` y `hard_cancel=true`.

No se asume hard cancellation para providers que no tienen ese contrato. Sus
fallos pueden ser retryables, pero `hard_cancel=false` hasta que el adaptador
publique una semántica segura equivalente.

## Invariantes

- Un `candidate_index` tiene como máximo un child run durable por parent e
  inputs de la receta vigente.
- Dos parents distintos nunca deduplican al mismo child.
- Reintentar un candidato crea otro stage attempt en el mismo child.
- Un error no clasificado no es retryable.
- Una validación inválida no consume intentos adicionales.
- Cancelar el parent marca el child; si el provider es ComfyUI, la cancelación
  llega al broker job poseído.
- Un child running en otro proceso recibe la cancelación por SQLite, no mediante
  memoria local.
- Los campos anteriores del status de design-batch permanecen; `child_runs` y
  `failures` son aditivos.

## Consecuencias

- La trazabilidad pasa de «batch tuvo N intentos» a lineage exacto por candidato.
- La recuperación puede decidir retries leyendo estado durable, sin interpretar
  mensajes libres.
- Los candidatos completados siguen siendo utilizables aunque otros agoten su
  presupuesto.
- El parent permanece como unidad de UX/API y el child como unidad de ejecución.
- El manifiesto vigente pasa a `forja-design-batch/7`.

## Límites

La hard cancellation se valida contra el broker mediante dobles deterministas;
este corte no ejecuta GPU real. Un proceso externo que use ComfyUI sin respetar
el broker sigue fuera del dominio de ownership de Forja, igual que en ADR-008.

Un provider cloud que no ofrezca cancelación remota puede dejar una operación
en curso aunque el pipeline local ya esté cancelado. Ese adaptador debe declarar
y probar su propio contrato antes de marcar `hard_cancel=true`.
