# ADR-005 — Aprobaciones append-only y maestro editable de apparel

Fecha: 2026-08-04
Estado: aceptado para R5

## Contexto

El piloto SKY-004 ya demostró un flujo técnico útil, pero dependía de scripts y
archivos cuyo estado no estaba conectado al motor de pipelines. Además, un run
bloqueado conservaba las compuertas de su creación: `resume` sin una forma
durable de registrar la aprobación volvía a bloquearse.

## Decisión

- Modelar proyectos, colecciones, versiones inmutables y aprobaciones de
  apparel en SQLite.
- Conservar las decisiones de compuerta en un log append-only separado de los
  inputs originales del run.
- Permitir que una aprobación de Atelier se enlace sólo a un run `apparel-v1`
  del mismo proyecto, diseño y versión.
- Prohibir gates preaprobados dentro del diseño o al crear un run
  `apparel-v1`.
- Entregar al operador un snapshot explícito `pipeline_gate_status` y volver a
  resolverlo antes de cada stage pendiente.
- Mantener el manifiesto técnico bloqueado; la autorización se decide en el
  último stage y exige arte, técnica, derechos, proveedor y muestra física.
- Construir ORA reproducible, convertirlo con Krita y aceptar el KRA sólo si el
  roundtrip conserva píxeles, alfa, dimensiones y estructura semántica.
- Reclamar cada run con un lease SQLite antes de ejecutar para que dos workers
  no dupliquen una etapa.
- Invalidar el lease durante recuperación; un proceso hijo sobreviviente no
  puede cerrar una etapa con un token obsoleto.
- Publicar cualquier cambio de una receta persistida con una versión nueva.

## Consecuencias

Una aprobación nueva puede reanudar un run sin falsificar su submission ni
perder decisiones anteriores. Las revocaciones son visibles y prevalecen. El
flujo produce entregables editables auditables, pero Krita sigue siendo una
capacidad externa obligatoria para completar la receta real.

La autorización HTTP aún confía en el entorno local; R7 añadirá identidad y
roles. Un manifiesto digital validado no certifica producción comercial.

## Verificación

- un run bloqueado recibe una decisión, se reanuda y conserva `inputs_json`;
- gates inexistentes, runs terminados y diseños ajenos se rechazan;
- no se aceptan gates embebidos ni una lista de seguridad debilitada;
- el lease permite un único ejecutor y los huérfanos quedan recuperables;
- partición exacta, alfa exterior, PPI, ORA, KRA y hashes tienen pruebas;
- el manifiesto permanece bloqueado sin proveedor y muestra física.
