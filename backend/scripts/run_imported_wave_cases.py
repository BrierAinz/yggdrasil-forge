"""Run selected production-wave cases through durable imported candidate execution.

This is an internal administrative adapter. It deliberately creates standalone
design-batch -> design-candidate lineage and never writes Apparel authority or
commercial-release state.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.application.design_batches import design_batch_recipe
from app.application.pipelines.runtime import PipelineRuntime
from app.persistence.atomic import atomic_write_json
from app.persistence.database import Database
from app.persistence.paths import artifact_root, database_path, workspace_root
from scripts.admit_production_wave import admit_wave
from scripts.backup_restore_drill import (
    _artifact_inventory,
    _copy_artifacts,
    _sha256,
    _sqlite_backup,
)
from scripts.preflight_production_wave import _asset_path, _trusted_asset_roots


SCHEMA = 'forja-wave-admin-imported-processing/1'
ALLOWED_CASES = ('A_clean', 'B_alpha_edges')
AUTHORITY_TABLES = (
    'apparel_approvals',
    'apparel_human_challenges',
    'apparel_manufacturing_specifications',
    'apparel_physical_samples',
    'apparel_commercial_releases',
)
MINIMUM_FREE_MARGIN = 256 * 1024 * 1024


class ImportedWaveExecutionError(RuntimeError):
    """The administrative imported run could not proceed safely."""


def _load_json(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(raw, dict):
        raise ImportedWaveExecutionError(f'JSON root must be an object: {path}')
    return raw


def _selected_cases(config: dict[str, Any], requested: tuple[str, ...]) -> list[dict[str, Any]]:
    if not requested:
        raise ImportedWaveExecutionError('at least one case is required')
    if len(set(requested)) != len(requested):
        raise ImportedWaveExecutionError('case selection contains duplicates')
    forbidden = sorted(set(requested) - set(ALLOWED_CASES))
    if forbidden:
        raise ImportedWaveExecutionError(
            f'only A_clean and B_alpha_edges are executable; rejected: {forbidden}'
        )
    raw_cases = config.get('cases')
    if not isinstance(raw_cases, list):
        raise ImportedWaveExecutionError('wave cases must be a list')
    by_id = {
        str(item.get('case')): item
        for item in raw_cases
        if isinstance(item, dict) and isinstance(item.get('case'), str)
    }
    missing = [case_id for case_id in requested if case_id not in by_id]
    if missing:
        raise ImportedWaveExecutionError(f'case is absent from wave config: {missing}')
    selected = [by_id[case_id] for case_id in requested]
    if any(item.get('expected_result') != 'pass' for item in selected):
        raise ImportedWaveExecutionError('only cases pinned to expected_result=pass may run')
    return selected


def _admission(
    database: Path,
    workspace: Path,
    config: dict[str, Any],
    expected: dict[str, Any],
) -> dict[str, Any]:
    fresh = admit_wave(database, workspace, config)
    expected_fingerprint = expected.get('admission_fingerprint')
    if (
        expected.get('status') != 'PASS'
        or expected.get('gate') != 'WAVE1_ADMISSION_LOCKED'
        or expected.get('selection_state') != 'SELECTED_NOT_PROCESSED'
        or expected.get('production_canaries_credited') != 0
        or fresh.get('status') != 'PASS'
        or fresh.get('admission_fingerprint') != expected_fingerprint
    ):
        raise ImportedWaveExecutionError('locked Wave 1 admission is stale or not fail-closed')
    return fresh


def _table_counts(database: Path) -> dict[str, int]:
    resolved = database.expanduser().resolve(strict=True)
    with closing(sqlite3.connect(f'{resolved.as_uri()}?mode=ro', uri=True)) as connection:
        counts = {
            table: int(connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0])
            for table in AUTHORITY_TABLES
        }
        counts['generation_jobs'] = int(
            connection.execute('SELECT COUNT(*) FROM generation_jobs').fetchone()[0]
        )
    return counts


def _existing_parent_count(runtime: PipelineRuntime, run_id: str) -> int:
    with runtime.database.connect() as connection:
        row = connection.execute(
            'SELECT COUNT(*) FROM pipeline_runs WHERE parent_run_id = ?', (run_id,)
        ).fetchone()
    return int(row[0])


def _snapshot_root(snapshot: Path, database: Path, artifacts: Path) -> dict[str, Any]:
    target = snapshot.expanduser().resolve()
    if target.exists():
        if not target.is_dir() or any(target.iterdir()):
            raise ImportedWaveExecutionError(f'snapshot directory is not empty: {target}')
    resolved_artifacts = artifacts.expanduser().resolve(strict=True)
    if target == resolved_artifacts or target in resolved_artifacts.parents:
        raise ImportedWaveExecutionError('snapshot directory overlaps the ArtifactStore')

    database_size = database.stat().st_size
    with closing(sqlite3.connect(database)) as connection:
        source_quick_check = str(connection.execute('PRAGMA quick_check').fetchone()[0])
        artifact_bytes = int(
            connection.execute('SELECT COALESCE(SUM(size_bytes), 0) FROM artifacts').fetchone()[0]
        )
    if source_quick_check != 'ok':
        raise ImportedWaveExecutionError('source SQLite quick_check failed')
    probe = target
    while not probe.exists():
        probe = probe.parent
    required = database_size + artifact_bytes + MINIMUM_FREE_MARGIN
    available = shutil.disk_usage(probe).free
    if available < required:
        raise ImportedWaveExecutionError(
            f'insufficient snapshot capacity: need {required}, have {available}'
        )

    target.mkdir(parents=True, exist_ok=True)
    backup_db = target / 'database' / 'forja.sqlite3'
    _sqlite_backup(database, backup_db)
    with closing(sqlite3.connect(backup_db)) as connection:
        inventory = _artifact_inventory(connection)
        schema_version = int(
            connection.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0]
        )
    _copy_artifacts(resolved_artifacts, target / 'artifacts', inventory)
    database_digest, copied_database_size = _sha256(backup_db)
    manifest = {
        'schema': 'forja-wave-admin-snapshot/1',
        'created_iso': datetime.now(timezone.utc).isoformat(),
        'source_quick_check': source_quick_check,
        'database': {
            'path': 'database/forja.sqlite3',
            'sha256': database_digest,
            'size_bytes': copied_database_size,
            'schema_version': schema_version,
            'quick_check': 'ok',
        },
        'artifact_count': len(inventory),
        'artifact_bytes': sum(int(item['size_bytes']) for item in inventory),
        'artifacts': inventory,
    }
    atomic_write_json(target / 'manifest.json', manifest)
    manifest_digest = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode('utf-8')
    ).hexdigest()
    return {
        'path': target.as_posix(),
        'manifest_sha256': manifest_digest,
        'database_sha256': database_digest,
        'schema_version': schema_version,
        'artifact_count': len(inventory),
        'artifact_bytes': manifest['artifact_bytes'],
    }


@contextmanager
def _runtime_environment(
    roots: tuple[Path, ...], artifacts: Path, workspaces: Path
) -> Iterator[None]:
    previous_imports = os.environ.get('FORJA_IMPORT_ROOTS')
    previous_artifacts = os.environ.get('FORJA_ARTIFACTS_DIR')
    previous_workspaces = os.environ.get('FORJA_WORKSPACES_DIR')
    os.environ['FORJA_IMPORT_ROOTS'] = os.pathsep.join(str(root) for root in roots)
    os.environ['FORJA_ARTIFACTS_DIR'] = str(artifacts)
    os.environ['FORJA_WORKSPACES_DIR'] = str(workspaces)
    try:
        yield
    finally:
        if previous_imports is None:
            os.environ.pop('FORJA_IMPORT_ROOTS', None)
        else:
            os.environ['FORJA_IMPORT_ROOTS'] = previous_imports
        if previous_artifacts is None:
            os.environ.pop('FORJA_ARTIFACTS_DIR', None)
        else:
            os.environ['FORJA_ARTIFACTS_DIR'] = previous_artifacts
        if previous_workspaces is None:
            os.environ.pop('FORJA_WORKSPACES_DIR', None)
        else:
            os.environ['FORJA_WORKSPACES_DIR'] = previous_workspaces


def _stage_outputs(run: dict[str, Any], stage_id: str) -> dict[str, Any]:
    for stage in reversed(run.get('stages', [])):
        if (
            isinstance(stage, dict)
            and stage.get('stage_id') == stage_id
            and stage.get('status') == 'completed'
            and isinstance(stage.get('outputs'), dict)
        ):
            return dict(stage['outputs'])
    raise ImportedWaveExecutionError(f'completed {stage_id} outputs are unavailable')


def _artifacts(run: dict[str, Any]) -> dict[str, str]:
    return {
        str(artifact['role']): str(artifact['digest'])
        for stage in run.get('stages', [])
        if isinstance(stage, dict)
        for artifact in stage.get('artifacts', [])
        if isinstance(artifact, dict) and artifact.get('role') and artifact.get('digest')
    }


def _admin_identity(config: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    return {
        'schema': SCHEMA,
        'wave_id': config.get('wave_id'),
        'case': item['case'],
        'project_id': item.get('project_id'),
        'design_id': item['design_id'],
        'design_version': item.get('design_version'),
        'source_sha256': item['asset_sha256'],
    }


def _case_inputs(
    config: dict[str, Any], item: dict[str, Any], source: Path
) -> dict[str, Any]:
    name = str(item.get('name') or item['design_id'])
    purpose = str(item.get('purpose') or 'imported technical candidate')
    return {
        'brief': f'{name}: {purpose}',
        'count': 1,
        'product': 'standalone apparel print master',
        'directions': [purpose],
        'retries': 0,
        'execution_mode': 'imported',
        'admin_import_identity': _admin_identity(config, item),
        'imported_sources': [
            {'source_path': str(source), 'sha256': str(item['asset_sha256'])}
        ],
    }


def _existing_admin_run(
    runtime: PipelineRuntime, identity: dict[str, Any]
) -> dict[str, Any] | None:
    matches: list[str] = []
    with runtime.database.connect() as connection:
        rows = connection.execute(
            "SELECT run_id, inputs_json FROM pipeline_runs "
            "WHERE recipe_id = 'design-batch-v1' AND recipe_version = 8 "
            'AND parent_run_id IS NULL ORDER BY created_iso'
        ).fetchall()
    for row in rows:
        raw = json.loads(str(row['inputs_json']))
        if isinstance(raw, dict) and raw.get('admin_import_identity') == identity:
            matches.append(str(row['run_id']))
    if len(matches) > 1:
        raise ImportedWaveExecutionError(
            f"duplicate administrative identity already exists: {identity['case']}"
        )
    return runtime.repository.get_run(matches[0]) if matches else None


async def run_imported_wave_cases(
    database: Path,
    artifacts: Path,
    workspace: Path,
    config: dict[str, Any],
    expected_admission: dict[str, Any],
    *,
    requested: tuple[str, ...] = ALLOWED_CASES,
    snapshot_dir: Path | None = None,
    workspaces: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Validate, snapshot, and execute A/B as standalone durable imported runs."""
    workspace = workspace.expanduser().resolve(strict=True)
    database = database.expanduser().resolve(strict=True)
    artifacts = artifacts.expanduser().resolve(strict=True)
    workspaces = (workspaces or (workspace / 'data' / 'workspaces')).expanduser().resolve()
    selected = _selected_cases(config, requested)
    fresh_admission = _admission(database, workspace, config, expected_admission)
    roots = _trusted_asset_roots(workspace, config.get('asset_roots'))
    prepared: list[tuple[dict[str, Any], Path]] = []
    for item in selected:
        source = _asset_path(workspace, item.get('asset_path'), roots)
        digest, _size = _sha256(source)
        if digest != item.get('asset_sha256'):
            raise ImportedWaveExecutionError(f"asset hash mismatch: {item.get('case')}")
        prepared.append((item, source))

    base = {
        'schema': SCHEMA,
        'wave_id': config.get('wave_id'),
        'admission_fingerprint': fresh_admission['admission_fingerprint'],
        'selection_state': 'SELECTED_NOT_PROCESSED',
        'production_canaries_credited': 0,
        'authority': {
            'human_decisions_written': False,
            'commercial_release_authorized': False,
            'gpu_authorized': False,
            'gpu_used': False,
        },
    }
    if dry_run:
        return {
            **base,
            'status': 'DRY_RUN_PASS',
            'snapshot': None,
            'cases': [
                {
                    'case': item['case'],
                    'design_id': item['design_id'],
                    'asset_path': Path(str(item['asset_path'])).as_posix(),
                    'asset_sha256': item['asset_sha256'],
                    'status': 'validated_not_executed',
                }
                for item, _source in prepared
            ],
        }

    if snapshot_dir is None:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        snapshot_dir = workspace / 'data' / 'backups' / f'wave1-imported-{stamp}'
    before = _table_counts(database)
    snapshot = _snapshot_root(snapshot_dir, database, artifacts)
    results: list[dict[str, Any]] = []
    execution_error: str | None = None

    with _runtime_environment(roots, artifacts, workspaces):
        runtime = PipelineRuntime(Database(database))
        for item, source in prepared:
            case_id = str(item['case'])
            identity = _admin_identity(config, item)
            run = _existing_admin_run(runtime, identity)
            if run is None:
                run, deduplicated = runtime.engine.create_run(
                    design_batch_recipe(),
                    _case_inputs(config, item, source),
                    workspace=f'production-wave-1/imported/{case_id.lower()}',
                    force=False,
                )
            else:
                deduplicated = True
            run_id = str(run['run_id'])
            child_count_before = _existing_parent_count(runtime, run_id)
            run = await runtime.engine.execute_run(run_id)
            run = runtime.repository.get_run(run_id)
            case_result: dict[str, Any] = {
                'case': case_id,
                'project_id': item.get('project_id'),
                'design_id': item.get('design_id'),
                'design_version': item.get('design_version'),
                'asset_path': Path(str(item['asset_path'])).as_posix(),
                'asset_sha256': item['asset_sha256'],
                'run_id': run_id,
                'deduplicated': deduplicated,
                'status': str(run['status']),
            }
            if run['status'] != 'completed':
                case_result['error'] = run.get('error')
                results.append(case_result)
                execution_error = f'{case_id} ended in {run["status"]}'
                break

            outputs = _stage_outputs(run, 'produce')
            candidates = outputs.get('candidates')
            if not isinstance(candidates, list) or len(candidates) != 1:
                raise ImportedWaveExecutionError(f'{case_id} produced invalid candidates')
            candidate = candidates[0]
            if not isinstance(candidate, dict):
                raise ImportedWaveExecutionError(f'{case_id} candidate output is invalid')
            children = runtime.repository.list_child_runs(run_id)
            if len(children) != 1 or str(children[0]['status']) != 'completed':
                raise ImportedWaveExecutionError(f'{case_id} child lineage is not completed')
            parent_artifacts = _artifacts(run)
            required_roles = {'design_source_01', 'candidate_technical_01'}
            if (
                outputs.get('native_candidate_count') != 0
                or outputs.get('imported_candidate_count') != 1
                or candidate.get('execution_mode') != 'imported'
                or candidate.get('source_sha256') != item['asset_sha256']
                or not required_roles.issubset(parent_artifacts)
            ):
                raise ImportedWaveExecutionError(f'{case_id} imported provenance is invalid')
            child_count_after = _existing_parent_count(runtime, run_id)
            if child_count_after != 1 or (deduplicated and child_count_before != 1):
                raise ImportedWaveExecutionError(f'{case_id} child idempotency was violated')
            case_result.update(
                {
                    'status': 'completed',
                    'execution_mode': 'imported',
                    'child_run_id': str(children[0]['run_id']),
                    'source_sha256': candidate['source_sha256'],
                    'technical_sha256': candidate['sha256'],
                    'source_root_index': candidate.get('imported_source_root_index'),
                    'source_name': candidate.get('imported_source_name'),
                    'artifact_roles': parent_artifacts,
                    'qa': candidate.get('qa'),
                }
            )
            results.append(case_result)

    after = _table_counts(database)
    unchanged = {
        key: before[key] == after[key]
        for key in (*AUTHORITY_TABLES, 'generation_jobs')
    }
    if not all(unchanged.values()):
        raise ImportedWaveExecutionError('GPU or authority table mutation was detected')
    post_admission = _admission(database, workspace, config, expected_admission)
    passed = execution_error is None and len(results) == len(prepared)
    return {
        **base,
        'status': 'PASS' if passed else 'FAIL',
        'snapshot': snapshot,
        'cases': results,
        'invariants': {
            'standalone_design_batch_lineage': True,
            'admission_fingerprint_unchanged': (
                post_admission['admission_fingerprint']
                == fresh_admission['admission_fingerprint']
            ),
            'authority_and_generation_counts_unchanged': unchanged,
        },
        'error': execution_error,
    }


