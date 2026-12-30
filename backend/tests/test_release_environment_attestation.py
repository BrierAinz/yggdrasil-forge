from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from scripts.build_release_candidate import build_release_candidate
from scripts.build_release_environment_attestation import (
    build_release_environment_attestation,
)


COMMIT = 'd' * 40


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _candidate(root: Path, tmp_path: Path) -> Path:
    budget = tmp_path / 'budget.json'
    budget.write_text(
        json.dumps(
            {
                'schema': 'forja-release-budget-report/1',
                'version': '1.0.0',
                'metrics': {},
                'smoke_timings_ms': None,
                'smoke_timings_enforced': False,
                'failures': [],
            }
        ),
        encoding='utf-8',
    )
    leaks = tmp_path / 'gitleaks.json'
    leaks.write_text('[]', encoding='utf-8')
    candidate = tmp_path / 'candidate'
    build_release_candidate(
        root,
        candidate,
        version='1.0.0',
        commit_sha=COMMIT,
        rollback_ref='e0ef7a2',
        frontend_budget_report=budget,
        gitleaks_report=leaks,
        ci_verified=False,
        local_partial=True,
        timestamp='2026-08-11T00:00:00+00:00',
    )
    return candidate


def _evidence(path: Path, *, commit: str = COMMIT, status: str = 'PASS') -> Path:
    value: dict[str, Any] = {
        'schema': 'forja-docker-acceptance-revalidation/1',
        'status': status,
        'gate': 'DOCKER_ACCEPTANCE_REVALIDATED',
        'source': {
            'commit': commit,
            'gpu_used': False,
            'remote_publication_performed': False,
        },
        'persistence_recreate': {'canonical_state_identical': True},
        'integrity': {'final_status': 'PASS'},
        'shutdown': {'api_exit_code': 0, 'frontend_exit_code': 0},
    }
    path.write_text(json.dumps(value), encoding='utf-8')
    return path


def _visual_evidence(path: Path, *, commit: str = COMMIT) -> Path:
    value: dict[str, Any] = {
        'schema': 'forja-windows-visual-acceptance/1',
        'status': 'PASS',
        'gate': 'WINDOWS_NATIVE_VISUAL_ACCEPTANCE_PASS',
        'source': {'commit': commit, 'core_contract_changed': False},
        'isolation': {
            'foreign_process_stopped': False,
            'isolated_services_stopped_cleanly': True,
            'isolated_ports_free_after_shutdown': True,
        },
        'visual_smoke': {
            'failures': [],
            'fresh_screenshot_count': 10,
            'report_sha256': 'a' * 64,
            'screenshot_set_sha256': 'b' * 64,
        },
        'authority': {
            'gpu_used': False,
            'human_decisions_written': False,
            'supplier_records_written': False,
            'physical_samples_written': False,
            'commercial_release_authorized': False,
            'push_performed': False,
            'remote_release_performed': False,
        },
    }
    path.write_text(json.dumps(value), encoding='utf-8')
    return path


def test_sidecar_attests_docker_without_mutating_or_releasing_candidate(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    candidate = _candidate(root, tmp_path)
    before = {path.name: _sha256(path) for path in candidate.iterdir() if path.is_file()}
    output = tmp_path / 'attestations' / 'docker.json'

    result = build_release_environment_attestation(
        root,
        candidate,
        _evidence(tmp_path / 'docker.json'),
        output,
        expected_commit=COMMIT,
        timestamp='2026-08-11T01:00:00+00:00',
    )

    after = {path.name: _sha256(path) for path in candidate.iterdir() if path.is_file()}
    assert before == after
    assert json.loads(output.read_text(encoding='utf-8')) == result
    assert result['candidate']['manifest_sha256'] == _sha256(
        candidate / 'MANIFEST.sha256'
    )
    assert result['candidate']['mutated'] is False
    assert result['attestations'][0]['check'] == 'Docker creator smoke'
    assert result['attestations'][0]['status'] == 'PASS'
    assert result['unresolved_environmental_checks'] == [
        'Windows launcher/visual smoke',
        'remote CI matrix',
    ]
    assert result['aggregate'] == {
        'status': 'PARTIAL',
        'release_ready': False,
        'software_release_authorized': False,
    }
    assert not any(result['external_actions'].values())


@pytest.mark.parametrize(
    ('mutation', 'message'),
    [
        ('commit', 'not bound to the candidate commit'),
        ('status', 'not a passing acceptance record'),
        ('candidate', 'candidate manifest hash mismatch'),
    ],
)
def test_sidecar_fails_closed_on_mismatched_or_mutated_evidence(
    tmp_path: Path,
    mutation: str,
    message: str,
) -> None:
    root = Path(__file__).resolve().parents[2]
    candidate = _candidate(root, tmp_path)
    evidence = _evidence(
        tmp_path / 'docker.json',
        commit='e' * 40 if mutation == 'commit' else COMMIT,
        status='FAIL' if mutation == 'status' else 'PASS',
    )
    if mutation == 'candidate':
        (candidate / 'KNOWN_LIMITATIONS.md').write_text('tampered', encoding='utf-8')

    with pytest.raises(ValueError, match=message):
        build_release_environment_attestation(
            root,
            candidate,
            evidence,
            tmp_path / 'attestation.json',
            expected_commit=COMMIT,
        )


def test_sidecar_is_append_only_and_cannot_be_written_inside_candidate(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    candidate = _candidate(root, tmp_path)
    evidence = _evidence(tmp_path / 'docker.json')
    existing = tmp_path / 'existing.json'
    existing.write_text('{}', encoding='utf-8')

    with pytest.raises(FileExistsError, match='already exists'):
        build_release_environment_attestation(
            root,
            candidate,
            evidence,
            existing,
            expected_commit=COMMIT,
        )
    with pytest.raises(ValueError, match='outside the candidate'):
        build_release_environment_attestation(
            root,
            candidate,
            evidence,
            candidate / 'attestation.json',
            expected_commit=COMMIT,
        )
    (candidate / 'unmanifested').mkdir()
    with pytest.raises(ValueError, match='unmanifested or invalid entries'):
        build_release_environment_attestation(
            root,
            candidate,
            evidence,
            tmp_path / 'unmanifested.json',
            expected_commit=COMMIT,
        )


def test_sidecar_attests_matching_windows_visual_evidence_append_only(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    candidate = _candidate(root, tmp_path)
    before = {path.name: _sha256(path) for path in candidate.iterdir() if path.is_file()}

    result = build_release_environment_attestation(
        root,
        candidate,
        _evidence(tmp_path / 'docker.json'),
        tmp_path / 'environment.json',
        expected_commit=COMMIT,
        windows_visual_evidence=_visual_evidence(tmp_path / 'visual.json'),
    )

    after = {path.name: _sha256(path) for path in candidate.iterdir() if path.is_file()}
    assert before == after
    assert [item['check'] for item in result['attestations']] == [
        'Docker creator smoke',
        'Windows launcher/visual smoke',
    ]
    assert result['unresolved_environmental_checks'] == ['remote CI matrix']
    assert result['aggregate']['release_ready'] is False


def test_sidecar_rejects_mismatched_windows_visual_evidence(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    candidate = _candidate(root, tmp_path)

    with pytest.raises(ValueError, match='not bound to the candidate commit'):
        build_release_environment_attestation(
            root,
            candidate,
            _evidence(tmp_path / 'docker.json'),
            tmp_path / 'environment.json',
            expected_commit=COMMIT,
            windows_visual_evidence=_visual_evidence(
                tmp_path / 'visual.json', commit='e' * 40
            ),
        )
