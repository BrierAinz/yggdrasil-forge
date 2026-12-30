# ADR-004 — Proveedores y herramientas detrás de capacidades auditables

Fecha: 2026-08-04
Estado: aceptado para R4

## Contexto

ComfyUI, Seedream, Pillow y la galería estática existían como llamadas directas
desde servicios o routers. Una receta que quisiera alternar fuente, upscale o
formato debía conocer esas implementaciones. Tampoco existía un registro común
de capacidades, salud, costo conocido, idempotencia ni ejecución externa.

## Decisión

- Definir contratos de dominio para proveedor de imagen, upscale, operación
  raster, editable y entrega.
- Registrar adaptadores por nombre y capacidades declarativas.
- Conservar las fachadas v1 existentes mientras las nuevas recetas dependen de
  `provider_execute@1`.
- Seleccionar proveedor, operación y payload desde inputs del run.
- Persistir la ejecución antes de invocar una herramienta y enlazar todas las
  salidas al almacén SHA-256.
- Comprobar salud antes de ejecutar y aplicar timeout y circuit breaker.
- Reintentar sólo operaciones idempotentes; no reintentar generación cloud ni
  submissions ambiguos.
- Rechazar cualquier artefacto fuera del workspace.
- Sanear credenciales antes de persistir requests, responses o metadata.
- Exponer por HTTP descubrimiento, health, auditoría e importación manual; no
  exponer una ejecución genérica capaz de consumir GPU o crédito cloud.

## Consecuencias

Una receta puede alternar proveedores sin cambiar el motor ni su definición.
La importación manual tiene la misma trazabilidad durable que una llamada
automática. A cambio, cada integración debe declarar con honestidad sus límites
y transformar errores de SDK a errores de proveedor.

El catálogo sin `probe` no toca red. ComfyUI se marca como no verificado hasta
un probe real. Seedream sólo puede comprobar presencia de configuración sin
crear una generación facturable.

## Verificación

- la misma receta ejecuta dos proveedores seleccionados por inputs;
- importación permitida y escape de root rechazado;
- artefacto externo al workspace rechazado;
- requests y manifests sin secretos;
- reintentos limitados a idempotentes y circuito abierto tras fallos;
- Pillow reproducible, ORA reproducible y manifest con hashes verificables;
- API de catálogo, health, importación y auditoría bajo contrato OpenAPI.
