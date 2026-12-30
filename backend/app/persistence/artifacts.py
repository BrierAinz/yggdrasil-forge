"""Content-addressed artifact storage and gallery lineage registry."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.persistence.atomic import FileLock
from app.persistence.database import Database


@dataclass(frozen=True)
class ArtifactRecord:
    digest: str
    path: Path
    size_bytes: int
    media_type: str | None
    kind: str


class ArtifactStore:
    """Immutable SHA-256 store; source files remain in their working location."""

    def __init__(self, database: Database, root: Path) -> None:
        self.database = database
        self.root = root

    @staticmethod
    def _digest(path: Path) -> tuple[str, int]:
        digest = hashlib.sha256()
        size = 0
        with path.open('rb') as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
        return digest.hexdigest(), size

    def _destination(self, digest: str) -> tuple[Path, str]:
        relative = Path('sha256') / digest[:2] / digest
        return self.root / relative, relative.as_posix()

    def put_file(
        self,
        source: Path,
        *,
        kind: str,
        metadata: dict[str, Any] | None = None,
    ) -> ArtifactRecord:
        if not source.is_file():
            raise FileNotFoundError(source)
        digest, size = self._digest(source)
        destination, relative = self._destination(digest)
        destination.parent.mkdir(parents=True, exist_ok=True)
        lock = destination.with_name(f'.{destination.name}.lock')
        with FileLock(lock):
            if not destination.exists():
                descriptor, temp_name = tempfile.mkstemp(
                    dir=destination.parent,
                    prefix=f'.{destination.name}.',
                    suffix='.tmp',
                )
                temp_path = Path(temp_name)
                try:
                    with os.fdopen(descriptor, 'wb') as target, source.open('rb') as origin:
                        shutil.copyfileobj(origin, target, length=1024 * 1024)
                        target.flush()
                        os.fsync(target.fileno())
                    os.replace(temp_path, destination)
                finally:
                    temp_path.unlink(missing_ok=True)

        media_type = mimetypes.guess_type(source.name)[0]
        now = datetime.now(timezone.utc).isoformat()
        with self.database.transaction() as connection:
            connection.execute(
                'INSERT INTO artifacts('
                'digest, algorithm, size_bytes, media_type, extension, relative_path, '
                'kind, metadata_json, created_iso, last_accessed_iso'
                ') VALUES (?, \'sha256\', ?, ?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT(digest) DO UPDATE SET '
                'last_accessed_iso = excluded.last_accessed_iso, '
                "kind = CASE WHEN artifacts.kind IN ('temporary', 'preview', 'cache') "
                "AND excluded.kind NOT IN ('temporary', 'preview', 'cache') "
                'THEN excluded.kind ELSE artifacts.kind END, '
                'metadata_json = excluded.metadata_json',
                (
                    digest,
                    size,
                    media_type,
                    source.suffix.lower() or '.bin',
                    relative,
                    kind,
                    json.dumps(metadata or {}, ensure_ascii=False, allow_nan=False),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                'SELECT kind FROM artifacts WHERE digest = ?',
                (digest,),
            ).fetchone()
        stored_kind = str(row['kind']) if row is not None else kind
        return ArtifactRecord(digest, destination, size, media_type, stored_kind)

    def resolve(self, digest: str) -> Path | None:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT relative_path FROM artifacts WHERE digest = ?',
                (digest,),
            ).fetchone()
        if row is None:
            return None
        candidate = (self.root / str(row['relative_path'])).resolve()
        try:
            candidate.relative_to(self.root.resolve())
        except ValueError:
            return None
        if not candidate.is_file():
            return None
        now = datetime.now(timezone.utc).isoformat()
        with self.database.transaction() as connection:
            connection.execute(
                'UPDATE artifacts SET last_accessed_iso = ? WHERE digest = ?',
                (now, digest),
            )
        return candidate


class ImageLineageRepository:
    def __init__(self, database: Database, artifacts: ArtifactStore) -> None:
        self.database = database
        self.artifacts = artifacts

    def _history_id(self, filename: str) -> int | None:
        return self._history_ids().get(filename)

    def _history_ids(self) -> dict[str, int]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT id, images_json FROM history_entries ORDER BY id DESC'
            ).fetchall()
        result: dict[str, int] = {}
        for row in rows:
            images = json.loads(str(row['images_json']))
            for image in images:
                result.setdefault(str(image), int(row['id']))
        return result

    def _upsert(
        self,
        path: Path,
        *,
        stat: os.stat_result,
        history_id: int | None,
        existing: Any | None,
    ) -> None:
        classification = 'run' if history_id is not None else 'legacy'
        unchanged = (
            existing is not None
            and int(existing['size_bytes']) == stat.st_size
            and int(existing['modified_ns']) == stat.st_mtime_ns
            and existing['deleted_iso'] is None
        )
        if unchanged and existing is not None:
            if existing['history_entry_id'] != history_id:
                now = datetime.now(timezone.utc).isoformat()
                with self.database.transaction() as connection:
                    connection.execute(
                        'UPDATE image_lineage SET history_entry_id = ?, '
                        'classification = ?, updated_iso = ? WHERE filename = ?',
                        (history_id, classification, now, path.name),
                    )
            return

        artifact = self.artifacts.put_file(
            path,
            kind='output',
            metadata={'gallery_filename': path.name, 'classification': classification},
        )
        now = datetime.now(timezone.utc).isoformat()
        with self.database.transaction() as connection:
            connection.execute(
                'INSERT INTO image_lineage('
                'filename, history_entry_id, artifact_digest, classification, size_bytes, '
                'modified_ns, discovered_iso, updated_iso, deleted_iso'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL) '
                'ON CONFLICT(filename) DO UPDATE SET '
                'history_entry_id = excluded.history_entry_id, '
                'artifact_digest = excluded.artifact_digest, '
                'classification = excluded.classification, size_bytes = excluded.size_bytes, '
                'modified_ns = excluded.modified_ns, updated_iso = excluded.updated_iso, '
                'deleted_iso = NULL',
                (
                    path.name,
                    history_id,
                    artifact.digest,
                    classification,
                    stat.st_size,
                    stat.st_mtime_ns,
                    now,
                    now,
                ),
            )

    def register(self, path: Path) -> dict[str, Any]:
        stat = path.stat()
        history_id = self._history_id(path.name)
        with self.database.connect() as connection:
            existing = connection.execute(
                'SELECT * FROM image_lineage WHERE filename = ?',
                (path.name,),
            ).fetchone()
        self._upsert(path, stat=stat, history_id=history_id, existing=existing)
        return self.get(path.name) or {}

    def reconcile(self, paths: list[Path]) -> dict[str, int]:
        present = {path.name for path in paths}
        history_ids = self._history_ids()
        with self.database.connect() as connection:
            existing_rows = connection.execute('SELECT * FROM image_lineage').fetchall()
        existing = {str(row['filename']): row for row in existing_rows}
        for path in paths:
            self._upsert(
                path,
                stat=path.stat(),
                history_id=history_ids.get(path.name),
                existing=existing.get(path.name),
            )
        now = datetime.now(timezone.utc).isoformat()
        with self.database.transaction() as connection:
            active = connection.execute(
                'SELECT filename FROM image_lineage WHERE deleted_iso IS NULL'
            ).fetchall()
            missing = [str(row['filename']) for row in active if str(row['filename']) not in present]
            connection.executemany(
                'UPDATE image_lineage SET deleted_iso = ?, updated_iso = ? WHERE filename = ?',
                [(now, now, filename) for filename in missing],
            )
        return {'registered': len(paths), 'missing': len(missing)}

    def mark_deleted(self, filename: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.database.transaction() as connection:
            connection.execute(
                'UPDATE image_lineage SET deleted_iso = ?, updated_iso = ? WHERE filename = ?',
                (now, now, filename),
            )

    def get(self, filename: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT filename, history_entry_id, artifact_digest, classification, '
                'size_bytes, discovered_iso, updated_iso, deleted_iso '
                'FROM image_lineage WHERE filename = ?',
                (filename,),
            ).fetchone()
        return None if row is None else dict(row)
