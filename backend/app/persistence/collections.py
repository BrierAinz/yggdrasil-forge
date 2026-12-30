"""Compatibility facade: SQLite authority with atomic portable JSON mirrors."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from app.persistence.database import Database
from app.persistence.documents import DocumentRepository, JsonObject
from app.persistence.legacy import JsonValue, import_json_if_changed, write_json_mirror
from app.persistence.paths import database_path


def _list_value(raw: Any) -> JsonValue | None:
    if not isinstance(raw, list) or not all(isinstance(item, dict) for item in raw):
        return None
    return raw


def ordinal_key(_document: JsonObject, index: int) -> str:
    return f'{index:08d}'


def load_collection(
    path: Path,
    collection: str,
    *,
    default: list[JsonObject],
    key: Callable[[JsonObject, int], str],
    rewrite_invalid: bool,
    write_default_if_absent: bool,
) -> list[JsonObject]:
    database = Database(database_path(path))
    repository = DocumentRepository(database, collection)

    def persist(value: JsonValue) -> None:
        if not isinstance(value, list):
            raise TypeError('expected a JSON list')
        repository.replace_all(value, key)

    result = import_json_if_changed(database, path, collection, _list_value, persist)
    if result.state in {'imported', 'unchanged'}:
        return repository.all()

    existing = repository.all()
    if existing:
        return existing
    if result.state == 'invalid' and not rewrite_invalid:
        return []
    if result.state == 'absent' and not write_default_if_absent:
        return list(default)

    save_collection(path, collection, default, key=key)
    return list(default)


def save_collection(
    path: Path,
    collection: str,
    documents: list[JsonObject],
    *,
    key: Callable[[JsonObject, int], str],
) -> None:
    database = Database(database_path(path))
    DocumentRepository(database, collection).replace_all(documents, key)
    write_json_mirror(database, path, collection, documents)
