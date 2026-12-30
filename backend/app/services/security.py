"""Fail-closed local/LAN security policy and sanitized runtime status."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Literal

from app.services import agent_auth

SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
_REQUEST_ID = re.compile(r'^[A-Za-z0-9._-]{1,64}$')
_DEFAULT_ORIGINS = ('http://127.0.0.1:5173', 'http://localhost:5173')
_DEFAULT_HOSTS = ('127.0.0.1', 'localhost', '::1', 'testserver')
_TRUSTED_PROXY = re.compile(r'^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$')


@dataclass(frozen=True)
class SecurityConfig:
    mode: str
    valid: bool
    allowed_origins: tuple[str, ...]
    allowed_hosts: tuple[str, ...]
    trusted_proxies: tuple[str, ...]
    max_json_bytes: int
    max_upload_bytes: int
    token_configured: bool
    recommendations: tuple[str, ...]


@dataclass(frozen=True)
class SecurityPrincipal:
    principal_id: str
    principal_type: Literal['anonymous', 'service', 'human']
    roles: frozenset[str]
    authentication_method: str
    assurance_level: Literal['none', 'transport', 'verified']


@dataclass(frozen=True)
class SecurityDecision:
    allowed: bool
    status_code: int
    detail: str
    actor: str
    challenge: bool = False
    principal_type: Literal['anonymous', 'service', 'human'] = 'service'
    roles: frozenset[str] = frozenset({'forja_mutation'})
    authentication_method: str = 'transport'
    assurance_level: Literal['none', 'transport', 'verified'] = 'transport'

    @property
    def principal(self) -> SecurityPrincipal:
        return SecurityPrincipal(
            principal_id=self.actor,
            principal_type=self.principal_type,
            roles=self.roles,
            authentication_method=self.authentication_method,
            assurance_level=self.assurance_level,
        )


def _csv_env(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None:
        return default
    return tuple(dict.fromkeys(item.strip() for item in raw.split(',') if item.strip()))


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> tuple[int, bool]:
    raw = os.getenv(name)
    if raw is None:
        return default, True
    try:
        value = int(raw)
    except ValueError:
        return default, False
    return max(minimum, min(value, maximum)), minimum <= value <= maximum


def get_security_config() -> SecurityConfig:
    raw_mode = os.getenv('FORJA_SECURITY_MODE', 'local').strip().lower()
    valid_mode = raw_mode in {'local', 'lan'}
    mode = raw_mode if valid_mode else 'invalid'
    origins = _csv_env('FORJA_ALLOWED_ORIGINS', _DEFAULT_ORIGINS)
    hosts = _csv_env('FORJA_ALLOWED_HOSTS', _DEFAULT_HOSTS)
    trusted_proxies = _csv_env('FORJA_TRUSTED_PROXIES', ())
    max_json, valid_json = _bounded_int(
        'FORJA_MAX_JSON_BYTES', 2 * 1024 * 1024, 64 * 1024, 32 * 1024 * 1024
    )
    max_upload, valid_upload = _bounded_int(
        'FORJA_MAX_UPLOAD_BYTES', 132 * 1024 * 1024, 1024 * 1024, 512 * 1024 * 1024
    )
    recommendations: list[str] = []
    if not valid_mode:
        recommendations.append('FORJA_SECURITY_MODE debe ser local o lan.')
    if not origins or '*' in origins:
        recommendations.append('Configura una allowlist explícita en FORJA_ALLOWED_ORIGINS.')
    if not hosts or '*' in hosts:
        recommendations.append('Configura una allowlist explícita en FORJA_ALLOWED_HOSTS.')
    if not valid_json or not valid_upload:
        recommendations.append('Corrige los límites de cuerpo configurados por entorno.')
    valid_proxies = all(_TRUSTED_PROXY.fullmatch(item) for item in trusted_proxies)
    if not valid_proxies:
        recommendations.append('FORJA_TRUSTED_PROXIES contains an invalid proxy name.')
    token_configured = agent_auth.is_enabled()
    if mode == 'lan' and not token_configured:
        recommendations.append('Modo LAN bloqueado: configura FORJA_AGENT_TOKEN.')
    if mode == 'local':
        recommendations.append('En modo local, solo puedes hacer cambios desde este equipo.')
    return SecurityConfig(
        mode=mode,
        valid=valid_mode and bool(origins) and '*' not in origins and bool(hosts) and '*' not in hosts
        and valid_proxies and valid_json and valid_upload,
        allowed_origins=origins,
        allowed_hosts=hosts,
        trusted_proxies=trusted_proxies,
        max_json_bytes=max_json,
        max_upload_bytes=max_upload,
        token_configured=token_configured,
        recommendations=tuple(recommendations),
    )


def cors_origins() -> list[str]:
    config = get_security_config()
    return list(config.allowed_origins) if config.allowed_origins and '*' not in config.allowed_origins else []


def _normalized_host(host_header: str | None) -> str:
    value = (host_header or '').strip().lower()
    if value.startswith('['):
        closing = value.find(']')
        return value[1:closing] if closing > 0 else value
    if value.count(':') == 1:
        return value.rsplit(':', 1)[0]
    return value


def host_allowed(host_header: str | None, config: SecurityConfig | None = None) -> bool:
    host = _normalized_host(host_header)
    active = config or get_security_config()
    for candidate in active.allowed_hosts:
        allowed = candidate.strip().lower().strip('[]')
        if host == allowed:
            return True
        if allowed.startswith('*.') and host.endswith(allowed[1:]) and host != allowed[2:]:
            return True
    return False


def origin_allowed(
    origin_header: str | None, config: SecurityConfig | None = None
) -> bool:
    """Match a browser Origin against the explicit allowlist.

    Non-browser clients normally omit Origin and are handled by the transport
    boundary. Callers decide whether an absent Origin is acceptable.
    """
    if origin_header is None:
        return False
    origin = origin_header.strip().lower().rstrip('/')
    if not origin or origin == 'null':
        return False
    active = config or get_security_config()
    return any(
        origin == candidate.strip().lower().rstrip('/')
        for candidate in active.allowed_origins
    )


def is_loopback_client(host: str | None) -> bool:
    value = (host or '').strip().lower()
    if value in {'testclient', 'testserver', 'localhost'}:
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def trusted_proxy_actor(
    host: str | None, config: SecurityConfig | None = None
) -> str | None:
    """Identify an immediate proxy by address without trusting forwarded headers."""
    try:
        peer = ipaddress.ip_address((host or '').strip())
    except ValueError:
        return None
    active = config or get_security_config()
    for proxy in active.trusted_proxies:
        try:
            addresses = {
                ipaddress.ip_address(str(item[4][0]))
                for item in socket.getaddrinfo(proxy, None, type=socket.SOCK_STREAM)
            }
        except (OSError, ValueError):
            continue
        if peer in addresses:
            return f'local:proxy:{proxy.lower()}'
    return None


def presented_token(headers: Mapping[str, str]) -> str | None:
    authorization = headers.get('authorization')
    if authorization:
        parts = authorization.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == 'bearer':
            return parts[1].strip() or None
    raw = headers.get('x-forja-token')
    return raw.strip() if raw and raw.strip() else None


def authorize_mutation(
    method: str,
    client_host: str | None,
    headers: Mapping[str, str],
) -> SecurityDecision:
    if method.upper() in SAFE_METHODS:
        return SecurityDecision(
            True,
            200,
            'public read',
            'reader',
            principal_type='anonymous',
            roles=frozenset({'forja_read'}),
            authentication_method='public',
            assurance_level='none',
        )
    config = get_security_config()
    if not config.valid:
        return SecurityDecision(
            False,
            503,
            'Configuración de seguridad inválida; revisa /api/v1/security/status.',
            'anonymous',
            principal_type='anonymous',
            roles=frozenset(),
            authentication_method='none',
            assurance_level='none',
        )
    if config.mode == 'local':
        if is_loopback_client(client_host):
            return SecurityDecision(
                True,
                200,
                'trusted loopback',
                'local:loopback',
                principal_type='service',
                roles=frozenset({'forja_mutation'}),
                authentication_method='loopback',
                assurance_level='transport',
            )
        proxy_actor = trusted_proxy_actor(client_host, config)
        if proxy_actor is not None:
            return SecurityDecision(
                True,
                200,
                'trusted local reverse proxy',
                proxy_actor,
                principal_type='service',
                roles=frozenset({'forja_mutation'}),
                authentication_method='trusted_proxy',
                assurance_level='transport',
            )
        return SecurityDecision(
            False,
            403,
            'El modo local sólo permite mutaciones desde loopback; usa modo LAN con token.',
            'remote:denied',
            principal_type='anonymous',
            roles=frozenset(),
            authentication_method='none',
            assurance_level='none',
        )
    if not config.token_configured:
        return SecurityDecision(
            False,
            503,
            'Modo LAN bloqueado: configura FORJA_AGENT_TOKEN.',
            'lan:unconfigured',
            principal_type='anonymous',
            roles=frozenset(),
            authentication_method='none',
            assurance_level='none',
        )
    if not agent_auth.verify_token(presented_token(headers)):
        return SecurityDecision(
            False,
            401,
            'Token LAN inválido o ausente.',
            'lan:denied',
            challenge=True,
            principal_type='anonymous',
            roles=frozenset(),
            authentication_method='bearer_token',
            assurance_level='none',
        )
    return SecurityDecision(
        True,
        200,
        'authenticated LAN request',
        'lan:token',
        principal_type='service',
        roles=frozenset({'forja_mutation'}),
        authentication_method='bearer_token',
        assurance_level='transport',
    )


def valid_request_id(value: str | None) -> bool:
    return bool(value and _REQUEST_ID.fullmatch(value))


def public_status() -> dict[str, object]:
    config = get_security_config()
    payload = asdict(config)
    payload['allowed_origins'] = list(config.allowed_origins)
    payload['allowed_hosts'] = list(config.allowed_hosts)
    payload['recommendations'] = list(config.recommendations)
    payload['mutation_auth_required'] = config.mode == 'lan'
    payload['lan_ready'] = config.mode == 'lan' and config.valid and config.token_configured
    return payload
