"""Durable provider execution and artifact audit records."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.persistence.artifacts import ArtifactRecord
from app.persistence.database import Database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProviderExecutionRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def start(
        self,
        execution_id: str,
        *,
        provider_name: str,
        operation: str,
        request: dict[str, Any],
        workspace_rel: str,
    ) -> None:
        now = _now()
        with self.database.transaction() as connection:
            connection.execute(
                'INSERT INTO provider_executions('
                'execution_id, provider_name, operation, status, request_json, '
                'workspace_rel, created_iso, started_iso'
                ") VALUES (?, ?, ?, 'running', ?, ?, ?, ?)",
                (
                    execution_id,
                    provider_name,
                    operation,
                    json.dumps(request, ensure_ascii=False, allow_nan=False),
                    workspace_rel,
                    now,
                    now,
                ),
            )

    def complete(
        self,
        execution_id: str,
        *,
        response: dict[str, Any],
        external_id: str | None,
        artifacts: list[tuple[ArtifactRecord, str, str, dict[str, Any]]],
    ) -> None:
        now = _now()
        with self.database.transaction() as connection:
            connection.execute(
                "UPDATE provider_executions SET status = 'completed', response_json = ?, "
                'external_id = ?, finished_iso = ? WHERE execution_id = ?',
                (
                    json.dumps(response, ensure_ascii=False, allow_nan=False),
                    external_id,
                    now,
                    execution_id,
                ),
            )
            connection.executemany(
                'INSERT INTO provider_execution_artifacts('
                'execution_id, artifact_digest, role, workspace_relative_path, metadata_json'
                ') VALUES (?, ?, ?, ?, ?)',
                [
                    (
                        execution_id,
                        artifact.digest,
                        role,
                        relative_path,
                        json.dumps(metadata, ensure_ascii=False, allow_nan=False),
                    )
                    for artifact, role, relative_path, metadata in artifacts
                ],
            )

    def fail(self, execution_id: str, error: dict[str, Any]) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                "UPDATE provider_executions SET status = 'failed', error_json = ?, "
                'finished_iso = ? WHERE execution_id = ?',
                (
                    json.dumps(error, ensure_ascii=False, allow_nan=False),
                    _now(),
                    execution_id,
                ),
            )

    def recover_orphans(self) -> list[str]:
        """Fail executions left active by a stopped provider process."""
        now = _now()
        error = json.dumps(
            {'code': 'orphaned', 'message': 'provider process stopped before completion'},
            ensure_ascii=False,
            allow_nan=False,
        )
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT execution_id FROM provider_executions WHERE status = 'running' "
                'ORDER BY created_iso'
            ).fetchall()
            execution_ids = [str(row['execution_id']) for row in rows]
            if not execution_ids:
                return []
            placeholders = ','.join('?' for _ in execution_ids)
            connection.execute(
                f"UPDATE provider_executions SET status = 'failed', error_json = ?, "
                f"finished_iso = ? WHERE execution_id IN ({placeholders})",
                (error, now, *execution_ids),
            )
        return execution_ids

    @staticmethod
    def _decode(row: Any) -> dict[str, Any]:
        item = dict(row)
        item['request'] = json.loads(str(item.pop('request_json')))
        item['response'] = json.loads(str(item.pop('response_json')))
        raw_error = item.pop('error_json')
        item['error'] = None if raw_error is None else json.loads(str(raw_error))
        return item

    def get(self, execution_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT * FROM provider_executions WHERE execution_id = ?',
                (execution_id,),
            ).fetchone()
            artifacts = connection.execute(
                'SELECT artifact_digest, role, workspace_relative_path, metadata_json '
                'FROM provider_execution_artifacts WHERE execution_id = ? '
                'ORDER BY role, artifact_digest',
                (execution_id,),
            ).fetchall()
        if row is None:
            return None
        item = self._decode(row)
        item['artifacts'] = [
            {
                'digest': artifact['artifact_digest'],
                'role': artifact['role'],
                'workspace_relative_path': artifact['workspace_relative_path'],
                'metadata': json.loads(str(artifact['metadata_json'])),
            }
            for artifact in artifacts
        ]
        return item

    def list(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT * FROM provider_executions ORDER BY created_iso DESC LIMIT ?',
                (limit,),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def counts(self) -> dict[str, int]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT status, COUNT(*) AS count FROM provider_executions GROUP BY status'
            ).fetchall()
        return {str(row['status']): int(row['count']) for row in rows}
