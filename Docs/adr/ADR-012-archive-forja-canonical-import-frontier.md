# ADR-012: frontera canónica de importación Archive → Forja

- Estado: aceptado
- Fecha: 2026-08-10

## Contexto

ADR-006 declaró a Forja como runtime y almacén operativo canónico y a Archive
Creative OS como paquete de dominio/políticas e importador. Hasta P1-E esa
separación era normativa, pero no existía un contrato ejecutable para mover
revisiones, artefactos, verificaciones y reparaciones desde Archive sin compartir
bases SQLite vivas ni duplicar autoridad.

Archive mantiene información útil de revisión: `design_revision_id`, artefactos
con SHA-256, lineage, verificaciones técnicas, repair records y decisiones de
review. Esas decisiones pertenecen a la historia de Archive y no equivalen a las
atestaciones humanas verificadas de Forja definidas por ADR-007.

## Decisión

La frontera es un intercambio por snapshot inmutable. Forja **nunca abre la base
operativa de Archive** como parte del runtime normal.

Archive exporta:

```text
archive-creative-os/forja-snapshot/1
```

para una revisión exacta. El exporter abre SQLite en modo read-only/query-only,
usa una transacción consistente y recalcula los SHA-256 de todos los artefactos
y evidencias referenciados. Las decisiones se exportan explícitamente con:

```text
forja_authority = audit_only
can_satisfy_forja_human_gate = false
```

Forja consume el snapshot mediante `backend/scripts/import_archive_snapshot.py`.
La operación tiene dos fases:

1. `--plan`: valida snapshot, paths, hashes, límites, referencias y autoridad sin
   copiar bytes ni registrar una importación;
2. `--apply`: repite toda la validación, copia los blobs al ArtifactStore
   direccionado por SHA-256 y registra el lineage canónico en SQLite.

`--apply` exige `--idempotency-key`. Una clave sólo puede pertenecer al mismo
snapshot exacto.

## Persistencia

La migración `0013_archive_import_frontier.sql` añade tablas separadas:

- `archive_import_snapshots`: snapshot exacto, identidad de proyecto/diseño/revisión
  y JSON original;
- `archive_import_mappings`: identidad externa → identidad canónica estable;
- `archive_import_artifacts`: artifact ID Archive → digest SHA-256 de Forja;
- `archive_import_lineage`: relaciones entre digests importados;
- `archive_import_records`: verificaciones, repairs, review bundles, evidencias y
  decisiones audit-only;
- `archive_import_attempts`: journal de apply/noop/conflict e idempotencia.

Las identidades canónicas derivadas son deterministas. Los artifacts usan su
SHA-256 directamente. Proyecto, diseño, revisión y records usan IDs derivados de
la identidad fuente; no dependen de orden de importación ni de memoria local.

## Conflictos e idempotencia

La importación falla cerrada si:

- la misma revisión externa ya fue ligada a otro snapshot SHA-256;
- un external artifact ID cambia de digest;
- un mapping externo cambia de identidad canónica;
- un record previamente observado cambia su payload inmutable;
- un archivo no coincide con su SHA-256;
- una ruta absoluta, `..` o symlink resuelto escapa del source root;
- el snapshot intenta conceder autoridad humana en Forja.

Reimportar el mismo snapshot es `noop`. Reusar la misma idempotency key con el
mismo snapshot reproduce el resultado; usarla con otro snapshot es conflicto.

## Autoridad

P1-E es deliberadamente una **frontera de evidencia**, no una promoción a
operación apparel.

El importer no escribe:

- `apparel_projects`;
- `apparel_designs`;
- `apparel_design_versions`;
- `apparel_approvals`;
- `pipeline_gate_decisions`.

Por tanto, un snapshot Archive no puede satisfacer `reviewer_*`, iniciar release ni
fabricar un ApparelSpec que no estaba presente en la fuente. Una futura
promoción Archive→apparel deberá ser una acción separada y explícita que consuma
este registro canónico ya importado.

## Consecuencias

- Forja continúa siendo la única autoridad operativa mutable.
- Archive puede evolucionar su DB sin acoplar el runtime Forja a sus tablas.
- Los bytes fuente quedan preservados en el ArtifactStore de Forja y sobreviven
  a la desaparición del workspace Archive.
- La procedencia y decisiones históricas siguen auditables sin elevarse a
  autoridad humana.
- La importación es local/admin; no se expone por HTTP una ruta capaz de leer
  paths arbitrarios del host.

## Límites

- El snapshot v1 no contiene un ApparelSpec completo. P1-E no intenta inferirlo.
- El snapshot y sus archivos deben permanecer estables durante un apply; Forja
  rehasha inmediatamente antes de copiar y comprueba el digest resultante.
- Los records se tratan como evidencia inmutable. Correcciones en Archive deben
  producir una revisión/snapshot nuevo, no reescribir una identidad ya importada.
