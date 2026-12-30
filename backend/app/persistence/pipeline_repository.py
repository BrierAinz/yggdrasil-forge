"""SQLite repository for recipes, pipeline runs, checkpoints, and events."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Iterable, cast

from app.domain.pipelines import (
    PipelineBackpressureError,
    PipelineLeaseLostError,
    PipelineNotFoundError,
    PipelineStateError,
    RecipeConflictError,
    RecipeDefinition,
)
from app.domain.redaction import redact_sensitive
from app.persistence.database import Database

if TYPE_CHECKING:
    from app.persistence.pipeline_facades import PipelineRepositoryFacade


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _lease_window(ttl_seconds: float) -> tuple[str, str]:
    ttl = float(ttl_seconds)
    if not math.isfinite(ttl) or ttl <= 0 or ttl > 3600:
        raise ValueError('pipeline lease ttl_seconds must be in (0, 3600]')
    current = datetime.now(timezone.utc)
    return current.isoformat(), (current + timedelta(seconds=ttl)).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class PipelineRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    @property
    def facade(self) -> "PipelineRepositoryFacade":
        """Return grouped compatibility views without changing the legacy API."""
        from app.persistence.pipeline_facades import PipelineRepositoryFacade

        return PipelineRepositoryFacade(self)

    def save_recipe(self, recipe: RecipeDefinition) -> bool:
        now = _now()
        with self.database.transaction() as connection:
            row = connection.execute(
                'SELECT fingerprint FROM pipeline_recipes WHERE recipe_id = ? AND version = ?',
                (recipe.id, recipe.version),
            ).fetchone()
            if row is not None:
                if str(row['fingerprint']) != recipe.fingerprint:
                    raise RecipeConflictError(
                        f'recipe {recipe.id}@{recipe.version} already has another definition'
                    )
                return False
            connection.execute(
                'INSERT INTO pipeline_recipes('
                'recipe_id, version, fingerprint, definition_json, created_iso'
                ') VALUES (?, ?, ?, ?, ?)',
                (recipe.id, recipe.version, recipe.fingerprint, _json(recipe.as_dict()), now),
            )
        return True

    def get_recipe(self, recipe_id: str, version: int) -> RecipeDefinition:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT definition_json FROM pipeline_recipes '
                'WHERE recipe_id = ? AND version = ?',
                (recipe_id, version),
            ).fetchone()
        if row is None:
            raise PipelineNotFoundError(f'recipe not found: {recipe_id}@{version}')
        raw = cast(dict[str, Any], json.loads(str(row['definition_json'])))
        return RecipeDefinition.from_dict(raw)

    def list_recipes(self) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT recipe_id, version, fingerprint, definition_json, created_iso '
                'FROM pipeline_recipes ORDER BY recipe_id, version DESC'
            ).fetchall()
        return [
            {
                'id': str(row['recipe_id']),
                'version': int(row['version']),
                'fingerprint': str(row['fingerprint']),
                'definition': json.loads(str(row['definition_json'])),
                'created_iso': str(row['created_iso']),
            }
            for row in rows
        ]

    def create_run(
        self,
        *,
        run_id: str,
        recipe: RecipeDefinition,
        input_fingerprint: str,
        dedupe_key: str,
        inputs: dict[str, Any],
        workspace_rel: str,
        priority: int,
        parent_run_id: str | None = None,
        max_active_design_batches: int | None = None,
        max_pending_review: int | None = None,
    ) -> tuple[dict[str, Any], bool]:
        now = _now()
        existing_run_id: str | None = None
        try:
            with self.database.transaction() as connection:
                existing = connection.execute(
                    'SELECT run_id FROM pipeline_runs WHERE dedupe_key = ?',
                    (dedupe_key,),
                ).fetchone()
                if existing is not None:
                    existing_run_id = str(existing['run_id'])
                elif recipe.id == 'design-batch-v1':
                    usage = self._design_admission_usage(connection)
                    if (
                        max_active_design_batches is not None
                        and usage['active_design_batches'] >= max_active_design_batches
                    ):
                        raise PipelineBackpressureError(
                            'active_design_batches',
                            limit=max_active_design_batches,
                            observed=usage['active_design_batches'],
                        )
                    if (
                        max_pending_review is not None
                        and usage['pending_review'] >= max_pending_review
                    ):
                        raise PipelineBackpressureError(
                            'pending_review',
                            limit=max_pending_review,
                            observed=usage['pending_review'],
                        )
                if existing_run_id is None:
                    connection.execute(
                        'INSERT INTO pipeline_runs('
                        'run_id, recipe_id, recipe_version, recipe_fingerprint, '
                        'input_fingerprint, dedupe_key, inputs_json, workspace_rel, '
                        'status, priority, created_iso, updated_iso, parent_run_id'
                        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)",
                        (
                            run_id,
                            recipe.id,
                            recipe.version,
                            recipe.fingerprint,
                            input_fingerprint,
                            dedupe_key,
                            _json(inputs),
                            workspace_rel,
                            priority,
                            now,
                            now,
                            parent_run_id,
                        ),
                    )
                    self._append_event(
                        connection,
                        run_id,
                        None,
                        'run_created',
                        {'status': 'queued', 'priority': priority},
                        now,
                    )
        except sqlite3.IntegrityError:
            with self.database.connect() as connection:
                row = connection.execute(
                    'SELECT run_id FROM pipeline_runs WHERE dedupe_key = ?',
                    (dedupe_key,),
                ).fetchone()
            if row is None:
                raise
            return self.get_run(str(row['run_id'])), True
        if existing_run_id is not None:
            return self.get_run(existing_run_id), True
        return self.get_run(run_id), False

    @staticmethod
    def _design_admission_usage(connection: sqlite3.Connection) -> dict[str, int]:
        active = int(
            connection.execute(
                "SELECT COUNT(*) FROM pipeline_runs WHERE recipe_id = 'design-batch-v1' "
                "AND status IN ('queued', 'running')"
            ).fetchone()[0]
        )
        pending_review = 0
        rows = connection.execute(
            "SELECT error_json FROM pipeline_runs WHERE recipe_id = 'apparel-v1' "
            "AND status = 'blocked' AND error_json IS NOT NULL"
        ).fetchall()
        for row in rows:
            error = json.loads(str(row['error_json']))
            gates = error.get('gates') if isinstance(error, dict) else None
            if (
                isinstance(error, dict)
                and error.get('code') == 'missing_gates'
                and isinstance(gates, list)
                and any(
                    gate in {'reviewer_art_approved', 'reviewer_technical_approved'}
                    for gate in gates
                )
            ):
                pending_review += 1
        return {
            'active_design_batches': active,
            'pending_review': pending_review,
        }

    def capacity_usage(self) -> dict[str, Any]:
        with self.database.connect() as connection:
            admission = self._design_admission_usage(connection)
            design_rows = connection.execute(
                "SELECT status, COUNT(*) AS count FROM pipeline_runs "
                "WHERE recipe_id = 'design-batch-v1' AND status IN ('queued', 'running') "
                'GROUP BY status'
            ).fetchall()
            design = {str(row['status']): int(row['count']) for row in design_rows}
            gpu_rows = connection.execute(
                "SELECT status, COUNT(*) AS count FROM generation_jobs "
                "WHERE status IN ('queued', 'claimed', 'submitted') GROUP BY status"
            ).fetchall()
            gpu = {str(row['status']): int(row['count']) for row in gpu_rows}
            maximum = connection.execute(
                'SELECT COALESCE(MAX(bytes), 0) FROM ('
                'SELECT SUM(artifacts.size_bytes) AS bytes '
                'FROM pipeline_stage_artifacts '
                'JOIN pipeline_stage_runs '
                'ON pipeline_stage_runs.id = pipeline_stage_artifacts.stage_run_id '
                'JOIN artifacts '
                'ON artifacts.digest = pipeline_stage_artifacts.artifact_digest '
                'GROUP BY pipeline_stage_runs.run_id)'
            ).fetchone()
        return {
            'design_batches': {
                'active': admission['active_design_batches'],
                'queued': design.get('queued', 0),
                'running': design.get('running', 0),
            },
            'pending_review': admission['pending_review'],
            'gpu_jobs': {
                'queued': gpu.get('queued', 0),
                'running': gpu.get('claimed', 0) + gpu.get('submitted', 0),
            },
            'max_artifact_bytes_observed': int(maximum[0]) if maximum is not None else 0,
        }

    @staticmethod
    def _append_event(
        connection: sqlite3.Connection,
        run_id: str,
        stage_id: str | None,
        event_type: str,
        payload: dict[str, Any],
        created_iso: str | None = None,
    ) -> int:
        cursor = connection.execute(
            'INSERT INTO pipeline_events('
            'run_id, stage_id, event_type, payload_json, created_iso'
            ') VALUES (?, ?, ?, ?, ?)',
            (run_id, stage_id, event_type, _json(payload), created_iso or _now()),
        )
        if cursor.lastrowid is None:
            raise RuntimeError('SQLite did not return an event sequence')
        return int(cursor.lastrowid)

    def append_event(
        self,
        run_id: str,
        event_type: str,
        payload: dict[str, Any],
        stage_id: str | None = None,
    ) -> int:
        with self.database.transaction() as connection:
            return self._append_event(connection, run_id, stage_id, event_type, payload)

    def get_run(self, run_id: str, *, include_stages: bool = True) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT * FROM pipeline_runs WHERE run_id = ?',
                (run_id,),
            ).fetchone()
            if row is None:
                raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
            run = self._decode_run(row)
            if include_stages:
                stage_rows = connection.execute(
                    'SELECT * FROM pipeline_stage_runs '
                    'WHERE run_id = ? ORDER BY id',
                    (run_id,),
                ).fetchall()
                artifact_rows = connection.execute(
                    'SELECT stage_run_id, artifact_digest, role, workspace_relative_path '
                    'FROM pipeline_stage_artifacts WHERE stage_run_id IN '
                    '(SELECT id FROM pipeline_stage_runs WHERE run_id = ?) '
                    'ORDER BY stage_run_id, role, artifact_digest',
                    (run_id,),
                ).fetchall()
                artifacts: dict[int, list[dict[str, Any]]] = {}
                for artifact in artifact_rows:
                    artifacts.setdefault(int(artifact['stage_run_id']), []).append(
                        {
                            'digest': str(artifact['artifact_digest']),
                            'role': str(artifact['role']),
                            'path': str(artifact['workspace_relative_path']),
                        }
                    )
                decoded_stages = [self._decode_stage(stage) for stage in stage_rows]
                for stage in decoded_stages:
                    stage['artifacts'] = artifacts.get(int(stage['id']), [])
                run['stages'] = decoded_stages
        return run

    @staticmethod
    def _decode_run(row: sqlite3.Row) -> dict[str, Any]:
        lease_expires_iso = row['lease_expires_iso']
        return {
            'run_id': str(row['run_id']),
            'recipe_id': str(row['recipe_id']),
            'recipe_version': int(row['recipe_version']),
            'recipe_fingerprint': str(row['recipe_fingerprint']),
            'input_fingerprint': str(row['input_fingerprint']),
            'inputs': json.loads(str(row['inputs_json'])),
            'workspace': str(row['workspace_rel']),
            'status': str(row['status']),
            'priority': int(row['priority']),
            'pause_requested': bool(row['pause_requested']),
            'cancel_requested': bool(row['cancel_requested']),
            'created_iso': str(row['created_iso']),
            'updated_iso': str(row['updated_iso']),
            'started_iso': row['started_iso'],
            'finished_iso': row['finished_iso'],
            'rolled_back_iso': row['rolled_back_iso'],
            'error': json.loads(str(row['error_json'])) if row['error_json'] else None,
            'parent_run_id': row['parent_run_id'],
            'lease_active': bool(
                row['lease_token'] is not None
                and lease_expires_iso is not None
                and str(lease_expires_iso) > _now()
            ),
            'lease_heartbeat_iso': row['lease_heartbeat_iso'],
            'lease_expires_iso': lease_expires_iso,
        }

    @staticmethod
    def _decode_stage(row: sqlite3.Row) -> dict[str, Any]:
        return {
            'id': int(row['id']),
            'run_id': str(row['run_id']),
            'stage_id': str(row['stage_id']),
            'operator': str(row['operator_name']),
            'operator_version': str(row['operator_version']),
            'attempt': int(row['attempt']),
            'status': str(row['status']),
            'inputs': json.loads(str(row['inputs_json'])),
            'outputs': json.loads(str(row['outputs_json'])),
            'error': json.loads(str(row['error_json'])) if row['error_json'] else None,
            'started_iso': str(row['started_iso']),
            'finished_iso': row['finished_iso'],
        }

    def list_runs(self, *, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT * FROM pipeline_runs ORDER BY created_iso DESC LIMIT ? OFFSET ?',
                (limit, offset),
            ).fetchall()
        return [self._decode_run(row) for row in rows]

    def list_child_runs(self, parent_run_id: str) -> list[dict[str, Any]]:
        """Return durable child runs in creation order for lineage workflows."""
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT * FROM pipeline_runs WHERE parent_run_id = ? '
                'ORDER BY created_iso, run_id',
                (parent_run_id,),
            ).fetchall()
        return [self._decode_run(row) for row in rows]

    def gate_decisions(self, run_id: str) -> list[dict[str, Any]]:
        """Return the immutable decision log for a run in insertion order."""
        with self.database.connect() as connection:
            exists = connection.execute(
                'SELECT 1 FROM pipeline_runs WHERE run_id = ?', (run_id,)
            ).fetchone()
            if exists is None:
                raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
            rows = connection.execute(
                'SELECT decision_id, run_id, gate_name, decision, authority, '
                'evidence_json, created_iso FROM pipeline_gate_decisions '
                'WHERE run_id = ? ORDER BY decision_id',
                (run_id,),
            ).fetchall()
        decisions: list[dict[str, Any]] = []
        for row in rows:
            decisions.append(
                {
                    'decision_id': int(row['decision_id']),
                    'run_id': str(row['run_id']),
                    'gate_name': str(row['gate_name']),
                    'decision': bool(row['decision']),
                    'authority': str(row['authority']),
                    'evidence': json.loads(str(row['evidence_json'])),
                    'created_iso': str(row['created_iso']),
                }
            )
        return decisions

    def gate_status(self, run_id: str) -> dict[str, bool]:
        """Resolve initial gates plus every later append-only decision."""
        run = self.get_run(run_id, include_stages=False)
        is_apparel = run['recipe_id'] == 'apparel-v1'
        raw_initial = cast(dict[str, Any], run['inputs']).get('_gates', {})
        initial = raw_initial if isinstance(raw_initial, dict) else {}
        status = {
            str(gate): value
            for gate, value in initial.items()
            if isinstance(gate, str)
            and isinstance(value, bool)
            and not (is_apparel and gate.startswith('reviewer_'))
        }
        for item in self.gate_decisions(run_id):
            gate_name = str(item['gate_name'])
            if (
                is_apparel
                and gate_name.startswith('reviewer_')
                and not self._is_canonical_human_gate_decision(item)
            ):
                continue
            status[gate_name] = bool(item['decision'])
        return status

    def _is_canonical_human_gate_decision(self, item: dict[str, Any]) -> bool:
        evidence = item.get('evidence')
        if not isinstance(evidence, dict):
            return False
        approval_id = evidence.get('apparel_approval_id')
        decision_id = evidence.get('decision_id')
        if not isinstance(approval_id, str) or not isinstance(decision_id, str):
            return False
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT a.gate_name, a.decision, a.decision_id, a.actor_type, '
                'a.assurance_level, a.authentication_method, a.attestation_provider, '
                'a.attestation_id, h.consumed_iso, h.relay_run_id, h.relay_approval_id, '
                'h.approval_id AS challenge_approval_id '
                'FROM apparel_approvals AS a '
                'LEFT JOIN apparel_human_challenges AS h ON h.approval_id = a.approval_id '
                'WHERE a.approval_id = ?',
                (approval_id,),
            ).fetchone()
        return bool(
            row is not None
            and row['actor_type'] == 'human'
            and row['assurance_level'] == 'verified'
            and row['authentication_method'] == 'local_relay_approval'
            and row['attestation_provider'] == 'local_relay'
            and isinstance(row['attestation_id'], str)
            and bool(row['attestation_id'])
            and row['consumed_iso'] is not None
            and row['relay_run_id'] is not None
            and row['relay_approval_id'] == row['attestation_id']
            and row['challenge_approval_id'] == approval_id
            and row['gate_name'] == item['gate_name']
            and row['decision_id'] == decision_id
            and (row['decision'] == 'approved') == bool(item['decision'])
        )

    def record_gate_decisions(
        self,
        run_id: str,
        gate_status: dict[str, bool],
        *,
        authority: str,
        evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append decisions without mutating the run's original submission."""
        if not gate_status:
            raise ValueError('gate_status must contain at least one decision')
        if not authority.strip():
            raise ValueError('authority must be non-empty')
        evidence_json = _json(redact_sensitive(evidence or {}))
        now = _now()
        recorded: list[int] = []
        with self.database.transaction() as connection:
            row = connection.execute(
                'SELECT status, rolled_back_iso FROM pipeline_runs WHERE run_id = ?', (run_id,)
            ).fetchone()
            if row is None:
                raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
            if row['rolled_back_iso'] is not None:
                raise PipelineStateError('cannot update gates for a rolled-back run')
            if row['status'] in {'completed', 'failed', 'cancelled'}:
                raise PipelineStateError(
                    f"cannot update gates for run in status {row['status']}"
                )
            for gate, decision in sorted(gate_status.items()):
                cursor = connection.execute(
                    'INSERT INTO pipeline_gate_decisions('
                    'run_id, gate_name, decision, authority, evidence_json, created_iso'
                    ') VALUES (?, ?, ?, ?, ?, ?)',
                    (run_id, gate, int(decision), authority.strip(), evidence_json, now),
                )
                if cursor.lastrowid is None:
                    raise RuntimeError('SQLite did not return a gate decision id')
                recorded.append(int(cursor.lastrowid))
            self._append_event(
                connection,
                run_id,
                None,
                'run_gates_updated',
                {
                    'gate_status': dict(sorted(gate_status.items())),
                    'authority': authority.strip(),
                    'decision_ids': recorded,
                },
                now,
            )
        return {
            'run_id': run_id,
            'gate_status': self.gate_status(run_id),
            'decision_ids': recorded,
        }

    @staticmethod
    def _assert_lease(
        connection: sqlite3.Connection, run_id: str, lease_token: str
    ) -> None:
        row = connection.execute(
            'SELECT lease_token, lease_expires_iso FROM pipeline_runs WHERE run_id = ?',
            (run_id,),
        ).fetchone()
        if row is None:
            raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
        if (
            row['lease_token'] != lease_token
            or row['lease_expires_iso'] is None
            or str(row['lease_expires_iso']) <= _now()
        ):
            raise PipelineLeaseLostError(f'execution lease lost for run: {run_id}')

    def assert_lease(self, run_id: str, lease_token: str) -> None:
        with self.database.connect() as connection:
            self._assert_lease(connection, run_id, lease_token)

    def claim_run(
        self,
        run_id: str,
        lease_token: str,
        *,
        ttl_seconds: float = 120.0,
    ) -> bool:
        """Atomically claim a queued run for exactly one live process."""
        if not lease_token:
            raise ValueError('lease_token must be non-empty')
        now, expires = _lease_window(ttl_seconds)
        with self.database.transaction() as connection:
            cursor = connection.execute(
                "UPDATE pipeline_runs SET status = 'running', lease_token = ?, "
                'lease_started_iso = ?, lease_heartbeat_iso = ?, lease_expires_iso = ?, '
                'updated_iso = ?, started_iso = COALESCE(started_iso, ?), '
                'finished_iso = NULL, error_json = NULL WHERE run_id = ? '
                "AND status IN ('queued', 'retrying') AND lease_token IS NULL "
                'AND pause_requested = 0 AND cancel_requested = 0',
                (lease_token, now, now, expires, now, now, run_id),
            )
            if cursor.rowcount == 0:
                row = connection.execute(
                    'SELECT 1 FROM pipeline_runs WHERE run_id = ?', (run_id,)
                ).fetchone()
                if row is None:
                    raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
                return False
            self._append_event(
                connection,
                run_id,
                None,
                'run_running',
                {'status': 'running', 'lease': 'acquired', 'lease_expires_iso': expires},
                now,
            )
        return True

    def renew_run_lease(
        self,
        run_id: str,
        lease_token: str,
        *,
        ttl_seconds: float = 120.0,
    ) -> str:
        """Extend a live lease without reviving an owner after expiration."""
        now, expires = _lease_window(ttl_seconds)
        with self.database.transaction() as connection:
            cursor = connection.execute(
                'UPDATE pipeline_runs SET lease_heartbeat_iso = ?, lease_expires_iso = ?, '
                'updated_iso = ? WHERE run_id = ? AND lease_token = ? '
                "AND status = 'running' AND lease_expires_iso > ?",
                (now, expires, now, run_id, lease_token, now),
            )
            if cursor.rowcount != 1:
                row = connection.execute(
                    'SELECT 1 FROM pipeline_runs WHERE run_id = ?', (run_id,)
                ).fetchone()
                if row is None:
                    raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
                raise PipelineLeaseLostError(f'execution lease lost for run: {run_id}')
        return expires

    def set_run_status(
        self,
        run_id: str,
        status: str,
        *,
        error: dict[str, Any] | None = None,
        event_type: str | None = None,
        payload: dict[str, Any] | None = None,
        lease_token: str | None = None,
    ) -> None:
        now = _now()
        started = now if status == 'running' else None
        finished = now if status in {'completed', 'failed', 'cancelled', 'blocked'} else None
        reset_finished = finished is None
        with self.database.transaction() as connection:
            where = 'run_id = ?'
            parameters: list[Any] = [
                status,
                now,
                started,
                reset_finished,
                finished,
                finished,
                _json(error) if error is not None else None,
                status != 'running',
                status != 'running',
                status != 'running',
                status != 'running',
                run_id,
            ]
            if lease_token is not None:
                where += ' AND lease_token = ?'
                parameters.append(lease_token)
            cursor = connection.execute(
                'UPDATE pipeline_runs SET status = ?, updated_iso = ?, '
                'started_iso = COALESCE(started_iso, ?), '
                'finished_iso = CASE WHEN ? THEN NULL '
                'WHEN ? IS NULL THEN finished_iso ELSE ? END, '
                'error_json = ?, '
                'lease_token = CASE WHEN ? THEN NULL ELSE lease_token END, '
                'lease_started_iso = CASE WHEN ? THEN NULL ELSE lease_started_iso END, '
                'lease_heartbeat_iso = CASE WHEN ? THEN NULL ELSE lease_heartbeat_iso END, '
                'lease_expires_iso = CASE WHEN ? THEN NULL ELSE lease_expires_iso END '
                f'WHERE {where}',
                parameters,
            )
            if cursor.rowcount == 0:
                if lease_token is not None:
                    raise PipelineLeaseLostError(
                        f'execution lease lost for run: {run_id}'
                    )
                raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
            self._append_event(
                connection,
                run_id,
                None,
                event_type or f'run_{status}',
                payload or {'status': status},
                now,
            )

    def queue_retry(self, run_id: str) -> dict[str, Any]:
        """Atomically move one failed run back to queued without a recoverable gap."""
        now = _now()
        with self.database.transaction() as connection:
            cursor = connection.execute(
                "UPDATE pipeline_runs SET status = 'queued', updated_iso = ?, "
                'finished_iso = NULL, error_json = NULL, lease_token = NULL, '
                'lease_started_iso = NULL, lease_heartbeat_iso = NULL, '
                "lease_expires_iso = NULL WHERE run_id = ? AND status = 'failed'",
                (now, run_id),
            )
            if cursor.rowcount != 1:
                row = connection.execute(
                    'SELECT status FROM pipeline_runs WHERE run_id = ?', (run_id,)
                ).fetchone()
                if row is None:
                    raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
                raise PipelineStateError(
                    f"cannot retry run in status {row['status']}"
                )
            self._append_event(
                connection,
                run_id,
                None,
                'run_retrying',
                {'status': 'queued', 'from_status': 'failed'},
                now,
            )
        return self.get_run(run_id)

    def request_control(self, run_id: str, control: str) -> dict[str, Any]:
        if control not in {'pause', 'cancel'}:
            raise ValueError(f'unsupported control: {control}')
        column = 'pause_requested' if control == 'pause' else 'cancel_requested'
        now = _now()
        with self.database.transaction() as connection:
            cursor = connection.execute(
                f'UPDATE pipeline_runs SET {column} = 1, updated_iso = ? WHERE run_id = ?',
                (now, run_id),
            )
            if cursor.rowcount == 0:
                raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
            self._append_event(connection, run_id, None, f'{control}_requested', {}, now)
        return self.get_run(run_id)

    def clear_control(self, run_id: str, control: str) -> None:
        if control not in {'pause', 'cancel'}:
            raise ValueError(f'unsupported control: {control}')
        column = 'pause_requested' if control == 'pause' else 'cancel_requested'
        with self.database.transaction() as connection:
            connection.execute(
                f'UPDATE pipeline_runs SET {column} = 0, updated_iso = ? WHERE run_id = ?',
                (_now(), run_id),
            )

    def start_stage(
        self,
        run_id: str,
        stage_id: str,
        operator: str,
        operator_version: str,
        inputs: dict[str, Any],
        *,
        lease_token: str,
    ) -> tuple[int, int]:
        now = _now()
        with self.database.transaction() as connection:
            self._assert_lease(connection, run_id, lease_token)
            row = connection.execute(
                'SELECT COALESCE(MAX(attempt), 0) AS attempt FROM pipeline_stage_runs '
                'WHERE run_id = ? AND stage_id = ?',
                (run_id, stage_id),
            ).fetchone()
            attempt = int(row['attempt']) + 1 if row is not None else 1
            cursor = connection.execute(
                'INSERT INTO pipeline_stage_runs('
                'run_id, stage_id, operator_name, operator_version, attempt, status, '
                'inputs_json, started_iso'
                ") VALUES (?, ?, ?, ?, ?, 'running', ?, ?)",
                (run_id, stage_id, operator, operator_version, attempt, _json(inputs), now),
            )
            if cursor.lastrowid is None:
                raise RuntimeError('SQLite did not return a stage run id')
            stage_run_id = int(cursor.lastrowid)
            self._append_event(
                connection,
                run_id,
                stage_id,
                'stage_started',
                {'attempt': attempt, 'operator': operator, 'operator_version': operator_version},
                now,
            )
        return stage_run_id, attempt

    def complete_stage(
        self,
        stage_run_id: int,
        outputs: dict[str, Any],
        artifacts: Iterable[tuple[str, str, str]],
        *,
        lease_token: str,
    ) -> None:
        now = _now()
        with self.database.transaction() as connection:
            row = connection.execute(
                'SELECT run_id, stage_id, attempt FROM pipeline_stage_runs WHERE id = ?',
                (stage_run_id,),
            ).fetchone()
            if row is None:
                raise PipelineNotFoundError(f'stage run not found: {stage_run_id}')
            self._assert_lease(connection, str(row['run_id']), lease_token)
            connection.execute(
                "UPDATE pipeline_stage_runs SET status = 'completed', outputs_json = ?, "
                'finished_iso = ? WHERE id = ?',
                (_json(outputs), now, stage_run_id),
            )
            connection.executemany(
                'INSERT INTO pipeline_stage_artifacts('
                'stage_run_id, artifact_digest, role, workspace_relative_path, created_iso'
                ') VALUES (?, ?, ?, ?, ?)',
                [
                    (stage_run_id, digest, role, relative_path, now)
                    for digest, role, relative_path in artifacts
                ],
            )
            self._append_event(
                connection,
                str(row['run_id']),
                str(row['stage_id']),
                'stage_completed',
                {'attempt': int(row['attempt']), 'outputs': outputs},
                now,
            )

    def fail_stage(
        self, stage_run_id: int, error: dict[str, Any], *, lease_token: str
    ) -> None:
        now = _now()
        with self.database.transaction() as connection:
            row = connection.execute(
                'SELECT run_id, stage_id, attempt FROM pipeline_stage_runs WHERE id = ?',
                (stage_run_id,),
            ).fetchone()
            if row is None:
                raise PipelineNotFoundError(f'stage run not found: {stage_run_id}')
            self._assert_lease(connection, str(row['run_id']), lease_token)
            connection.execute(
                "UPDATE pipeline_stage_runs SET status = 'failed', error_json = ?, "
                'finished_iso = ? WHERE id = ?',
                (_json(error), now, stage_run_id),
            )
            self._append_event(
                connection,
                str(row['run_id']),
                str(row['stage_id']),
                'stage_failed',
                {'attempt': int(row['attempt']), 'error': error},
                now,
            )

    def block_stage(
        self, stage_run_id: int, error: dict[str, Any], *, lease_token: str
    ) -> None:
        """Persist an explicit policy block without classifying it as a failure."""
        now = _now()
        with self.database.transaction() as connection:
            row = connection.execute(
                'SELECT run_id, stage_id, attempt FROM pipeline_stage_runs WHERE id = ?',
                (stage_run_id,),
            ).fetchone()
            if row is None:
                raise PipelineNotFoundError(f'stage run not found: {stage_run_id}')
            self._assert_lease(connection, str(row['run_id']), lease_token)
            connection.execute(
                "UPDATE pipeline_stage_runs SET status = 'blocked', error_json = ?, "
                'finished_iso = ? WHERE id = ?',
                (_json(error), now, stage_run_id),
            )
            self._append_event(
                connection,
                str(row['run_id']),
                str(row['stage_id']),
                'stage_blocked',
                {'attempt': int(row['attempt']), 'error': error},
                now,
            )

    def cancel_stage(
        self, stage_run_id: int, error: dict[str, Any], lease_token: str
    ) -> None:
        """Persist a cooperatively cancelled stage without mislabeling it failed."""
        now = _now()
        with self.database.transaction() as connection:
            row = connection.execute(
                'SELECT run_id, stage_id, attempt FROM pipeline_stage_runs WHERE id = ?',
                (stage_run_id,),
            ).fetchone()
            if row is None:
                raise PipelineNotFoundError(f'stage run not found: {stage_run_id}')
            self._assert_lease(connection, str(row['run_id']), lease_token)
            connection.execute(
                "UPDATE pipeline_stage_runs SET status = 'cancelled', error_json = ?, "
                'finished_iso = ? WHERE id = ?',
                (_json(error), now, stage_run_id),
            )
            self._append_event(
                connection,
                str(row['run_id']),
                str(row['stage_id']),
                'stage_cancelled',
                {'attempt': int(row['attempt']), 'error': error},
                now,
            )

    def completed_outputs(self, run_id: str) -> dict[str, dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT stage_id, outputs_json FROM pipeline_stage_runs WHERE run_id = ? "
                "AND status = 'completed' ORDER BY id",
                (run_id,),
            ).fetchall()
        return {
            str(row['stage_id']): cast(dict[str, Any], json.loads(str(row['outputs_json'])))
            for row in rows
        }

    def artifact_usage(self, run_id: str) -> int:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT COALESCE(SUM(artifacts.size_bytes), 0) AS bytes '
                'FROM pipeline_stage_artifacts '
                'JOIN pipeline_stage_runs '
                'ON pipeline_stage_runs.id = pipeline_stage_artifacts.stage_run_id '
                'JOIN artifacts '
                'ON artifacts.digest = pipeline_stage_artifacts.artifact_digest '
                'WHERE pipeline_stage_runs.run_id = ?',
                (run_id,),
            ).fetchone()
        return int(row['bytes']) if row is not None else 0

    def events(self, run_id: str, *, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        self.get_run(run_id, include_stages=False)
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT sequence, run_id, stage_id, event_type, payload_json, created_iso '
                'FROM pipeline_events WHERE run_id = ? AND sequence > ? '
                'ORDER BY sequence LIMIT ?',
                (run_id, after, limit),
            ).fetchall()
        return [
            {
                'sequence': int(row['sequence']),
                'run_id': str(row['run_id']),
                'stage_id': row['stage_id'],
                'type': str(row['event_type']),
                'payload': json.loads(str(row['payload_json'])),
                'created_iso': str(row['created_iso']),
            }
            for row in rows
        ]

    def mark_rolled_back(self, run_id: str) -> None:
        now = _now()
        with self.database.transaction() as connection:
            cursor = connection.execute(
                "UPDATE pipeline_runs SET status = 'cancelled', rolled_back_iso = ?, "
                'updated_iso = ?, finished_iso = COALESCE(finished_iso, ?), '
                'lease_token = NULL, lease_started_iso = NULL, lease_heartbeat_iso = NULL, '
                'lease_expires_iso = NULL WHERE run_id = ?',
                (now, now, now, run_id),
            )
            if cursor.rowcount == 0:
                raise PipelineNotFoundError(f'pipeline run not found: {run_id}')
            self._append_event(
                connection,
                run_id,
                None,
                'run_rolled_back',
                {'logical': True, 'artifacts_preserved': True},
                now,
            )

    def recover_orphans(self) -> list[str]:
        """Pause only runs whose execution lease is absent or actually expired."""
        now = _now()
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT run_id FROM pipeline_runs WHERE status IN ('running', 'retrying') "
                'AND (lease_token IS NULL OR lease_expires_iso IS NULL OR lease_expires_iso <= ?) '
                'ORDER BY created_iso, run_id',
                (now,),
            ).fetchall()
            run_ids = [str(row['run_id']) for row in rows]
            if not run_ids:
                return []
            placeholders = ','.join('?' for _ in run_ids)
            connection.execute(
                "UPDATE pipeline_stage_runs SET status = 'failed', finished_iso = ?, "
                f"error_json = ? WHERE status = 'running' AND run_id IN ({placeholders})",
                (
                    now,
                    _json({'code': 'orphaned', 'message': 'execution lease expired'}),
                    *run_ids,
                ),
            )
            connection.execute(
                f"UPDATE pipeline_runs SET status = 'paused', pause_requested = 1, "
                f"lease_token = NULL, lease_started_iso = NULL, lease_heartbeat_iso = NULL, "
                f"lease_expires_iso = NULL, updated_iso = ? "
                f"WHERE run_id IN ({placeholders})",
                (now, *run_ids),
            )
            for run_id in run_ids:
                self._append_event(
                    connection,
                    run_id,
                    None,
                    'run_recovered',
                    {'status': 'paused', 'reason': 'execution lease expired'},
                    now,
                )
        return run_ids

    def queued_runs(self) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM pipeline_runs WHERE status = 'queued' "
                'ORDER BY priority DESC, created_iso'
            ).fetchall()
        return [self._decode_run(row) for row in rows]
