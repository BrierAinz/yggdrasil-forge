"""Transactional repository for small ordered JSON document collections."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, cast

from app.persistence.database import Database

JsonObject = dict[str, Any]


class DocumentRepository:
    """Store lossless JSON objects while exposing stable collection ordering."""

    def __init__(self, database: Database, collection: str) -> None:
        if not collection:
            raise ValueError('collection cannot be empty')
        self.database = database
        self.collection = collection

    def all(self) -> list[JsonObject]:
        with self.database.connect() as connection:
            rows = connection.execute(
                'SELECT payload_json FROM documents '
                'WHERE collection = ? ORDER BY ordinal, document_key',
                (self.collection,),
            ).fetchall()
        return [json.loads(str(row['payload_json'])) for row in rows]

    def count(self) -> int:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT COUNT(*) AS count FROM documents WHERE collection = ?',
                (self.collection,),
            ).fetchone()
        return int(row['count']) if row is not None else 0

    def replace_all(
        self,
        documents: list[JsonObject],
        key: Callable[[JsonObject, int], str],
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        rows: list[tuple[str, str, int, str, str, str]] = []
        seen: set[str] = set()
        for ordinal, document in enumerate(documents):
            document_key = key(document, ordinal)
            if not document_key or document_key in seen:
                raise ValueError(f'duplicate or empty document key: {document_key!r}')
            seen.add(document_key)
            rows.append(
                (
                    self.collection,
                    document_key,
                    ordinal,
                    json.dumps(document, ensure_ascii=False, allow_nan=False),
                    now,
                    now,
                )
            )

        with self.database.transaction() as connection:
            connection.execute(
                'DELETE FROM documents WHERE collection = ?',
                (self.collection,),
            )
            connection.executemany(
                'INSERT INTO documents('
                'collection, document_key, ordinal, payload_json, created_iso, updated_iso'
                ') VALUES (?, ?, ?, ?, ?, ?)',
                rows,
            )

    def get(self, document_key: str) -> JsonObject | None:
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT payload_json FROM documents '
                'WHERE collection = ? AND document_key = ?',
                (self.collection, document_key),
            ).fetchone()
        if row is None:
            return None
        return cast(JsonObject, json.loads(str(row['payload_json'])))
