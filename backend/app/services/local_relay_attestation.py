"""Read-only verification of durable human approvals issued through Local Relay."""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from app.domain.apparel import (
    ApparelAttestationRejectedError,
    ApparelAttestationUnavailableError,
)
from app.persistence.paths import project_root
from app.services.security import SecurityPrincipal

_PROVIDER = 'local_relay'
_AUTHENTICATION_METHOD = 'local_relay_approval'
_ASSURANCE_LEVEL: Literal['verified'] = 'verified'
_HUMAN_ROLE = 'apparel_human_approver'
_SAFE_LABEL = re.compile(r'[^a-z0-9._-]+')


@dataclass(frozen=True)
class VerifiedRelayAttestation:
    principal: SecurityPrincipal
    provider: str
    relay_run_id: str
    relay_approval_id: str
    action: str
    decided_by: str
    decided_at: str
    requested_by: str
    relay_workspace_root: str

    @property
    def evidence(self) -> dict[str, str]:
        return {
            'provider': self.provider,
            'relay_run_id': self.relay_run_id,
            'relay_approval_id': self.relay_approval_id,
            'action': self.action,
            'decided_by': self.decided_by,
            'decided_at': self.decided_at,
            'requested_by': self.requested_by,
            'relay_workspace_root': self.relay_workspace_root,
            'authentication_method': self.principal.authentication_method,
            'assurance_level': self.principal.assurance_level,
        }


