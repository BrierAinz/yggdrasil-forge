# ADR-006: runtime canónico y decisiones humanas explícitas

- Estado: aceptado
- Fecha: 2026-08-09

## Contexto

Forja y Archive Creative OS mantenían responsabilidades solapadas para proyectos,
diseños, artefactos, gates y auditoría. Además, Forja Studio trataba la selección
de un candidato como aprobación de dirección y arte, aceptando `authority` desde
el cliente. Una validación geométrica también podía terminar etiquetada como
arte final.

## Decisión

Forja es el runtime y almacén de dominio canónico. SQLite conserva proyectos,
versiones inmutables, artefactos, decisiones y runs. Archive Creative OS pasa a
ser un paquete de dominio y políticas: reglas de marca, recetas, perfiles,
prompts e importadores; no mantiene una segunda autoridad mutable.

Local Relay es el plano de control, coordinación, handoff y auditoría. ADR-007
implementa el enlace durable: la API no atribuye una acción a `Reviewer` por texto
del frontend y sólo proyecta gates humanos después de verificar y consumir un
receipt exacto del journal del Relay.

El contrato separa:

1. generación;
2. QA técnica;
3. selección para revisión;
4. aprobación humana explícita.

`select` fija el SHA-256, crea una versión inmutable e inicia `apparel-v1`
bloqueado. No escribe ni reanuda gates `reviewer_*`. Dirección, arte y técnica usan
endpoints separados; el actor se deriva del contexto de seguridad y la decisión
queda ligada a `design_version` y `artifact_digest`. Los gates del pipeline son
una proyección de ese registro canónico. Las decisiones humanas heredadas sin
identidad estructurada permanecen en auditoría, pero no cuentan para readiness.

Un artefacto automático se denomina `candidate_technical` o
`candidate-normalized.png`. `final` y `released` se reservan para estados
derivados después de todas las compuertas obligatorias.

## Consecuencias

- Seleccionar ya no equivale a aprobar ni a liberar.
- Los clientes genéricos no pueden escribir gates `reviewer_*`.
- Cambiar versión o SHA-256 exige decisiones nuevas.
- El JSON externo sólo configura o importa; SQLite es la autoridad operativa.
- No se añade PostgreSQL, Redis ni un runtime paralelo para Archive.
