"""High-level persistence operations used by automation and the CLI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.persistence.database import Database
from app.persistence.paths import artifact_root, database_path
from app.persistence.retention import prune_artifacts


def _runtime_database() -> Database:
    from app.services import history

    return Database(database_path(history._HISTORY_PATH))


def migrate_legacy() -> dict[str, Any]:
    """Migrate every mutable legacy source and index the complete gallery."""
    from app.application.apparel.recipe import apparel_v1_recipe, apparel_v1_selected_recipe
    from app.application.design_batches import design_batch_recipe
    from app.application.pipelines.operators import synthetic_recipe
    from app.services import characters, gallery, generation_presets, history, settings, styles

    from app.persistence.pipeline_repository import PipelineRepository

    database = _runtime_database()
    migration = database.migrate()
    PipelineRepository(database).save_recipe(synthetic_recipe())
    repository = PipelineRepository(database)
    repository.save_recipe(apparel_v1_recipe())
    repository.save_recipe(apparel_v1_selected_recipe())
    PipelineRepository(database).save_recipe(design_batch_recipe())
    counts = {
        'history': len(history._load_entries()),
        'styles': len(styles._load_styles()),
        'characters': len(characters._load_characters()),
        'generation_presets': len(generation_presets._load_presets()),
        'settings': len(settings.get_settings()),
        'gallery': len(gallery.list_images(limit=1_000_000)),
        'pipeline_recipes': len(PipelineRepository(database).list_recipes()),
    }
    return {
        'database': str(database.path),
        'previous_version': migration.previous_version,
        'current_version': migration.current_version,
        'applied': list(migration.applied),
        'migration_backup': (
            str(migration.backup_path) if migration.backup_path is not None else None
        ),
        'counts': counts,
        'quick_check': database.quick_check(),
    }


def persistence_status() -> dict[str, Any]:
    database = _runtime_database()
    with database.connect() as connection:
        version = connection.execute(
            'SELECT COALESCE(MAX(version), 0) FROM schema_migrations'
        ).fetchone()[0]
        documents = {
            str(row['collection']): int(row['count'])
            for row in connection.execute(
                'SELECT collection, COUNT(*) AS count FROM documents GROUP BY collection'
            ).fetchall()
        }
        history = int(connection.execute('SELECT COUNT(*) FROM history_entries').fetchone()[0])
        lineage = {
            str(row['classification']): int(row['count'])
            for row in connection.execute(
                'SELECT classification, COUNT(*) AS count FROM image_lineage '
                'WHERE deleted_iso IS NULL GROUP BY classification'
            ).fetchall()
        }
        artifacts = {
            str(row['kind']): {'count': int(row['count']), 'bytes': int(row['bytes'] or 0)}
            for row in connection.execute(
                'SELECT kind, COUNT(*) AS count, SUM(size_bytes) AS bytes '
                'FROM artifacts GROUP BY kind'
            ).fetchall()
        }
        imports = {
            str(row['source_kind']): int(row['row_count'])
            for row in connection.execute(
                'SELECT source_kind, row_count FROM legacy_imports'
            ).fetchall()
        }
        pipeline_runs = {
            str(row['status']): int(row['count'])
            for row in connection.execute(
                'SELECT status, COUNT(*) AS count FROM pipeline_runs GROUP BY status'
            ).fetchall()
        }
        pipeline_counts = {
            'recipes': int(
                connection.execute('SELECT COUNT(*) FROM pipeline_recipes').fetchone()[0]
            ),
            'runs': sum(pipeline_runs.values()),
            'events': int(
                connection.execute('SELECT COUNT(*) FROM pipeline_events').fetchone()[0]
            ),
        }
        provider_executions = {
            str(row['status']): int(row['count'])
            for row in connection.execute(
                'SELECT status, COUNT(*) AS count FROM provider_executions GROUP BY status'
            ).fetchall()
        }
        apparel_counts = {
            'projects': int(connection.execute('SELECT COUNT(*) FROM apparel_projects').fetchone()[0]),
            'collections': int(
                connection.execute('SELECT COUNT(*) FROM apparel_collections').fetchone()[0]
            ),
            'designs': int(connection.execute('SELECT COUNT(*) FROM apparel_designs').fetchone()[0]),
            'approvals': int(
                connection.execute('SELECT COUNT(*) FROM apparel_approvals').fetchone()[0]
            ),
        }
    return {
        'database': str(database.path),
        'schema_version': int(version),
        'quick_check': database.quick_check(),
        'documents': documents,
        'history': history,
        'lineage': lineage,
        'artifacts': artifacts,
        'legacy_imports': imports,
        'pipelines': {**pipeline_counts, 'by_status': pipeline_runs},
        'providers': {
            'executions': sum(provider_executions.values()),
            'by_status': provider_executions,
        },
        'apparel': apparel_counts,
    }


def export_json_mirrors() -> dict[str, Any]:
    """Refresh all portable JSON mirrors from the authoritative database."""
    from app.services import characters, generation_presets, history, settings, styles

    history_entries = history._load_entries()
    style_entries = styles._load_styles()
    character_entries = characters._load_characters()
    preset_entries = generation_presets._load_presets()
    current_settings = settings.get_settings()

    history._save_entries(history_entries)
    styles._save_styles(style_entries)
    characters._save_characters(character_entries)
    generation_presets._save_presets(preset_entries)
    settings.update_settings(current_settings)
    return {
        'history': len(history_entries),
        'styles': len(style_entries),
        'characters': len(character_entries),
        'generation_presets': len(preset_entries),
        'settings': len(current_settings),
    }


def backup_database() -> Path:
    return _runtime_database().create_backup()


def restore_database(backup: Path) -> Path | None:
    return _runtime_database().restore_backup(backup)


def run_retention(*, dry_run: bool) -> dict[str, Any]:
    database = _runtime_database()
    result = prune_artifacts(
        database,
        artifact_root(database.path),
        dry_run=dry_run,
    )
    return {
        'dry_run': dry_run,
        'examined': result.examined,
        'deleted': list(result.deleted),
        'missing': list(result.missing),
    }
