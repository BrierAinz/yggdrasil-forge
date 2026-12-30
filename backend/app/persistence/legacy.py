"""Idempotent legacy JSON import and portable JSON mirror support."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from app.persistence.atomic import atomic_write_json
from app.persistence.database import Database

JsonValue = list[dict[str, Any]] | dict[str, Any]
ImportState = Literal['absent', 'invalid', 'unchanged', 'imported']


@dataclass(frozen=True)
class LegacyImportResult:
    state: ImportState
    value: JsonValue | None
    fingerprint: str | None = None
    backup_path: Path | None = None


def _fingerprint(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _backup_source(path: Path, source_kind: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    directory = path.parent / 'backups' / 'legacy'
    directory.mkdir(parents=True, exist_ok=True)
    safe_kind = ''.join(character for character in source_kind if character.isalnum() or character in '-_')
    destination = directory / f'{path.stem}-{safe_kind}-{stamp}{path.suffix}.bak'
    shutil.copy2(path, destination)
    return destination


def import_json_if_changed(
    database: Database,
    path: Path,
    source_kind: str,
    accept: Callable[[Any], JsonValue | None],
    persist: Callable[[JsonValue], None],
) -> LegacyImportResult:
    """Import a valid JSON source once per content hash.

    The source is copied before its first successful import. Invalid JSON is
    never recorded, allowing a corrected file to be retried later.
    """
    if not path.is_file():
        return LegacyImportResult('absent', None)
    try:
        content = path.read_bytes()
        raw = json.loads(content.decode('utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return LegacyImportResult('invalid', None)
    value = accept(raw)
    if value is None:
        return LegacyImportResult('invalid', None)

    fingerprint = _fingerprint(content)
    resolved = str(path.resolve())
    with database.connect() as connection:
        row = connection.execute(
            'SELECT fingerprint, backup_path FROM legacy_imports '
            'WHERE source_kind = ? AND source_path = ?',
            (source_kind, resolved),
        ).fetchone()
    if row is not None and str(row['fingerprint']) == fingerprint:
        backup = Path(str(row['backup_path'])) if row['backup_path'] else None
        return LegacyImportResult('unchanged', value, fingerprint, backup)

    backup_path = _backup_source(path, source_kind) if row is None else None
    persist(value)
    now = datetime.now(timezone.utc).isoformat()
    row_count = len(value)
    with database.transaction() as connection:
        connection.execute(
            'INSERT INTO legacy_imports('
            'source_kind, source_path, fingerprint, imported_iso, row_count, backup_path'
            ') VALUES (?, ?, ?, ?, ?, ?) '
            'ON CONFLICT(source_kind, source_path) DO UPDATE SET '
            'fingerprint = excluded.fingerprint, imported_iso = excluded.imported_iso, '
            'row_count = excluded.row_count, '
            'backup_path = COALESCE(legacy_imports.backup_path, excluded.backup_path)',
            (
                source_kind,
                resolved,
                fingerprint,
                now,
                row_count,
                str(backup_path) if backup_path is not None else None,
            ),
        )
    return LegacyImportResult('imported', value, fingerprint, backup_path)


def write_json_mirror(
    database: Database,
    path: Path,
    source_kind: str,
    value: JsonValue,
) -> None:
    atomic_write_json(path, value)
    content = path.read_bytes()
    fingerprint = _fingerprint(content)
    now = datetime.now(timezone.utc).isoformat()
    with database.transaction() as connection:
        connection.execute(
            'INSERT INTO legacy_imports('
            'source_kind, source_path, fingerprint, imported_iso, row_count, backup_path'
            ') VALUES (?, ?, ?, ?, ?, NULL) '
            'ON CONFLICT(source_kind, source_path) DO UPDATE SET '
            'fingerprint = excluded.fingerprint, imported_iso = excluded.imported_iso, '
            'row_count = excluded.row_count',
            (source_kind, str(path.resolve()), fingerprint, now, len(value)),
        )
