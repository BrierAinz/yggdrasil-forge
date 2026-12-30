from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.build_release_candidate import build_release_candidate


def _budget(
    path: Path,
    *,
    failures: list[str] | None = None,
    encoding: str = 'utf-8',
) -> Path:
    path.write_text(
        json.dumps(
            {
                'schema': 'forja-release-budget-report/1',
                'version': '1.0.0',
                'metrics': {
                    'entry_js_bytes': 1,
                    'largest_lazy_js_bytes': 1,
                    'total_js_bytes': 1,
                    'total_css_bytes': 1,
                },
                'smoke_timings_ms': None,
                'smoke_timings_enforced': False,
                'failures': failures or [],
            }
        ),
        encoding=encoding,
    )
    return path


def _gitleaks(path: Path, *, findings: list[dict[str, str]] | None = None) -> Path:
    path.write_text(json.dumps(findings if findings is not None else []), encoding='utf-8')
    return path


def test_release_candidate_contains_verified_evidence_without_publication(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    output = tmp_path / 'candidate'
    result = build_release_candidate(
        root,
        output,
        version='1.0.0',
        commit_sha='a' * 40,
        rollback_ref='e0ef7a2',
        frontend_budget_report=_budget(tmp_path / 'budget.json'),
        gitleaks_report=_gitleaks(tmp_path / 'gitleaks.json'),
        ci_verified=True,
        timestamp='2026-08-11T00:00:00+00:00',
    )

    expected = {
        'KNOWN_LIMITATIONS.md',
        'MANIFEST.sha256',
        'RELEASE_NOTES.md',
        'frontend-budget-report.json',
        'gitleaks-report.json',
        'migration-inventory.json',
        'openapi-contract.json',
        'openapi.json',
        'release-metadata.json',
        'sbom.cdx.json',
        'test-matrix.json',
    }
    assert {path.name for path in output.iterdir()} == expected
    metadata = json.loads((output / 'release-metadata.json').read_text(encoding='utf-8'))
    migrations = json.loads(
        (output / 'migration-inventory.json').read_text(encoding='utf-8')
    )
    contract = json.loads((output / 'openapi-contract.json').read_text(encoding='utf-8'))
    sbom = json.loads((output / 'sbom.cdx.json').read_text(encoding='utf-8'))
    matrix = json.loads((output / 'test-matrix.json').read_text(encoding='utf-8'))

    assert result['ci_verified'] is True
    assert result['release_ready'] is True
    assert metadata['publish_performed'] is False
    assert metadata['deployment_performed'] is False
    assert metadata['remote_release_created'] is False
    assert metadata['rollback_ref'] == 'e0ef7a2'
    assert migrations['schema_version'] == 18
    assert migrations['migration_count'] == 18
    assert all(len(item['sha256']) == 64 for item in migrations['migrations'])
    assert contract == {
        'schema': 'forja-openapi-contract/1',
        'sha256': '3f00d060b67e288c4dd571e4368100c93838ef95ad6df38d47b36cda69c1bba9',
        'paths': 105,
        'operations': 123,
        'schemas': 78,
    }
    assert sbom['bomFormat'] == 'CycloneDX'
    assert sbom['metadata']['component']['version'] == '1.0.0'
    assert matrix['status'] == 'PASS'
    assert matrix['ci_verified'] is True
    assert matrix['release_ready'] is True
    assert {item['name']: item['status'] for item in matrix['checks']}[
        'tracked-history secret scan'
    ] == 'PASS'
    assert {item['status'] for item in matrix['checks']} == {'PASS'}
    manifest = (output / 'MANIFEST.sha256').read_text(encoding='ascii').splitlines()
    assert len(manifest) == len(expected) - 1
    assert all(len(line.split('  ', 1)[0]) == 64 for line in manifest)

    with pytest.raises(FileExistsError, match='must be empty'):
        build_release_candidate(
            root,
            output,
            version='1.0.0',
            commit_sha='a' * 40,
            rollback_ref='e0ef7a2',
            frontend_budget_report=tmp_path / 'budget.json',
            gitleaks_report=tmp_path / 'gitleaks.json',
            ci_verified=True,
        )


def test_release_candidate_fails_closed_without_green_evidence(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    budget = _budget(tmp_path / 'budget.json', failures=['total_css_bytes exceeded'])

    with pytest.raises(ValueError, match='verified CI matrix'):
        build_release_candidate(
            root,
            tmp_path / 'unverified',
            version='1.0.0',
            commit_sha='b' * 40,
            rollback_ref='e0ef7a2',
            frontend_budget_report=budget,
            gitleaks_report=_gitleaks(tmp_path / 'gitleaks.json'),
            ci_verified=False,
        )
    with pytest.raises(ValueError, match='budget report is not green'):
        build_release_candidate(
            root,
            tmp_path / 'failed-budget',
            version='1.0.0',
            commit_sha='b' * 40,
            rollback_ref='e0ef7a2',
            frontend_budget_report=budget,
            gitleaks_report=tmp_path / 'gitleaks.json',
            ci_verified=True,
        )
    with pytest.raises(ValueError, match='contains findings'):
        build_release_candidate(
            root,
            tmp_path / 'failed-gitleaks',
            version='1.0.0',
            commit_sha='b' * 40,
            rollback_ref='e0ef7a2',
            frontend_budget_report=_budget(tmp_path / 'green-budget.json'),
            gitleaks_report=_gitleaks(
                tmp_path / 'failed-gitleaks.json',
                findings=[{'RuleID': 'generic-api-key', 'Secret': 'REDACTED'}],
            ),
            ci_verified=True,
        )


def test_release_candidate_accepts_powershell_utf16_budget_report(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    result = build_release_candidate(
        root,
        tmp_path / 'candidate',
        version='1.0.0',
        commit_sha='c' * 40,
        rollback_ref='e0ef7a2',
        frontend_budget_report=_budget(
            tmp_path / 'powershell-budget.json', encoding='utf-16'
        ),
        gitleaks_report=_gitleaks(tmp_path / 'gitleaks.json'),
        ci_verified=True,
        timestamp='2026-08-11T00:00:00+00:00',
    )

    assert result['ci_verified'] is True


def test_release_candidate_records_local_environment_as_partial(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    output = tmp_path / 'candidate'
    result = build_release_candidate(
        root,
        output,
        version='1.0.0',
        commit_sha='d' * 40,
        rollback_ref='e0ef7a2',
        frontend_budget_report=_budget(tmp_path / 'budget.json'),
        gitleaks_report=_gitleaks(tmp_path / 'gitleaks.json'),
        ci_verified=False,
        local_partial=True,
        timestamp='2026-08-11T00:00:00+00:00',
    )

    metadata = json.loads((output / 'release-metadata.json').read_text(encoding='utf-8'))
    matrix = json.loads((output / 'test-matrix.json').read_text(encoding='utf-8'))
    statuses = {item['name']: item['status'] for item in matrix['checks']}

    assert result['verification_status'] == 'PARTIAL'
    assert result['release_ready'] is False
    assert metadata['ci_verified'] is False
    assert metadata['release_ready'] is False
    assert matrix['status'] == 'PARTIAL'
    assert matrix['release_ready'] is False
    assert statuses['Ruff'] == 'PASS'
    assert statuses['tracked-history secret scan'] == 'PASS'
    assert statuses['Windows launcher/visual smoke'] == 'NOT_RUN'
    assert statuses['Docker creator smoke'] == 'NOT_RUN'
    assert statuses['remote CI matrix'] == 'NOT_RUN'
