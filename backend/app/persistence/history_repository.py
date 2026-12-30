"""Transactional repository for generation history."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, cast

from app.persistence.database import Database

HistoryEntry = dict[str, Any]


def _nested_string(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _columns(entry: HistoryEntry, ordinal: int = 0) -> tuple[Any, ...]:
    params = entry.get('params')
    params_dict = params if isinstance(params, dict) else {}
    project = params_dict.get('project')
    project_dict = project if isinstance(project, dict) else {}
    images = entry.get('images')
    image_list = images if isinstance(images, list) else []
    prompt_id = _nested_string(entry.get('prompt_id')) or f'legacy-{ordinal}'
    created = _nested_string(entry.get('created_iso')) or datetime.now(timezone.utc).isoformat()
    raw_group = entry.get('group_id')
    group_id = raw_group if isinstance(raw_group, str) else None
    return (
        prompt_id,
        group_id,
        _nested_string(project_dict.get('id')),
        _nested_string(params_dict.get('character')),
        json.dumps(entry, ensure_ascii=False),
        json.dumps(params_dict, ensure_ascii=False),
        json.dumps(image_list, ensure_ascii=False),
        created,
    )


class HistoryRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def replace_all(self, entries: list[HistoryEntry]) -> None:
        rows = [_columns(entry, ordinal) for ordinal, entry in enumerate(entries)]
        with self.database.transaction() as connection:
            connection.execute('DELETE FROM history_entries')
            connection.executemany(
                'INSERT INTO history_entries('
                'prompt_id, group_id, project_id, character_id, entry_json, '
                'params_json, images_json, created_iso'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                rows,
            )

    def append(self, entry: HistoryEntry) -> int:
        columns = _columns(entry)
        with self.database.transaction() as connection:
            cursor = connection.execute(
                'INSERT INTO history_entries('
                'prompt_id, group_id, project_id, character_id, entry_json, '
                'params_json, images_json, created_iso'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                columns,
            )
            if cursor.lastrowid is None:
                raise RuntimeError('SQLite did not return a history entry id')
            return int(cursor.lastrowid)

    @staticmethod
    def _decode_rows(rows: list[Any]) -> list[HistoryEntry]:
        return [json.loads(str(row['entry_json'])) for row in rows]

    def all(self) -> list[HistoryEntry]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT entry_json FROM history_entries ORDER BY id'
            ).fetchall()
        return self._decode_rows(rows)

    def recent(self, limit: int, offset: int) -> list[HistoryEntry]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT entry_json FROM history_entries '
                'ORDER BY id DESC LIMIT ? OFFSET ?',
                (limit, offset),
            ).fetchall()
        return self._decode_rows(rows)

    def get(self, prompt_id: str) -> HistoryEntry | None:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT entry_json FROM history_entries '
                'WHERE prompt_id = ? ORDER BY id LIMIT 1',
                (prompt_id,),
            ).fetchone()
        if row is None:
            return None
        return cast(HistoryEntry, json.loads(str(row['entry_json'])))

    def by_group(self, group_id: str) -> list[HistoryEntry]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT entry_json FROM history_entries '
                'WHERE group_id = ? ORDER BY id',
                (group_id,),
            ).fetchall()
        return self._decode_rows(rows)

    def by_project(self, project_id: str, limit: int, offset: int) -> list[HistoryEntry]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT entry_json FROM history_entries '
                'WHERE project_id = ? ORDER BY id DESC LIMIT ? OFFSET ?',
                (project_id, limit, offset),
            ).fetchall()
        return self._decode_rows(rows)

    def attach_images(self, prompt_id: str, images: list[str]) -> bool:
        with self.database.transaction() as connection:
            row = connection.execute(
                'SELECT id, entry_json FROM history_entries '
                'WHERE prompt_id = ? ORDER BY id LIMIT 1',
                (prompt_id,),
            ).fetchone()
            if row is None:
                return False
            entry = json.loads(str(row['entry_json']))
            entry['images'] = list(images)
            connection.execute(
                'UPDATE history_entries SET entry_json = ?, images_json = ? WHERE id = ?',
                (
                    json.dumps(entry, ensure_ascii=False),
                    json.dumps(images, ensure_ascii=False),
                    int(row['id']),
                ),
            )
        return True

    def get_by_image(self, filename: str) -> HistoryEntry | None:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT entry_json, images_json FROM history_entries ORDER BY id DESC'
            ).fetchall()
        for row in rows:
            images = json.loads(str(row['images_json']))
            if filename in {str(image) for image in images}:
                return cast(HistoryEntry, json.loads(str(row['entry_json'])))
        return None

    def internal_id_by_image(self, filename: str) -> int | None:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT id, images_json FROM history_entries ORDER BY id DESC'
            ).fetchall()
        for row in rows:
            images = json.loads(str(row['images_json']))
            if filename in {str(image) for image in images}:
                return int(row['id'])
        return None
