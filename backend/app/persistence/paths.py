"""Canonical persistence paths."""

from __future__ import annotations

import os
from pathlib import Path


def project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def database_path(legacy_path: Path | None = None) -> Path:
    """Resolve the SQLite database, preserving test/path isolation.

    ``FORJA_DB_PATH`` is authoritative. Otherwise a legacy JSON path places
    the database beside that file, so historical monkeypatch points keep tests
    and portable installations isolated.
    """
    configured = os.getenv('FORJA_DB_PATH')
    if configured:
        return Path(configured).expanduser()
    if legacy_path is not None:
        return legacy_path.parent / 'forja.sqlite3'
    return project_root() / 'data' / 'forja.sqlite3'


def artifact_root(db_path: Path | None = None) -> Path:
    configured = os.getenv('FORJA_ARTIFACTS_DIR')
    if configured:
        return Path(configured).expanduser()
    resolved_db = db_path or database_path()
    return resolved_db.parent / 'artifacts'


def workspace_root() -> Path:
    configured = os.getenv('FORJA_WORKSPACES_DIR')
    if configured:
        return Path(configured).expanduser()
    return project_root() / 'data' / 'workspaces'
