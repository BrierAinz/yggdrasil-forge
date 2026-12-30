from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
import pytest

from scripts import validate_wave_replacement_intake as intake


def _save_art(path: Path, *, surrounding: bool = False, color: str = '#3b82f6') -> str:
    image = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    if surrounding:
        draw.rounded_rectangle((30, 30, 226, 226), radius=22, outline=color, width=22)
    else:
        draw.polygon(((128, 24), (210, 220), (50, 220)), fill=color)
        draw.ellipse((106, 112, 150, 156), fill='#f8fafc')
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, dpi=(300, 300))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fixture(tmp_path: Path) -> tuple[dict[str, Any], str]:
    current_path = tmp_path / 'exports' / 'current.png'
    current_sha = _save_art(current_path, surrounding=True)
    wave = {
        'schema': 'forja-production-wave/1',
        'wave_id': intake.EXPECTED_WAVE,
        'asset_roots': ['exports'],
        'cases': [
            {
                'case': intake.EXPECTED_CASE,
                'project_id': intake.EXPECTED_PROJECT,
                'design_id': intake.EXPECTED_DESIGN,
                'design_version': 1,
                'name': 'Beast Blades',
                'asset_path': 'exports/current.png',
                'asset_sha256': current_sha,
                'strict_surrounding_shape_qa': True,
                'expected_result': 'fail',
                'expected_error_contains': 'marco',
            }
        ],
    }
    _write_json(tmp_path / 'config' / 'wave.json', wave)
    admission = {
        'status': 'PASS',
        'gate': 'WAVE1_ADMISSION_LOCKED',
        'selection_state': 'SELECTED_NOT_PROCESSED',
        'production_canaries_credited': 0,
        'cases': [
            {
                'case': intake.EXPECTED_CASE,
                'pins': {'source_sha256': current_sha},
                'observed': {'strict_qa_result': 'fail'},
            }
        ],
    }
    _write_json(tmp_path / 'Docs' / 'admission.json', admission)
    config = {
        'schema': intake.SCHEMA,
        'wave_id': intake.EXPECTED_WAVE,
        'case': intake.EXPECTED_CASE,
        'project_id': intake.EXPECTED_PROJECT,
        'design_id': intake.EXPECTED_DESIGN,
        'wave_config_path': 'config/wave.json',
        'wave_admission_path': 'Docs/admission.json',
        'rejected_source_sha256s': [current_sha],
        'rejection': {
            'source_revision_id': 'revision-v1',
            'source_revision_sha256': current_sha,
            'decision': 'changes_requested',
            'decision_record_sha256': 'a' * 64,
        },
        'replacement_request': {
            'scope_id': 'scope-sea-004-replacement-v1',
            'status': 'pending_reviewer_authorization',
            'request_record_sha256': 'b' * 64,
        },
        'candidate_requirements': {
            'width_px': 256,
            'height_px': 256,
            'dpi': 300,
            'mode': 'RGBA',
            'strict_surrounding_shape_qa': True,
        },
        'candidate': None,
        'production_canaries_credited': 0,
        'authority': {
            'human_decisions_written': False,
            'commercial_release_authorized': False,
            'gpu_authorized': False,
        },
    }
    return config, current_sha


def _candidate(tmp_path: Path, config: dict[str, Any], *, surrounding: bool = False) -> None:
    asset = tmp_path / 'exports' / 'replacement' / 'print-master.png'
    digest = _save_art(asset, surrounding=surrounding, color='#7c3aed')
    manifest_path = tmp_path / 'exports' / 'replacement' / 'provenance.json'
    manifest = {
        'schema': intake.PROVENANCE_SCHEMA,
        'wave_id': intake.EXPECTED_WAVE,
        'case': intake.EXPECTED_CASE,
        'project_id': intake.EXPECTED_PROJECT,
        'design_id': intake.EXPECTED_DESIGN,
        'design_version': 2,
        'source_revision_id': 'revision-v2',
        'asset_path': 'exports/replacement/print-master.png',
        'asset_sha256': digest,
        'canvas': {'width_px': 256, 'height_px': 256, 'dpi': 300, 'mode': 'RGBA'},
        'origin': {
            'method': 'external_non_gpu_revision',
            'producer': 'fixture',
            'gpu_used': False,
            'parent_revision_id': 'revision-v1',
            'parent_revision_sha256': config['rejection']['source_revision_sha256'],
            'change_summary': 'Removed the enclosing frame while preserving the motif.',
        },
    }
    manifest_sha = _write_json(manifest_path, manifest)
    config['candidate'] = {
        'design_version': 2,
        'source_revision_id': 'revision-v2',
        'asset_path': 'exports/replacement/print-master.png',
        'asset_sha256': digest,
        'provenance_manifest_path': 'exports/replacement/provenance.json',
        'provenance_manifest_sha256': manifest_sha,
    }


