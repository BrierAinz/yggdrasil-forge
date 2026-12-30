# ADR-002 — SQLite autoritativo con espejos JSON y artefactos por contenido

Fecha: 2026-08-04
Estado: aceptado para R2

## Contexto

El estado mutable de Forja estaba repartido entre cinco JSON y el directorio de
salida. Cada escritura reemplazaba un archivo completo sin bloqueo; dos procesos
podían perder cambios y una interrupción podía dejar JSON truncado. La galería
tampoco distinguía una imagen ligada a una generación de un archivo heredado.

## Decisión

- Usar SQLite en modo WAL y `synchronous=FULL` como autoridad local.
- Aplicar migraciones SQL numeradas, transaccionales y con backup previo.
- Mantener los JSON como espejos atómicos e importadores compatibles basados en
  huella SHA-256; no eliminarlos durante la transición.
- Conservar binarios inmutables en un almacén SHA-256 deduplicado.
- Registrar cada imagen visible como `run` o `legacy` y conservar su estado de
  borrado.
- Limitar la retención automática a clases descartables; un `output` no puede ser
  purgado por esta política.
- Preservar las funciones públicas de `history`, `styles`, `characters`,
  `generation_presets` y `settings` como fachadas de compatibilidad.

## Consecuencias

La escritura operativa ya no depende de leer/modificar/reemplazar listas
completas sin transacción. Un fallo entre actualizar SQLite y refrescar el espejo
no destruye la versión JSON anterior; el siguiente ciclo puede reconstruirla.
Los blobs repetidos ocupan una sola copia y la eliminación visual no destruye el
maestro registrado.

El costo es mantener temporalmente doble representación y sincronización por
huella. SQLite sigue siendo de una sola máquina; una necesidad multiusuario real
requerirá el adaptador PostgreSQL previsto, no compartir el archivo SQLite por
red.

## Verificación

- migración repetida sin filas duplicadas;
- migración SQL fallida sin tabla parcial ni pérdida de datos;
- escritura atómica interrumpida conserva el archivo anterior;
- backup y restauración verificados;
- deduplicación y precedencia de artefactos permanentes sobre caché;
- galería ligada a ejecución o marcada honestamente como legado;
- 1,523 pruebas backend aprobadas con la compuerta de colección completa.
