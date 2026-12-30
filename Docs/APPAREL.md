# Forja Atelier y `apparel-v1@2`

R5 convierte el flujo técnico de playeras en una receta durable. El punto de
entrada es una fuente seleccionada para revisión; la receta valida checkpoints,
detiene el trabajo en aprobaciones explícitas, congela el arte aprobado y
produce maestros, máscaras, ORA, KRA, roundtrip de Krita, tablero de revisión y
un manifiesto SHA-256.

## Contrato del diseño

Cada versión de diseño es inmutable e incluye proyecto, colección, nombre,
SHA-256 de la fuente aprobada, colorways, métodos de impresión y un lienzo con
píxeles, PPI y dimensiones físicas coherentes. `release_gates` no es
configurable en `apparel-v1`: siempre exige:

- `reviewer_art_approved`;
- `reviewer_technical_approved`;
- `commercial_rights`;
- `supplier_specification`;
- `physical_sample`.

El estado de estas compuertas no puede incrustarse en el diseño. Las decisiones
se añaden a un registro append-only con actor derivado del contexto, versión,
SHA-256, evidencia y fecha.

## Flujo operativo

El camino principal ya está disponible sin terminal desde el área **Taller**:
crear la orden, adjuntar fuentes, iniciar `apparel-v1@2`, revisar gates,
registrar decisiones, reanudar el run y descargar artefactos. Los controles y
sus límites se describen en [ATELIER_UI.md](ATELIER_UI.md).

Para arte nuevo, **Forja Studio** reduce la entrada inicial a dos acciones:
**Crear diseños** inicia `design-batch-v1@8` y **Seleccionar para revisión**
fija un candidato que pasó QA técnica. Cada propuesta de v8 tiene su propio
`design-candidate-v1@2` durable; los reintentos son stage attempts del mismo
child y el status agrega `child_runs`/`failures` para auditar el lineage. La
selección sigue siendo idempotente, conserva linaje padre/hijo e inicia
`apparel-v1@2` bloqueado; no registra ni infiere una aprobación humana.
**Importar arte** mantiene disponible el flujo técnico manual. Véase
ADR-009.

1. Registrar proyecto, colección y diseño mediante `/api/v1/atelier`.
2. Crear un run de `apparel-v1` sin `gate_status` inicial.
3. Dejar que el run alcance una compuerta y quede `blocked`.
4. Crear un desafío con `POST /approvals/human/challenges`, incluyendo gate,
   decisión, `artifact_digest`, comentario y, si corresponde, `pipeline_run_id`.
5. Solicitar y decidir en Local Relay la orden `privileged` exacta devuelta por el
   desafío. Forja no puede emitir ese receipt.
6. Consumir una sola vez el receipt en `/approvals/direction`,
   `/approvals/art` o `/approvals/technical`, enviando `challenge_id`,
   `relay_run_id` y `relay_approval_id`.
7. Reanudar con `POST /api/v1/pipelines/runs/{run_id}/resume`.
8. Repetir para la aprobación técnica y las compuertas externas.

También existe una API genérica para recetas no Atelier:

- `GET /api/v1/pipelines/runs/{run_id}/gates`;
- `POST /api/v1/pipelines/runs/{run_id}/gates`.

Actualizar una compuerta no reescribe los inputs originales ni su huella. Un
rechazo posterior se conserva como una decisión nueva y pasa a ser el estado
vigente. Los runs completados, fallidos, cancelados o revertidos no aceptan
nuevas decisiones.

## Maestro técnico

El operador de master registra la fuente restaurada contra el arte aprobado,
limita el tamaño físico del arte, separa personaje y efectos con reconstrucción
exacta, conserva el negro interior y genera variantes clara/oscura, underpaint,
outline y máscaras de impresión/color.

El ORA se construye de forma reproducible con diez grupos semánticos. La fuente
bloqueada, logos y fondos de preview permanecen ocultos o no imprimibles. Krita
se ejecuta por CLI (`krita.com` en Windows), convierte ORA a KRA y exporta de
nuevo a PNG. El roundtrip exige dimensiones idénticas, 100 % de píxeles y alfa
iguales y presencia de todos los grupos esperados.

La CLI se resuelve desde `PATH` o desde `FORJA_KRITA_EXECUTABLE`. Si la variable
está definida pero no apunta a un archivo, el pipeline falla cerrado con una
causa explícita.

## Fallo cerrado

`MANIFEST.json` describe el paquete digital y permanece con
`commercial_release_authorized=false` mientras falte cualquier compuerta. El
stage final vuelve a evaluar las decisiones vigentes; una aprobación anterior
revocada bloquea la liberación. La QA digital no reemplaza ficha de proveedor,
calibración ni muestra física.

R7 limita el modo local a mutaciones loopback y exige token compartido para
mutaciones LAN; además registra las mutaciones en el journal HTTP. Esos actores
son principals de servicio con assurance `transport`, no humanos. Las compuertas
`reviewer_*` sólo cuentan si un desafío de un solo uso fue consumido con un receipt
verificado de Local Relay, según
ADR-007. La configuración está en
[SECURITY.md](SECURITY.md).

P1-E permite importar desde Archive Creative OS snapshots verificados de revisión,
artefactos, verificaciones y reparaciones. Esa frontera es sólo de evidencia:
las decisiones Archive se guardan como `audit_only` y nunca escriben
`apparel_approvals`, `pipeline_gate_decisions` ni un `reviewer_*`. Tampoco crea un
`apparel_design` operativo automáticamente, porque el snapshot v1 no contiene un
ApparelSpec completo. Véase
ADR-012.

## Supplier y manufacturing

Schema 16 agrega fichas append-only de proveedor y especificación de manufactura
sin modificar el master artístico ni satisfacer gates. El contrato, endpoints y
separación de autoridad están en [MANUFACTURING.md](MANUFACTURING.md).

## Piloto aceptado

Como evidencia técnica histórica, `SKY-004 ASHEN HEIR@1` completó once etapas
con `apparel-v1@2` en el run `6abd503e725b4642af594189d06d5cb4`, sin GPU ni
cloud. Sus decisiones fixture no constituyen autoridad humana vigente bajo
ADR-007. El roundtrip de Krita
conservó píxeles y alfa al 100 % y detectó los diez grupos. La liberación quedó
bloqueada por aprobación técnica, derechos documentados, ficha del proveedor y
muestra física. La evidencia y hashes están en BASELINE_R5.md.
