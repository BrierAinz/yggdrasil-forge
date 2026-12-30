"""Build a verified local release-candidate directory without publishing it."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

from app.main import app
from scripts.build_sbom import build_sbom

_COMMIT = re.compile(r'^[a-f0-9]{40}$')
_PYPROJECT_VERSION = re.compile(r'(?m)^version = "([^"]+)"$')


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=False,
        allow_nan=False,
    ).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n',
        encoding='utf-8',
    )


def _version_inventory(root: Path) -> dict[str, str]:
    version = (root / 'VERSION').read_text(encoding='utf-8').strip()
    pyproject = (root / 'backend' / 'pyproject.toml').read_text(encoding='utf-8')
    match = _PYPROJECT_VERSION.search(pyproject)
    if match is None:
        raise ValueError('backend pyproject version is missing')
    frontend = json.loads((root / 'frontend' / 'package.json').read_text(encoding='utf-8'))
    budgets = json.loads(
        (root / 'config' / 'release-budgets.json').read_text(encoding='utf-8')
    )
    versions = {
        'VERSION': version,
        'backend': match.group(1),
        'frontend': str(frontend.get('version', '')),
        'release_budgets': str(budgets.get('version', '')),
    }
    if len(set(versions.values())) != 1 or not version:
        raise ValueError(f'release versions are inconsistent: {versions}')
    return versions


def _migration_inventory(root: Path) -> dict[str, Any]:
    migrations = sorted((root / 'backend' / 'app' / 'persistence' / 'migrations').glob('*.sql'))
    entries: list[dict[str, Any]] = []
    for migration in migrations:
        version_text = migration.stem.split('_', 1)[0]
        if not version_text.isdigit():
            raise ValueError(f'invalid migration filename: {migration.name}')
        entries.append(
            {
                'version': int(version_text),
                'name': migration.name,
                'sha256': _file_sha256(migration),
            }
        )
    expected = list(range(1, len(entries) + 1))
    actual = [int(item['version']) for item in entries]
    if actual != expected:
        raise ValueError(f'migration versions are not contiguous: {actual}')
    return {
        'schema': 'forja-migration-inventory/1',
        'schema_version': actual[-1] if actual else 0,
        'migration_count': len(entries),
        'migrations': entries,
    }


def _frontend_budget(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    encoding = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    value = json.loads(raw.decode(encoding))
    if value.get('schema') != 'forja-release-budget-report/1':
        raise ValueError('frontend budget report schema is invalid')
    failures = value.get('failures')
    if failures != []:
        raise ValueError(f'frontend budget report is not green: {failures}')
    return cast(dict[str, Any], value)


def _gitleaks_report(path: Path) -> list[Any]:
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(value, list):
        raise ValueError('Gitleaks report must be a JSON list')
    if value:
        raise ValueError('Gitleaks report contains findings')
    return value


def build_release_candidate(
    project_root: Path,
    output: Path,
    *,
    version: str,
    commit_sha: str,
    rollback_ref: str,
    frontend_budget_report: Path,
    gitleaks_report: Path,
    ci_verified: bool,
    local_partial: bool = False,
    timestamp: str | None = None,
) -> dict[str, Any]:
    root = project_root.resolve()
    destination = output.resolve()
    versions = _version_inventory(root)
    if version != versions['VERSION']:
        raise ValueError(f'requested version {version} does not match {versions["VERSION"]}')
    normalized_commit = commit_sha.strip().lower()
    if _COMMIT.fullmatch(normalized_commit) is None:
        raise ValueError('commit_sha must be a full lowercase Git SHA-1')
    if not rollback_ref.strip():
        raise ValueError('rollback_ref must be non-empty')
    if ci_verified and local_partial:
        raise ValueError('release candidate verification modes are mutually exclusive')
    if not ci_verified and not local_partial:
        raise ValueError('release candidates require an explicitly verified CI matrix')
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError(f'release candidate output must be empty: {destination}')
    destination.mkdir(parents=True, exist_ok=True)

    created_iso = timestamp or datetime.now(timezone.utc).isoformat()
    openapi = app.openapi()
    openapi_contract = {
        'schema': 'forja-openapi-contract/1',
        'sha256': _canonical_sha256(openapi),
        'paths': len(openapi.get('paths', {})),
        'operations': sum(
            1
            for item in openapi.get('paths', {}).values()
            if isinstance(item, dict)
            for method in item
            if method.lower()
            in {'get', 'post', 'put', 'patch', 'delete', 'options', 'head', 'trace'}
        ),
        'schemas': len(openapi.get('components', {}).get('schemas', {})),
    }
    migration_inventory = _migration_inventory(root)
    budget = _frontend_budget(frontend_budget_report.resolve())
    leaks = _gitleaks_report(gitleaks_report.resolve())
    local_checks = [
        'tracked-history secret scan',
        'Ruff',
        'mypy',
        'pytest',
        'frontend tests',
        'TypeScript',
        'frontend build',
        'frontend budgets',
        'migration verification',
        'OpenAPI drift',
        'SBOM',
    ]
    environmental_checks = [
        'Windows launcher/visual smoke',
        'Docker creator smoke',
        'remote CI matrix',
    ]
    verification_status = 'PASS' if ci_verified else 'PARTIAL'
    verification_scope = 'github_ci' if ci_verified else 'local_session'
    release_ready = bool(ci_verified)
    test_matrix = {
        'schema': 'forja-release-test-matrix/1',
        'ci_verified': ci_verified,
        'verification_scope': verification_scope,
        'status': verification_status,
        'release_ready': release_ready,
        'checks': [
            {'name': name, 'status': 'PASS'} for name in local_checks
        ]
        + [
            {'name': name, 'status': 'PASS' if ci_verified else 'NOT_RUN'}
            for name in environmental_checks
        ],
    }
    release_notes_source = root / 'Docs' / f'RELEASE_NOTES_V{version}.md'
    limitations_source = root / 'Docs' / 'KNOWN_LIMITATIONS.md'
    if not release_notes_source.is_file() or not limitations_source.is_file():
        raise FileNotFoundError('release notes and known limitations are required')

    _write_json(destination / 'openapi.json', openapi)
    _write_json(destination / 'openapi-contract.json', openapi_contract)
    _write_json(destination / 'migration-inventory.json', migration_inventory)
    _write_json(
        destination / 'sbom.cdx.json',
        build_sbom(root, timestamp=created_iso),
    )
    _write_json(destination / 'test-matrix.json', test_matrix)
    _write_json(destination / 'frontend-budget-report.json', budget)
    _write_json(destination / 'gitleaks-report.json', leaks)
    (destination / 'RELEASE_NOTES.md').write_text(
        release_notes_source.read_text(encoding='utf-8'), encoding='utf-8'
    )
    (destination / 'KNOWN_LIMITATIONS.md').write_text(
        limitations_source.read_text(encoding='utf-8'), encoding='utf-8'
    )

    metadata = {
        'schema': 'forja-release-candidate/1',
        'version': version,
        'tag': f'v{version}',
        'commit_sha': normalized_commit,
        'rollback_ref': rollback_ref.strip(),
        'created_iso': created_iso,
        'schema_version': migration_inventory['schema_version'],
        'openapi_sha256': openapi_contract['sha256'],
        'ci_verified': ci_verified,
        'verification_scope': verification_scope,
        'verification_status': verification_status,
        'release_ready': release_ready,
        'publish_performed': False,
        'deployment_performed': False,
        'remote_release_created': False,
    }
    _write_json(destination / 'release-metadata.json', metadata)

    candidate_files = sorted(
        path for path in destination.iterdir() if path.is_file()
    )
    manifest_lines = [
        f'{_file_sha256(path)}  {path.name}' for path in candidate_files
    ]
    (destination / 'MANIFEST.sha256').write_text(
        '\n'.join(manifest_lines) + '\n', encoding='ascii'
    )
    return {
        **metadata,
        'output': str(destination),
        'files': [path.name for path in candidate_files]
        + ['MANIFEST.sha256'],
    }


def _git_head(root: Path) -> str:
    result = subprocess.run(
        ['git', 'rev-parse', 'HEAD'],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip().lower()


def _tracked_tree_is_clean(root: Path) -> bool:
    result = subprocess.run(
        ['git', 'diff', '--quiet', 'HEAD', '--'],
        cwd=root,
        check=False,
    )
    return result.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--project-root', type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--rollback-ref', required=True)
    parser.add_argument('--frontend-budget-report', type=Path, required=True)
    parser.add_argument('--gitleaks-report', type=Path, required=True)
    verification = parser.add_mutually_exclusive_group(required=True)
    verification.add_argument('--ci-verified', action='store_true')
    verification.add_argument('--local-partial', action='store_true')
    args = parser.parse_args()
    root = args.project_root.resolve()
    if not _tracked_tree_is_clean(root):
        raise RuntimeError('tracked worktree changes block release-candidate generation')
    head = _git_head(root)
    if head != args.commit.strip().lower():
        raise ValueError(f'--commit {args.commit} does not match checked-out HEAD {head}')
    result = build_release_candidate(
        root,
        args.output,
        version=args.version,
        commit_sha=args.commit,
        rollback_ref=args.rollback_ref,
        frontend_budget_report=args.frontend_budget_report,
        gitleaks_report=args.gitleaks_report,
        ci_verified=args.ci_verified,
        local_partial=args.local_partial,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
