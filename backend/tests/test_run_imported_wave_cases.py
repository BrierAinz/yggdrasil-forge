from __future__ import annotations

import hashlib
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
import pytest

from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from scripts import admit_production_wave as admission_module
from scripts import run_imported_wave_cases as runner


def _art(path: Path, *, accent: str = '#3b82f6') -> str:
    image = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.polygon(
        ((72, 46), (128, 24), (184, 46), (204, 120), (176, 220), (80, 220), (52, 120)),
        fill=accent,
    )
    draw.ellipse((104, 82, 152, 130), fill='#f8fafc')
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, dict[str, Any], dict[str, Any]]:
    database = tmp_path / 'data' / 'forja.sqlite3'
    Database(database).migrate()
    artifacts = database.parent / 'artifacts'
    artifacts.mkdir()
    seed = tmp_path / 'seed.bin'
    seed.write_bytes(b'pre-existing authoritative artifact')
    ArtifactStore(Database(database), artifacts).put_file(seed, kind='fixture')
    monkeypatch.setenv('FORJA_WORKSPACES_DIR', str(tmp_path / 'data' / 'workspaces'))

    cases: list[dict[str, Any]] = []
    definitions = (
        ('A_clean', 'ICE-003', 'Blue Rose Mystery', 'happy path with clean silhouette'),
        ('B_alpha_edges', 'BAY-001', 'Bay Atlas Stars', 'hair and particles alpha stress'),
        ('C_revision', 'SEA-004', 'Beast Blades', 'replacement required'),
    )
    for index, (case_id, design_id, name, purpose) in enumerate(definitions, start=1):
        source = tmp_path / 'exports' / case_id / 'print-master.png'
        digest = _art(source, accent=('#3b82f6' if index == 1 else '#7c3aed'))
        cases.append(
            {
                'case': case_id,
                'project_id': 'anime-capsules',
                'design_id': design_id,
                'design_version': 1,
                'name': name,
                'asset_path': source.relative_to(tmp_path).as_posix(),
                'asset_sha256': digest,
                'expected_result': 'fail' if case_id == 'C_revision' else 'pass',
                'purpose': purpose,
            }
        )
    config = {
        'schema': 'forja-production-wave/1',
        'wave_id': 'production-ramp-wave-1',
        'asset_roots': ['exports'],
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
    admission = {
        'status': 'PASS',
        'gate': 'WAVE1_ADMISSION_LOCKED',
        'selection_state': 'SELECTED_NOT_PROCESSED',
        'production_canaries_credited': 0,
        'admission_fingerprint': 'a' * 64,
    }
    fresh_admission = dict(admission)
    monkeypatch.setattr(runner, 'admit_wave', lambda *_args: dict(fresh_admission))
    original_inputs = runner._case_inputs

    def small_inputs(
        config: dict[str, Any], item: dict[str, Any], source: Path
    ) -> dict[str, Any]:
        result = original_inputs(config, item, source)
        result.update(
            {
                'target_width_px': 240,
                'target_height_px': 300,
                'dpi': 100,
                'artwork_maximum_cm': 6.0,
            }
        )
        return result

    monkeypatch.setattr(runner, '_case_inputs', small_inputs)
    return database, artifacts, config, admission


def _count(database: Path, table: str) -> int:
    with sqlite3.connect(database) as connection:
        return int(connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0])


@pytest.mark.asyncio
async def test_runner_snapshots_executes_a_b_and_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, artifacts, config, admission = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(
        runner.PipelineRuntime,
        'initialize',
        lambda _self: pytest.fail('runner must not register unrelated recipes'),
    )
    first = await runner.run_imported_wave_cases(
        database,
        artifacts,
        tmp_path,
        config,
        admission,
        snapshot_dir=tmp_path / 'snapshots' / 'first',
    )

    assert first['status'] == 'PASS'
    assert first['selection_state'] == 'SELECTED_NOT_PROCESSED'
    assert first['production_canaries_credited'] == 0
    assert [item['case'] for item in first['cases']] == ['A_clean', 'B_alpha_edges']
    assert all(item['status'] == 'completed' for item in first['cases'])
    assert all(item['execution_mode'] == 'imported' for item in first['cases'])
    assert all(item['deduplicated'] is False for item in first['cases'])
    assert all(
        set(item['artifact_roles'])
        >= {'design_source_01', 'candidate_technical_01'}
        for item in first['cases']
    )
    assert first['snapshot']['artifact_count'] == 1
    assert (tmp_path / 'snapshots' / 'first' / 'manifest.json').is_file()
    assert _count(database, 'generation_jobs') == 0
    assert _count(database, 'apparel_approvals') == 0
    assert _count(database, 'apparel_commercial_releases') == 0

    for item in config['cases'][:2]:
        old = tmp_path / item['asset_path']
        relocated = tmp_path / 'exports' / 'relocated' / str(item['case']) / old.name
        relocated.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(old, relocated)
        item['asset_path'] = relocated.relative_to(tmp_path).as_posix()

    second = await runner.run_imported_wave_cases(
        database,
        artifacts,
        tmp_path,
        config,
        admission,
        snapshot_dir=tmp_path / 'snapshots' / 'second',
    )

    assert second['status'] == 'PASS'
    assert all(item['deduplicated'] is True for item in second['cases'])
    assert [item['run_id'] for item in second['cases']] == [
        item['run_id'] for item in first['cases']
    ]
    assert [item['child_run_id'] for item in second['cases']] == [
        item['child_run_id'] for item in first['cases']
    ]
    assert _count(database, 'pipeline_runs') == 4
    assert _count(database, 'generation_jobs') == 0


