"""Read-only operational projection for the production Review Inbox."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from app.persistence.apparel_repository import ApparelRepository
from app.persistence.database import Database
from app.persistence.pipeline_repository import PipelineRepository

_HUMAN_GATES = {
    'reviewer_direction_approved',
    'reviewer_art_approved',
    'reviewer_technical_approved',
}
_DIFF_FIELDS = (
    'collection_id',
    'name',
    'approved_source_sha256',
    'canvas',
    'colorways',
    'print_methods',
    'release_gates',
)
_RUN_LIMIT = 10_000


def _decision_summary(decision: dict[str, Any]) -> dict[str, Any]:
    return {
        'decision_id': decision['decision_id'],
        'gate_name': decision['gate_name'],
        'decision': decision['decision'],
        'authority': decision['authority'],
        'actor_id': decision['actor_id'],
        'actor_type': decision['actor_type'],
        'assurance_level': decision['assurance_level'],
        'authentication_method': decision['authentication_method'],
        'attestation_provider': decision['attestation_provider'],
        'attestation_consumed': decision['attestation_consumed'],
        'artifact_digest': decision['artifact_digest'],
        'comment': decision['comment'],
        'created_iso': decision['created_iso'],
    }


def _spec_difference(
    current: dict[str, Any], previous: dict[str, Any] | None
) -> dict[str, Any]:
    if previous is None:
        return {
            'has_previous_revision': False,
            'source_changed': False,
            'changed_fields': [],
        }
    changed = [field for field in _DIFF_FIELDS if current.get(field) != previous.get(field)]
    return {
        'has_previous_revision': True,
        'source_changed': 'approved_source_sha256' in changed,
        'changed_fields': changed,
    }


def _run_identity(run: dict[str, Any]) -> tuple[str, str, int] | None:
    inputs = run.get('inputs')
    if not isinstance(inputs, dict):
        return None
    raw_spec = inputs.get('apparel_spec')
    if not isinstance(raw_spec, dict):
        return None
    project_id = raw_spec.get('project_id')
    design_id = raw_spec.get('design_id')
    version = raw_spec.get('version')
    if not isinstance(project_id, str) or not isinstance(design_id, str):
        return None
    if not isinstance(version, int):
        return None
    return project_id, design_id, version


def _failure(run: dict[str, Any] | None) -> dict[str, Any] | None:
    if run is None or run['status'] != 'failed':
        return None
    error = run.get('error')
    if not isinstance(error, dict):
        return {'code': 'pipeline_failed', 'message': 'pipeline failed without detail'}
    return {
        'code': str(error.get('code') or 'pipeline_failed'),
        'message': str(error.get('message') or 'pipeline failed'),
    }


def _pipeline_missing_gates(run: dict[str, Any] | None) -> list[str]:
    if run is None:
        return []
    error = run.get('error')
    if not isinstance(error, dict) or error.get('code') != 'missing_gates':
        return []
    gates = error.get('gates')
    if not isinstance(gates, list):
        return []
    return [gate for gate in gates if isinstance(gate, str)]


def _technical_status(
    run: dict[str, Any] | None,
    *,
    imported_technical_verifications: int,
) -> str:
    if run is None:
        return 'pass' if imported_technical_verifications > 0 else 'pending'
    stages = run.get('stages', [])
    if any(stage.get('status') == 'failed' for stage in stages):
        return 'failed'
    if run['status'] == 'failed':
        return 'failed'
    completed = {
        str(stage.get('stage_id'))
        for stage in stages
        if stage.get('status') == 'completed'
    }
    if 'build_review' in completed or imported_technical_verifications > 0:
        return 'pass'
    if run['status'] in {'queued', 'running', 'paused'}:
        return 'in_progress'
    return 'pending'


def _workflow_status(
    run: dict[str, Any] | None,
    readiness: dict[str, Any],
) -> str:
    if run is not None and run['status'] in {'failed', 'cancelled'}:
        return str(run['status'])
    if run is not None and run['status'] == 'blocked':
        pipeline_gates = set(_pipeline_missing_gates(run))
        if pipeline_gates & _HUMAN_GATES:
            return 'review_pending'
        if pipeline_gates:
            return 'blocked_external'
        return 'blocked'
    missing = set(readiness['missing_gates'])
    if missing & _HUMAN_GATES:
        return 'review_pending'
    if readiness['release_ready']:
        return 'release_ready'
    if run is None:
        return 'not_started'
    return str(run['status'])


def _event_history(repository: PipelineRepository, run_id: str) -> dict[str, Any]:
    events = repository.events(run_id)

    def select(fragment: str) -> list[dict[str, Any]]:
        return [
            {
                'sequence': event['sequence'],
                'type': event['type'],
                'stage_id': event['stage_id'],
                'created_iso': event['created_iso'],
            }
            for event in events
            if fragment in str(event['type'])
        ]

    return {
        'retry_history': select('retry'),
        'cancel_history': select('cancel'),
        'recovery_history': select('recover'),
        'lease_history': select('lease'),
    }


def _operational_history(
    database: Database, run: dict[str, Any]
) -> dict[str, Any]:
    """Project correlated provider, generation and GPU history without payloads."""
    run_id = str(run['run_id'])
    workspace = str(run['workspace'])
    with database.connect() as connection:
        provider_rows = connection.execute(
            'SELECT execution_id, provider_name, operation, status, external_id, '
            'created_iso, started_iso, finished_iso '
            'FROM provider_executions WHERE workspace_rel = ? '
            'ORDER BY created_iso, execution_id',
            (workspace,),
        ).fetchall()
        provider_history = [dict(row) for row in provider_rows]

        generation_history: list[dict[str, Any]] = []
        generation_ids: list[str] = []
        for row in connection.execute(
            'SELECT job_id, kind, status, external_prompt_id, attempt, '
            'cancel_requested, metadata_json, created_iso, started_iso, '
            'submitted_iso, finished_iso FROM generation_jobs '
            'ORDER BY created_iso, job_id'
        ).fetchall():
            try:
                metadata = json.loads(str(row['metadata_json']))
            except json.JSONDecodeError:
                metadata = {}
            if not isinstance(metadata, dict) or metadata.get('group_id') != run_id:
                continue
            job_id = str(row['job_id'])
            generation_ids.append(job_id)
            generation_history.append(
                {
                    'job_id': job_id,
                    'kind': str(row['kind']),
                    'status': str(row['status']),
                    'external_prompt_id': row['external_prompt_id'],
                    'attempt': int(row['attempt']),
                    'cancel_requested': bool(row['cancel_requested']),
                    'created_iso': row['created_iso'],
                    'started_iso': row['started_iso'],
                    'submitted_iso': row['submitted_iso'],
                    'finished_iso': row['finished_iso'],
                }
            )

        generation_events: list[dict[str, Any]] = []
        if generation_ids:
            placeholders = ','.join('?' for _ in generation_ids)
            rows = connection.execute(
                'SELECT job_id, event_type, created_iso FROM generation_job_events '
                f'WHERE job_id IN ({placeholders}) ORDER BY created_iso, event_id',
                tuple(generation_ids),
            ).fetchall()
            generation_events = [dict(row) for row in rows]

        gpu_rows = connection.execute(
            'SELECT resource_name, owner_kind, owner_id, fencing_token, '
            'acquired_iso, heartbeat_iso, expires_iso, released_iso '
            'FROM gpu_resource_leases WHERE owner_id = ? OR owner_id LIKE ? '
            'ORDER BY acquired_iso, resource_name',
            (run_id, f'{run_id}:%'),
        ).fetchall()
        gpu_history = [dict(row) for row in gpu_rows]

    return {
        'provider_history': provider_history,
        'generation_history': generation_history,
        'generation_event_history': generation_events,
        'gpu_lease_history': gpu_history,
    }


def _lineage_context(database: Database) -> tuple[
    dict[tuple[str, str, int], dict[str, Any]],
    dict[tuple[str, str, int], list[dict[str, Any]]],
]:
    promotions: dict[tuple[str, str, int], dict[str, Any]] = {}
    invalidations: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    technical_verifications: defaultdict[tuple[str, str], int] = defaultdict(int)
    with database.connect() as connection:
        rows = connection.execute(
            'SELECT p.promotion_id, p.source_snapshot_sha256, p.source_revision_id, '
            'p.source_artifact_sha256, p.status, p.project_id, p.design_id, '
            'p.design_version, p.created_iso, s.source_revision_ordinal, '
            's.source_label, s.snapshot_json, '
            '(SELECT COUNT(*) FROM archive_import_records AS r '
            "WHERE r.snapshot_sha256 = p.source_snapshot_sha256 "
            "AND r.record_kind = 'technical_verification') AS technical_verifications, "
            '(SELECT r.external_id FROM archive_import_records AS r '
            "WHERE r.snapshot_sha256 = p.source_snapshot_sha256 "
            "AND r.record_kind = 'review_bundle' ORDER BY r.external_id LIMIT 1) "
            'AS recorded_review_bundle_sha256 '
            'FROM apparel_promotion_records AS p '
            'LEFT JOIN archive_import_snapshots AS s '
            'ON s.snapshot_sha256 = p.source_snapshot_sha256 '
            'ORDER BY p.created_iso DESC, p.promotion_id DESC'
        ).fetchall()
        for row in rows:
            key = (str(row['project_id']), str(row['design_id']), int(row['design_version']))
            if key in promotions:
                continue
            snapshot: dict[str, Any] | None = None
            lineage_status = 'linked'
            if row['snapshot_json'] is None:
                lineage_status = 'missing_snapshot'
            else:
                try:
                    decoded = json.loads(str(row['snapshot_json']))
                    snapshot = decoded if isinstance(decoded, dict) else None
                except json.JSONDecodeError:
                    lineage_status = 'invalid_snapshot'
            source = snapshot.get('source', {}) if snapshot else {}
            revision = snapshot.get('revision', {}) if snapshot else {}
            promotions[key] = {
                'status': lineage_status,
                'promotion_id': str(row['promotion_id']),
                'promotion_status': str(row['status']),
                'snapshot_sha256': str(row['source_snapshot_sha256']),
                'source_revision_id': str(row['source_revision_id']),
                'source_revision_ordinal': (
                    int(row['source_revision_ordinal'])
                    if row['source_revision_ordinal'] is not None
                    else None
                ),
                'source_artifact_sha256': str(row['source_artifact_sha256']),
                'source_label': row['source_label'],
                'franchise': source.get('franchise') if isinstance(source, dict) else None,
                'review_bundle_sha256': (
                    revision.get('review_bundle_sha256')
                    if isinstance(revision, dict)
                    and revision.get('review_bundle_sha256')
                    else row['recorded_review_bundle_sha256']
                ),
                'technical_verifications': int(row['technical_verifications']),
                'created_iso': str(row['created_iso']),
            }
        verification_rows = connection.execute(
            'SELECT s.snapshot_json, r.payload_json '
            'FROM archive_import_records AS r '
            'JOIN archive_import_snapshots AS s ON s.snapshot_sha256 = r.snapshot_sha256 '
            "WHERE r.record_kind = 'technical_verification'"
        ).fetchall()
        for row in verification_rows:
            try:
                snapshot = json.loads(str(row['snapshot_json']))
                payload = json.loads(str(row['payload_json']))
            except json.JSONDecodeError:
                continue
            source = snapshot.get('source', {}) if isinstance(snapshot, dict) else {}
            metadata = source.get('metadata', {}) if isinstance(source, dict) else {}
            if not isinstance(metadata, dict) or not isinstance(payload, dict):
                continue
            canonical_design_id = metadata.get('canonical_design_id')
            source_revision_id = payload.get('source_revision_id') or metadata.get('source_revision_id')
            if isinstance(canonical_design_id, str) and isinstance(source_revision_id, str):
                technical_verifications[(canonical_design_id, source_revision_id)] += 1
        for key, promotion in promotions.items():
            lookup = (key[1], promotion['source_revision_id'])
            promotion['technical_verifications'] += technical_verifications.get(lookup, 0)
        rows = connection.execute(
            'SELECT invalidation_id, project_id, design_id, design_version, '
            'gate_name, previous_artifact_sha256, current_artifact_sha256, '
            'reason, created_iso FROM apparel_decision_invalidations '
            'ORDER BY created_iso, invalidation_id'
        ).fetchall()
        for row in rows:
            key = (str(row['project_id']), str(row['design_id']), int(row['design_version']))
            invalidations[key].append(dict(row))
    return promotions, invalidations


def review_inbox(
    database: Database,
    *,
    collection: str | None = None,
    franchise: str | None = None,
    status: str | None = None,
    failure: str | None = None,
    revision: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Compose Review Inbox state without mutating or satisfying any gate."""
    apparel = ApparelRepository(database)
    pipelines = PipelineRepository(database)
    designs = apparel.list_designs()
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for design in designs:
        grouped[(str(design['project_id']), str(design['design_id']))].append(design)

    latest_runs: dict[tuple[str, str, int], dict[str, Any]] = {}
    runs = pipelines.list_runs(limit=_RUN_LIMIT)
    for candidate_run in runs:
        if candidate_run['recipe_id'] != 'apparel-v1':
            continue
        key = _run_identity(candidate_run)
        if key is not None and key not in latest_runs:
            latest_runs[key] = candidate_run

    promotions, invalidations = _lineage_context(database)
    items: list[dict[str, Any]] = []
    for versions in grouped.values():
        versions.sort(key=lambda item: int(item['version']), reverse=True)
        current_summary = versions[0]
        previous_summary = versions[1] if len(versions) > 1 else None
        key = (
            str(current_summary['project_id']),
            str(current_summary['design_id']),
            int(current_summary['version']),
        )
        current = apparel.get_design(*key).to_dict()
        previous = (
            apparel.get_design(
                str(previous_summary['project_id']),
                str(previous_summary['design_id']),
                int(previous_summary['version']),
            ).to_dict()
            if previous_summary is not None
            else None
        )
        previous_key = (
            (
                str(previous_summary['project_id']),
                str(previous_summary['design_id']),
                int(previous_summary['version']),
            )
            if previous_summary is not None
            else None
        )
        readiness = apparel.readiness(*key)
        current_decisions = [_decision_summary(item) for item in readiness['approvals']]
        previous_decisions = (
            [
                _decision_summary(item)
                for item in apparel.approvals_for(
                    str(previous_summary['project_id']),
                    str(previous_summary['design_id']),
                    int(previous_summary['version']),
                )
            ]
            if previous_summary is not None
            else []
        )
        run = latest_runs.get(key)
        detailed_run = (
            pipelines.get_run(str(run['run_id'])) if run is not None else None
        )
        lineage = promotions.get(
            key,
            {
                'status': 'unlinked',
                'promotion_id': None,
                'promotion_status': None,
                'snapshot_sha256': None,
                'source_revision_id': None,
                'source_revision_ordinal': None,
                'source_artifact_sha256': current['approved_source_sha256'],
                'source_label': None,
                'franchise': None,
                'review_bundle_sha256': None,
                'technical_verifications': 0,
                'created_iso': None,
            },
        )
        previous_lineage = promotions.get(previous_key) if previous_key is not None else None
        run_failure = _failure(detailed_run)
        workflow_status = _workflow_status(detailed_run, readiness)
        item = {
            'project_id': key[0],
            'collection_id': current['collection_id'],
            'franchise': lineage['franchise'],
            'design_id': key[1],
            'name': current['name'],
            'status': workflow_status,
            'technical_status': _technical_status(
                detailed_run,
                imported_technical_verifications=int(lineage['technical_verifications']),
            ),
            'failure': run_failure,
            'current_revision': {
                'design_version': key[2],
                'source_revision_id': lineage['source_revision_id'],
                'source_revision_ordinal': lineage['source_revision_ordinal'],
                'source_sha256': current['approved_source_sha256'],
                'review_bundle_sha256': lineage['review_bundle_sha256'],
                'fingerprint': current_summary['fingerprint'],
                'created_iso': current_summary['created_iso'],
            },
            'previous_revision': (
                {
                    'design_version': int(previous_summary['version']),
                    'source_revision_id': (
                        previous_lineage['source_revision_id']
                        if previous_lineage is not None
                        else None
                    ),
                    'source_revision_ordinal': (
                        previous_lineage['source_revision_ordinal']
                        if previous_lineage is not None
                        else None
                    ),
                    'source_sha256': previous['approved_source_sha256'],
                    'review_bundle_sha256': (
                        previous_lineage['review_bundle_sha256']
                        if previous_lineage is not None
                        else None
                    ),
                    'fingerprint': previous_summary['fingerprint'],
                    'created_iso': previous_summary['created_iso'],
                }
                if previous_summary is not None and previous is not None
                else None
            ),
            'differences': _spec_difference(current, previous),
            'lineage': lineage,
            'missing_gates': readiness['missing_gates'],
            'pipeline_missing_gates': _pipeline_missing_gates(detailed_run),
            'release_ready': readiness['release_ready'],
            'decisions': current_decisions,
            'previous_decisions': previous_decisions,
            'invalidations': invalidations.get(key, []),
            'pipeline': (
                {
                    'run_id': detailed_run['run_id'],
                    'status': detailed_run['status'],
                    'created_iso': detailed_run['created_iso'],
                    'updated_iso': detailed_run['updated_iso'],
                    'lease_active': detailed_run['lease_active'],
                    'lease_heartbeat_iso': detailed_run['lease_heartbeat_iso'],
                    'lease_expires_iso': detailed_run['lease_expires_iso'],
                    'stages': [
                        {
                            'stage_id': stage['stage_id'],
                            'attempt': stage['attempt'],
                            'status': stage['status'],
                            'artifact_count': len(stage['artifacts']),
                            'error_code': (
                                stage['error'].get('code')
                                if isinstance(stage['error'], dict)
                                else None
                            ),
                        }
                        for stage in detailed_run['stages']
                    ],
                    **_event_history(pipelines, str(detailed_run['run_id'])),
                    **_operational_history(database, detailed_run),
                }
                if detailed_run is not None
                else None
            ),
        }
        if collection and item['collection_id'].casefold() != collection.casefold():
            continue
        if franchise and (
            not isinstance(item['franchise'], str)
            or item['franchise'].casefold() != franchise.casefold()
        ):
            continue
        if status and item['status'].casefold() != status.casefold():
            continue
        if revision:
            revision_value = revision.casefold()
            revisions = {
                str(item['current_revision']['design_version']).casefold(),
                str(item['current_revision']['source_revision_id']).casefold(),
            }
            if item['previous_revision'] is not None:
                revisions.update(
                    {
                        str(item['previous_revision']['design_version']).casefold(),
                        str(item['previous_revision']['source_revision_id']).casefold(),
                    }
                )
            if revision_value not in revisions:
                continue
        if failure:
            failure_code = item['failure']['code'] if item['failure'] else None
            if failure.casefold() == 'any':
                if failure_code is None:
                    continue
            elif failure_code is None or failure_code.casefold() != failure.casefold():
                continue
        items.append(item)

    items.sort(
        key=lambda item: (
            item['status'] != 'review_pending',
            str(item['project_id']),
            str(item['collection_id']),
            str(item['design_id']),
        )
    )
    total = len(items)
    return {
        'schema': 'forja-review-inbox/1',
        'authority_scope': 'audit_only',
        'can_satisfy_human_gate': False,
        'filters': {
            'collection': collection,
            'franchise': franchise,
            'status': status,
            'failure': failure,
            'revision': revision,
        },
        'total': total,
        'returned': min(total, limit),
        'runs_scanned': len(runs),
        'runs_truncated': len(runs) == _RUN_LIMIT,
        'items': items[:limit],
    }
