"""Shared credential redaction for persisted requests, evidence, and manifests."""

from __future__ import annotations

import re
from typing import Any

_SENSITIVE_KEY = re.compile(
    r'(?:authorization|api[_-]?key|token|secret|password|passwd|cookie|credential)',
    re.IGNORECASE,
)
_BEARER = re.compile(r'(?i)\bbearer\s+[^\s,;]+')
_SENSITIVE_ASSIGNMENT = re.compile(
    r'(?i)\b(authorization|api[_-]?key|token|secret|password|passwd|cookie|credential)'
    r'(\s*[:=]\s*)[^\s,;]+'
)
_KNOWN_TOKEN = re.compile(
    r'(?<![A-Za-z0-9_])(?:github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{30,}'
    r'|sk-(?:proj-)?[A-Za-z0-9_-]{20,})(?![A-Za-z0-9_])'
)


def _redact_text(value: str) -> str:
    value = _BEARER.sub('Bearer [REDACTED]', value)
    value = _SENSITIVE_ASSIGNMENT.sub(r'\1\2[REDACTED]', value)
    return _KNOWN_TOKEN.sub('[REDACTED]', value)


def redact_sensitive(value: Any) -> Any:
    """Return a JSON-safe structure without credential values."""
    if isinstance(value, dict):
        return {
            str(key): '[REDACTED]' if _SENSITIVE_KEY.search(str(key)) else redact_sensitive(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)
