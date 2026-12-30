# Persistencia local de Forja

Desde R2, `data/forja.sqlite3` es la autoridad para historial, estilos,
personajes, presets, settings, artefactos y linaje de galería. Los JSON
históricos continúan como espejos portables y puntos de importación compatibles;
no se borran.

## Operación

Desde R9, ejecutar desde la raíz mediante el supervisor:

```powershell
.\scripts\forja.ps1 migrate
.\scripts\forja.ps1 backup
.\scripts\forja.ps1 restore -BackupPath <backup.sqlite3>
```

La CLI `python -m app.persistence.cli` continúa como interfaz interna y añade
`status`, `export-json` y `retention`; el supervisor reutiliza esa lógica en vez
de duplicarla. `restore` y `migrate` exigen que la API esté detenida.

- `migrate` aplica SQL pendiente, importa JSON cuyo SHA-256 haya cambiado e
  indexa toda la galería. Repetirlo no duplica filas ni artefactos.
- `status` ejecuta `PRAGMA quick_check` y reporta versión, conteos, fuentes
  importadas, linaje y bytes de artefactos.
- `export-json` reconstruye los cinco espejos JSON mediante reemplazo atómico.
- `backup` usa la API de backup de SQLite, incluyendo el estado confirmado del
  WAL.
- `restore` valida el backup, conserva primero una copia de seguridad del estado
  actual y reemplaza la base bajo bloqueo exclusivo. Debe ejecutarse con el
  backend detenido para que no existan conexiones SQLite abiertas.

Las migraciones SQL viven en `backend/app/persistence/migrations/` y se aplican
en transacciones `BEGIN IMMEDIATE`. Antes de actualizar una base con versión
previa se crea una copia en `data/backups/migrations/`. El primer import de cada
JSON también se conserva en `data/backups/legacy/`.

P1-C eleva el esquema a **12** con `0012_pipeline_lease_expiry.sql`, que añade
heartbeat y expiración a los leases de ejecución de pipelines. Un lease activo
heredado de v11 se migra con su último timestamp conocido como expiración: se
prefiere recuperarlo de forma conservadora antes que asumir falsamente que un
proceso anterior sigue vivo. Véase
ADR-010.

P1-E eleva el esquema a **13** con `0013_archive_import_frontier.sql`. La
integración Archive→Forja no comparte SQLite entre runtimes: Archive produce un
snapshot inmutable y Forja registra snapshot, mappings, artifacts, lineage,
records de evidencia y attempts de importación en tablas `archive_import_*`.
Los bytes se copian al ArtifactStore SHA-256 de Forja. Las decisiones Archive se
conservan como `audit_only`; estas tablas no proyectan `apparel_approvals` ni
gates de pipeline. Véase
ADR-012.

El flujo administrativo exige plan antes de apply:

```powershell
uv run python scripts/import_archive_snapshot.py `
  --source-root <archive-workspace> `
  --snapshot <snapshot-relative.json> `
  --expected-sha256 <sha256> `
  --plan

uv run python scripts/import_archive_snapshot.py `
  --source-root <archive-workspace> `
  --snapshot <snapshot-relative.json> `
  --expected-sha256 <sha256> `
  --apply `
  --idempotency-key <stable-key>
```

`--snapshot` siempre es relativo a `--source-root`; paths absolutos o escapes
con `..`/symlinks se rechazan. Reutilizar una idempotency key con otro snapshot
también falla cerrado.

## Esquema actual y baseline

El acceptance inmutable de Framework v1 permanece en **schema 15** y se conserva
en `FRAMEWORK_V1_ACCEPTANCE.md`. El runtime aditivo actual usa **schema 18**:

- `0014_apparel_promotion_and_invalidations.sql` registra promociones Archive →
  Apparel e invalidaciones append-only;
- `0015_migration_checksums.sql` fija el SHA-256 de cada migración aplicada;
- `0016_manufacturing_records.sql` añade proveedores y especificaciones de
  manufactura ligadas a una revisión exacta;
- `0017_physical_sample_records.sql` añade muestras físicas y fotos append-only,
  separando problemas de calibración del rechazo artístico;
- `0018_commercial_release_records.sql` añade autorización comercial append-only,
  con decisiones y artefactos normalizados.

Los registros 16–18 son operativos y no modifican el master artístico. Una fila de
proveedor o muestra no satisface por sí sola un gate; la evidencia y la decisión
deben coincidir exactamente. La autorización comercial vuelve a evaluar los cinco
gates dentro de la misma transacción y no publica ni despliega externamente.

Una migración aplicada nunca se edita. Si el archivo comprometido falta o su hash no
coincide con `schema_migrations`, el arranque y las herramientas de recuperación
fallan cerrado. Véanse [MANUFACTURING.md](MANUFACTURING.md),
RELEASE_RUNBOOK.md y
[BACKUP_RESTORE_RUNBOOK.md](BACKUP_RESTORE_RUNBOOK.md).

## Artefactos y linaje

El almacén predeterminado es `data/artifacts/sha256/<prefijo>/<digest>`. El
nombre físico depende sólo del contenido, por lo que archivos idénticos comparten
un blob aunque tengan nombres distintos. La extensión, MIME, tamaño, clase y
metadata permanecen en SQLite.

Cada imagen visible se clasifica como:

- `run`: existe una entrada del historial que declara ese nombre de archivo;
- `legacy`: el archivo existe, pero no hay una ejecución demostrable.

El endpoint `GET /api/v1/images/{name}/metadata` incluye este linaje. Borrar una
imagen de la galería marca la entrada como eliminada, pero conserva el artefacto
inmutable.

## Retención

```powershell
uv run python -m app.persistence.cli retention
uv run python -m app.persistence.cli retention --apply
```

El primer comando es dry-run. Sólo pueden purgarse `temporary`, `preview` y
`cache`; `output` nunca entra en retención. Los plazos predeterminados son 7, 30
y 14 días, configurables con:

- `FORJA_RETENTION_TEMPORARY_DAYS`
- `FORJA_RETENTION_PREVIEW_DAYS`
- `FORJA_RETENTION_CACHE_DAYS`

`FORJA_DB_PATH` y `FORJA_ARTIFACTS_DIR` permiten reubicar base y almacén sin
codificar rutas de una máquina en la aplicación.
