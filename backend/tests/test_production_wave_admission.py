from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from scripts import admit_production_wave as admission


CASES = ('A_clean', 'B_alpha_edges', 'C_revision')


def _database(path: Path) -> Path:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY);
            INSERT INTO schema_migrations(version) VALUES (18);
            CREATE TABLE apparel_designs(
                project_id TEXT, design_id TEXT, version INTEGER, name TEXT,
                fingerprint TEXT, spec_json TEXT
            );
            CREATE TABLE apparel_approvals(
                project_id TEXT, design_id TEXT, design_version INTEGER,
                actor_type TEXT, assurance_level TEXT, attestation_provider TEXT
            );
            CREATE TABLE apparel_human_challenges(
                project_id TEXT, design_id TEXT, design_version INTEGER
            );
            CREATE TABLE apparel_manufacturing_specifications(
                project_id TEXT, design_id TEXT, design_version INTEGER
            );
            CREATE TABLE apparel_physical_samples(
                project_id TEXT, design_id TEXT, design_version INTEGER
            );
            CREATE TABLE apparel_commercial_releases(
                project_id TEXT, design_id TEXT, design_version INTEGER
            );
            CREATE TABLE pipeline_stage_runs(id INTEGER PRIMARY KEY, run_id TEXT);
            CREATE TABLE artifacts(digest TEXT PRIMARY KEY, size_bytes INTEGER);
            CREATE TABLE pipeline_stage_artifacts(
                stage_run_id INTEGER, artifact_digest TEXT
            );
            """
        )
        for index, case in enumerate(CASES, start=1):
            design_id = f'DES-{index:03d}'
            connection.execute(
                'INSERT INTO apparel_designs VALUES (?, ?, 1, ?, ?, ?)',
                (
                    'project',
                    design_id,
                    case,
                    f'fingerprint-{index}',
                    json.dumps({'approved_source_sha256': str(index) * 64}),
                ),
            )
            connection.executemany(
                'INSERT INTO apparel_approvals VALUES (?, ?, 1, NULL, ?, NULL)',
                [('project', design_id, 'unverified')] * 3,
            )
            digest = f'{index:064x}'
            connection.execute(
                'INSERT INTO pipeline_stage_runs VALUES (?, ?)', (index, f'run-{index}')
            )
            connection.execute(
                'INSERT INTO artifacts VALUES (?, ?)', (digest, index * 100)
            )
            connection.execute(
                'INSERT INTO pipeline_stage_artifacts VALUES (?, ?)', (index, digest)
            )
    return path


def _config() -> dict[str, object]:
    cases = []
    for index, case in enumerate(CASES, start=1):
        digest = f'{index:064x}'
        inventory = json.dumps(
            [{'digest': digest, 'size_bytes': index * 100}],
            sort_keys=True,
            separators=(',', ':'),
        )
        cases.append(
            {
                'case': case,
                'project_id': 'project',
                'design_id': f'DES-{index:03d}',
                'design_version': 1,
                'asset_sha256': str(index) * 64,
                'apparel_fingerprint': f'fingerprint-{index}',
                'apparel_run_id': f'run-{index}',
                'expected_pipeline_status': 'blocked',
                'expected_native_candidate_count': 0,
                'expected_imported_candidate_count': 0,
                'expected_linked_artifact_count': 1,
                'expected_linked_artifact_bytes': index * 100,
                'expected_linked_artifact_set_sha256': hashlib.sha256(
                    inventory.encode('utf-8')
                ).hexdigest(),
                'expected_verified_local_approval_count': 0,
                'expected_unverified_legacy_approval_count': 3,
                'expected_human_challenge_count': 0,
                'expected_manufacturing_specification_count': 0,
                'expected_physical_sample_count': 0,
                'expected_commercial_release_count': 0,
                'expected_result': 'fail' if case == 'C_revision' else 'pass',
                'purpose': case,
            }
        )
    return {
        'wave_id': 'wave-1',
        'admission': {
            'gate': 'WAVE1_ADMISSION_LOCKED',
            'state': 'SELECTED_NOT_PROCESSED',
            'production_canaries_credited': 0,
        },
        'authority': {
            'human_decisions_written': False,
            'commercial_release_authorized': False,
            'gpu_authorized': False,
        },
        'cases': cases,
    }


def _technical(config: dict[str, object]) -> dict[str, object]:
    return {
        'status': 'PASS',
        'results': [
            {
                'case': item['case'],
                'actual_result': item['expected_result'],
                'qa_error': 'expected rejection' if item['expected_result'] == 'fail' else None,
            }
            for item in config['cases']  # type: ignore[union-attr]
        ],
    }


def _metrics(config: dict[str, object]) -> dict[str, object]:
    return {
        'status': 'MEASUREMENT_READY',
        'designs': [
            {
                'case': item['case'],
                'identity': {
                    'apparel_run_id': item['apparel_run_id'],
                    'lineage_run_ids': [item['apparel_run_id']],
                },
                'status': 'blocked',
                'metrics': {
                    'candidate_count': 0,
                    'native_candidate_count': 0,
                    'imported_candidate_count': 0,
                    'artifact_count': 1,
                    'artifact_bytes': index * 100,
                },
            }
            for index, item in enumerate(  # type: ignore[union-attr]
                config['cases'], start=1
            )
        ],
    }


def _patch_reports(monkeypatch: pytest.MonkeyPatch, config: dict[str, object]) -> None:
    monkeypatch.setattr(admission, 'preflight', lambda *_: _technical(config))
    monkeypatch.setattr(admission, 'wave_metrics', lambda *_: _metrics(config))


def test_admission_locks_three_cases_without_crediting_processing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config()
    _patch_reports(monkeypatch, config)
    database = _database(tmp_path / 'forja.sqlite3')

    first = admission.admit_wave(database, tmp_path, config)
    second = admission.admit_wave(database, tmp_path, config)

    assert first == second
    assert first['status'] == 'PASS'
    assert first['gate'] == 'WAVE1_ADMISSION_LOCKED'
    assert first['selection_state'] == 'SELECTED_NOT_PROCESSED'
    assert first['production_canaries_credited'] == 0
    assert first['next_required_action'] == (
        'EXPLICIT_GPU_AUTHORIZATION_OR_NON_GPU_REPLACEMENT_INPUT'
    )
    assert all(item['status'] == 'PASS' for item in first['cases'])
    assert first['authority'] == {
        'database_opened_read_only': True,
        'gpu_used': False,
        'human_decisions_written': False,
        'commercial_release_authorized': False,
    }


def test_admission_fails_closed_when_identity_or_frontier_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config()
    _patch_reports(monkeypatch, config)
    database = _database(tmp_path / 'forja.sqlite3')
    config['cases'][0]['apparel_fingerprint'] = 'changed'  # type: ignore[index]

    report = admission.admit_wave(database, tmp_path, config)

    assert report['status'] == 'FAIL'
    assert report['gate'] is None
    assert report['cases'][0]['checks']['apparel_fingerprint'] is False
    assert report['next_required_action'] == 'REBASE_SELECTION_EVIDENCE'


def test_admission_rejects_authority_or_processing_claims(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = _database(tmp_path / 'forja.sqlite3')
    config = _config()
    _patch_reports(monkeypatch, config)
    config['authority']['gpu_authorized'] = True  # type: ignore[index]
    with pytest.raises(admission.ProductionWaveAdmissionError, match='authority'):
        admission.admit_wave(database, tmp_path, config)

    config = _config()
    _patch_reports(monkeypatch, config)
    config['admission']['production_canaries_credited'] = 3  # type: ignore[index]
    with pytest.raises(admission.ProductionWaveAdmissionError, match='cannot credit'):
        admission.admit_wave(database, tmp_path, config)
