from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.persistence import atomic
from app.persistence.artifacts import ArtifactStore, ImageLineageRepository
from app.persistence import cli
from app.persistence.database import Database
from app.persistence.documents import DocumentRepository
from app.persistence.history_repository import HistoryRepository
from app.persistence.legacy import import_json_if_changed, write_json_mirror
from app.persistence.paths import database_path
from app.persistence.retention import prune_artifacts
from app.services import gallery, history


def test_migrations_are_versioned_and_idempotent(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')

    first = database.migrate()
    with sqlite3.connect(database.path) as connection:
        checksums = connection.execute(
            'SELECT sha256 FROM schema_migrations ORDER BY version'
        ).fetchall()
    second = database.migrate()

    assert first.previous_version == 0
    assert first.current_version == 18
    assert first.applied == (
        '0001_core.sql',
        '0002_image_lineage.sql',
        '0003_pipelines.sql',
        '0004_provider_executions.sql',
        '0005_apparel.sql',
        '0006_pipeline_leases.sql',
        '0007_pipeline_gate_decisions.sql',
        '0008_security_audit.sql',
        '0009_apparel_decision_identity.sql',
        '0010_apparel_human_attestations.sql',
        '0011_generation_broker.sql',
        '0012_pipeline_lease_expiry.sql',
        '0013_archive_import_frontier.sql',
        '0014_apparel_promotion_and_invalidations.sql',
        '0015_migration_checksums.sql',
        '0016_manufacturing_records.sql',
        '0017_physical_sample_records.sql',
        '0018_commercial_release_records.sql',
        )
    assert second.previous_version == 18
    assert second.current_version == 18
    assert second.applied == ()
    assert len(checksums) == 18
    assert all(
        isinstance(row[0], str) and len(row[0]) == 64 for row in checksums
    )
    assert database.quick_check() == 'ok'


def test_pipeline_lease_upgrade_expires_legacy_active_owner(tmp_path: Path) -> None:
    from app.application.pipelines.operators import synthetic_recipe
    from app.persistence.pipeline_repository import PipelineRepository

    source = Path(__file__).parents[1] / 'app' / 'persistence' / 'migrations'
    migrations = tmp_path / 'migrations'
    migrations.mkdir()
    for migration in sorted(source.glob('*.sql')):
        version = int(migration.stem.split('_', 1)[0])
        if version <= 11:
            (migrations / migration.name).write_bytes(migration.read_bytes())

    database = Database(tmp_path / 'legacy.sqlite3')
    database.migrations_dir = migrations
    assert database.migrate().current_version == 11
    repository = PipelineRepository(database)
    definition = synthetic_recipe()
    repository.save_recipe(definition)
    run_id = 'a' * 32
    legacy_iso = '2020-01-01T00:00:00+00:00'
    with database.transaction() as connection:
        connection.execute(
            'INSERT INTO pipeline_runs('
            'run_id, recipe_id, recipe_version, recipe_fingerprint, input_fingerprint, '
            'dedupe_key, inputs_json, workspace_rel, status, priority, created_iso, '
            'updated_iso, started_iso, lease_token, lease_started_iso'
            ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                run_id,
                definition.id,
                definition.version,
                definition.fingerprint,
                'b' * 64,
                'c' * 64,
                '{"value":"legacy-owner"}',
                'runs/legacy-owner',
                'running',
                0,
                legacy_iso,
                legacy_iso,
                legacy_iso,
                'legacy-process',
                legacy_iso,
            ),
        )

    migration_12 = source / '0012_pipeline_lease_expiry.sql'
    (migrations / migration_12.name).write_bytes(migration_12.read_bytes())
    upgraded = database.migrate()

    assert upgraded.previous_version == 11
    assert upgraded.current_version == 12
    state = repository.get_run(run_id, include_stages=False)
    assert state['lease_heartbeat_iso'] == legacy_iso
    assert state['lease_expires_iso'] == legacy_iso
    assert state['lease_active'] is False
    assert repository.recover_orphans() == [run_id]
    assert repository.get_run(run_id, include_stages=False)['status'] == 'paused'


