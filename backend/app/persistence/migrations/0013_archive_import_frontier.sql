CREATE TABLE archive_import_snapshots (
    snapshot_sha256 TEXT PRIMARY KEY,
    schema_name TEXT NOT NULL,
    source_system TEXT NOT NULL,
    source_project_id TEXT NOT NULL,
    source_design_id TEXT NOT NULL,
    source_revision_id TEXT NOT NULL,
    source_revision_ordinal INTEGER NOT NULL,
    source_blob_sha256 TEXT NOT NULL,
    source_label TEXT NOT NULL,
    source_snapshot_path TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    imported_iso TEXT NOT NULL,
    UNIQUE (source_system, source_project_id, source_design_id, source_revision_id)
);

CREATE INDEX idx_archive_import_snapshots_design
    ON archive_import_snapshots(source_project_id, source_design_id, source_revision_ordinal);

CREATE TABLE archive_import_mappings (
    source_system TEXT NOT NULL,
    source_project_id TEXT NOT NULL,
    source_design_id TEXT NOT NULL,
    entity_kind TEXT NOT NULL,
    external_id TEXT NOT NULL,
    canonical_kind TEXT NOT NULL,
    canonical_id TEXT NOT NULL,
    first_snapshot_sha256 TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    PRIMARY KEY (
        source_system,
        source_project_id,
        source_design_id,
        entity_kind,
        external_id
    ),
    FOREIGN KEY (first_snapshot_sha256)
        REFERENCES archive_import_snapshots(snapshot_sha256) ON DELETE RESTRICT
);

CREATE INDEX idx_archive_import_mappings_canonical
    ON archive_import_mappings(canonical_kind, canonical_id);

CREATE TABLE archive_import_artifacts (
    snapshot_sha256 TEXT NOT NULL,
    external_artifact_id TEXT NOT NULL,
    artifact_digest TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    source_version TEXT,
    source_provenance TEXT,
    roles_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (snapshot_sha256, external_artifact_id),
    FOREIGN KEY (snapshot_sha256)
        REFERENCES archive_import_snapshots(snapshot_sha256) ON DELETE CASCADE,
    FOREIGN KEY (artifact_digest)
        REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE INDEX idx_archive_import_artifacts_digest
    ON archive_import_artifacts(artifact_digest);

CREATE TABLE archive_import_lineage (
    snapshot_sha256 TEXT NOT NULL,
    parent_artifact_digest TEXT NOT NULL,
    child_artifact_digest TEXT NOT NULL,
    relation TEXT NOT NULL,
    source_created_at TEXT,
    PRIMARY KEY (
        snapshot_sha256,
        parent_artifact_digest,
        child_artifact_digest,
        relation
    ),
    FOREIGN KEY (snapshot_sha256)
        REFERENCES archive_import_snapshots(snapshot_sha256) ON DELETE CASCADE,
    FOREIGN KEY (parent_artifact_digest)
        REFERENCES artifacts(digest) ON DELETE RESTRICT,
    FOREIGN KEY (child_artifact_digest)
        REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE TABLE archive_import_records (
    snapshot_sha256 TEXT NOT NULL,
    record_kind TEXT NOT NULL,
    external_id TEXT NOT NULL,
    canonical_id TEXT NOT NULL,
    authority_scope TEXT NOT NULL,
    evidence_artifact_digest TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_sha256, record_kind, external_id),
    FOREIGN KEY (snapshot_sha256)
        REFERENCES archive_import_snapshots(snapshot_sha256) ON DELETE CASCADE,
    FOREIGN KEY (evidence_artifact_digest)
        REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE INDEX idx_archive_import_records_external
    ON archive_import_records(record_kind, external_id);

CREATE TABLE archive_import_attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE,
    snapshot_sha256 TEXT NOT NULL,
    source_label TEXT NOT NULL,
    source_snapshot_path TEXT NOT NULL,
    status TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_iso TEXT NOT NULL,
    finished_iso TEXT NOT NULL
);

CREATE INDEX idx_archive_import_attempts_snapshot
    ON archive_import_attempts(snapshot_sha256, attempt_id);
