"""SQLite connection, versioned migrations, backup, and rollback."""

from __future__ import annotations

import os
import hashlib
import shutil
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Iterator

from app.persistence.atomic import FileLock


_WAL_READY: set[Path] = set()
_WAL_LOCK = Lock()
_MIGRATED_READY: set[Path] = set()
_MIGRATION_LOCK = Lock()


@dataclass(frozen=True)
class MigrationReport:
    previous_version: int
    current_version: int
    applied: tuple[str, ...]
    backup_path: Path | None


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.migrations_dir = Path(__file__).with_name('migrations')

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        resolved_path = self.path.resolve()
        connection = sqlite3.connect(self.path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        connection.execute('PRAGMA busy_timeout = 10000')
        if resolved_path not in _WAL_READY:
            with _WAL_LOCK:
                if resolved_path not in _WAL_READY:
                    journal_mode = connection.execute('PRAGMA journal_mode').fetchone()
                    if journal_mode is None or str(journal_mode[0]).lower() != 'wal':
                        connection.execute('PRAGMA journal_mode = WAL')
                    synchronous = connection.execute('PRAGMA synchronous').fetchone()
                    if synchronous is None or int(synchronous[0]) != 2:
                        connection.execute('PRAGMA synchronous = FULL')
                    _WAL_READY.add(resolved_path)
        return connection

    @staticmethod
    def _version(connection: sqlite3.Connection) -> int:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if exists is None:
            return 0
        row = connection.execute(
            'SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations'
        ).fetchone()
        return int(row['version']) if row is not None else 0

    def _migration_files(self) -> list[tuple[int, Path]]:
        migrations: list[tuple[int, Path]] = []
        for path in sorted(self.migrations_dir.glob('*.sql')):
            prefix = path.stem.split('_', 1)[0]
            if prefix.isdigit():
                migrations.append((int(prefix), path))
        return migrations

    @staticmethod
    def _has_column(connection: sqlite3.Connection, table: str, column: str) -> bool:
        return any(row[1] == column for row in connection.execute(f'PRAGMA table_info({table})'))

    @staticmethod
    def _migration_digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _validate_migration_integrity(
        self, connection: sqlite3.Connection, migrations: list[tuple[int, Path]]
    ) -> None:
        if not self._has_column(connection, 'schema_migrations', 'sha256'):
            return
        known = {version: self._migration_digest(path) for version, path in migrations}
        rows = connection.execute(
            'SELECT version, name, sha256 FROM schema_migrations ORDER BY version'
        ).fetchall()
        for row in rows:
            version = int(row['version'])
            expected = known.get(version)
            if expected is None:
                raise RuntimeError(f'unknown applied migration version: {version}')
            stored = row['sha256']
            if stored is None:
                connection.execute(
                    'UPDATE schema_migrations SET sha256 = ? WHERE version = ?',
                    (expected, version),
                )
            elif str(stored) != expected:
                raise RuntimeError(
                    f'migration checksum mismatch for version {version}: '
                    f'{row["name"]}'
                )
        connection.commit()

    def _backup(self, connection: sqlite3.Connection, version: int) -> Path:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        directory = self.path.parent / 'backups' / 'migrations'
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / f'{self.path.stem}-v{version}-{stamp}.sqlite3'
        with closing(sqlite3.connect(destination)) as backup:
            connection.backup(backup)
        return destination

    def _ensure_migrated(self) -> None:
        resolved_path = self.path.resolve()
        if not self.path.exists():
            with _MIGRATION_LOCK:
                _MIGRATED_READY.discard(resolved_path)
        if resolved_path in _MIGRATED_READY:
            return
        with _MIGRATION_LOCK:
            if resolved_path in _MIGRATED_READY:
                return
            self.migrate()
            _MIGRATED_READY.add(resolved_path)

    def migrate(self) -> MigrationReport:
        lock = self.path.with_suffix(f'{self.path.suffix}.migration.lock')
        with FileLock(lock, timeout=30.0):
            connection = self._connect()
            try:
                previous = self._version(connection)
                migrations = self._migration_files()
                self._validate_migration_integrity(connection, migrations)
                pending = [item for item in migrations if item[0] > previous]
                if not pending:
                    _MIGRATED_READY.add(self.path.resolve())
                    return MigrationReport(previous, previous, (), None)

                backup_path = None
                if self.path.exists() and self.path.stat().st_size > 0 and previous > 0:
                    backup_path = self._backup(connection, previous)

                applied: list[str] = []
                for version, path in pending:
                    sql = path.read_text(encoding='utf-8')
                    stamp = datetime.now(timezone.utc).isoformat()
                    escaped_name = path.name.replace("'", "''")
                    escaped_stamp = stamp.replace("'", "''")
                    digest = self._migration_digest(path)
                    has_checksum = version >= 15 or self._has_column(
                        connection, 'schema_migrations', 'sha256'
                    )
                    insert = (
                        f"INSERT INTO schema_migrations(version, name, applied_iso, sha256) "
                        f"VALUES ({version}, '{escaped_name}', '{escaped_stamp}', '{digest}');"
                        if has_checksum
                        else f"INSERT INTO schema_migrations(version, name, applied_iso) "
                        f"VALUES ({version}, '{escaped_name}', '{escaped_stamp}');"
                    )
                    script = (
                        'BEGIN IMMEDIATE;\n'
                        + (
                            'CREATE TABLE IF NOT EXISTS schema_migrations ('
                            'version INTEGER PRIMARY KEY, name TEXT NOT NULL, '
                            'applied_iso TEXT NOT NULL);\n'
                            if version == 1
                            else ''
                        )
                        + sql
                        + f'\n{insert}\nCOMMIT;'
                    )
                    try:
                        connection.executescript(script)
                    except Exception:
                        try:
                            connection.execute('ROLLBACK')
                        except sqlite3.OperationalError:
                            pass
                        raise
                    applied.append(path.name)

                # A migration may introduce the checksum column itself. Validate
                # again so a database reaching the checksum-bearing migrations is
                # complete on its first pass instead of relying on a later restart.
                self._validate_migration_integrity(connection, migrations)
                current = self._version(connection)
                _MIGRATED_READY.add(self.path.resolve())
                return MigrationReport(previous, current, tuple(applied), backup_path)
            finally:
                connection.close()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self._ensure_migrated()
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            try:
                yield connection
            except Exception:
                connection.rollback()
                raise
            else:
                connection.commit()

    def quick_check(self) -> str:
        with self.connect() as connection:
            row = connection.execute('PRAGMA quick_check').fetchone()
        return str(row[0]) if row is not None else 'unknown'

    def create_backup(self) -> Path:
        self.migrate()
        lock = self.path.with_suffix(f'{self.path.suffix}.migration.lock')
        with FileLock(lock, timeout=30.0), closing(self._connect()) as connection:
            return self._backup(connection, self._version(connection))

    def restore_backup(self, backup_path: Path) -> Path | None:
        backup_path = backup_path.resolve()
        if not backup_path.is_file():
            raise FileNotFoundError(backup_path)
        with closing(sqlite3.connect(backup_path)) as candidate:
            row = candidate.execute('PRAGMA quick_check').fetchone()
            if row is None or row[0] != 'ok':
                raise ValueError(f'invalid SQLite backup: {backup_path}')

        lock = self.path.with_suffix(f'{self.path.suffix}.migration.lock')
        with FileLock(lock, timeout=30.0):
            current_backup: Path | None = None
            if self.path.exists() and self.path.stat().st_size > 0:
                with closing(self._connect()) as current:
                    current_backup = self._backup(current, self._version(current))
            temp_path = self.path.with_suffix(f'{self.path.suffix}.restore.tmp')
            try:
                shutil.copy2(backup_path, temp_path)
                with temp_path.open('r+b') as handle:
                    os.fsync(handle.fileno())
                os.replace(temp_path, self.path)
                resolved_path = self.path.resolve()
                with _WAL_LOCK:
                    _WAL_READY.discard(resolved_path)
                with _MIGRATION_LOCK:
                    _MIGRATED_READY.discard(resolved_path)
            finally:
                temp_path.unlink(missing_ok=True)
            for suffix in ('-wal', '-shm'):
                Path(f'{self.path}{suffix}').unlink(missing_ok=True)
            return current_backup