def test_failed_migration_keeps_previous_schema_and_data(tmp_path: Path) -> None:
    migrations = tmp_path / 'migrations'
    migrations.mkdir()
    (migrations / '0001_start.sql').write_text(
        'CREATE TABLE durable(value TEXT NOT NULL);', encoding='utf-8'
    )
    database = Database(tmp_path / 'forja.sqlite3')
    database.migrations_dir = migrations
    database.migrate()
    with database.transaction() as connection:
        connection.execute("INSERT INTO durable(value) VALUES ('safe')")

    (migrations / '0002_broken.sql').write_text(
        'CREATE TABLE partial(value TEXT); THIS IS NOT SQL;', encoding='utf-8'
    )
    with pytest.raises(sqlite3.DatabaseError):
        database.migrate()

    with sqlite3.connect(database.path) as connection:
        assert connection.execute('SELECT value FROM durable').fetchone() == ('safe',)
        assert connection.execute('SELECT MAX(version) FROM schema_migrations').fetchone() == (1,)
        partial = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='partial'"
        ).fetchone()
        assert partial is None
    assert list((tmp_path / 'backups' / 'migrations').glob('*.sqlite3'))


def test_restore_backup_replaces_current_database(tmp_path: Path) -> None:
    migrations = tmp_path / 'migrations'
    migrations.mkdir()
    (migrations / '0001_start.sql').write_text(
        'CREATE TABLE durable(value TEXT NOT NULL);', encoding='utf-8'
    )
    database = Database(tmp_path / 'forja.sqlite3')
    database.migrations_dir = migrations
    database.migrate()
    with database.transaction() as connection:
        connection.execute("INSERT INTO durable(value) VALUES ('before')")
    (migrations / '0002_more.sql').write_text(
        'CREATE TABLE second(value TEXT);', encoding='utf-8'
    )
    report = database.migrate()
    assert report.backup_path is not None
    with database.transaction() as connection:
        connection.execute("UPDATE durable SET value = 'after'")

    safety_backup = database.restore_backup(report.backup_path)

    assert safety_backup is not None
    with sqlite3.connect(database.path) as connection:
        assert connection.execute('SELECT value FROM durable').fetchone() == ('before',)


def test_interrupted_atomic_write_preserves_previous_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / 'state.json'
    target.write_text('{"version": 1}', encoding='utf-8')

    def fail_replace(source: Path, destination: Path) -> None:
        raise OSError(f'interrupted: {source} -> {destination}')

    monkeypatch.setattr(atomic.os, 'replace', fail_replace)
    with pytest.raises(OSError, match='interrupted'):
        atomic.atomic_write_json(target, {'version': 2})

    assert target.read_text(encoding='utf-8') == '{"version": 1}'
    assert list(tmp_path.glob('.state.json.*.tmp')) == []


def test_document_replace_is_atomic(tmp_path: Path) -> None:
    repository = DocumentRepository(Database(tmp_path / 'forja.sqlite3'), 'styles')
    repository.replace_all([{'id': 'one'}], lambda item, _index: str(item['id']))

    with pytest.raises(ValueError, match='duplicate'):
        repository.replace_all(
            [{'id': 'same'}, {'id': 'same'}],
            lambda item, _index: str(item['id']),
        )

    assert repository.all() == [{'id': 'one'}]


def test_legacy_import_is_idempotent_and_tracks_source_changes(tmp_path: Path) -> None:
    path = tmp_path / 'styles.json'
    path.write_text('[{"id": "one"}]', encoding='utf-8')
    database = Database(tmp_path / 'forja.sqlite3')
    repository = DocumentRepository(database, 'styles')

    def accept(raw: Any) -> list[dict[str, Any]] | None:
        return raw if isinstance(raw, list) and all(isinstance(item, dict) for item in raw) else None

    def persist(value: list[dict[str, Any]] | dict[str, Any]) -> None:
        assert isinstance(value, list)
        repository.replace_all(value, lambda item, _index: str(item['id']))

    first = import_json_if_changed(database, path, 'styles', accept, persist)
    second = import_json_if_changed(database, path, 'styles', accept, persist)
    path.write_text('[{"id": "two"}]', encoding='utf-8')
    third = import_json_if_changed(database, path, 'styles', accept, persist)

    assert (first.state, second.state, third.state) == ('imported', 'unchanged', 'imported')
    assert repository.all() == [{'id': 'two'}]
    assert first.backup_path is not None and first.backup_path.is_file()
    with database.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM legacy_imports').fetchone()[0] == 1