def test_missing_candidate_is_explicit_and_credits_nothing(tmp_path: Path) -> None:
    config, _current_sha = _fixture(tmp_path)

    report = intake.validate_replacement_intake(tmp_path, config)

    assert report['status'] == 'REPLACEMENT_INPUT_REQUIRED'
    assert report['gate'] is None
    assert report['candidate'] is None
    assert report['production_canaries_credited'] == 0
    assert report['current_rejection']['decision'] == 'changes_requested'
    assert report['current_rejection']['strict_qa_result'] == 'fail'
    assert all(value is False for value in report['authority'].values())


def test_distinct_hash_pinned_candidate_is_validated_but_not_executed(tmp_path: Path) -> None:
    config, _current_sha = _fixture(tmp_path)
    _candidate(tmp_path, config)

    report = intake.validate_replacement_intake(tmp_path, config)

    assert report['status'] == 'VALIDATED_NOT_EXECUTED'
    assert report['gate'] == 'WAVE1_C_REPLACEMENT_INPUT_VALIDATED'
    assert report['candidate']['design_version'] == 2
    assert report['candidate']['source_revision_id'] == 'revision-v2'
    assert report['candidate']['strict_qa_result'] == 'pass'
    assert report['candidate']['alpha_corners_clear'] is True
    assert report['production_canaries_credited'] == 0
    assert report['authority']['pipeline_executed'] is False


def test_rejected_hash_cannot_be_reintroduced_as_replacement(tmp_path: Path) -> None:
    config, current_sha = _fixture(tmp_path)
    manifest = {
        'schema': intake.PROVENANCE_SCHEMA,
        'wave_id': intake.EXPECTED_WAVE,
        'case': intake.EXPECTED_CASE,
        'project_id': intake.EXPECTED_PROJECT,
        'design_id': intake.EXPECTED_DESIGN,
        'design_version': 2,
        'source_revision_id': 'revision-v2',
        'asset_path': 'exports/current.png',
        'asset_sha256': current_sha,
        'canvas': {'width_px': 256, 'height_px': 256, 'dpi': 300, 'mode': 'RGBA'},
        'origin': {
            'method': 'copy',
            'producer': 'fixture',
            'gpu_used': False,
            'parent_revision_id': 'revision-v1',
            'parent_revision_sha256': current_sha,
            'change_summary': 'No material change.',
        },
    }
    manifest_sha = _write_json(tmp_path / 'exports' / 'provenance.json', manifest)
    config['candidate'] = {
        'design_version': 2,
        'source_revision_id': 'revision-v2',
        'asset_path': 'exports/current.png',
        'asset_sha256': current_sha,
        'provenance_manifest_path': 'exports/provenance.json',
        'provenance_manifest_sha256': manifest_sha,
    }

    with pytest.raises(intake.WaveReplacementIntakeError, match='rejected'):
        intake.validate_replacement_intake(tmp_path, config)


def test_candidate_fails_closed_on_qa_or_provenance_drift(tmp_path: Path) -> None:
    config, _current_sha = _fixture(tmp_path)
    _candidate(tmp_path, config, surrounding=True)
    with pytest.raises(intake.WaveReplacementIntakeError, match='technical QA failed'):
        intake.validate_replacement_intake(tmp_path, config)

    config, _current_sha = _fixture(tmp_path / 'drift')
    _candidate(tmp_path / 'drift', config)
    config['candidate']['provenance_manifest_sha256'] = '0' * 64
    with pytest.raises(intake.WaveReplacementIntakeError, match='manifest hash mismatch'):
        intake.validate_replacement_intake(tmp_path / 'drift', config)


def test_candidate_fails_closed_on_canvas_or_gpu_provenance(tmp_path: Path) -> None:
    config, _current_sha = _fixture(tmp_path)
    _candidate(tmp_path, config)
    config['candidate_requirements']['width_px'] = 255
    with pytest.raises(intake.WaveReplacementIntakeError, match='canvas'):
        intake.validate_replacement_intake(tmp_path, config)

    config, _current_sha = _fixture(tmp_path / 'gpu')
    _candidate(tmp_path / 'gpu', config)
    manifest_path = tmp_path / 'gpu' / config['candidate']['provenance_manifest_path']
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    manifest['origin']['gpu_used'] = True
    config['candidate']['provenance_manifest_sha256'] = _write_json(manifest_path, manifest)
    with pytest.raises(intake.WaveReplacementIntakeError, match='non-GPU'):
        intake.validate_replacement_intake(tmp_path / 'gpu', config)


def test_frontier_or_authority_drift_invalidates_intake(tmp_path: Path) -> None:
    config, _current_sha = _fixture(tmp_path)
    config['production_canaries_credited'] = 1
    with pytest.raises(intake.WaveReplacementIntakeError, match='cannot credit'):
        intake.validate_replacement_intake(tmp_path, config)

    config, _current_sha = _fixture(tmp_path / 'authority')
    config['authority']['gpu_authorized'] = True
    with pytest.raises(intake.WaveReplacementIntakeError, match='authority boundary'):
        intake.validate_replacement_intake(tmp_path / 'authority', config)
