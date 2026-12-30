from __future__ import annotations

from fastapi.testclient import TestClient

from app.services import security as security_service
from app.services import agent_auth
from app.services.security import (
    authorize_mutation,
    get_security_config,
    host_allowed,
    origin_allowed,
)


def test_default_security_is_explicit_local_and_never_uses_wildcards(monkeypatch) -> None:
    for name in (
        'FORJA_SECURITY_MODE',
        'FORJA_ALLOWED_ORIGINS',
        'FORJA_ALLOWED_HOSTS',
        'FORJA_TRUSTED_PROXIES',
        'FORJA_MAX_JSON_BYTES',
        'FORJA_MAX_UPLOAD_BYTES',
    ):
        monkeypatch.delenv(name, raising=False)

    config = get_security_config()

    assert config.mode == 'local'
    assert config.valid is True
    assert '*' not in config.allowed_origins
    assert '*' not in config.allowed_hosts
    assert config.max_json_bytes == 2 * 1024 * 1024
    assert config.max_upload_bytes == 132 * 1024 * 1024
    assert config.trusted_proxies == ()
    assert host_allowed('localhost:8000', config) is True
    assert host_allowed('forja.invalid', config) is False
    assert origin_allowed('http://localhost:5173', config) is True
    assert origin_allowed('https://attacker.invalid', config) is False
    assert origin_allowed('null', config) is False


def test_local_mode_allows_loopback_and_rejects_remote_mutations(monkeypatch) -> None:
    monkeypatch.setenv('FORJA_SECURITY_MODE', 'local')

    local = authorize_mutation('POST', '127.0.0.1', {})
    remote = authorize_mutation('DELETE', '192.0.2.10', {})

    assert local.allowed is True
    assert local.actor == 'local:loopback'
    assert local.principal.principal_type == 'service'
    assert local.principal.assurance_level == 'transport'
    assert 'apparel_human_approver' not in local.principal.roles
    assert remote.allowed is False
    assert remote.status_code == 403


def test_local_mode_accepts_only_the_configured_immediate_proxy(monkeypatch) -> None:
    monkeypatch.setenv('FORJA_SECURITY_MODE', 'local')
    monkeypatch.setenv('FORJA_TRUSTED_PROXIES', 'frontend')
    monkeypatch.setattr(
        security_service.socket,
        'getaddrinfo',
        lambda *_args, **_kwargs: [(2, 1, 6, '', ('198.51.100.3', 0))],
    )

    trusted = authorize_mutation('POST', '198.51.100.3', {})
    untrusted = authorize_mutation('POST', '198.51.100.4', {'x-forwarded-for': '127.0.0.1'})

    assert trusted.allowed is True
    assert trusted.actor == 'local:proxy:frontend'
    assert trusted.principal.principal_type == 'service'
    assert trusted.principal.authentication_method == 'trusted_proxy'
    assert trusted.principal.assurance_level == 'transport'
    assert 'apparel_human_approver' not in trusted.principal.roles
    assert untrusted.allowed is False


def test_lan_mode_is_fail_closed_and_accepts_shared_token(monkeypatch) -> None:
    monkeypatch.setenv('FORJA_SECURITY_MODE', 'lan')
    monkeypatch.setattr(agent_auth, 'get_agent_token', lambda: None)
    unconfigured = authorize_mutation('POST', '192.0.2.10', {})
    assert unconfigured.status_code == 503

    monkeypatch.setattr(agent_auth, 'get_agent_token', lambda: 'r7-secret')
    missing = authorize_mutation('POST', '192.0.2.10', {})
    valid = authorize_mutation(
        'POST', '192.0.2.10', {'authorization': 'Bearer r7-secret'}
    )
    assert missing.status_code == 401
    assert missing.challenge is True
    assert valid.allowed is True
    assert valid.actor == 'lan:token'
    assert valid.principal.principal_type == 'service'
    assert valid.principal.authentication_method == 'bearer_token'
    assert valid.principal.assurance_level == 'transport'
    assert 'apparel_human_approver' not in valid.principal.roles