def _parse_utc(value: object, label: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ApparelAttestationRejectedError(f'Local Relay receipt has no valid {label}')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ApparelAttestationRejectedError(
            f'Local Relay receipt has an invalid {label}'
        ) from exc
    if parsed.tzinfo is None:
        raise ApparelAttestationRejectedError(
            f'Local Relay receipt {label} must be timezone-aware'
        )
    return parsed.astimezone(timezone.utc)


def _normalized_path(value: str | Path) -> str:
    return os.path.normcase(str(Path(value).expanduser().resolve()))


def _relay_database_path() -> Path:
    configured = os.getenv('FORJA_LOCAL_RELAY_DB', '').strip()
    if not configured:
        raise ApparelAttestationUnavailableError(
            'human approvals are disabled until FORJA_LOCAL_RELAY_DB is configured'
        )
    path = Path(configured).expanduser().resolve()
    if not path.is_file():
        raise ApparelAttestationUnavailableError(
            'the configured Local Relay database is unavailable'
        )
    return path


def _expected_workspace_root() -> str:
    configured = os.getenv('FORJA_LOCAL_RELAY_WORKSPACE_ROOT', '').strip()
    return _normalized_path(configured or project_root())


def _allowed_deciders() -> set[str]:
    raw = os.getenv('FORJA_LOCAL_RELAY_HUMAN_DECIDERS', 'user')
    values = {item.strip().casefold() for item in raw.split(',') if item.strip()}
    if not values:
        raise ApparelAttestationUnavailableError(
            'FORJA_LOCAL_RELAY_HUMAN_DECIDERS must contain at least one human identity'
        )
    return values


def _principal_id(decided_by: str) -> str:
    normalized = _SAFE_LABEL.sub('-', decided_by.strip().casefold()).strip('-')
    if not normalized:
        raise ApparelAttestationRejectedError(
            'Local Relay receipt does not identify a human decision maker'
        )
    return f'human:local-relay:{normalized}'


def _read_receipt(database_path: Path, relay_run_id: str, relay_approval_id: str) -> dict[str, Any]:
    uri = f'{database_path.as_uri()}?mode=ro'
    try:
        with sqlite3.connect(uri, uri=True, timeout=3.0) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute('PRAGMA query_only = ON')
            version = connection.execute(
                'SELECT COALESCE(MAX(version), 0) FROM schema_migrations'
            ).fetchone()
            if version is None or int(version[0]) < 2:
                raise ApparelAttestationUnavailableError(
                    'the configured Local Relay database does not support approvals'
                )
            row = connection.execute(
                'SELECT a.*, r.workspace_root AS relay_workspace_root '
                'FROM approvals AS a JOIN runs AS r ON r.run_id = a.run_id '
                'WHERE a.approval_id = ? AND a.run_id = ?',
                (relay_approval_id, relay_run_id),
            ).fetchone()
    except ApparelAttestationUnavailableError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise ApparelAttestationUnavailableError(
            'the Local Relay approval journal could not be verified safely'
        ) from exc
    if row is None:
        raise ApparelAttestationRejectedError(
            'Local Relay approval was not found in the configured journal'
        )
    return dict(row)


def verify_local_relay_attestation(
    *,
    challenge: Mapping[str, Any],
    relay_run_id: str,
    relay_approval_id: str,
    now: datetime | None = None,
) -> VerifiedRelayAttestation:
    """Verify one exact, current, explicitly human-approved Relay receipt."""

    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    challenge_expires = _parse_utc(challenge.get('expires_iso'), 'challenge expires_iso')
    if challenge.get('consumed_iso') is not None:
        raise ApparelAttestationRejectedError('the human approval challenge was already consumed')
    if challenge_expires <= current:
        raise ApparelAttestationRejectedError('the human approval challenge expired')

    row = _read_receipt(_relay_database_path(), relay_run_id, relay_approval_id)
    if str(row.get('status')) != 'approved':
        raise ApparelAttestationRejectedError(
            'Local Relay approval is not in the approved state'
        )
    if str(row.get('risk')) != 'privileged':
        raise ApparelAttestationRejectedError(
            'Local Relay approval does not carry the required privileged risk class'
        )
    for field in ('action', 'reason', 'requested_by'):
        if str(row.get(field)) != str(challenge.get(field)):
            raise ApparelAttestationRejectedError(
                f'Local Relay approval {field} does not match the Forja challenge'
            )

    relay_workspace_root = str(row.get('relay_workspace_root') or '')
    if _normalized_path(relay_workspace_root) != _expected_workspace_root():
        raise ApparelAttestationRejectedError(
            'Local Relay approval belongs to a different workspace'
        )

    requested_at = _parse_utc(row.get('requested_at'), 'requested_at')
    decided_at = _parse_utc(row.get('decided_at'), 'decided_at')
    relay_expires = _parse_utc(row.get('expires_at'), 'expires_at')
    challenge_created = _parse_utc(challenge.get('created_iso'), 'challenge created_iso')
    if requested_at < challenge_created:
        raise ApparelAttestationRejectedError(
            'Local Relay approval predates the Forja challenge'
        )
    if decided_at < requested_at:
        raise ApparelAttestationRejectedError(
            'Local Relay approval has an invalid decision chronology'
        )
    if decided_at > challenge_expires:
        raise ApparelAttestationRejectedError(
            'Local Relay approval was decided after the Forja challenge expired'
        )
    if relay_expires <= current:
        raise ApparelAttestationRejectedError('Local Relay approval expired')

    decided_by = str(row.get('decided_by') or '').strip()
    if decided_by.casefold() not in _allowed_deciders():
        raise ApparelAttestationRejectedError(
            'Local Relay approval was not decided by an allowed human identity'
        )
    principal = SecurityPrincipal(
        principal_id=_principal_id(decided_by),
        principal_type='human',
        roles=frozenset({_HUMAN_ROLE}),
        authentication_method=_AUTHENTICATION_METHOD,
        assurance_level=_ASSURANCE_LEVEL,
    )
    return VerifiedRelayAttestation(
        principal=principal,
        provider=_PROVIDER,
        relay_run_id=relay_run_id,
        relay_approval_id=relay_approval_id,
        action=str(row['action']),
        decided_by=decided_by,
        decided_at=str(row['decided_at']),
        requested_by=str(row['requested_by']),
        relay_workspace_root=relay_workspace_root,
    )