def test_json_mirror_records_its_fingerprint(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    target = tmp_path / 'characters.json'
    write_json_mirror(database, target, 'characters', [{'id': 'one'}])

    assert json.loads(target.read_text(encoding='utf-8')) == [{'id': 'one'}]
    with database.connect() as connection:
        row = connection.execute(
            "SELECT row_count FROM legacy_imports WHERE source_kind='characters'"
        ).fetchone()
    assert row is not None and row['row_count'] == 1


def test_artifacts_are_deduplicated_and_gallery_lineage_is_honest(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    store = ArtifactStore(database, tmp_path / 'artifacts')
    lineage = ImageLineageRepository(database, store)
    source = tmp_path / 'image.png'
    source.write_bytes(b'same image bytes')

    first = store.put_file(source, kind='output')
    second = store.put_file(source, kind='output')
    legacy = lineage.register(source)
    HistoryRepository(database).append(
        {'prompt_id': 'run-1', 'params': {}, 'images': ['image.png']}
    )
    linked = lineage.register(source)

    assert first.digest == second.digest
    assert first.path == second.path
    assert legacy['classification'] == 'legacy'
    assert linked['classification'] == 'run'
    assert linked['history_entry_id'] is not None
    with database.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0] == 1


def test_gallery_reconcile_batches_unchanged_lineage_without_rehashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    store = ArtifactStore(database, tmp_path / 'artifacts')
    lineage = ImageLineageRepository(database, store)
    images = [tmp_path / f'image-{index}.png' for index in range(3)]
    for index, image in enumerate(images):
        image.write_bytes(f'image-{index}'.encode())

    first = lineage.reconcile(images)
    HistoryRepository(database).append(
        {'prompt_id': 'run-batched', 'params': {}, 'images': [images[1].name]}
    )

    def unexpected_put(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError('unchanged reconciliation must not hash artifacts again')

    monkeypatch.setattr(store, 'put_file', unexpected_put)
    second = lineage.reconcile(images)

    assert first == second == {'registered': 3, 'missing': 0}
    assert lineage.get(images[0].name)['classification'] == 'legacy'
    assert lineage.get(images[1].name)['classification'] == 'run'


def test_retention_never_prunes_outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    store = ArtifactStore(database, tmp_path / 'artifacts')
    output = tmp_path / 'output.png'
    cache = tmp_path / 'cache.bin'
    output.write_bytes(b'output')
    cache.write_bytes(b'cache')
    output_record = store.put_file(output, kind='output')
    cache_record = store.put_file(cache, kind='cache')
    old = (datetime.now(timezone.utc) - timedelta(days=100)).isoformat()
    with database.transaction() as connection:
        connection.execute('UPDATE artifacts SET last_accessed_iso = ?', (old,))
    monkeypatch.setenv('FORJA_RETENTION_CACHE_DAYS', '1')

    result = prune_artifacts(database, store.root)

    assert cache_record.digest in result.deleted
    assert output_record.digest not in result.deleted
    assert output_record.path.is_file()
    assert not cache_record.path.exists()


def test_permanent_kind_wins_when_content_was_cached_first(tmp_path: Path) -> None:
    database = Database(tmp_path / 'forja.sqlite3')
    store = ArtifactStore(database, tmp_path / 'artifacts')
    source = tmp_path / 'same.bin'
    source.write_bytes(b'identical')

    store.put_file(source, kind='cache')
    record = store.put_file(source, kind='output')
    duplicate = store.put_file(source, kind='cache')

    with database.connect() as connection:
        row = connection.execute(
            'SELECT kind FROM artifacts WHERE digest = ?', (record.digest,)
        ).fetchone()
    assert row is not None and row['kind'] == 'output'
    assert duplicate.kind == 'output'


def test_gallery_metadata_exposes_lineage_and_delete_marks_it(
    client: Any, tmp_path: Path
) -> None:
    image = tmp_path / 'legacy.png'
    image.write_bytes(b'not a decoded PNG, but a valid gallery artifact')

    listed = client.get('/api/v1/images')
    metadata = client.get('/api/v1/images/legacy.png/metadata')

    assert listed.status_code == 200
    assert metadata.status_code == 200
    assert metadata.json()['lineage']['classification'] == 'legacy'
    history.append_entry('run-1', {'prompt': 'x'})
    assert history.attach_images('run-1', ['legacy.png']) is True
    assert gallery.image_lineage('legacy.png')['classification'] == 'run'

    deleted = client.delete('/api/v1/images/legacy.png')

    assert deleted.status_code == 200
    database = Database(database_path(history._HISTORY_PATH))
    with database.connect() as connection:
        row = connection.execute(
            "SELECT deleted_iso FROM image_lineage WHERE filename='legacy.png'"
        ).fetchone()
    assert row is not None and row['deleted_iso'] is not None


def test_cli_retention_is_dry_run_unless_apply(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bool] = []

    def retention(*, dry_run: bool) -> dict[str, Any]:
        calls.append(dry_run)
        return {'dry_run': dry_run}

    monkeypatch.setattr(cli, 'run_retention', retention)

    assert cli.execute(['retention']) == {'dry_run': True}
    assert cli.execute(['retention', '--apply']) == {'dry_run': False}
    assert calls == [True, False]
