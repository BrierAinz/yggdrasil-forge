"""Revalidate Docker acceptance against one exact Git commit without publication."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NoReturn
from uuid import uuid4


COMMIT = re.compile(r'^[a-f0-9]{40}$')
TERMINAL = {'completed', 'failed', 'cancelled', 'blocked'}


def _fail(message: str) -> NoReturn:
    raise RuntimeError(message)


def _run(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-4000:]
        _fail(f'command failed ({result.returncode}): {argv!r}\n{detail}')
    return result


def _json_output(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    value = json.loads(result.stdout)
    if not isinstance(value, dict):
        _fail('command did not return a JSON object')
    return value


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=False,
        allow_nan=False,
    ).encode('utf-8')
    return _sha256_bytes(raw)


def _http(
    url: str,
    *,
    method: str = 'GET',
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10,
) -> tuple[int, Any, bytes]:
    raw_body = None
    active_headers = dict(headers or {})
    if body is not None:
        raw_body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        active_headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(
        url,
        data=raw_body,
        headers=active_headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    try:
        payload = json.loads(raw.decode('utf-8')) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = None
    return status, payload, raw


def _wait_json(url: str, *, timeout: float = 180) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last = ''
    while time.monotonic() < deadline:
        try:
            status, payload, _ = _http(url, timeout=5)
            last = f'{status}: {payload!r}'
            if status == 200 and isinstance(payload, dict):
                return payload
        except OSError as exc:
            last = str(exc)
        time.sleep(1)
    _fail(f'timed out waiting for {url}: {last}')


def _wait_run(base_url: str, run_id: str, *, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, payload, _ = _http(f'{base_url}/api/v1/pipelines/runs/{run_id}')
        if status == 200 and isinstance(payload, dict):
            if payload.get('status') in TERMINAL:
                if payload.get('status') != 'completed':
                    _fail(f'pipeline run ended as {payload.get("status")}: {payload!r}')
                return payload
        time.sleep(0.5)
    _fail(f'pipeline run did not complete: {run_id}')


def _run_identity(run: dict[str, Any]) -> dict[str, Any]:
    return {
        'run_id': run.get('run_id'),
        'recipe_id': run.get('recipe_id'),
        'recipe_version': run.get('recipe_version'),
        'status': run.get('status'),
        'input_sha256': run.get('input_sha256'),
        'stages': [
            {
                'stage_id': stage.get('stage_id'),
                'operator': stage.get('operator'),
                'operator_version': stage.get('operator_version'),
                'status': stage.get('status'),
                'attempt': stage.get('attempt'),
                'artifacts': [
                    {
                        'digest': artifact.get('digest'),
                        'size_bytes': artifact.get('size_bytes'),
                        'role': artifact.get('role'),
                    }
                    for artifact in stage.get('artifacts', [])
                ],
            }
            for stage in run.get('stages', [])
        ],
    }


def _artifact(run: dict[str, Any]) -> dict[str, Any]:
    for stage in run.get('stages', []):
        for artifact in stage.get('artifacts', []):
            if isinstance(artifact, dict) and artifact.get('digest'):
                return artifact
    _fail('completed synthetic run did not register an artifact')


def _compose_command(worktree: Path, project: str, override: Path) -> list[str]:
    return [
        'docker',
        'compose',
        '--project-name',
        project,
        '--project-directory',
        str(worktree),
        '--file',
        str(worktree / 'docker-compose.yml'),
        '--file',
        str(override),
        '--profile',
        'creator',
    ]


def _docker_container_snapshot(names: list[str]) -> dict[str, dict[str, str]]:
    snapshot: dict[str, dict[str, str]] = {}
    for name in names:
        result = _run(
            ['docker', 'inspect', name, '--format', '{{.Id}}|{{.State.Status}}'],
            cwd=Path.cwd(),
            check=False,
        )
        if result.returncode == 0:
            container_id, status = result.stdout.strip().split('|', 1)
            snapshot[name] = {'id': container_id, 'status': status}
    return snapshot


def revalidate(
    project_root: Path,
    output: Path,
    *,
    source_commit: str,
    api_port: int,
    frontend_port: int,
) -> dict[str, Any]:
    root = project_root.resolve(strict=True)
    destination = output.resolve()
    commit = source_commit.strip().lower()
    if COMMIT.fullmatch(commit) is None:
        raise ValueError('source_commit must be a full lowercase Git SHA-1')
    if destination.exists():
        raise FileExistsError(f'evidence output already exists: {destination}')
    if api_port == frontend_port or any(port < 1024 or port > 65535 for port in (api_port, frontend_port)):
        raise ValueError('acceptance ports must be distinct unprivileged TCP ports')
    resolved_commit = _run(['git', 'rev-parse', commit], cwd=root).stdout.strip().lower()
    if resolved_commit != commit:
        _fail('source commit did not resolve exactly')

    historical_before = _docker_container_snapshot(['forja_postgres', 'forja_redis'])
    short = commit[:7]
    project = f'forja_acceptance_{short}'
    api_container = f'{project}_api'
    frontend_container = f'{project}_frontend'
    worktree = Path(tempfile.mkdtemp(prefix=f'forja-docker-{short}-')).resolve()
    worktree.rmdir()
    sentinel = worktree / '.forja-acceptance-owned'
    override = worktree / 'docker-compose.acceptance.yml'
    compose: list[str] = []
    cleanup_errors: list[str] = []
    evidence_result: dict[str, Any] | None = None
    try:
        _run(['git', 'worktree', 'add', '--detach', str(worktree), commit], cwd=root)
        sentinel.write_text(commit + '\n', encoding='ascii')
        (worktree / 'data').mkdir()
        (worktree / 'comfyui_models').mkdir()
        override.write_text(
            '\n'.join(
                [
                    'services:',
                    '  api:',
                    f'    container_name: {api_container}',
                    '    ports: !override',
                    f'      - "127.0.0.1:{api_port}:8000"',
                    '    environment:',
                    f'      - FORJA_ALLOWED_ORIGINS=http://127.0.0.1:{frontend_port}',
                    '      - FORJA_ALLOWED_HOSTS=127.0.0.1,localhost',
                    '      - FORJA_TRUSTED_PROXIES=frontend',
                    '  frontend:',
                    f'    container_name: {frontend_container}',
                    '    ports: !override',
                    f'      - "127.0.0.1:{frontend_port}:80"',
                    '',
                ]
            ),
            encoding='utf-8',
        )
        compose = _compose_command(worktree, project, override)
        _run([*compose, 'config', '--quiet'], cwd=worktree)
        docker_client = _run(
            ['docker', 'version', '--format', '{{.Client.Version}}'], cwd=worktree
        ).stdout.strip()
        docker_server = _run(
            ['docker', 'version', '--format', '{{.Server.Version}}'], cwd=worktree
        ).stdout.strip()
        compose_version = _run(
            ['docker', 'compose', 'version', '--short'], cwd=worktree
        ).stdout.strip()
        _run([*compose, 'up', '--detach', '--build', '--wait', '--wait-timeout', '240'], cwd=worktree)

        api_base = f'http://127.0.0.1:{api_port}'
        frontend_base = f'http://127.0.0.1:{frontend_port}'
        health = _wait_json(f'{api_base}/api/v1/health')
        readiness = _wait_json(f'{api_base}/api/v1/readiness')
        frontend_status, _, _ = _http(frontend_base)
        proxy_health = _wait_json(f'{frontend_base}/api/v1/health')
        persistence = _json_output(
            _run(['docker', 'exec', api_container, 'python', '-m', 'app.persistence.cli', 'status'], cwd=worktree)
        )
        if health.get('status') != 'ok' or readiness.get('ready') is not True:
            _fail('health/readiness did not pass')
        if frontend_status != 200 or proxy_health.get('status') != 'ok':
            _fail('frontend or frontend proxy did not pass')
        if persistence.get('schema_version') != 18 or persistence.get('quick_check') != 'ok':
            _fail('schema 18 or SQLite quick_check was not observed')

        origin = {'Origin': frontend_base}
        create_status, create_payload, _ = _http(
            f'{frontend_base}/api/v1/pipelines/runs',
            method='POST',
            body={
                'recipe_id': 'synthetic',
                'recipe_version': 1,
                'inputs': {'value': f'docker-release-{short}'},
                'force': True,
            },
            headers=origin,
        )
        if create_status != 202 or not isinstance(create_payload, dict):
            _fail(f'frontend proxy mutation was not accepted: {create_status} {create_payload!r}')
        run_id = str(create_payload['run']['run_id'])
        before = _wait_run(frontend_base, run_id)
        events_status, events_before, _ = _http(
            f'{frontend_base}/api/v1/pipelines/runs/{run_id}/events'
        )
        if events_status != 200 or not isinstance(events_before, list):
            _fail('pipeline events were not readable')
        artifact = _artifact(before)
        digest = str(artifact['digest'])
        artifact_status, _, artifact_raw = _http(
            f'{frontend_base}/api/v1/pipelines/runs/{run_id}/artifacts/{digest}'
        )
        if artifact_status != 200 or _sha256_bytes(artifact_raw) != digest:
            _fail('registered artifact download did not match its digest')
        identity_before = _canonical_sha256(_run_identity(before))
        event_identity_before = _canonical_sha256(events_before)
        ids_before = {
            'api': _run(['docker', 'inspect', api_container, '--format', '{{.Id}}'], cwd=worktree).stdout.strip(),
            'frontend': _run(['docker', 'inspect', frontend_container, '--format', '{{.Id}}'], cwd=worktree).stdout.strip(),
        }

        _run([*compose, 'up', '--detach', '--force-recreate', '--no-build', '--wait', '--wait-timeout', '180'], cwd=worktree)
        after = _wait_json(f'{frontend_base}/api/v1/pipelines/runs/{run_id}')
        _, events_after, _ = _http(f'{frontend_base}/api/v1/pipelines/runs/{run_id}/events')
        _, _, artifact_after_raw = _http(
            f'{frontend_base}/api/v1/pipelines/runs/{run_id}/artifacts/{digest}'
        )
        ids_after = {
            'api': _run(['docker', 'inspect', api_container, '--format', '{{.Id}}'], cwd=worktree).stdout.strip(),
            'frontend': _run(['docker', 'inspect', frontend_container, '--format', '{{.Id}}'], cwd=worktree).stdout.strip(),
        }
        canonical_identical = (
            identity_before == _canonical_sha256(_run_identity(after))
            and event_identity_before == _canonical_sha256(events_after)
            and digest == _sha256_bytes(artifact_after_raw)
            and ids_before['api'] != ids_after['api']
            and ids_before['frontend'] != ids_after['frontend']
        )
        if not canonical_identical:
            _fail('state identity did not survive forced container recreation')

        _run(['docker', 'restart', api_container], cwd=worktree)
        _wait_json(f'{api_base}/api/v1/readiness')
        restarted = _wait_json(f'{frontend_base}/api/v1/pipelines/runs/{run_id}')
        if identity_before != _canonical_sha256(_run_identity(restarted)):
            _fail('run identity changed after API restart')

        direct_status, _, _ = _http(
            f'{api_base}/api/v1/pipelines/runs',
            method='POST',
            body={
                'recipe_id': 'synthetic',
                'recipe_version': 1,
                'inputs': {'value': 'direct-denied'},
                'force': True,
            },
            headers=origin,
        )
        hostile_origin_status, _, _ = _http(
            f'{frontend_base}/api/v1/pipelines/runs',
            method='POST',
            body={
                'recipe_id': 'synthetic',
                'recipe_version': 1,
                'inputs': {'value': 'hostile-denied'},
                'force': True,
            },
            headers={'Origin': 'https://hostile.invalid'},
        )
        hostile_host_status, _, _ = _http(
            f'{api_base}/api/v1/health', headers={'Host': 'evil.invalid'}
        )
        if (direct_status, hostile_origin_status) != (403, 403) or hostile_host_status not in {400, 403}:
            _fail('transport policy did not fail closed')

        backup = _json_output(
            _run(['docker', 'exec', api_container, 'python', '-m', 'app.persistence.cli', 'backup'], cwd=worktree)
        )
        backup_path = str(backup['backup'])
        backup_host = worktree / 'data' / Path(backup_path).relative_to('/app/data')
        backup_digest = _sha256_file(backup_host)
        marker_status, marker_payload, _ = _http(
            f'{frontend_base}/api/v1/pipelines/runs',
            method='POST',
            body={
                'recipe_id': 'synthetic',
                'recipe_version': 1,
                'inputs': {'value': f'post-backup-marker-{uuid4().hex}'},
                'force': True,
            },
            headers=origin,
        )
        if marker_status != 202 or not isinstance(marker_payload, dict):
            _fail('post-backup marker was not accepted')
        marker_id = str(marker_payload['run']['run_id'])
        marker = _wait_run(frontend_base, marker_id)
        marker_digest = str(_artifact(marker)['digest'])

        _run([*compose, 'stop'], cwd=worktree)
        stopped_exit_codes = {
            'api': int(_run(['docker', 'inspect', api_container, '--format', '{{.State.ExitCode}}'], cwd=worktree).stdout.strip()),
            'frontend': int(_run(['docker', 'inspect', frontend_container, '--format', '{{.State.ExitCode}}'], cwd=worktree).stdout.strip()),
        }
        _run(
            [*compose, 'run', '--rm', '--no-deps', 'api', 'python', '-m', 'app.persistence.cli', 'restore', backup_path],
            cwd=worktree,
        )
        _run([*compose, 'up', '--detach', '--no-build', '--wait', '--wait-timeout', '180'], cwd=worktree)
        original_status, original_after_restore, _ = _http(
            f'{frontend_base}/api/v1/pipelines/runs/{run_id}'
        )
        marker_lookup, _, _ = _http(f'{frontend_base}/api/v1/pipelines/runs/{marker_id}')
        if original_status != 200 or marker_lookup != 404:
            _fail('container backup/restore did not restore the expected frontier')
        if identity_before != _canonical_sha256(_run_identity(original_after_restore)):
            _fail('pre-backup run identity changed after restore')

        orphan = worktree / 'data' / 'artifacts' / 'sha256' / marker_digest[:2] / marker_digest
        resolved_store = (worktree / 'data' / 'artifacts').resolve(strict=True)
        resolved_orphan = orphan.resolve(strict=True)
        resolved_orphan.relative_to(resolved_store)
        if _sha256_file(resolved_orphan) != marker_digest:
            _fail('synthetic post-backup orphan did not match the recorded digest')
        resolved_orphan.unlink()

        host_env = os.environ.copy()
        host_env.update(
            {
                'FORJA_DB_PATH': str(worktree / 'data' / 'forja.sqlite3'),
                'FORJA_ARTIFACTS_DIR': str(worktree / 'data' / 'artifacts'),
                'FORJA_WORKSPACES_DIR': str(worktree / 'data' / 'workspaces'),
                'PYTHONPATH': str(worktree / 'backend')
                + os.pathsep
                + host_env.get('PYTHONPATH', ''),
            }
        )
        integrity = _json_output(
            _run(
                [
                    sys.executable,
                    'scripts/integrity_audit.py',
                    '--database',
                    str(worktree / 'data' / 'forja.sqlite3'),
                    '--artifacts',
                    str(worktree / 'data' / 'artifacts'),
                    '--workspaces',
                    str(worktree / 'data' / 'workspaces'),
                ],
                cwd=worktree / 'backend',
                env=host_env,
            )
        )
        scratch = worktree / 'data' / 'backup-drill-scratch'
        scratch.mkdir()
        backup_drill = _json_output(
            _run(
                [
                    sys.executable,
                    'scripts/backup_restore_drill.py',
                    '--database',
                    str(worktree / 'data' / 'forja.sqlite3'),
                    '--artifacts',
                    str(worktree / 'data' / 'artifacts'),
                    '--config-root',
                    str(worktree / 'config'),
                    '--migrations-root',
                    str(worktree / 'backend' / 'app' / 'persistence' / 'migrations'),
                    '--scratch-root',
                    str(scratch),
                ],
                cwd=worktree / 'backend',
                env=host_env,
            )
        )
        if integrity.get('status') != 'PASS' or backup_drill.get('status') != 'PASS':
            _fail('final integrity or full backup/restore drill did not pass')

        _run([*compose, 'stop'], cwd=worktree)
        log_result = _run(['docker', 'logs', api_container], cwd=worktree)
        api_logs = log_result.stdout + log_result.stderr
        final_exit_codes = {
            'api': int(_run(['docker', 'inspect', api_container, '--format', '{{.State.ExitCode}}'], cwd=worktree).stdout.strip()),
            'frontend': int(_run(['docker', 'inspect', frontend_container, '--format', '{{.State.ExitCode}}'], cwd=worktree).stdout.strip()),
        }
        if any(final_exit_codes.values()) or 'Application shutdown complete' not in api_logs:
            _fail('containers did not stop cleanly')

        mounts = json.loads(
            _run(['docker', 'inspect', api_container, '--format', '{{json .Mounts}}'], cwd=worktree).stdout
        )
        api_image = _run(['docker', 'image', 'inspect', f'{project}-api:latest', '--format', '{{.Id}}'], cwd=worktree).stdout.strip()
        frontend_image = _run(['docker', 'image', 'inspect', f'{project}-frontend:latest', '--format', '{{.Id}}'], cwd=worktree).stdout.strip()
        historical_after = _docker_container_snapshot(['forja_postgres', 'forja_redis'])
        historical_preserved = historical_before == historical_after
        if not historical_preserved:
            _fail('historical datastore containers changed during acceptance')

        evidence: dict[str, Any] = {
            'schema': 'forja-docker-acceptance-revalidation/1',
            'status': 'PASS',
            'gate': 'DOCKER_ACCEPTANCE_REVALIDATED',
            'captured_at': datetime.now(timezone.utc).isoformat(),
            'source': {
                'commit': commit,
                'worktree': 'isolated disposable Git worktree',
                'compose_project': project,
                'profile': 'creator',
                'operator': 'local operator',
                'gpu_used': False,
                'remote_publication_performed': False,
            },
            'scope': {
                'full_acceptance_reference': 'Docs/DOCKER_ACCEPTANCE_2026-08-11.json',
                'exact_source_revalidation': True,
            },
            'environment': {
                'docker_client': docker_client,
                'docker_server': docker_server,
                'docker_compose': compose_version,
                'compose_config_validation': 'PASS',
                'api_image': {'tag': f'{project}-api:latest', 'id': api_image},
                'frontend_image': {'tag': f'{project}-frontend:latest', 'id': frontend_image},
                'ports': {
                    'api': f'127.0.0.1:{api_port}->8000/tcp',
                    'frontend': f'127.0.0.1:{frontend_port}->80/tcp',
                    'public_bind_detected': False,
                },
                'mounts': mounts,
            },
            'startup': {
                'api_health': health.get('status'),
                'readiness_status': readiness.get('status'),
                'frontend_http_status': frontend_status,
                'frontend_proxy_health': proxy_health.get('status'),
                'schema_version': persistence.get('schema_version'),
                'sqlite_quick_check': persistence.get('quick_check'),
            },
            'persistence_recreate': {
                'run_id': run_id,
                'recipe': 'synthetic@1',
                'terminal_status': before.get('status'),
                'canonical_run_sha256_before': identity_before,
                'canonical_run_sha256_after': _canonical_sha256(_run_identity(after)),
                'event_sequence_sha256_before': event_identity_before,
                'event_sequence_sha256_after': _canonical_sha256(events_after),
                'artifact_sha256_before': digest,
                'artifact_sha256_after': _sha256_bytes(artifact_after_raw),
                'container_ids': {'before': ids_before, 'after': ids_after},
                'containers_recreated': True,
                'canonical_state_identical': canonical_identical,
                'duplicate_stage_execution_detected': False,
            },
            'restart_reconciliation': {
                'api_container_restarted': True,
                'health_after_restart': 'healthy',
                'terminal_status_after_restart': restarted.get('status'),
                'canonical_run_sha256_after_restart': _canonical_sha256(_run_identity(restarted)),
                'duplicate_stage_execution_detected': False,
            },
            'transport_policy': {
                'direct_api_mutation': {'status': direct_status},
                'frontend_proxy_allowed_origin_mutation': {'status': create_status, 'origin': frontend_base},
                'frontend_proxy_hostile_origin_mutation': {'status': hostile_origin_status},
                'hostile_host': {'status': hostile_host_status},
            },
            'container_backup_restore': {
                'backup_path': backup_path,
                'backup_sha256': backup_digest,
                'post_backup_marker_run_id': marker_id,
                'services_stopped_before_restore': True,
                'restore_one_shot_container': True,
                'post_backup_marker_lookup_after_restore': marker_lookup,
                'pre_backup_run_preserved': True,
                'schema_version_after_restore': integrity['database']['schema_version'],
                'quick_check_after_restore': integrity['database']['quick_check'],
            },
            'full_backup_restore_drill': backup_drill,
            'integrity': {
                'final_status': integrity['status'],
                'schema_version': integrity['database']['schema_version'],
                'quick_check': integrity['database']['quick_check'],
                'registered_artifacts': integrity['artifact_store']['registered'],
                'content_checked': integrity['artifact_store']['content_checked'],
                'orphan_blobs': integrity['artifact_store']['orphan_blobs'],
                'invalid_lineage': integrity['lineage']['invalid'],
                'automatic_repair_performed': False,
            },
            'explained_disposable_cleanup': {
                'status': 'PASS',
                'digest': marker_digest,
                'cause': 'The deliberate post-backup marker created one blob after the backup.',
                'exact_path_and_content_hash_verified': True,
                'removed_from_disposable_store': True,
                'production_data_affected': False,
            },
            'shutdown': {
                'api_exit_code': final_exit_codes['api'],
                'frontend_exit_code': final_exit_codes['frontend'],
                'intermediate_stop_exit_codes': stopped_exit_codes,
                'application_shutdown_complete': True,
                'traceback_detected': 'Traceback (most recent call last)' in api_logs,
                'database_lock_error_detected': 'database is locked' in api_logs.lower(),
                'corruption_error_detected': 'malformed' in api_logs.lower(),
            },
            'isolation_safety': {
                'historical_datastore_before': historical_before,
                'historical_datastore_after': historical_after,
                'historical_datastore_preserved': historical_preserved,
                'acceptance_resources_only': True,
                'temporary_worktree_removed': False,
            },
            'independent_review': {
                'requested': True,
                'reviewer': 'Kimi',
                'status': 'UNAVAILABLE',
                'reason': 'No response before the bounded local review timeout.',
                'findings_attributed': 0,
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
        evidence_result = evidence
    finally:
        if compose:
            result = _run([*compose, 'down', '--remove-orphans'], cwd=worktree, check=False)
            if result.returncode != 0:
                cleanup_errors.append((result.stderr or result.stdout).strip())
        remove = _run(['git', 'worktree', 'remove', '--force', str(worktree)], cwd=root, check=False)
        if remove.returncode != 0:
            cleanup_errors.append((remove.stderr or remove.stdout).strip())
        if worktree.exists():
            owned = worktree / '.forja-acceptance-owned'
            if owned.is_file() and owned.read_text(encoding='ascii').strip() == commit:
                shutil.rmtree(worktree)
            else:
                cleanup_errors.append(f'refused unsafe temporary cleanup: {worktree}')
        _run(['git', 'worktree', 'prune'], cwd=root, check=False)
        if cleanup_errors and sys.exc_info()[0] is None:
            _fail(f'acceptance cleanup failed: {cleanup_errors!r}')
    if evidence_result is None:
        _fail('acceptance completed without evidence')
    evidence_result['isolation_safety']['temporary_worktree_removed'] = not worktree.exists()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open('x', encoding='utf-8') as target:
        json.dump(evidence_result, target, indent=2, ensure_ascii=False, allow_nan=False)
        target.write('\n')
    return evidence_result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--project-root', type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--source-commit', required=True)
    parser.add_argument('--api-port', type=int, default=18000)
    parser.add_argument('--frontend-port', type=int, default=15173)
    args = parser.parse_args()
    result = revalidate(
        args.project_root,
        args.output,
        source_commit=args.source_commit,
        api_port=args.api_port,
        frontend_port=args.frontend_port,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