def _path(workspace: Path, raw: Path) -> Path:
    return raw if raw.is_absolute() else workspace / raw


def main() -> int:
    workspace_default = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=workspace_default)
    parser.add_argument('--database', type=Path, default=database_path())
    parser.add_argument('--artifacts', type=Path)
    parser.add_argument('--config', type=Path, default=Path('config/production-wave-1.json'))
    parser.add_argument(
        '--admission', type=Path, default=Path('Docs/PRODUCTION_WAVE_1_ADMISSION.json')
    )
    parser.add_argument('--cases', default=','.join(ALLOWED_CASES))
    parser.add_argument('--snapshot-dir', type=Path)
    parser.add_argument('--workspaces', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    workspace = args.workspace.expanduser().resolve(strict=True)
    database = args.database.expanduser().resolve(strict=True)
    artifacts = (args.artifacts or artifact_root(database)).expanduser().resolve(strict=True)
    config_path = _path(workspace, args.config)
    admission_path = _path(workspace, args.admission)
    requested = tuple(item.strip() for item in args.cases.split(',') if item.strip())
    snapshot_dir = (
        _path(workspace, args.snapshot_dir).expanduser().resolve()
        if args.snapshot_dir is not None
        else None
    )
    workspaces = (
        _path(workspace, args.workspaces).expanduser().resolve()
        if args.workspaces is not None
        else workspace_root().expanduser().resolve()
    )
    report = asyncio.run(
        run_imported_wave_cases(
            database,
            artifacts,
            workspace,
            _load_json(config_path),
            _load_json(admission_path),
            requested=requested,
            snapshot_dir=snapshot_dir,
            workspaces=workspaces,
            dry_run=args.dry_run,
        )
    )
    if args.output is not None:
        atomic_write_json(_path(workspace, args.output), report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report['status'] in {'PASS', 'DRY_RUN_PASS'} else 1


if __name__ == '__main__':
    raise SystemExit(main())