@pytest.mark.asyncio
async def test_runner_detects_generation_or_authority_count_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, artifacts, config, admission = _fixture(tmp_path, monkeypatch)
    before = {table: 0 for table in (*runner.AUTHORITY_TABLES, 'generation_jobs')}
    after = {**before, 'generation_jobs': 1}
    observed = iter((before, after))
    monkeypatch.setattr(runner, '_table_counts', lambda _database: next(observed))

    with pytest.raises(runner.ImportedWaveExecutionError, match='mutation'):
        await runner.run_imported_wave_cases(
            database,
            artifacts,
            tmp_path,
            config,
            admission,
            requested=('A_clean',),
            snapshot_dir=tmp_path / 'snapshots' / 'invariant',
        )

    assert (tmp_path / 'snapshots' / 'invariant' / 'manifest.json').is_file()


@pytest.mark.asyncio
async def test_runner_invokes_real_admission_authority_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, artifacts, config, admission = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(runner, 'admit_wave', admission_module.admit_wave)
    config['authority']['gpu_authorized'] = True

    with pytest.raises(
        admission_module.ProductionWaveAdmissionError, match='authority boundary'
    ):
        await runner.run_imported_wave_cases(
            database,
            artifacts,
            tmp_path,
            config,
            admission,
            snapshot_dir=tmp_path / 'authority-snapshot',
            dry_run=True,
        )

    assert not (tmp_path / 'authority-snapshot').exists()


@pytest.mark.asyncio
async def test_runner_dry_run_has_no_snapshot_or_pipeline_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, artifacts, config, admission = _fixture(tmp_path, monkeypatch)

    report = await runner.run_imported_wave_cases(
        database,
        artifacts,
        tmp_path,
        config,
        admission,
        snapshot_dir=tmp_path / 'must-not-exist',
        dry_run=True,
    )

    assert report['status'] == 'DRY_RUN_PASS'
    assert report['snapshot'] is None
    assert not (tmp_path / 'must-not-exist').exists()
    assert _count(database, 'pipeline_runs') == 0


@pytest.mark.asyncio
async def test_runner_rejects_c_before_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, artifacts, config, admission = _fixture(tmp_path, monkeypatch)
    snapshot = tmp_path / 'must-not-exist'

    with pytest.raises(runner.ImportedWaveExecutionError, match='rejected'):
        await runner.run_imported_wave_cases(
            database,
            artifacts,
            tmp_path,
            config,
            admission,
            requested=('C_revision',),
            snapshot_dir=snapshot,
        )

    assert not snapshot.exists()
    assert _count(database, 'pipeline_runs') == 0


@pytest.mark.asyncio
async def test_runner_rejects_hash_and_root_drift_before_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, artifacts, config, admission = _fixture(tmp_path, monkeypatch)
    config['cases'][0]['asset_sha256'] = '0' * 64
    with pytest.raises(runner.ImportedWaveExecutionError, match='hash mismatch'):
        await runner.run_imported_wave_cases(
            database,
            artifacts,
            tmp_path,
            config,
            admission,
            requested=('A_clean',),
            snapshot_dir=tmp_path / 'hash-snapshot',
        )
    assert not (tmp_path / 'hash-snapshot').exists()

    database, artifacts, config, admission = _fixture(tmp_path / 'outside', monkeypatch)
    config['cases'][0]['asset_path'] = '../not-allowed.png'
    with pytest.raises(ValueError, match='escapes'):
        await runner.run_imported_wave_cases(
            database,
            artifacts,
            tmp_path / 'outside',
            config,
            admission,
            requested=('A_clean',),
            snapshot_dir=tmp_path / 'root-snapshot',
        )
    assert not (tmp_path / 'root-snapshot').exists()


@pytest.mark.asyncio
async def test_runner_rejects_stale_admission_before_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, artifacts, config, admission = _fixture(tmp_path, monkeypatch)
    admission['admission_fingerprint'] = 'b' * 64

    with pytest.raises(runner.ImportedWaveExecutionError, match='stale'):
        await runner.run_imported_wave_cases(
            database,
            artifacts,
            tmp_path,
            config,
            admission,
            snapshot_dir=tmp_path / 'stale-snapshot',
        )

    assert not (tmp_path / 'stale-snapshot').exists()
    assert _count(database, 'pipeline_runs') == 0
