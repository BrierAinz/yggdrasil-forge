"""Read-only R8 diagnostics, metrics, and redacted support snapshots."""

from __future__ import annotations

import json
import os
import platform
import shutil
import sqlite3
import statistics
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.application.providers.runtime import get_provider_runtime
from app.domain.apparel import HUMAN_APPROVAL_GATES
from app.domain.redaction import redact_sensitive
from app.persistence.generation_broker_repository import GenerationBrokerRepository
from app.persistence.paths import artifact_root, workspace_root
from app.services.capacity import capacity_status
from app.services.security import public_status

if TYPE_CHECKING:
    from app.application.pipelines.runtime import PipelineRuntime


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _directory_ready(path: Path) -> bool:
    candidate = path.resolve()
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    return candidate.is_dir() and os.access(candidate, os.R_OK | os.W_OK)


def _duration_seconds(started: object, finished: object) -> float | None:
    if not isinstance(started, str) or not isinstance(finished, str):
        return None
    try:
        start = datetime.fromisoformat(started)
        end = datetime.fromisoformat(finished)
    except ValueError:
        return None
    return max(0.0, (end - start).total_seconds())


def _percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * ratio)))
    return round(ordered[index], 3)


def _production_metrics(connection: sqlite3.Connection) -> dict[str, Any]:
    """Aggregate production state without projecting authority or mutating it."""
    latest_rows = connection.execute(
        'SELECT project_id, design_id, MAX(version) AS version '
        'FROM apparel_designs GROUP BY project_id, design_id'
    ).fetchall()
    latest_designs = {
        (str(row['project_id']), str(row['design_id']), int(row['version']))
        for row in latest_rows
    }
    design_versions = int(
        connection.execute('SELECT COUNT(*) FROM apparel_designs').fetchone()[0]
    )
    collections = int(
        connection.execute('SELECT COUNT(*) FROM apparel_collections').fetchone()[0]
    )

    approval_rows = connection.execute(
        'SELECT a.*, CASE WHEN EXISTS('
        'SELECT 1 FROM apparel_human_challenges AS h '
        'WHERE h.approval_id = a.approval_id AND h.consumed_iso IS NOT NULL '
        'AND h.relay_approval_id = a.attestation_id AND h.relay_run_id IS NOT NULL'
        ') THEN 1 ELSE 0 END AS attestation_consumed '
        'FROM apparel_approvals AS a JOIN ('
        'SELECT project_id, design_id, MAX(version) AS version '
        'FROM apparel_designs GROUP BY project_id, design_id'
        ') AS d ON d.project_id = a.project_id AND d.design_id = a.design_id '
        'AND d.version = a.design_version ORDER BY a.created_iso, a.rowid'
    ).fetchall()
    current_human: dict[tuple[str, str, int, str], bool] = {}
    verified_human_approved = 0
    for row in approval_rows:
        gate_name = str(row['gate_name'])
        if gate_name not in HUMAN_APPROVAL_GATES:
            continue
        verified = (
            row['actor_type'] == 'human'
            and row['assurance_level'] == 'verified'
            and row['authentication_method'] == 'local_relay_approval'
            and row['attestation_provider'] == 'local_relay'
            and isinstance(row['attestation_id'], str)
            and bool(row['attestation_id'])
            and bool(row['attestation_consumed'])
        )
        if not verified:
            continue
        approved = row['decision'] == 'approved'
        current_human[
            (
                str(row['project_id']),
                str(row['design_id']),
                int(row['design_version']),
                gate_name,
            )
        ] = approved
        if approved:
            verified_human_approved += 1

    reviews_pending = sum(
        any(current_human.get((*design, gate_name)) is not True for gate_name in HUMAN_APPROVAL_GATES)
        for design in latest_designs
    )
    approval_decisions = int(
        connection.execute('SELECT COUNT(*) FROM apparel_approvals').fetchone()[0]
    )

    candidate_counts = {
        str(row['status']): int(row['count'])
        for row in connection.execute(
            "SELECT status, COUNT(*) AS count FROM pipeline_runs "
            "WHERE recipe_id = 'design-candidate-v1' GROUP BY status"
        ).fetchall()
    }
    candidate_runs = sum(candidate_counts.values())
    candidate_active = candidate_counts.get('queued', 0) + candidate_counts.get('running', 0)

    pipeline_failed = int(
        connection.execute(
            "SELECT COUNT(*) FROM pipeline_runs WHERE status = 'failed'"
        ).fetchone()[0]
    )
    generation_failed = int(
        connection.execute(
            "SELECT COUNT(*) FROM generation_jobs WHERE status = 'failed'"
        ).fetchone()[0]
    )
    provider_failed = int(
        connection.execute(
            "SELECT COUNT(*) FROM provider_executions WHERE status = 'failed'"
        ).fetchone()[0]
    )

    authorized_designs = int(
        connection.execute(
            'SELECT COUNT(*) FROM ('
            'SELECT DISTINCT r.project_id, r.design_id, r.design_version '
            'FROM apparel_commercial_releases AS r JOIN ('
            'SELECT project_id, design_id, MAX(version) AS version '
            'FROM apparel_designs GROUP BY project_id, design_id'
            ') AS d ON d.project_id = r.project_id AND d.design_id = r.design_id '
            'AND d.version = r.design_version'
            ')'
        ).fetchone()[0]
    )
    release_records = int(
        connection.execute('SELECT COUNT(*) FROM apparel_commercial_releases').fetchone()[0]
    )
    pipeline_recoveries = int(
        connection.execute(
            "SELECT COUNT(*) FROM pipeline_events WHERE event_type = 'run_recovered'"
        ).fetchone()[0]
    )
    generation_recoveries = int(
        connection.execute(
            "SELECT COUNT(*) FROM generation_job_events WHERE event_type = 'job_recovered'"
        ).fetchone()[0]
    )

    return {
        'authority_scope': 'audit_only',
        'can_satisfy_human_gate': False,
        'designs': {
            'identities': len(latest_designs),
            'versions': design_versions,
            'collections': collections,
        },
        'candidates': {
            'runs': candidate_runs,
            'active': candidate_active,
            'failed': candidate_counts.get('failed', 0),
        },
        'failures': {
            'durable_records': pipeline_failed + generation_failed + provider_failed,
            'pipeline_runs': pipeline_failed,
            'generation_jobs': generation_failed,
            'provider_executions': provider_failed,
        },
        'reviews': {
            'pending': reviews_pending,
            'approval_decisions': approval_decisions,
            'verified_human_approved_decisions': verified_human_approved,
        },
        'release': {
            'blocked_latest_designs': max(0, len(latest_designs) - authorized_designs),
            'authorized_latest_designs': authorized_designs,
            'records': release_records,
        },
        'recoveries': {
            'events': pipeline_recoveries + generation_recoveries,
            'pipeline_runs': pipeline_recoveries,
            'generation_jobs': generation_recoveries,
        },
    }