def test_status_is_public_sanitized_and_sets_security_headers(client: TestClient) -> None:
    response = client.get('/api/v1/security/status', headers={'X-Request-ID': 'r7-check'})

    assert response.status_code == 200
    body = response.json()
    assert body['mode'] == 'local'
    assert 'token' not in body
    assert body['mutation_auth_required'] is False
    assert 'En modo local, solo puedes hacer cambios desde este equipo.' in body['recommendations']
    assert response.headers['x-request-id'] == 'r7-check'
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['referrer-policy'] == 'no-referrer'


def test_mutation_is_audited_without_request_body(client: TestClient) -> None:
    updated = client.put(
        '/api/v1/settings',
        json={'vram_tier': '8gb'},
        headers={'X-Request-ID': 'settings-r7'},
    )
    assert updated.status_code == 200

    audit = client.get('/api/v1/security/audit?limit=10')
    assert audit.status_code == 200
    event = next(item for item in audit.json() if item['request_id'] == 'settings-r7')
    assert event['event_type'] == 'http.mutation'
    assert event['actor'] == 'local:loopback'
    assert event['action'] == 'PUT'
    assert event['target'] == '/api/v1/settings'
    assert event['outcome'] == 'succeeded'
    assert event['details'] == {'status_code': 200, 'security_mode': 'local'}


def test_lan_mutation_and_audit_read_require_token(monkeypatch, client: TestClient) -> None:
    monkeypatch.setenv('FORJA_SECURITY_MODE', 'lan')
    monkeypatch.setattr(agent_auth, 'get_agent_token', lambda: 'r7-secret')

    denied = client.put('/api/v1/settings', json={'vram_tier': '8gb'})
    assert denied.status_code == 401
    assert denied.headers['www-authenticate'] == 'Bearer'

    authorized = client.put(
        '/api/v1/settings',
        json={'vram_tier': '8gb'},
        headers={'Authorization': 'Bearer r7-secret'},
    )
    assert authorized.status_code == 200
    assert client.get('/api/v1/security/audit').status_code == 401
    audit = client.get(
        '/api/v1/security/audit', headers={'X-Forja-Token': 'r7-secret'}
    )
    assert audit.status_code == 200
    assert {event['outcome'] for event in audit.json()} >= {'denied', 'succeeded'}


def test_json_body_limit_and_compressed_body_fail_closed(monkeypatch, client: TestClient) -> None:
    monkeypatch.setenv('FORJA_MAX_JSON_BYTES', str(64 * 1024))
    oversized = client.post(
        '/api/v1/styles',
        content='x' * (65 * 1024),
        headers={'Content-Type': 'application/json'},
    )
    assert oversized.status_code == 413

    compressed = client.post(
        '/api/v1/styles',
        content=b'compressed',
        headers={'Content-Type': 'application/json', 'Content-Encoding': 'gzip'},
    )
    assert compressed.status_code == 415


def test_cors_preflight_only_accepts_configured_origin(client: TestClient) -> None:
    allowed = client.options(
        '/api/v1/settings',
        headers={
            'Origin': 'http://localhost:5173',
            'Access-Control-Request-Method': 'PUT',
            'Access-Control-Request-Headers': 'authorization,content-type',
        },
    )
    denied = client.options(
        '/api/v1/settings',
        headers={
            'Origin': 'https://attacker.invalid',
            'Access-Control-Request-Method': 'PUT',
        },
    )

    assert allowed.status_code == 200
    assert allowed.headers['access-control-allow-origin'] == 'http://localhost:5173'
    assert denied.status_code == 400
    assert 'access-control-allow-origin' not in denied.headers


def test_browser_mutation_requires_an_allowed_origin_when_origin_is_present(
    client: TestClient,
) -> None:
    denied = client.put(
        '/api/v1/settings',
        json={'vram_tier': '8gb'},
        headers={'Origin': 'https://attacker.invalid'},
    )
    allowed = client.put(
        '/api/v1/settings',
        json={'vram_tier': '8gb'},
        headers={'Origin': 'http://localhost:5173'},
    )
    non_browser = client.put('/api/v1/settings', json={'vram_tier': '8gb'})

    assert denied.status_code == 403
    assert denied.json()['detail'] == 'Origin no permitido para una mutación.'
    assert allowed.status_code == 200
    assert non_browser.status_code == 200
