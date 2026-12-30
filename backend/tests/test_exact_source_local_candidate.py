from __future__ import annotations

from pathlib import Path

import pytest

from scripts.build_exact_source_local_candidate import (
    _remove_owned_tree,
    _require_empty_report,
    build_exact_source_local_candidate,
)


def test_gitleaks_report_must_be_an_empty_json_list(tmp_path: Path) -> None:
    report = tmp_path / 'gitleaks.json'
    report.write_text('[]\n', encoding='utf-8')
    _require_empty_report(report)

    report.write_text('[{"RuleID":"generic-api-key"}]\n', encoding='utf-8')
    with pytest.raises(ValueError, match='not empty'):
        _require_empty_report(report)


def test_owned_tree_cleanup_requires_matching_sentinel(tmp_path: Path) -> None:
    owned = tmp_path / 'owned'
    owned.mkdir()
    (owned / '.owned').write_text('token\n', encoding='ascii')
    (owned / 'payload').write_text('disposable', encoding='utf-8')
    _remove_owned_tree(owned, '.owned', 'token')
    assert not owned.exists()

    foreign = tmp_path / 'foreign'
    foreign.mkdir()
    (foreign / '.owned').write_text('different\n', encoding='ascii')
    with pytest.raises(RuntimeError, match='refused unsafe'):
        _remove_owned_tree(foreign, '.owned', 'token')
    assert foreign.is_dir()


def test_candidate_builder_rejects_short_commit_before_external_actions(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match='full lowercase Git SHA-1'):
        build_exact_source_local_candidate(
            tmp_path,
            tmp_path / 'bundle',
            source_commit='987cb16',
            docker_evidence=tmp_path / 'docker.json',
            windows_visual_evidence=tmp_path / 'visual.json',
            smoke_report=tmp_path / 'smoke.json',
            node_modules=tmp_path / 'node_modules',
            rollback_ref='baseline',
        )