def gpu_metrics(*, in_use: bool) -> dict[str, Any]:
    """Return optional NVIDIA telemetry plus Forja's own GPU lease state."""
    payload: dict[str, Any] = {
        'scheduler_slot_in_use': in_use,
        'scheduler_slots': 1,
        'telemetry_available': False,
        'devices': [],
    }
    executable = shutil.which('nvidia-smi')
    if executable is None:
        return payload
    try:
        result = subprocess.run(
            [
                executable,
                '--query-gpu=name,memory.total,memory.used,utilization.gpu',
                '--format=csv,noheader,nounits',
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except (OSError, subprocess.SubprocessError):
        return payload
    if result.returncode != 0:
        return payload
    devices: list[dict[str, Any]] = []
    for index, line in enumerate(result.stdout.splitlines()):
        parts = [item.strip() for item in line.split(',')]
        if len(parts) != 4:
            continue
        try:
            devices.append(
                {
                    'index': index,
                    'name': parts[0],
                    'memory_total_mib': int(parts[1]),
                    'memory_used_mib': int(parts[2]),
                    'utilization_percent': int(parts[3]),
                }
            )
        except ValueError:
            continue
    payload['telemetry_available'] = bool(devices)
    payload['devices'] = devices
    return payload


def readiness(runtime: PipelineRuntime) -> dict[str, Any]:
    security = public_status()
    try:
        database_check = runtime.database.quick_check()
    except Exception as exc:  # noqa: BLE001 - diagnostic boundary
        database_check = f'error:{type(exc).__name__}'
    scheduler = runtime.scheduler.state()
    checks: dict[str, dict[str, Any]] = {
        'database': {
            'ready': database_check == 'ok',
            'detail': database_check,
        },
        'scheduler': {
            'ready': bool(scheduler['started']),
            'detail': scheduler,
        },
        'security': {
            'ready': bool(security['valid']),
            'detail': {
                'mode': security['mode'],
                'valid': security['valid'],
                'lan_ready': security['lan_ready'],
            },
        },
        'artifact_storage': {
            'ready': _directory_ready(artifact_root(runtime.database.path)),
        },
        'workspace_storage': {
            'ready': _directory_ready(workspace_root()),
        },
    }
    ready = all(bool(item['ready']) for item in checks.values())
    return {
        'status': 'ready' if ready else 'not_ready',
        'ready': ready,
        'captured_at': _now(),
        'checks': checks,
        'recovery': runtime.recovery_state(),
    }


async def capabilities(runtime: PipelineRuntime) -> dict[str, Any]:
    operators = []
    for spec in runtime.operators.list_specs():
        operators.append(
            {
                'name': spec.name,
                'version': spec.version,
                'gpu': spec.gpu,
                'timeout_seconds': spec.timeout_seconds,
                'tools': list(spec.tools),
            }
        )
    return {
        'captured_at': _now(),
        'features': {
            'persistent_timeline': True,
            'startup_orphan_recovery': True,
            'safe_retry': True,
            'support_bundle': True,
            'structured_logs': True,
            'durable_generation_broker': True,
            'gpu_fencing': True,
        },
        'operators': operators,
        'providers': await get_provider_runtime().service.catalog(),
    }


def metrics(runtime: PipelineRuntime) -> dict[str, Any]:
    with runtime.database.connect() as connection:
        run_counts = {
            str(row['status']): int(row['count'])
            for row in connection.execute(
                'SELECT status, COUNT(*) AS count FROM pipeline_runs GROUP BY status'
            ).fetchall()
        }
        stage_counts = {
            str(row['status']): int(row['count'])
            for row in connection.execute(
                'SELECT status, COUNT(*) AS count FROM pipeline_stage_runs GROUP BY status'
            ).fetchall()
        }
        generation_counts = {
            str(row['status']): int(row['count'])
            for row in connection.execute(
                'SELECT status, COUNT(*) AS count FROM generation_jobs GROUP BY status'
            ).fetchall()
        }
        generation_event_count = int(
            connection.execute('SELECT COUNT(*) FROM generation_job_events').fetchone()[0]
        )
        duration_rows = connection.execute(
            'SELECT started_iso, finished_iso FROM pipeline_runs '
            'WHERE started_iso IS NOT NULL AND finished_iso IS NOT NULL'
        ).fetchall()
        artifact_rows = connection.execute(
            'SELECT kind, COUNT(*) AS count, COALESCE(SUM(size_bytes), 0) AS bytes '
            'FROM artifacts GROUP BY kind'
        ).fetchall()
        event_count = int(
            connection.execute('SELECT COUNT(*) FROM pipeline_events').fetchone()[0]
        )
        provider_failures = int(
            connection.execute(
                "SELECT COUNT(*) FROM provider_executions WHERE status = 'failed'"
            ).fetchone()[0]
        )
        production = _production_metrics(connection)

    durations = [
        value
        for row in duration_rows
        if (value := _duration_seconds(row['started_iso'], row['finished_iso'])) is not None
    ]
    artifacts = {
        str(row['kind']): {'count': int(row['count']), 'bytes': int(row['bytes'])}
        for row in artifact_rows
    }
    db_path = runtime.database.path
    disk_root = db_path.parent
    while not disk_root.exists() and disk_root != disk_root.parent:
        disk_root = disk_root.parent
    disk = shutil.disk_usage(disk_root)
    scheduler = runtime.scheduler.state()
    cache = artifacts.get('cache', {'count': 0, 'bytes': 0})
    gpu_lease = GenerationBrokerRepository(runtime.database).public_gpu_lease_state('gpu:0')
    gpu = gpu_metrics(in_use=bool(gpu_lease and gpu_lease['active']))
    gpu['lease'] = gpu_lease
    capacity = capacity_status(runtime.engine.repository, runtime.engine.capacity_limits)
    return {
        'captured_at': _now(),
        'queue': {
            'scheduler': scheduler,
            'runs_by_status': run_counts,
            'active': run_counts.get('running', 0) + run_counts.get('queued', 0),
            'recoverable': run_counts.get('paused', 0) + run_counts.get('failed', 0),
            'recovered_last_start': len(runtime.recovery_state()['run_ids']),
            'generation': {
                'jobs_by_status': generation_counts,
                'active': sum(
                    generation_counts.get(status, 0)
                    for status in ('queued', 'claimed', 'submitted')
                ),
                'failed': generation_counts.get('failed', 0),
                'events': generation_event_count,
            },
        },
        'gpu': gpu,
        'capacity': capacity,
        'durations_seconds': {
            'samples': len(durations),
            'average': round(statistics.fmean(durations), 3) if durations else None,
            'p95': _percentile(durations, 0.95),
            'maximum': round(max(durations), 3) if durations else None,
        },
        'errors': {
            'failed_runs': run_counts.get('failed', 0),
            'failed_stages': stage_counts.get('failed', 0),
            'failed_generation_jobs': generation_counts.get('failed', 0),
            'failed_provider_executions': provider_failures,
        },
        'storage': {
            'database_bytes': db_path.stat().st_size if db_path.is_file() else 0,
            'artifact_count': sum(item['count'] for item in artifacts.values()),
            'artifact_bytes': sum(item['bytes'] for item in artifacts.values()),
            'disk_total_bytes': disk.total,
            'disk_used_bytes': disk.used,
            'disk_free_bytes': disk.free,
        },
        'cache': cache,
        'timeline_events': event_count,
        'production': production,
    }


def recent_failures(runtime: PipelineRuntime, *, limit: int = 50) -> list[dict[str, Any]]:
    with runtime.database.connect() as connection:
        rows = connection.execute(
            "SELECT run_id, recipe_id, status, updated_iso, error_json FROM pipeline_runs "
            "WHERE status IN ('failed', 'blocked', 'paused') "
            'ORDER BY updated_iso DESC LIMIT ?',
            (limit,),
        ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        error = json.loads(str(row['error_json'])) if row['error_json'] else None
        result.append(
            {
                'run_id': str(row['run_id']),
                'recipe_id': str(row['recipe_id']),
                'status': str(row['status']),
                'updated_iso': str(row['updated_iso']),
                'error': redact_sensitive(error),
            }
        )
    return result


async def support_snapshot(runtime: PipelineRuntime) -> dict[str, Any]:
    snapshot = {
        'schema': 'forja-support-v1',
        'generated_at': _now(),
        'runtime': {
            'python': platform.python_version(),
            'platform': platform.system(),
            'machine': platform.machine(),
        },
        'readiness': readiness(runtime),
        'capabilities': await capabilities(runtime),
        'metrics': metrics(runtime),
        'recent_failures': recent_failures(runtime),
        'security': public_status(),
    }
    safe = redact_sensitive(snapshot)
    return safe if isinstance(safe, dict) else {}
