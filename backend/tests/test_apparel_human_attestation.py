from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.application.apparel.operators import sha256_file
from app.application.apparel.recipe import apparel_v1_recipe
from app.services import agent_auth

_RELAY_RUN_ID = 'relay_1111111111111111'
_RELAY_APPROVAL_ID = 'approval_1111111111111111'


def _spec(source_digest: str) -> dict[str, Any]:
    return {
        'project_id': 'studio',
        'collection_id': 'ANI-SKY-01',
        'design_id': 'SKY-004',
        'version': 1,
        'name': 'ASHEN HEIR',
        'approved_source_sha256': source_digest,
        'canvas': {
            'width_px': 240,
            'height_px': 300,
            'dpi': 100,
            'maximum_dimension_cm': 7.62,
            'artwork_maximum_cm': 6.0,
        },
        'colorways': ['light_garment', 'dark_garment'],
        'print_methods': ['DTG', 'DTF'],
        'gate_status': {},
    }


def _prepare_design(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    source = tmp_path / 'source.png'
    Image.new('RGBA', (2, 2), 'black').save(source)
    digest = sha256_file(source)
    assert client.post(
        '/api/v1/atelier/projects',
        json={'project_id': 'studio', 'name': 'PROMETEO × Brier Goods'},
    ).status_code == 201
    assert client.post(
        '/api/v1/atelier/collections',
        json={
            'project_id': 'studio',
            'collection_id': 'ANI-SKY-01',
            'name': 'Sky Atlas',
        },
    ).status_code == 201
    assert client.post(
        '/api/v1/atelier/designs', json={'spec': _spec(digest)}
    ).status_code == 201
    uploaded = client.post(
        '/api/v1/atelier/uploads',
        data={
            'project_id': 'studio',
            'design_id': 'SKY-004',
            'role': 'approved_source',
        },
        files={'asset': ('source.png', source.read_bytes(), 'image/png')},
    )
    assert uploaded.status_code == 201

    from app.routers import apparel as apparel_router

    run, _ = apparel_router.runtime.engine.create_run(
        apparel_v1_recipe(), {'apparel_spec': _spec(digest)}
    )
    return {
        'project_id': 'studio',
        'design_id': 'SKY-004',
        'design_version': 1,
        'decision': 'approved',
        'artifact_digest': digest,
        'comment': 'Exact human review',
        'pipeline_run_id': run['run_id'],
    }


def _create_challenge(
    client: TestClient,
    decision: dict[str, Any],
    gate_name: str = 'reviewer_art_approved',
) -> dict[str, Any]:
    response = client.post(
        '/api/v1/atelier/approvals/human/challenges',
        json={**decision, 'gate_name': gate_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_relay_database(path: Path, workspace_root: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );
            INSERT INTO schema_migrations(version, name, applied_at)
            VALUES (5, 'test', '2026-08-09T00:00:00+00:00');
            CREATE TABLE runs (
                run_id TEXT PRIMARY KEY,
                workspace_root TEXT NOT NULL
            );
            CREATE TABLE approvals (
                approval_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                action TEXT NOT NULL,
                risk TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL,
                requested_by TEXT NOT NULL,
                requested_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                decided_by TEXT,
                decided_at TEXT,
                decision_note TEXT NOT NULL DEFAULT ''
            );
            """
        )
        connection.execute(
            'INSERT INTO runs(run_id, workspace_root) VALUES (?, ?)',
            (_RELAY_RUN_ID, str(workspace_root)),
        )


def _insert_relay_approval(
    path: Path,
    challenge: dict[str, Any],
    *,
    approval_id: str = _RELAY_APPROVAL_ID,
    action: str | None = None,
    risk: str = 'privileged',
    reason: str | None = None,
    status: str = 'approved',
    requested_by: str | None = None,
    decided_by: str = 'user',
    expires_at: datetime | None = None,
) -> None:
    created = datetime.fromisoformat(str(challenge['created_iso']))
    requested_at = created + timedelta(seconds=1)
    decided_at = requested_at + timedelta(seconds=1)
    expiry = expires_at or created + timedelta(minutes=10)
    with sqlite3.connect(path) as connection:
        connection.execute(
            'INSERT INTO approvals('
            'approval_id, run_id, action, risk, reason, status, requested_by, '
            'requested_at, expires_at, decided_by, decided_at, decision_note'
            ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                approval_id,
                _RELAY_RUN_ID,
                action or challenge['relay_request']['action'],
                risk,
                reason or challenge['relay_request']['reason'],
                status,
                requested_by or challenge['relay_request']['requested_by'],
                requested_at.isoformat(),
                expiry.isoformat(),
                decided_by,
                decided_at.isoformat(),
                'Explicit human decision surfaced by the MCP host.',
            ),
        )


def _configure_relay(
    monkeypatch: pytest.MonkeyPatch,
    database: Path,
    expected_workspace: Path,
) -> None:
    monkeypatch.setenv('FORJA_LOCAL_RELAY_DB', str(database))
    monkeypatch.setenv('FORJA_LOCAL_RELAY_WORKSPACE_ROOT', str(expected_workspace))
    monkeypatch.setenv('FORJA_LOCAL_RELAY_HUMAN_DECIDERS', 'user')


def _attested(decision: dict[str, Any], challenge: dict[str, Any]) -> dict[str, Any]:
    return {
        **decision,
        'attestation': {
            'provider': 'local_relay',
            'challenge_id': challenge['challenge_id'],
            'relay_run_id': _RELAY_RUN_ID,
            'relay_approval_id': _RELAY_APPROVAL_ID,
        },
    }


def test_exact_local_relay_receipt_creates_verified_human_decision_once(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _prepare_design(client, tmp_path)
    assert client.post('/api/v1/atelier/approvals/art', json=decision).status_code == 422
    challenge = _create_challenge(client, decision)
    expected_workspace = tmp_path / 'forja-workspace'
    expected_workspace.mkdir()
    relay_database = tmp_path / 'relay.sqlite3'
    _create_relay_database(relay_database, expected_workspace)
    _insert_relay_approval(relay_database, challenge)
    _configure_relay(monkeypatch, relay_database, expected_workspace)

    approved = client.post(
        '/api/v1/atelier/approvals/art', json=_attested(decision, challenge)
    )
    replay = client.post(
        '/api/v1/atelier/approvals/art', json=_attested(decision, challenge)
    )
    readiness = client.get('/api/v1/atelier/designs/studio/SKY-004/readiness')

    assert approved.status_code == 201, approved.text
    body = approved.json()
    assert body['actor_id'] == 'human:local-relay:user'
    assert body['actor_type'] == 'human'
    assert body['assurance_level'] == 'verified'
    assert body['authentication_method'] == 'local_relay_approval'
    assert body['attestation_provider'] == 'local_relay'
    assert body['attestation_id'] == _RELAY_APPROVAL_ID
    assert body['decision_id'] == _RELAY_APPROVAL_ID
    assert body['evidence']['transport_principal']['principal_type'] == 'service'
    assert body['evidence']['human_principal']['principal_type'] == 'human'
    assert body['pipeline']['gate_status']['reviewer_art_approved'] is True
    assert replay.status_code == 403
    assert readiness.json()['gate_status']['reviewer_art_approved'] is True

    from app.routers import apparel as apparel_router

    assert apparel_router.runtime.repository.gate_status(
        str(decision['pipeline_run_id'])
    )['reviewer_art_approved'] is True
    with sqlite3.connect(tmp_path / 'forja.sqlite3') as connection:
        challenge_row = connection.execute(
            'SELECT consumed_iso, relay_run_id, relay_approval_id, approval_id '
            'FROM apparel_human_challenges WHERE challenge_id = ?',
            (challenge['challenge_id'],),
        ).fetchone()
    assert challenge_row is not None
    assert all(challenge_row)
    assert challenge_row[1:3] == (_RELAY_RUN_ID, _RELAY_APPROVAL_ID)


def test_loopback_and_lan_agent_token_do_not_become_human(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _prepare_design(client, tmp_path)
    local = client.post('/api/v1/atelier/approvals/art', json=decision)

    monkeypatch.setenv('FORJA_SECURITY_MODE', 'lan')
    monkeypatch.setattr(agent_auth, 'get_agent_token', lambda: 'agent-secret')
    lan = client.post(
        '/api/v1/atelier/approvals/art',
        json=decision,
        headers={'Authorization': 'Bearer agent-secret'},
    )

    assert local.status_code == 422
    assert lan.status_code == 422
    readiness = client.get(
        '/api/v1/atelier/designs/studio/SKY-004/readiness',
        headers={'Authorization': 'Bearer agent-secret'},
    )
    assert readiness.json()['gate_status'].get('reviewer_art_approved') is None


def test_human_endpoint_fails_closed_without_relay_journal(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _prepare_design(client, tmp_path)
    challenge = _create_challenge(client, decision)
    monkeypatch.delenv('FORJA_LOCAL_RELAY_DB', raising=False)

    response = client.post(
        '/api/v1/atelier/approvals/art', json=_attested(decision, challenge)
    )

    assert response.status_code == 503
    assert 'FORJA_LOCAL_RELAY_DB' in response.json()['detail']


@pytest.mark.parametrize(
    ('mutation', 'expected_fragment'),
    (
        ('action', 'action'),
        ('risk', 'risk class'),
        ('reason', 'reason'),
        ('requested_by', 'requested_by'),
        ('workspace', 'different workspace'),
        ('decider', 'human identity'),
        ('status', 'approved state'),
    ),
)
def test_relay_receipt_must_match_authority_and_workspace_exactly(
    mutation: str,
    expected_fragment: str,
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _prepare_design(client, tmp_path)
    challenge = _create_challenge(client, decision)
    expected_workspace = tmp_path / 'forja-workspace'
    relay_workspace = (
        tmp_path / 'other-workspace' if mutation == 'workspace' else expected_workspace
    )
    relay_workspace.mkdir()
    relay_database = tmp_path / 'relay.sqlite3'
    _create_relay_database(relay_database, relay_workspace)
    _insert_relay_approval(
        relay_database,
        challenge,
        action='forja:wrong' if mutation == 'action' else None,
        risk='credential' if mutation == 'risk' else 'privileged',
        reason='wrong reason' if mutation == 'reason' else None,
        requested_by='forja:other' if mutation == 'requested_by' else None,
        decided_by='service' if mutation == 'decider' else 'user',
        status='denied' if mutation == 'status' else 'approved',
    )
    _configure_relay(monkeypatch, relay_database, expected_workspace)

    response = client.post(
        '/api/v1/atelier/approvals/art', json=_attested(decision, challenge)
    )

    assert response.status_code == 403
    assert expected_fragment in response.json()['detail']
    readiness = client.get('/api/v1/atelier/designs/studio/SKY-004/readiness')
    assert readiness.json()['gate_status'].get('reviewer_art_approved') is None


def test_challenge_binds_gate_decision_version_sha_comment_and_run(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _prepare_design(client, tmp_path)
    challenge = _create_challenge(client, decision)
    expected_workspace = tmp_path / 'forja-workspace'
    expected_workspace.mkdir()
    relay_database = tmp_path / 'relay.sqlite3'
    _create_relay_database(relay_database, expected_workspace)
    _insert_relay_approval(relay_database, challenge)
    _configure_relay(monkeypatch, relay_database, expected_workspace)
    attested = _attested(decision, challenge)

    variants = (
        ('/api/v1/atelier/approvals/art', {**attested, 'decision': 'rejected'}),
        (
            '/api/v1/atelier/approvals/art',
            {**attested, 'artifact_digest': 'b' * 64},
        ),
        ('/api/v1/atelier/approvals/art', {**attested, 'comment': 'changed'}),
        (
            '/api/v1/atelier/approvals/art',
            {**attested, 'design_version': 2},
        ),
        ('/api/v1/atelier/approvals/direction', attested),
    )
    for path, payload in variants:
        response = client.post(path, json=payload)
        assert response.status_code == 409, (path, response.text)

    accepted = client.post('/api/v1/atelier/approvals/art', json=attested)
    assert accepted.status_code == 201, accepted.text


def test_expired_relay_receipt_is_rejected(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = _prepare_design(client, tmp_path)
    challenge = _create_challenge(client, decision)
    now = datetime.now(timezone.utc)
    challenge['created_iso'] = (now - timedelta(minutes=10)).isoformat()
    challenge['expires_iso'] = (now + timedelta(minutes=10)).isoformat()
    with sqlite3.connect(tmp_path / 'forja.sqlite3') as connection:
        connection.execute(
            'UPDATE apparel_human_challenges SET created_iso = ?, expires_iso = ? '
            'WHERE challenge_id = ?',
            (
                challenge['created_iso'],
                challenge['expires_iso'],
                challenge['challenge_id'],
            ),
        )
    expected_workspace = tmp_path / 'forja-workspace'
    expected_workspace.mkdir()
    relay_database = tmp_path / 'relay.sqlite3'
    _create_relay_database(relay_database, expected_workspace)
    _insert_relay_approval(
        relay_database,
        challenge,
        expires_at=now - timedelta(seconds=1),
    )
    _configure_relay(monkeypatch, relay_database, expected_workspace)

    response = client.post(
        '/api/v1/atelier/approvals/art', json=_attested(decision, challenge)
    )

    assert response.status_code == 403
    assert 'expired' in response.json()['detail']
