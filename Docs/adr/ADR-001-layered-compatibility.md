# ADR-001 — Modularización gradual con fachadas compatibles

Fecha: 2026-08-04  
Estado: aceptado para R1

## Contexto

Forja creció alrededor de routers FastAPI, servicios con varias responsabilidades
y dos componentes React que concentraban estado, reglas y presentación. Cambiar
todo a la vez habría roto importaciones históricas, monkeypatches de pruebas y el
contrato OpenAPI que ya consumen la UI y las automatizaciones.

## Decisión

Adoptar capas gradualmente:

- `domain`: vocabulario, constantes y errores sin HTTP;
- `application`: orquestación de casos de uso y composición de generación;
- `adapters`: fronteras con infraestructura externa;
- `api`: esquemas Pydantic y traducción de errores a HTTP;
- `routers` y `services` históricos: fachadas de compatibilidad durante la
  migración.

La compatibilidad se protege de tres formas:

1. Los routers reexportan los nombres de esquemas que antes definían.
2. `GenerationEngine` conserva su clase y todos sus métodos mediante mixins de
   aplicación; también conserva el punto de parcheo histórico de
   `ComfyUIClient`.
3. Un test normaliza y firma el OpenAPI completo. Cualquier cambio accidental en
   rutas, defaults, respuestas o nombres de componentes falla antes de integrarse.

En React, los archivos históricos siguen siendo los puntos de entrada. Su estado
y acciones viven en controladores/hooks, mientras la presentación se divide por
dominio. No cambia el DOM observable ni las llamadas al backend.

## Consecuencias

Positivas:

- cada módulo productivo principal queda aproximadamente dentro de 500–700
  líneas;
- las capas nuevas pueden evolucionar sin una migración destructiva;
- el contrato v1 y los imports existentes quedan cubiertos por pruebas;
- proyecto, personajes, parámetros, galería y ControlNet pueden cambiar de forma
  independiente.

Costos:

- durante la transición existen fachadas y reexportaciones deliberadas;
- algunos nombres `__module__` de Pydantic se preservan explícitamente para que
  OpenAPI no renombre componentes equivalentes;
- retirar las rutas históricas exige una versión mayor o una deprecación formal.

## Alternativas descartadas

- Reescritura completa: demasiado riesgo para una base con más de 1,500 pruebas.
- Microservicios inmediatos: agregan despliegue y fallos de red sin resolver el
  acoplamiento interno.
- Cambiar el contrato y adaptar consumidores después: rompe la condición de R1
  de conservar comportamiento.

## Verificación

- OpenAPI normalizado: SHA-256
  `acbcc24981be1e42a0d16cafacefb2807a4ac4d9810fd69066273813bb576758`.
- Backend: Ruff y mypy sin hallazgos; 1,511 pruebas aprobadas.
- Frontend: TypeScript y build aprobados; 195 pruebas aprobadas.
