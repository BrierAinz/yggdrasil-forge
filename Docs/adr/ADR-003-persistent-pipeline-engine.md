# ADR-003 — Orquestador persistente separado de ComfyUI

Fecha: 2026-08-04
Estado: aceptado para R3

## Contexto

Forja podía generar imágenes y secuencias, pero una operación larga dependía del
request HTTP y del estado actual de ComfyUI. No existía una unidad persistente
que explicara qué etapa terminó, cuál falló, qué se podía reintentar o por qué un
trabajo seguía bloqueado después de reiniciar.

## Decisión

- Representar pipelines como recetas DAG inmutables identificadas por id,
  versión y SHA-256.
- Persistir runs, intentos de etapa, eventos y relaciones de artefactos en
  SQLite antes de anunciar éxito.
- Resolver operadores mediante un registro versionado con contratos de inputs,
  outputs, herramientas y recursos.
- Reutilizar checkpoints completados durante resume/retry.
- Deduplicar por huella de receta e inputs; exigir `force` para repetir.
- Ejecutar una cola local por prioridad con concurrencia CPU y exclusión GPU.
- Tratar ComfyUI como proveedor de operadores futuros, no como fuente del estado
  de Forja.
- Entregar eventos desde persistencia por consulta y SSE.
- Convertir runs huérfanos en `paused` al iniciar, con diagnóstico persistente.
- Aplicar rollback lógico sin borrar artefactos inmutables.

## Consecuencias

Un cierre ya no obliga a repetir etapas aprobadas ni deja runs falsamente
activos. El costo es que el scheduler actual pertenece a un solo proceso local;
un despliegue multiproceso necesitará leasing persistente o un adaptador de cola
distribuida antes de habilitar varios workers de servidor.

Los operadores son código confiable instalado en Forja. El motor restringe los
paths ofrecidos por su contexto y rechaza artefactos externos al workspace; esto
no pretende sandboxear código Python hostil de terceros.

## Verificación

- receta sintética completada sobre la base real con dos checkpoints y un
  artefacto SHA-256;
- fallo y retry sin repetir la etapa ya completada;
- pausa, resume, cancelación cooperativa y rollback lógico;
- recuperación simulada tras interrupción;
- prioridad pendiente y exclusión GPU con dos runs concurrentes;
- intento de `../escape.json` bloqueado sin crear el archivo;
- eventos reconstruidos por cursor y entregados por SSE;
- fuzzing aislado: 614 casos sin modificar el hash de la base real.
