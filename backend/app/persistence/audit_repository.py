"""Append-only security and mutation audit journal."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.domain.redaction import redact_sensitive
from app.persistence.database import Database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AuditRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def record(
        self,
        *,
        event_type: str,
        actor: str,
        action: str,
        target: str,
        outcome: str,
        request_id: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if outcome not in {'succeeded', 'failed', 'denied'}:
            raise ValueError(f'unsupported audit outcome: {outcome}')
        event = {
            'event_id': uuid4().hex,
            'event_type': event_type.strip(),
            'actor': actor.strip() or 'unknown',
            'action': action.strip(),
            'target': target.strip(),
            'outcome': outcome,
            'request_id': request_id.strip(),
            'details': redact_sensitive(details or {}),
            'created_iso': _now(),
        }
        payload = json.dumps(event['details'], ensure_ascii=False, allow_nan=False)
        with self.database.transaction() as connection:
            connection.execute(
                'INSERT INTO security_audit_events('
                'event_id, event_type, actor, action, target, outcome, request_id, '
                'details_json, created_iso) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    event['event_id'],
                    event['event_type'],
                    event['actor'],
                    event['action'],
                    event['target'],
                    event['outcome'],
                    event['request_id'],
                    payload,
                    event['created_iso'],
                ),
            )
        return event

    def list_events(
        self,
        *,
        limit: int = 100,
        event_type: str | None = None,
        outcome: str | None = None,
    ) -> list[dict[str, Any]]:
        query = 'SELECT * FROM security_audit_events'
        clauses: list[str] = []
        parameters: list[Any] = []
        if event_type:
            clauses.append('event_type = ?')
            parameters.append(event_type)
        if outcome:
            clauses.append('outcome = ?')
            parameters.append(outcome)
        if clauses:
            query += ' WHERE ' + ' AND '.join(clauses)
        query += ' ORDER BY created_iso DESC, event_id DESC LIMIT ?'
        parameters.append(max(1, min(limit, 500)))
        with self.database.connect() as connection:
            rows = connection.execute(query, tuple(parameters)).fetchall()
        events: list[dict[str, Any]] = []
        for row in rows:
            event = dict(row)
            event['details'] = json.loads(str(event.pop('details_json')))
            events.append(event)
        return events

    def summary(self) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT COUNT(*) AS events, '
                "SUM(CASE WHEN outcome = 'denied' THEN 1 ELSE 0 END) AS denied, "
                'MAX(created_iso) AS latest_event_iso FROM security_audit_events'
            ).fetchone()
        return {
            'events': int(row['events'] or 0) if row is not None else 0,
            'denied': int(row['denied'] or 0) if row is not None else 0,
            'latest_event_iso': row['latest_event_iso'] if row is not None else None,
        }
