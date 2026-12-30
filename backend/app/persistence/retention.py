"""Configurable pruning for disposable artifacts only."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.persistence.database import Database

EPHEMERAL_KINDS = frozenset({'temporary', 'preview', 'cache'})


@dataclass(frozen=True)
class RetentionResult:
    examined: int
    deleted: tuple[str, ...]
    missing: tuple[str, ...]


def retention_days(kind: str) -> int | None:
    if kind not in EPHEMERAL_KINDS:
        return None
    raw = os.getenv(f'FORJA_RETENTION_{kind.upper()}_DAYS')
    if raw is None or not raw.strip():
        return {'temporary': 7, 'preview': 30, 'cache': 14}[kind]
    days = int(raw)
    if days < 0:
        raise ValueError(f'retention days cannot be negative for {kind}')
    return days


def prune_artifacts(
    database: Database,
    root: Path,
    *,
    now: datetime | None = None,
    dry_run: bool = False,
) -> RetentionResult:
    current = now or datetime.now(timezone.utc)
    candidates: list[tuple[str, str]] = []
    with database.connect() as connection:
        for kind in sorted(EPHEMERAL_KINDS):
            days = retention_days(kind)
            if days is None:
                continue
            cutoff = (current - timedelta(days=days)).isoformat()
            rows = connection.execute(
                'SELECT digest, relative_path FROM artifacts '
                'WHERE kind = ? AND last_accessed_iso < ?',
                (kind, cutoff),
            ).fetchall()
            candidates.extend((str(row['digest']), str(row['relative_path'])) for row in rows)

    deleted: list[str] = []
    missing: list[str] = []
    if not dry_run:
        for digest, relative in candidates:
            path = (root / relative).resolve()
            try:
                path.relative_to(root.resolve())
            except ValueError:
                continue
            if path.exists():
                path.unlink()
                deleted.append(digest)
            else:
                missing.append(digest)
        removable = deleted + missing
        with database.transaction() as connection:
            connection.executemany(
                'DELETE FROM artifacts WHERE digest = ?',
                [(digest,) for digest in removable],
            )
    return RetentionResult(len(candidates), tuple(deleted), tuple(missing))
