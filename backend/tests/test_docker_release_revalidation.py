from __future__ import annotations

from pathlib import Path

import pytest

from scripts.revalidate_docker_release_source import (
    _canonical_sha256,
    _run_identity,
    revalidate,
)


def test_run_identity_is_stable_across_runtime_timestamps() -> None:
    run = {
        'run_id': 'run-1',
        'recipe_id': 'synthetic',
        'recipe_version': 1,
        'status': 'completed',
        'input_sha256': 'a' * 64,
        'created_iso': '2026-08-11T00:00:00Z',
        'stages': [
            {
                'stage_id': 'checkpoint',
                'operator': 'core_write_json',
                'operator_version': '1',
                'status': 'completed',
                'attempt': 1,
                'started_iso': '2026-08-11T00:00:01Z',
                'artifacts': [
                    {'digest': 'b' * 64, 'size_bytes': 12, 'role': 'output'}
                ],
            }
        ],
    }
    changed_timestamps = {**run, 'created_iso': '2026-08-12T00:00:00Z'}

    assert _canonical_sha256(_run_identity(run)) == _canonical_sha256(
        _run_identity(changed_timestamps)
    )


def test_run_identity_detects_duplicate_execution_attempt() -> None:
    original = {
        'run_id': 'run-1',
        'recipe_id': 'synthetic',
        'recipe_version': 1,
        'status': 'completed',
        'input_sha256': 'a' * 64,
        'stages': [{'stage_id': 'echo', 'status': 'completed', 'attempt': 1}],
    }
    retried = {
        **original,
        'stages': [{'stage_id': 'echo', 'status': 'completed', 'attempt': 2}],
    }

    assert _canonical_sha256(_run_identity(original)) != _canonical_sha256(
        _run_identity(retried)
    )


def test_revalidation_rejects_invalid_commit_before_external_actions(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match='full lowercase Git SHA-1'):
        revalidate(
            tmp_path,
            tmp_path / 'evidence.json',
            source_commit='987cb16',
            api_port=18000,
            frontend_port=15173,
        )
