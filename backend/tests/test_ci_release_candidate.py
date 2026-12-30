from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, cast

import yaml


def test_ci_candidate_waits_for_all_gates_and_never_publishes() -> None:
    root = Path(__file__).resolve().parents[2]
    workflow = cast(
        dict[str, Any],
        yaml.safe_load((root / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')),
    )
    assert workflow['permissions'] == {'contents': 'read'}
    candidate = workflow['jobs']['release-candidate']
    assert set(candidate['needs']) == {
        'secret-scan',
        'backend',
        'frontend',
        'junction-smoke-windows',
        'container-images',
    }
    serialized = str(candidate).lower()
    assert 'scripts/build_release_candidate.py' in serialized
    assert 'actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333' in serialized
    assert 'gitleaks-redacted' in serialized
    assert '--gitleaks-report ../gitleaks-report.json' in serialized
    assert '--ci-verified' in serialized
    assert 'actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9' in serialized
    upload_steps = [
        step for step in candidate['steps']
        if step.get('uses') == 'actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9'
    ]
    assert upload_steps and upload_steps[0].get('continue-on-error') is True
    assert 'manifest.sha256' in serialized
    assert 'github_step_summary' in serialized
    for forbidden in (
        'git push',
        'docker push',
        'gh release',
        'action-gh-release',
        'deployment',
    ):
        assert forbidden not in serialized


def test_ci_secret_scan_is_full_history_pinned_redacted_and_required() -> None:
    root = Path(__file__).resolve().parents[2]
    workflow = cast(
        dict[str, Any],
        yaml.safe_load((root / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')),
    )
    scan = workflow['jobs']['secret-scan']
    serialized = str(scan)
    assert 'fetch-depth' in serialized and ': 0' in serialized
    assert (
        'zricethezav/gitleaks:v8.27.2@sha256:'
        'ebfeb6fd4f2c37fa371d3731ebfa662fdf80f93cd37d3b4771bb82263edff8d0'
    ) in serialized
    assert '--config=/repo/.gitleaks.toml' in serialized
    assert '--log-opts=--all' in serialized
    assert '--redact=100' in serialized
    assert 'actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9' in serialized
    assert 'secret-scan' in workflow['jobs']['release-candidate']['needs']


def test_gitleaks_allowlists_are_narrow_and_keep_default_rules() -> None:
    root = Path(__file__).resolve().parents[2]
    policy = tomllib.loads((root / '.gitleaks.toml').read_text(encoding='utf-8'))
    assert policy['extend'] == {'useDefault': True}
    rules = policy['rules']
    assert {item['id'] for item in rules} == {'generic-api-key'}
    allowlists = [allowlist for rule in rules for allowlist in rule['allowlists']]
    assert {item['regexTarget'] for item in allowlists} == {'line', 'match'}
    assert all('commits' not in item and 'paths' not in item for item in allowlists)
    assert sum(len(item['regexes']) for item in allowlists) == 7
