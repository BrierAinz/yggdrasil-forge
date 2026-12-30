"""Bind post-build environmental evidence to an immutable release candidate."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast


_COMMIT = re.compile(r'^[a-f0-9]{40}$')
_MANIFEST_LINE = re.compile(r'^([a-f0-9]{64})  ([^/\\]+)$')
_DOCKER_SCHEMAS = {
    'forja-docker-acceptance/1',
    'forja-docker-acceptance-revalidation/1',
}
_DOCKER_GATES = {
    'DOCKER_ACCEPTANCE_PASS',
    'DOCKER_ACCEPTANCE_REVALIDATED',
}
_WINDOWS_VISUAL_SCHEMA = 'forja-windows-visual-acceptance/1'
_WINDOWS_VISUAL_GATE = 'WINDOWS_NATIVE_VISUAL_ACCEPTANCE_PASS'
_SHA256 = re.compile(r'^[a-f0-9]{64}$')


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict):
        raise ValueError(f'expected a JSON object: {path}')
    return cast(dict[str, Any], value)


def _candidate_inventory(candidate: Path) -> tuple[list[dict[str, str]], str]:
    if not candidate.is_dir() or candidate.is_symlink():
        raise ValueError('candidate must be a real directory')
    manifest = candidate / 'MANIFEST.sha256'
    if not manifest.is_file() or manifest.is_symlink():
        raise ValueError('candidate MANIFEST.sha256 is missing or invalid')
    entries: list[dict[str, str]] = []
    names: set[str] = set()
    for line in manifest.read_text(encoding='ascii').splitlines():
        match = _MANIFEST_LINE.fullmatch(line)
        if match is None:
            raise ValueError(f'invalid candidate manifest line: {line!r}')
        digest, name = match.groups()
        if name == manifest.name or name in names:
            raise ValueError(f'invalid or duplicate candidate manifest path: {name}')
        names.add(name)
        path = candidate / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f'candidate manifest file is missing or invalid: {name}')
        actual = _file_sha256(path)
        if actual != digest:
            raise ValueError(f'candidate manifest hash mismatch: {name}')
        entries.append({'name': name, 'sha256': digest})
    actual_entries = list(candidate.iterdir())
    if any(not path.is_file() or path.is_symlink() for path in actual_entries):
        raise ValueError('candidate contains unmanifested or invalid entries')
    actual_names = {path.name for path in actual_entries}
    expected_names = names | {manifest.name}
    if actual_names != expected_names:
        raise ValueError('candidate contains unmanifested or missing files')
    return entries, _file_sha256(manifest)


def _docker_integrity_status(evidence: dict[str, Any]) -> str:
    integrity = evidence.get('integrity')
    if not isinstance(integrity, dict):
        return ''
    return str(integrity.get('final_status') or integrity.get('status') or '')


def _validate_windows_visual_evidence(
    evidence: dict[str, Any], *, expected_commit: str
) -> None:
    if evidence.get('schema') != _WINDOWS_VISUAL_SCHEMA:
        raise ValueError('Windows visual evidence schema is invalid')
    if evidence.get('status') != 'PASS' or evidence.get('gate') != _WINDOWS_VISUAL_GATE:
        raise ValueError('Windows visual evidence is not a passing acceptance record')
    source = evidence.get('source')
    if not isinstance(source, dict) or source.get('commit') != expected_commit:
        raise ValueError('Windows visual evidence is not bound to the candidate commit')
    if source.get('core_contract_changed') is not False:
        raise ValueError('Windows visual evidence must explicitly preserve core contracts')
    isolation = evidence.get('isolation')
    if (
        not isinstance(isolation, dict)
        or isolation.get('foreign_process_stopped') is not False
        or isolation.get('isolated_services_stopped_cleanly') is not True
        or isolation.get('isolated_ports_free_after_shutdown') is not True
    ):
        raise ValueError('Windows visual evidence lacks clean isolated shutdown')
    smoke = evidence.get('visual_smoke')
    if (
        not isinstance(smoke, dict)
        or smoke.get('failures') != []
        or int(smoke.get('fresh_screenshot_count') or 0) < 10
        or _SHA256.fullmatch(str(smoke.get('report_sha256') or '')) is None
        or _SHA256.fullmatch(str(smoke.get('screenshot_set_sha256') or '')) is None
    ):
        raise ValueError('Windows visual evidence lacks a complete passing smoke record')
    authority = evidence.get('authority')
    required_false = {
        'gpu_used',
        'human_decisions_written',
        'supplier_records_written',
        'physical_samples_written',
        'commercial_release_authorized',
        'push_performed',
        'remote_release_performed',
    }
    if not isinstance(authority, dict) or any(
        authority.get(name) is not False for name in required_false
    ):
        raise ValueError('Windows visual evidence must explicitly exclude external authority')


def build_release_environment_attestation(
    project_root: Path,
    candidate: Path,
    docker_evidence: Path,
    output: Path,
    *,
    expected_commit: str,
    windows_visual_evidence: Path | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Create an external sidecar without changing the candidate directory."""
    root = project_root.resolve()
    candidate_path = candidate.resolve()
    evidence_path = docker_evidence.resolve()
    output_path = output.resolve()
    normalized_commit = expected_commit.strip().lower()
    if _COMMIT.fullmatch(normalized_commit) is None:
        raise ValueError('expected_commit must be a full lowercase Git SHA-1')
    try:
        output_path.relative_to(candidate_path)
    except ValueError:
        pass
    else:
        raise ValueError('attestation output must remain outside the candidate')
    if output_path.exists():
        raise FileExistsError(f'attestation output already exists: {output_path}')

    inventory, manifest_sha256 = _candidate_inventory(candidate_path)
    metadata_path = candidate_path / 'release-metadata.json'
    matrix_path = candidate_path / 'test-matrix.json'
    metadata = _json(metadata_path)
    matrix = _json(matrix_path)
    if metadata.get('schema') != 'forja-release-candidate/1':
        raise ValueError('candidate release metadata schema is invalid')
    if matrix.get('schema') != 'forja-release-test-matrix/1':
        raise ValueError('candidate test matrix schema is invalid')
    if metadata.get('commit_sha') != normalized_commit:
        raise ValueError('candidate commit does not match expected_commit')
    if metadata.get('release_ready') is not False or matrix.get('release_ready') is not False:
        raise ValueError('post-build attestation is only valid for a non-releasable candidate')
    if metadata.get('verification_status') != 'PARTIAL' or matrix.get('status') != 'PARTIAL':
        raise ValueError('post-build attestation requires an explicitly PARTIAL candidate')
    checks = {
        str(item.get('name')): str(item.get('status'))
        for item in matrix.get('checks', [])
        if isinstance(item, dict)
    }
    if checks.get('Docker creator smoke') != 'NOT_RUN':
        raise ValueError('candidate Docker check must remain its original NOT_RUN state')

    evidence = _json(evidence_path)
    source = evidence.get('source')
    if evidence.get('schema') not in _DOCKER_SCHEMAS:
        raise ValueError('Docker evidence schema is invalid')
    if evidence.get('status') != 'PASS' or evidence.get('gate') not in _DOCKER_GATES:
        raise ValueError('Docker evidence is not a passing acceptance record')
    if not isinstance(source, dict) or source.get('commit') != normalized_commit:
        raise ValueError('Docker evidence is not bound to the candidate commit')
    if source.get('gpu_used') is not False:
        raise ValueError('Docker evidence must explicitly exclude GPU use')
    if source.get('remote_publication_performed') is not False:
        raise ValueError('Docker evidence must explicitly exclude remote publication')
    recreate = evidence.get('persistence_recreate')
    if not isinstance(recreate, dict) or recreate.get('canonical_state_identical') is not True:
        raise ValueError('Docker evidence lacks recreate identity')
    if _docker_integrity_status(evidence) != 'PASS':
        raise ValueError('Docker evidence integrity is not PASS')
    shutdown = evidence.get('shutdown')
    if (
        not isinstance(shutdown, dict)
        or shutdown.get('api_exit_code') != 0
        or shutdown.get('frontend_exit_code') != 0
    ):
        raise ValueError('Docker evidence lacks clean container shutdown')

    try:
        evidence_reference = evidence_path.relative_to(root).as_posix()
    except ValueError:
        evidence_reference = evidence_path.name
    attestations = [
        {
            'check': 'Docker creator smoke',
            'status': 'PASS',
            'source_commit': normalized_commit,
            'evidence': evidence_reference,
            'evidence_sha256': _file_sha256(evidence_path),
            'evidence_schema': evidence['schema'],
            'evidence_gate': evidence['gate'],
        }
    ]
    visual_attested = False
    if windows_visual_evidence is not None:
        visual_path = windows_visual_evidence.resolve()
        visual = _json(visual_path)
        _validate_windows_visual_evidence(visual, expected_commit=normalized_commit)
        try:
            visual_reference = visual_path.relative_to(root).as_posix()
        except ValueError:
            visual_reference = visual_path.name
        attestations.append(
            {
                'check': 'Windows launcher/visual smoke',
                'status': 'PASS',
                'source_commit': normalized_commit,
                'evidence': visual_reference,
                'evidence_sha256': _file_sha256(visual_path),
                'evidence_schema': visual['schema'],
                'evidence_gate': visual['gate'],
            }
        )
        visual_attested = True
    unresolved = ['remote CI matrix']
    if not visual_attested:
        unresolved.insert(0, 'Windows launcher/visual smoke')
    created_iso = timestamp or datetime.now(timezone.utc).isoformat()
    attestation = {
        'schema': 'forja-release-environment-attestation/1',
        'created_iso': created_iso,
        'candidate': {
            'commit_sha': normalized_commit,
            'manifest_sha256': manifest_sha256,
            'metadata_sha256': _file_sha256(metadata_path),
            'test_matrix_sha256': _file_sha256(matrix_path),
            'manifest_entries': inventory,
            'original_verification_status': 'PARTIAL',
            'original_release_ready': False,
            'mutated': False,
        },
        'attestations': attestations,
        'unresolved_environmental_checks': unresolved,
        'aggregate': {
            'status': 'PARTIAL',
            'release_ready': False,
            'software_release_authorized': False,
        },
        'external_actions': {
            'publish_performed': False,
            'deployment_performed': False,
            'remote_release_created': False,
        },
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open('x', encoding='utf-8') as target:
        json.dump(attestation, target, indent=2, ensure_ascii=False, allow_nan=False)
        target.write('\n')
    return attestation


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--project-root', type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--docker-evidence', type=Path, required=True)
    parser.add_argument('--windows-visual-evidence', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expected-commit', required=True)
    args = parser.parse_args()
    result = build_release_environment_attestation(
        args.project_root,
        args.candidate,
        args.docker_evidence,
        args.output,
        expected_commit=args.expected_commit,
        windows_visual_evidence=args.windows_visual_evidence,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
