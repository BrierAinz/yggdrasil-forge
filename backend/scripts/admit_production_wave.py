"""Lock a production-wave selection against live read-only Forja evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from app.persistence.atomic import atomic_write_json
from app.persistence.paths import database_path
from scripts.preflight_production_wave import preflight
from scripts.report_production_metrics import wave_metrics


SCHEMA = 'forja-production-wave-admission/1'


class ProductionWaveAdmissionError(ValueError):
    """The wave selection or its expected evidence contract is invalid."""


def _read_only(path: Path) -> sqlite3.Connection:
    resolved = path.expanduser().resolve(strict=True)
    connection = sqlite3.connect(f'{resolved.as_uri()}?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _count(
    connection: sqlite3.Connection,
    table: str,
    *,
    project_id: str,
    design_id: str,
    version: int,
    suffix: str = '',
) -> int:
    row = connection.execute(
        f'SELECT COUNT(*) FROM {table} WHERE project_id = ? AND design_id = ? '
        f'AND design_version = ? {suffix}',
        (project_id, design_id, version),
    ).fetchone()
    return int(row[0])


def _expected(item: dict[str, Any], field: str) -> Any:
    if field not in item:
        raise ProductionWaveAdmissionError(f'{field} is required for every wave case')
    return item[field]


def _selection_fingerprint(report: dict[str, Any]) -> str:
    payload = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _artifact_inventory(
    connection: sqlite3.Connection, run_ids: list[str]
) -> dict[str, Any]:
    if not run_ids:
        raise ProductionWaveAdmissionError('pipeline lineage cannot be empty')
    placeholders = ','.join('?' for _ in run_ids)
    rows = connection.execute(
        'SELECT DISTINCT a.digest, a.size_bytes FROM artifacts AS a '
        'JOIN pipeline_stage_artifacts AS psa ON psa.artifact_digest = a.digest '
        'JOIN pipeline_stage_runs AS psr ON psr.id = psa.stage_run_id '
        f'WHERE psr.run_id IN ({placeholders}) ORDER BY a.digest',
        tuple(run_ids),
    ).fetchall()
    canonical = [
        {'digest': str(row['digest']), 'size_bytes': int(row['size_bytes'])}
        for row in rows
    ]
    payload = json.dumps(canonical, sort_keys=True, separators=(',', ':'))
    return {
        'linked_artifact_count': len(canonical),
        'linked_artifact_bytes': sum(item['size_bytes'] for item in canonical),
        'linked_artifact_set_sha256': hashlib.sha256(payload.encode('utf-8')).hexdigest(),
    }


def _case_frontier(
    connection: sqlite3.Connection,
    item: dict[str, Any],
    technical: dict[str, Any],
    metrics: dict[str, Any],
) -> dict[str, Any]:
    project_id = str(item.get('project_id') or '')
    design_id = str(item.get('design_id') or '')
    version = int(item.get('design_version') or 0)
    if not project_id or not design_id or version < 1:
        raise ProductionWaveAdmissionError('project, design and positive version are required')

    versions = connection.execute(
        'SELECT version, name, fingerprint, spec_json FROM apparel_designs '
        'WHERE project_id = ? AND design_id = ? ORDER BY version',
        (project_id, design_id),
    ).fetchall()
    if not versions:
        raise ProductionWaveAdmissionError(f'design does not exist: {project_id}/{design_id}')
    latest = versions[-1]
    spec = json.loads(str(latest['spec_json']))
    if not isinstance(spec, dict):
        raise ProductionWaveAdmissionError(f'design spec is invalid: {design_id}')

    verified = _count(
        connection,
        'apparel_approvals',
        project_id=project_id,
        design_id=design_id,
        version=version,
        suffix="AND actor_type = 'human' AND assurance_level = 'verified' "
        "AND attestation_provider = 'local_relay'",
    )
    unverified = _count(
        connection,
        'apparel_approvals',
        project_id=project_id,
        design_id=design_id,
        version=version,
        suffix="AND COALESCE(assurance_level, 'unverified') = 'unverified'",
    )
    lineage = metrics['identity'].get('lineage_run_ids')
    if not isinstance(lineage, list) or not all(isinstance(item, str) for item in lineage):
        raise ProductionWaveAdmissionError(f'pipeline lineage is invalid: {design_id}')
    artifact_inventory = _artifact_inventory(connection, lineage)
    observed = {
        'latest_design_version': int(latest['version']),
        'apparel_fingerprint': str(latest['fingerprint']),
        'source_sha256': spec.get('approved_source_sha256'),
        'apparel_run_id': metrics['identity']['apparel_run_id'],
        'pipeline_status': metrics['status'],
        'native_candidate_count': metrics['metrics']['native_candidate_count'],
        'imported_candidate_count': metrics['metrics']['imported_candidate_count'],
        **artifact_inventory,
        'verified_local_approval_count': verified,
        'unverified_legacy_approval_count': unverified,
        'human_challenge_count': _count(
            connection,
            'apparel_human_challenges',
            project_id=project_id,
            design_id=design_id,
            version=version,
        ),
        'manufacturing_specification_count': _count(
            connection,
            'apparel_manufacturing_specifications',
            project_id=project_id,
            design_id=design_id,
            version=version,
        ),
        'physical_sample_count': _count(
            connection,
            'apparel_physical_samples',
            project_id=project_id,
            design_id=design_id,
            version=version,
        ),
        'commercial_release_count': _count(
            connection,
            'apparel_commercial_releases',
            project_id=project_id,
            design_id=design_id,
            version=version,
        ),
        'strict_qa_result': technical['actual_result'],
        'strict_qa_error': technical['qa_error'],
    }
    pins = {
        'latest_design_version': version,
        'apparel_fingerprint': _expected(item, 'apparel_fingerprint'),
        'source_sha256': _expected(item, 'asset_sha256'),
        'apparel_run_id': _expected(item, 'apparel_run_id'),
        'pipeline_status': _expected(item, 'expected_pipeline_status'),
        'native_candidate_count': _expected(item, 'expected_native_candidate_count'),
        'imported_candidate_count': _expected(item, 'expected_imported_candidate_count'),
        'linked_artifact_count': _expected(item, 'expected_linked_artifact_count'),
        'linked_artifact_bytes': _expected(item, 'expected_linked_artifact_bytes'),
        'linked_artifact_set_sha256': _expected(
            item, 'expected_linked_artifact_set_sha256'
        ),
        'verified_local_approval_count': _expected(
            item, 'expected_verified_local_approval_count'
        ),
        'unverified_legacy_approval_count': _expected(
            item, 'expected_unverified_legacy_approval_count'
        ),
        'human_challenge_count': _expected(item, 'expected_human_challenge_count'),
        'manufacturing_specification_count': _expected(
            item, 'expected_manufacturing_specification_count'
        ),
        'physical_sample_count': _expected(item, 'expected_physical_sample_count'),
        'commercial_release_count': _expected(item, 'expected_commercial_release_count'),
        'strict_qa_result': _expected(item, 'expected_result'),
    }
    checks = {field: observed[field] == expected for field, expected in pins.items()}
    checks['metrics_artifact_count'] = (
        observed['linked_artifact_count'] == metrics['metrics']['artifact_count']
    )
    checks['metrics_artifact_bytes'] = (
        observed['linked_artifact_bytes'] == metrics['metrics']['artifact_bytes']
    )
    return {
        'case': item.get('case'),
        'project_id': project_id,
        'design_id': design_id,
        'design_version': version,
        'name': str(latest['name']),
        'purpose': item.get('purpose'),
        'status': 'PASS' if all(checks.values()) else 'FAIL',
        'pins': pins,
        'observed': observed,
        'checks': checks,
    }


def admit_wave(database: Path, workspace: Path, config: dict[str, Any]) -> dict[str, Any]:
    """Verify an exact selection without processing it or writing authority."""
    selection = config.get('admission')
    if not isinstance(selection, dict):
        raise ProductionWaveAdmissionError('admission contract is required')
    if selection.get('state') != 'SELECTED_NOT_PROCESSED':
        raise ProductionWaveAdmissionError('admission state must remain SELECTED_NOT_PROCESSED')
    if selection.get('production_canaries_credited') != 0:
        raise ProductionWaveAdmissionError('admission cannot credit production canaries')
    authority = config.get('authority')
    if authority != {
        'human_decisions_written': False,
        'commercial_release_authorized': False,
        'gpu_authorized': False,
    }:
        raise ProductionWaveAdmissionError('wave authority boundary is not fail-closed')

    technical = preflight(workspace, config)
    metrics = wave_metrics(database, config)
    metric_cases = {item['case']: item for item in metrics['designs']}
    technical_cases = {item['case']: item for item in technical['results']}
    cases = config.get('cases')
    if not isinstance(cases, list) or len(cases) != 3:
        raise ProductionWaveAdmissionError('Wave 1 requires exactly three canaries')
    case_ids = [item.get('case') for item in cases if isinstance(item, dict)]
    if case_ids != ['A_clean', 'B_alpha_edges', 'C_revision']:
        raise ProductionWaveAdmissionError('Wave 1 case order or roles changed')

    with closing(_read_only(database)) as connection:
        quick_check = str(connection.execute('PRAGMA quick_check').fetchone()[0])
        schema_version = int(
            connection.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0]
        )
        results = [
            _case_frontier(
                connection,
                item,
                technical_cases[str(item['case'])],
                metric_cases[str(item['case'])],
            )
            for item in cases
            if isinstance(item, dict)
        ]

    passed = (
        technical['status'] == 'PASS'
        and metrics['status'] == 'MEASUREMENT_READY'
        and quick_check == 'ok'
        and schema_version == 18
        and all(item['status'] == 'PASS' for item in results)
    )
    evidence = {
        'wave_id': config.get('wave_id'),
        'selection_state': selection.get('state'),
        'production_canaries_credited': 0,
        'schema_version': schema_version,
        'quick_check': quick_check,
        'cases': results,
    }
    return {
        'schema': SCHEMA,
        'status': 'PASS' if passed else 'FAIL',
        'gate': selection.get('gate') if passed else None,
        'admission_fingerprint': _selection_fingerprint(evidence),
        **evidence,
        'authority': {
            'database_opened_read_only': True,
            'gpu_used': False,
            'human_decisions_written': False,
            'commercial_release_authorized': False,
        },
        'next_required_action': (
            'EXPLICIT_GPU_AUTHORIZATION_OR_NON_GPU_REPLACEMENT_INPUT'
            if passed
            else 'REBASE_SELECTION_EVIDENCE'
        ),
    }


def main() -> int:
    workspace_default = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=workspace_default)
    parser.add_argument('--database', type=Path, default=database_path())
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve(strict=True)
    config_path = args.config if args.config.is_absolute() else workspace / args.config
    report = admit_wave(
        args.database,
        workspace,
        json.loads(config_path.read_text(encoding='utf-8')),
    )
    if args.output is not None:
        output = args.output if args.output.is_absolute() else workspace / args.output
        atomic_write_json(output, report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
