CREATE TABLE documents (
    collection TEXT NOT NULL,
    document_key TEXT NOT NULL,
    ordinal INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    updated_iso TEXT NOT NULL,
    PRIMARY KEY (collection, document_key)
);

CREATE INDEX idx_documents_collection_ordinal
    ON documents (collection, ordinal, document_key);

CREATE TABLE history_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id TEXT NOT NULL,
    group_id TEXT,
    project_id TEXT,
    character_id TEXT,
    entry_json TEXT NOT NULL,
    params_json TEXT NOT NULL,
    images_json TEXT NOT NULL DEFAULT '[]',
    created_iso TEXT NOT NULL
);

CREATE INDEX idx_history_prompt ON history_entries (prompt_id, id);
CREATE INDEX idx_history_group ON history_entries (group_id, id);
CREATE INDEX idx_history_project ON history_entries (project_id, id DESC);
CREATE INDEX idx_history_character ON history_entries (character_id, id DESC);

CREATE TABLE legacy_imports (
    source_kind TEXT NOT NULL,
    source_path TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    imported_iso TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    backup_path TEXT,
    PRIMARY KEY (source_kind, source_path)
);

CREATE TABLE artifacts (
    digest TEXT PRIMARY KEY,
    algorithm TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    media_type TEXT,
    extension TEXT NOT NULL,
    relative_path TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_iso TEXT NOT NULL,
    last_accessed_iso TEXT NOT NULL
);

CREATE INDEX idx_artifacts_retention ON artifacts (kind, last_accessed_iso);
