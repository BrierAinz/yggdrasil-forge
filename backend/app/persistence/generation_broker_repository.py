"""SQLite repository for durable generation jobs and fenced GPU ownership."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, cast
from uuid import uuid4

from app.domain.generation_broker import (
    ACTIVE_GENERATION_JOB_STATUSES,
    TERMINAL_GENERATION_JOB_STATUSES,
    GenerationClaimLostError,
    GenerationJobNotFoundError,
    GenerationJobStateError,
    GenerationJobStatus,
    GpuLease,
    GpuLeaseLostError,
)
from app.domain.redaction import redact_sensitive
from app.persistence.database import Database


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _object(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    parsed = json.loads(str(value))
    return parsed if isinstance(parsed, dict) else {}


class GenerationBrokerRepository:
    """Own all state transitions required by the local generation broker."""

    def __init__(self, database: Database) -> None:
        self.database = database

    @staticmethod
    def _validate_ttl(ttl_seconds: float) -> float:
        if not math.isfinite(ttl_seconds) or ttl_seconds <= 0:
            raise ValueError('lease ttl_seconds must be a positive finite number')
        return max(1.0, min(float(ttl_seconds), 3600.0))

    @staticmethod
    def _job(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item['workflow'] = _object(item.pop('workflow_json'))
        item['metadata'] = _object(item.pop('metadata_json'))
        item['result'] = _object(item.pop('result_json')) if item.get('result_json') else None
        item.pop('result_json', None)
        item['error'] = _object(item.pop('error_json')) if item.get('error_json') else None
        item.pop('error_json', None)
        item['cancel_requested'] = bool(item['cancel_requested'])
        return item

    @staticmethod
    def _append_event(
        connection: sqlite3.Connection,
        job_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        created_iso: str | None = None,
    ) -> None:
        connection.execute(
            'INSERT INTO generation_job_events(job_id, event_type, payload_json, created_iso) '
            'VALUES (?, ?, ?, ?)',
            (
                job_id,
                event_type,
                _json(redact_sensitive(payload or {})),
                created_iso or _iso(_now()),
            ),
        )

    def create_job(
        self,
        *,
        workflow: dict[str, Any],
        source: str,
        kind: str = 'comfyui_workflow',
        priority: int = 0,
        metadata: dict[str, Any] | None = None,
        timeout_seconds: float = 600.0,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        if not workflow:
            raise ValueError('generation workflow must be a non-empty object')
        if not source.strip() or not kind.strip():
            raise ValueError('generation source and kind must be non-empty')
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError('generation timeout_seconds must be positive and finite')
        durable_id = job_id or uuid4().hex
        now = _iso(_now())
        with self.database.transaction() as connection:
            connection.execute(
                'INSERT INTO generation_jobs('
                'job_id, kind, source, priority, status, workflow_json, metadata_json, '
                'timeout_seconds, created_iso, updated_iso'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    durable_id,
                    kind.strip(),
                    source.strip(),
                    int(priority),
                    GenerationJobStatus.QUEUED.value,
                    _json(workflow),
                    _json(redact_sensitive(metadata or {})),
                    float(timeout_seconds),
                    now,
                    now,
                ),
            )
            self._append_event(
                connection,
                durable_id,
                'job_queued',
                {'source': source.strip(), 'kind': kind.strip(), 'priority': int(priority)},
                created_iso=now,
            )
        return self.get_job(durable_id)

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT * FROM generation_jobs WHERE job_id = ?', (job_id,)
            ).fetchone()
        if row is None:
            raise GenerationJobNotFoundError(f'generation job not found: {job_id}')
        return self._job(row)

    def find_by_external_prompt(self, prompt_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT * FROM generation_jobs WHERE external_prompt_id = ?', (prompt_id,)
            ).fetchone()
        return self._job(row) if row is not None else None

    def list_jobs(
        self,
        *,
        statuses: tuple[str, ...] | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        parameters: list[Any] = []
        where = ''
        if statuses:
            where = f"WHERE status IN ({','.join('?' for _ in statuses)})"
            parameters.extend(statuses)
        parameters.append(limit)
        with self.database.connect() as connection:
            rows = connection.execute(
                f'SELECT * FROM generation_jobs {where} '
                'ORDER BY created_iso DESC, job_id DESC LIMIT ?',
                tuple(parameters),
            ).fetchall()
        return [self._job(row) for row in rows]

    def events(self, job_id: str) -> list[dict[str, Any]]:
        self.get_job(job_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT event_id, event_type, payload_json, created_iso '
                'FROM generation_job_events WHERE job_id = ? ORDER BY event_id',
                (job_id,),
            ).fetchall()
        return [
            {
                'event_id': int(row['event_id']),
                'event_type': str(row['event_type']),
                'payload': _object(row['payload_json']),
                'created_iso': str(row['created_iso']),
            }
            for row in rows
        ]

    def recover_expired_jobs(self, *, now: datetime | None = None) -> list[str]:
        current = _iso(now or _now())
        with self.database.connect() as connection:
            candidates = connection.execute(
                'SELECT job_id, status, external_prompt_id FROM generation_jobs '
                'WHERE status IN (?, ?) AND claim_expires_iso IS NOT NULL '
                'AND claim_expires_iso <= ? ORDER BY created_iso',
                (
                    GenerationJobStatus.CLAIMED.value,
                    GenerationJobStatus.SUBMITTED.value,
                    current,
                ),
            ).fetchall()
        if not candidates:
            return []

        recovered: list[str] = []
        with self.database.transaction() as connection:
            for row in candidates:
                job_id = str(row['job_id'])
                previous_status = str(row['status'])
                updated = connection.execute(
                    'UPDATE generation_jobs SET status = ?, claim_owner = NULL, '
                    'claim_token = NULL, claim_expires_iso = NULL, heartbeat_iso = NULL, '
                    'updated_iso = ? WHERE job_id = ? AND status = ? '
                    'AND claim_expires_iso IS NOT NULL AND claim_expires_iso <= ?',
                    (
                        GenerationJobStatus.QUEUED.value,
                        current,
                        job_id,
                        previous_status,
                        current,
                    ),
                )
                if updated.rowcount != 1:
                    continue
                self._append_event(
                    connection,
                    job_id,
                    'job_recovered',
                    {
                        'previous_status': previous_status,
                        'external_prompt_id': row['external_prompt_id'],
                    },
                    created_iso=current,
                )
                recovered.append(job_id)
        return recovered

    def claim_next(
        self,
        owner: str,
        *,
        ttl_seconds: float = 30.0,
    ) -> dict[str, Any] | None:
        if not owner.strip():
            raise ValueError('generation claim owner must be non-empty')
        ttl = self._validate_ttl(ttl_seconds)
        current = _now()
        now_iso = _iso(current)
        expires_iso = _iso(current + timedelta(seconds=ttl))
        token = uuid4().hex
        with self.database.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            rows = connection.execute(
                'SELECT job_id, claim_fence FROM generation_jobs '
                'WHERE status = ? '
                'ORDER BY cancel_requested DESC, priority DESC, created_iso, job_id LIMIT 1',
                (GenerationJobStatus.QUEUED.value,),
            ).fetchone()
            if rows is None:
                connection.commit()
                return None
            job_id = str(rows['job_id'])
            fence = int(rows['claim_fence']) + 1
            updated = connection.execute(
                'UPDATE generation_jobs SET status = ?, attempt = attempt + 1, '
                'claim_owner = ?, claim_token = ?, claim_fence = ?, '
                'claim_expires_iso = ?, heartbeat_iso = ?, '
                'started_iso = COALESCE(started_iso, ?), updated_iso = ? '
                'WHERE job_id = ? AND status = ?',
                (
                    GenerationJobStatus.CLAIMED.value,
                    owner.strip(),
                    token,
                    fence,
                    expires_iso,
                    now_iso,
                    now_iso,
                    now_iso,
                    job_id,
                    GenerationJobStatus.QUEUED.value,
                ),
            )
            if updated.rowcount != 1:
                connection.rollback()
                return None
            self._append_event(
                connection,
                job_id,
                'job_claimed',
                {'owner': owner.strip(), 'fencing_token': fence, 'expires_iso': expires_iso},
                created_iso=now_iso,
            )
            connection.commit()
        return self.get_job(job_id)

    @staticmethod
    def _require_claim_row(
        connection: sqlite3.Connection,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        *,
        now_iso: str,
    ) -> sqlite3.Row:
        row = connection.execute(
            'SELECT * FROM generation_jobs WHERE job_id = ?', (job_id,)
        ).fetchone()
        if row is None:
            raise GenerationJobNotFoundError(f'generation job not found: {job_id}')
        if (
            row['status'] not in ACTIVE_GENERATION_JOB_STATUSES
            or row['claim_token'] != claim_token
            or int(row['claim_fence']) != int(fencing_token)
            or not row['claim_expires_iso']
            or str(row['claim_expires_iso']) <= now_iso
        ):
            raise GenerationClaimLostError(
                f'generation claim is stale for job {job_id} at fence {fencing_token}'
            )
        return cast(sqlite3.Row, row)

    def assert_claim(self, job_id: str, claim_token: str, fencing_token: int) -> dict[str, Any]:
        now_iso = _iso(_now())
        with self.database.connect() as connection:
            row = self._require_claim_row(
                connection,
                job_id,
                claim_token,
                fencing_token,
                now_iso=now_iso,
            )
        return self._job(row)

    def renew_claim(
        self,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        *,
        ttl_seconds: float = 30.0,
    ) -> dict[str, Any]:
        ttl = self._validate_ttl(ttl_seconds)
        current = _now()
        now_iso = _iso(current)
        expires_iso = _iso(current + timedelta(seconds=ttl))
        with self.database.transaction() as connection:
            self._require_claim_row(
                connection,
                job_id,
                claim_token,
                fencing_token,
                now_iso=now_iso,
            )
            updated = connection.execute(
                'UPDATE generation_jobs SET claim_expires_iso = ?, heartbeat_iso = ?, '
                'updated_iso = ? WHERE job_id = ? AND claim_token = ? AND claim_fence = ?',
                (expires_iso, now_iso, now_iso, job_id, claim_token, int(fencing_token)),
            )
            if updated.rowcount != 1:
                raise GenerationClaimLostError(f'generation claim renewal failed: {job_id}')
        return self.get_job(job_id)

    def mark_submitted(
        self,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        external_prompt_id: str,
    ) -> dict[str, Any]:
        if not external_prompt_id.strip():
            raise ValueError('external_prompt_id must be non-empty')
        now_iso = _iso(_now())
        with self.database.transaction() as connection:
            row = self._require_claim_row(
                connection,
                job_id,
                claim_token,
                fencing_token,
                now_iso=now_iso,
            )
            existing = row['external_prompt_id']
            if existing is not None and str(existing) != external_prompt_id:
                raise GenerationJobStateError(
                    f'generation job {job_id} is already linked to another external prompt'
                )
            connection.execute(
                'UPDATE generation_jobs SET status = ?, external_prompt_id = ?, '
                'submitted_iso = COALESCE(submitted_iso, ?), updated_iso = ? '
                'WHERE job_id = ? AND claim_token = ? AND claim_fence = ?',
                (
                    GenerationJobStatus.SUBMITTED.value,
                    external_prompt_id.strip(),
                    now_iso,
                    now_iso,
                    job_id,
                    claim_token,
                    int(fencing_token),
                ),
            )
            self._append_event(
                connection,
                job_id,
                'job_submitted' if existing is None else 'job_reconciled',
                {
                    'external_prompt_id': external_prompt_id.strip(),
                    'fencing_token': fencing_token,
                },
                created_iso=now_iso,
            )
        return self.get_job(job_id)

    def complete_job(
        self,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        now_iso = _iso(_now())
        with self.database.transaction() as connection:
            self._require_claim_row(
                connection,
                job_id,
                claim_token,
                fencing_token,
                now_iso=now_iso,
            )
            connection.execute(
                'UPDATE generation_jobs SET status = ?, result_json = ?, error_json = NULL, '
                'finished_iso = ?, updated_iso = ?, claim_owner = NULL, claim_token = NULL, '
                'claim_expires_iso = NULL, heartbeat_iso = NULL '
                'WHERE job_id = ? AND claim_token = ? AND claim_fence = ?',
                (
                    GenerationJobStatus.COMPLETED.value,
                    _json(result),
                    now_iso,
                    now_iso,
                    job_id,
                    claim_token,
                    int(fencing_token),
                ),
            )
            self._append_event(
                connection,
                job_id,
                'job_completed',
                {'fencing_token': fencing_token},
                created_iso=now_iso,
            )
        return self.get_job(job_id)

    def fail_job(
        self,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        error: dict[str, Any],
    ) -> dict[str, Any]:
        now_iso = _iso(_now())
        with self.database.transaction() as connection:
            self._require_claim_row(
                connection,
                job_id,
                claim_token,
                fencing_token,
                now_iso=now_iso,
            )
            connection.execute(
                'UPDATE generation_jobs SET status = ?, error_json = ?, finished_iso = ?, '
                'updated_iso = ?, claim_owner = NULL, claim_token = NULL, '
                'claim_expires_iso = NULL, heartbeat_iso = NULL '
                'WHERE job_id = ? AND claim_token = ? AND claim_fence = ?',
                (
                    GenerationJobStatus.FAILED.value,
                    _json(redact_sensitive(error)),
                    now_iso,
                    now_iso,
                    job_id,
                    claim_token,
                    int(fencing_token),
                ),
            )
            self._append_event(
                connection,
                job_id,
                'job_failed',
                {'error': redact_sensitive(error), 'fencing_token': fencing_token},
                created_iso=now_iso,
            )
        return self.get_job(job_id)

    def cancel_claimed_job(
        self,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        *,
        external_cancelled: bool,
    ) -> dict[str, Any]:
        now_iso = _iso(_now())
        with self.database.transaction() as connection:
            self._require_claim_row(
                connection,
                job_id,
                claim_token,
                fencing_token,
                now_iso=now_iso,
            )
            connection.execute(
                'UPDATE generation_jobs SET status = ?, cancel_requested = 1, '
                'result_json = ?, finished_iso = ?, updated_iso = ?, '
                'claim_owner = NULL, claim_token = NULL, claim_expires_iso = NULL, '
                'heartbeat_iso = NULL WHERE job_id = ? AND claim_token = ? AND claim_fence = ?',
                (
                    GenerationJobStatus.CANCELLED.value,
                    _json({'external_cancelled': bool(external_cancelled)}),
                    now_iso,
                    now_iso,
                    job_id,
                    claim_token,
                    int(fencing_token),
                ),
            )
            self._append_event(
                connection,
                job_id,
                'job_cancelled',
                {'external_cancelled': bool(external_cancelled)},
                created_iso=now_iso,
            )
        return self.get_job(job_id)

    def abandon_claim(
        self,
        job_id: str,
        claim_token: str,
        fencing_token: int,
        *,
        reason: str,
    ) -> dict[str, Any]:
        """Return an owned job to the durable queue without losing its external id."""
        now_iso = _iso(_now())
        with self.database.transaction() as connection:
            self._require_claim_row(
                connection,
                job_id,
                claim_token,
                fencing_token,
                now_iso=now_iso,
            )
            connection.execute(
                'UPDATE generation_jobs SET status = ?, claim_owner = NULL, '
                'claim_token = NULL, claim_expires_iso = NULL, heartbeat_iso = NULL, '
                'updated_iso = ? WHERE job_id = ? AND claim_token = ? AND claim_fence = ?',
                (
                    GenerationJobStatus.QUEUED.value,
                    now_iso,
                    job_id,
                    claim_token,
                    int(fencing_token),
                ),
            )
            self._append_event(
                connection,
                job_id,
                'job_abandoned',
                {'reason': reason, 'fencing_token': fencing_token},
                created_iso=now_iso,
            )
        return self.get_job(job_id)

    def request_cancel(self, job_id: str) -> dict[str, Any]:
        now_iso = _iso(_now())
        with self.database.transaction() as connection:
            row = connection.execute(
                'SELECT * FROM generation_jobs WHERE job_id = ?', (job_id,)
            ).fetchone()
            if row is None:
                raise GenerationJobNotFoundError(f'generation job not found: {job_id}')
            status = str(row['status'])
            if status in TERMINAL_GENERATION_JOB_STATUSES:
                return self._job(row)
            if status == GenerationJobStatus.QUEUED.value:
                connection.execute(
                    'UPDATE generation_jobs SET status = ?, cancel_requested = 1, '
                    'finished_iso = ?, updated_iso = ? WHERE job_id = ?',
                    (GenerationJobStatus.CANCELLED.value, now_iso, now_iso, job_id),
                )
                event_type = 'job_cancelled'
            else:
                connection.execute(
                    'UPDATE generation_jobs SET cancel_requested = 1, updated_iso = ? '
                    'WHERE job_id = ?',
                    (now_iso, job_id),
                )
                event_type = 'job_cancel_requested'
            self._append_event(connection, job_id, event_type, created_iso=now_iso)
        return self.get_job(job_id)

    def acquire_gpu_lease(
        self,
        *,
        resource_name: str,
        owner_kind: str,
        owner_id: str,
        ttl_seconds: float = 30.0,
    ) -> GpuLease | None:
        if not resource_name.strip() or not owner_kind.strip() or not owner_id.strip():
            raise ValueError('GPU resource and owner identity must be non-empty')
        ttl = self._validate_ttl(ttl_seconds)
        current = _now()
        now_iso = _iso(current)
        expires_iso = _iso(current + timedelta(seconds=ttl))
        token = uuid4().hex
        with self.database.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute(
                'SELECT * FROM gpu_resource_leases WHERE resource_name = ?',
                (resource_name.strip(),),
            ).fetchone()
            if (
                row is not None
                and row['released_iso'] is None
                and str(row['expires_iso']) > now_iso
            ):
                connection.commit()
                return None
            fence = int(row['fencing_token']) + 1 if row is not None else 1
            connection.execute(
                'INSERT INTO gpu_resource_leases('
                'resource_name, owner_kind, owner_id, lease_token, fencing_token, '
                'acquired_iso, heartbeat_iso, expires_iso, released_iso'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL) '
                'ON CONFLICT(resource_name) DO UPDATE SET '
                'owner_kind = excluded.owner_kind, owner_id = excluded.owner_id, '
                'lease_token = excluded.lease_token, fencing_token = excluded.fencing_token, '
                'acquired_iso = excluded.acquired_iso, heartbeat_iso = excluded.heartbeat_iso, '
                'expires_iso = excluded.expires_iso, released_iso = NULL',
                (
                    resource_name.strip(),
                    owner_kind.strip(),
                    owner_id.strip(),
                    token,
                    fence,
                    now_iso,
                    now_iso,
                    expires_iso,
                ),
            )
            connection.commit()
        return GpuLease(
            resource_name=resource_name.strip(),
            owner_kind=owner_kind.strip(),
            owner_id=owner_id.strip(),
            token=token,
            fencing_token=fence,
            acquired_iso=now_iso,
            expires_iso=expires_iso,
        )

    @staticmethod
    def _require_gpu_row(
        connection: sqlite3.Connection,
        resource_name: str,
        token: str,
        fencing_token: int,
        *,
        now_iso: str,
    ) -> sqlite3.Row:
        row = connection.execute(
            'SELECT * FROM gpu_resource_leases WHERE resource_name = ?',
            (resource_name,),
        ).fetchone()
        if (
            row is None
            or row['released_iso'] is not None
            or row['lease_token'] != token
            or int(row['fencing_token']) != int(fencing_token)
            or str(row['expires_iso']) <= now_iso
        ):
            raise GpuLeaseLostError(
                f'GPU lease is stale for {resource_name} at fence {fencing_token}'
            )
        return cast(sqlite3.Row, row)

    def assert_gpu_lease(self, lease: GpuLease) -> dict[str, Any]:
        now_iso = _iso(_now())
        with self.database.connect() as connection:
            row = self._require_gpu_row(
                connection,
                lease.resource_name,
                lease.token,
                lease.fencing_token,
                now_iso=now_iso,
            )
        return dict(row)

    def renew_gpu_lease(
        self,
        lease: GpuLease,
        *,
        ttl_seconds: float = 30.0,
    ) -> GpuLease:
        ttl = self._validate_ttl(ttl_seconds)
        current = _now()
        now_iso = _iso(current)
        expires_iso = _iso(current + timedelta(seconds=ttl))
        with self.database.transaction() as connection:
            row = self._require_gpu_row(
                connection,
                lease.resource_name,
                lease.token,
                lease.fencing_token,
                now_iso=now_iso,
            )
            connection.execute(
                'UPDATE gpu_resource_leases SET heartbeat_iso = ?, expires_iso = ? '
                'WHERE resource_name = ? AND lease_token = ? AND fencing_token = ?',
                (
                    now_iso,
                    expires_iso,
                    lease.resource_name,
                    lease.token,
                    int(lease.fencing_token),
                ),
            )
        return GpuLease(
            resource_name=lease.resource_name,
            owner_kind=str(row['owner_kind']),
            owner_id=str(row['owner_id']),
            token=lease.token,
            fencing_token=lease.fencing_token,
            acquired_iso=str(row['acquired_iso']),
            expires_iso=expires_iso,
        )

    def release_gpu_lease(self, lease: GpuLease) -> None:
        now_iso = _iso(_now())
        with self.database.transaction() as connection:
            self._require_gpu_row(
                connection,
                lease.resource_name,
                lease.token,
                lease.fencing_token,
                now_iso=now_iso,
            )
            updated = connection.execute(
                'UPDATE gpu_resource_leases SET released_iso = ?, expires_iso = ?, '
                'heartbeat_iso = ? WHERE resource_name = ? AND lease_token = ? '
                'AND fencing_token = ? AND released_iso IS NULL',
                (
                    now_iso,
                    now_iso,
                    now_iso,
                    lease.resource_name,
                    lease.token,
                    int(lease.fencing_token),
                ),
            )
            if updated.rowcount != 1:
                raise GpuLeaseLostError(
                    f'GPU lease release failed for {lease.resource_name}'
                )

    def gpu_lease_state(self, resource_name: str = 'gpu:0') -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT * FROM gpu_resource_leases WHERE resource_name = ?',
                (resource_name,),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item['active'] = bool(
            item['released_iso'] is None and str(item['expires_iso']) > _iso(_now())
        )
        return item

    def public_gpu_lease_state(
        self, resource_name: str = 'gpu:0'
    ) -> dict[str, Any] | None:
        """Return observability fields without exposing the lease credential."""
        state = self.gpu_lease_state(resource_name)
        if state is None:
            return None
        return {
            key: state.get(key)
            for key in (
                'active',
                'resource_name',
                'owner_kind',
                'owner_id',
                'fencing_token',
                'acquired_iso',
                'heartbeat_iso',
                'expires_iso',
                'released_iso',
            )
        }
