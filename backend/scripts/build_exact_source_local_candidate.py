"""Build one immutable local PARTIAL candidate from an exact Git source commit."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from scripts.build_release_environment_attestation import (
    build_release_environment_attestation,
)
from scripts.revalidate_docker_release_source import (
    COMMIT,
    _run,
    _sha256_file,
)


GITLEAKS_IMAGE = (
    'zricethezav/gitleaks:v8.27.2@sha256:'
    'ebfeb6fd4f2c37fa371d3731ebfa662fdf80f93cd37d3b4771bb82263edff8d0'
)


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict):
        raise ValueError(f'expected a JSON object: {path}')
    return value


def _require_empty_report(path: Path) -> None:
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if value != []:
        raise ValueError('exact-source Gitleaks report is not empty')


def _remove_owned_tree(path: Path, sentinel_name: str, expected: str) -> None:
    if not path.exists():
        return
    sentinel = path / sentinel_name
    if not sentinel.is_file() or sentinel.read_text(encoding='ascii').strip() != expected:
        raise RuntimeError(f'refused unsafe temporary cleanup: {path}')
    shutil.rmtree(path)


def build_exact_source_local_candidate(
    project_root: Path,
    output_bundle: Path,
    *,
    source_commit: str,
    docker_evidence: Path,
    windows_visual_evidence: Path,
    smoke_report: Path,
    node_modules: Path,
    rollback_ref: str,
) -> dict[str, Any]:
    root = project_root.resolve(strict=True)
    destination = output_bundle.resolve()
    commit = source_commit.strip().lower()
    if COMMIT.fullmatch(commit) is None:
        raise ValueError('source_commit must be a full lowercase Git SHA-1')
    if destination.exists():
        raise FileExistsError(f'output bundle already exists: {destination}')
    resolved_commit = _run(['git', 'rev-parse', commit], cwd=root).stdout.strip().lower()
    if resolved_commit != commit:
        raise RuntimeError('source commit did not resolve exactly')
    if _run(['git', 'diff', '--quiet', 'HEAD', '--'], cwd=root, check=False).returncode != 0:
        raise RuntimeError('tracked main worktree changes block candidate generation')
    if _run(
        ['git', 'diff', '--quiet', commit, 'HEAD', '--', '.gitleaks.toml'],
        cwd=root,
        check=False,
    ).returncode != 0:
        raise RuntimeError('current Gitleaks policy differs from the exact source commit')

    docker_path = docker_evidence.resolve(strict=True)
    visual_path = windows_visual_evidence.resolve(strict=True)
    smoke_path = smoke_report.resolve(strict=True)
    node_modules_path = node_modules.resolve(strict=True)
    docker = _json(docker_path)
    visual = _json(visual_path)
    if docker.get('status') != 'PASS' or docker.get('source', {}).get('commit') != commit:
        raise ValueError('Docker evidence is not PASS for the exact source commit')
    if visual.get('status') != 'PASS' or visual.get('source', {}).get('commit') != commit:
        raise ValueError('Windows visual evidence is not PASS for the exact source commit')
    expected_smoke_sha = str(visual.get('visual_smoke', {}).get('report_sha256') or '')
    if _sha256_file(smoke_path) != expected_smoke_sha:
        raise ValueError('smoke report hash does not match Windows visual evidence')
    if not node_modules_path.is_dir() or node_modules_path.is_symlink():
        raise ValueError('node_modules must be an existing real dependency directory')

    short = commit[:7]
    worktree = Path(tempfile.mkdtemp(prefix=f'forja-candidate-{short}-')).resolve()
    worktree.rmdir()
    worktree_sentinel = '.forja-candidate-worktree-owned'
    staging_parent = root / 'data' / 'acceptance'
    staging_parent.mkdir(parents=True, exist_ok=True)
    staging = staging_parent / f'.candidate-{short}-{uuid4().hex}'
    staging.mkdir()
    staging_sentinel = '.forja-candidate-staging-owned'
    staging_token = uuid4().hex
    (staging / staging_sentinel).write_text(staging_token + '\n', encoding='ascii')
    node_modules_link = worktree / 'frontend' / 'node_modules'
    result: dict[str, Any] | None = None
    published = False
    try:
        _run(['git', 'worktree', 'add', '--detach', str(worktree), commit], cwd=root)
        (worktree / worktree_sentinel).write_text(commit + '\n', encoding='ascii')
        junction = _run(
            [
                'cmd.exe',
                '/d',
                '/c',
                'mklink',
                '/J',
                str(node_modules_link),
                str(node_modules_path),
            ],
            cwd=worktree,
        )
        if 'Junction created' not in junction.stdout and 'creada' not in junction.stdout.lower():
            raise RuntimeError('node_modules junction was not created')
        smoke_target = worktree / 'frontend' / '.smoke' / 'report.json'
        smoke_target.parent.mkdir()
        shutil.copy2(smoke_path, smoke_target)

        _run(['npm.cmd', 'run', 'build'], cwd=worktree / 'frontend')
        budget_result = _run(
            ['node.exe', 'scripts/check_release_budgets.mjs', '--require-smoke'],
            cwd=worktree / 'frontend',
        )
        budget = json.loads(budget_result.stdout)
        if not isinstance(budget, dict) or budget.get('failures') != []:
            raise RuntimeError('exact-source frontend budget report is not PASS')
        budget_path = staging / 'frontend-budget-report-source.json'
        budget_path.write_text(
            json.dumps(budget, indent=2, ensure_ascii=False, allow_nan=False) + '\n',
            encoding='utf-8',
        )

        gitleaks_path = staging / 'gitleaks-report-source.json'
        report_relative = gitleaks_path.relative_to(root).as_posix()
        _run(
            [
                'docker',
                'run',
                '--rm',
                '--volume',
                f'{root}:/repo',
                GITLEAKS_IMAGE,
                'git',
                '/repo',
                '--config=/repo/.gitleaks.toml',
                f'--log-opts={commit}',
                '--report-format=json',
                f'--report-path=/repo/{report_relative}',
                '--redact=100',
                '--no-banner',
                '--no-color',
            ],
            cwd=root,
        )
        _require_empty_report(gitleaks_path)
        ancestry_count = int(
            _run(['git', 'rev-list', '--count', commit], cwd=root).stdout.strip()
        )

        candidate = staging / 'candidate'
        candidate_result = _run(
            [
                sys.executable,
                'scripts/build_release_candidate.py',
                '--project-root',
                str(worktree),
                '--output',
                str(candidate),
                '--version',
                '1.0.0',
                '--commit',
                commit,
                '--rollback-ref',
                rollback_ref,
                '--frontend-budget-report',
                str(budget_path),
                '--gitleaks-report',
                str(gitleaks_path),
                '--local-partial',
            ],
            cwd=worktree / 'backend',
        )
        candidate_payload = json.loads(candidate_result.stdout)
        candidate_payload['output'] = 'candidate'
        manifest = candidate / 'MANIFEST.sha256'
        manifest_before = _sha256_file(manifest)

        attestation_path = staging / 'environment-attestation.json'
        attestation = build_release_environment_attestation(
            root,
            candidate,
            docker_path,
            attestation_path,
            expected_commit=commit,
            windows_visual_evidence=visual_path,
        )
        manifest_after = _sha256_file(manifest)
        if manifest_before != manifest_after:
            raise RuntimeError('environment attestation mutated the candidate manifest')
        if attestation.get('unresolved_environmental_checks') != ['remote CI matrix']:
            raise RuntimeError('environment sidecar did not leave only remote CI unresolved')
        aggregate = attestation.get('aggregate', {})
        if aggregate.get('status') != 'PARTIAL' or aggregate.get('release_ready') is not False:
            raise RuntimeError('environment sidecar did not remain explicitly non-releasable')
        metadata = _json(candidate / 'release-metadata.json')
        matrix = _json(candidate / 'test-matrix.json')
        if (
            metadata.get('commit_sha') != commit
            or metadata.get('release_ready') is not False
            or matrix.get('status') != 'PARTIAL'
        ):
            raise RuntimeError('candidate metadata is not exact-source PARTIAL')
        tracked_status = _run(
            ['git', 'status', '--porcelain', '--untracked-files=no'], cwd=worktree
        ).stdout.strip()
        if tracked_status:
            raise RuntimeError(f'exact-source worktree acquired tracked changes: {tracked_status}')

        summary = {
            'schema': 'forja-exact-source-local-candidate-build/1',
            'status': 'PASS',
            'created_iso': datetime.now(timezone.utc).isoformat(),
            'source_commit': commit,
            'ancestry_commits_scanned': ancestry_count,
            'gitleaks_image': GITLEAKS_IMAGE,
            'gitleaks_findings': 0,
            'frontend_budget_failures': [],
            'smoke_report_sha256': expected_smoke_sha,
            'candidate': {
                'manifest_sha256': manifest_before,
                'metadata_sha256': _sha256_file(candidate / 'release-metadata.json'),
                'test_matrix_sha256': _sha256_file(candidate / 'test-matrix.json'),
                'verification_status': metadata['verification_status'],
                'release_ready': metadata['release_ready'],
                'mutated_by_attestation': False,
            },
            'environment': {
                'docker_evidence_sha256': _sha256_file(docker_path),
                'windows_visual_evidence_sha256': _sha256_file(visual_path),
                'attestation_sha256': _sha256_file(attestation_path),
                'unresolved': ['remote CI matrix'],
            },
            'external_actions': {
                'push_performed': False,
                'publish_performed': False,
                'deployment_performed': False,
                'remote_release_created': False,
                'gpu_used': False,
                'human_authority_consumed': False,
            },
            'candidate_builder_result': candidate_payload,
            'temporary_worktree_removed': False,
        }
        summary_path = staging / 'build-summary.json'
        summary_path.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + '\n',
            encoding='utf-8',
        )
        result = summary
    finally:
        if node_modules_link.exists():
            os.rmdir(node_modules_link)
        remove = _run(
            ['git', 'worktree', 'remove', '--force', str(worktree)],
            cwd=root,
            check=False,
        )
        if remove.returncode != 0 and worktree.exists():
            _remove_owned_tree(worktree, worktree_sentinel, commit)
        _run(['git', 'worktree', 'prune'], cwd=root, check=False)
        if result is None:
            _remove_owned_tree(staging, staging_sentinel, staging_token)

    if result is None:
        raise RuntimeError('candidate build completed without a result')
    if worktree.exists():
        _remove_owned_tree(staging, staging_sentinel, staging_token)
        raise RuntimeError('temporary exact-source worktree was not removed')
    result['temporary_worktree_removed'] = True
    (staging / 'build-summary.json').write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n',
        encoding='utf-8',
    )
    (staging / staging_sentinel).unlink()
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging.replace(destination)
    published = True
    if not published or not destination.is_dir():
        raise RuntimeError('candidate bundle was not published locally')
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--project-root', type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument('--output-bundle', type=Path, required=True)
    parser.add_argument('--source-commit', required=True)
    parser.add_argument('--docker-evidence', type=Path, required=True)
    parser.add_argument('--windows-visual-evidence', type=Path, required=True)
    parser.add_argument('--smoke-report', type=Path, required=True)
    parser.add_argument('--node-modules', type=Path, required=True)
    parser.add_argument('--rollback-ref', default='forja-framework-v1-accepted')
    args = parser.parse_args()
    result = build_exact_source_local_candidate(
        args.project_root,
        args.output_bundle,
        source_commit=args.source_commit,
        docker_evidence=args.docker_evidence,
        windows_visual_evidence=args.windows_visual_evidence,
        smoke_report=args.smoke_report,
        node_modules=args.node_modules,
        rollback_ref=args.rollback_ref,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
