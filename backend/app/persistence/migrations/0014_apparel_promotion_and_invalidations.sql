CREATE TABLE apparel_promotion_records (
    promotion_id TEXT PRIMARY KEY,
    schema_name TEXT NOT NULL,
    source_snapshot_sha256 TEXT NOT NULL,
    source_revision_id TEXT NOT NULL,
    source_artifact_sha256 TEXT NOT NULL,
    spec_sha256 TEXT NOT NULL,
    project_id TEXT NOT NULL,
    collection_id TEXT NOT NULL,
    design_id TEXT NOT NULL,
    design_version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('applied', 'noop')),
    created_iso TEXT NOT NULL,
    UNIQUE (source_snapshot_sha256, spec_sha256),
    UNIQUE (project_id, design_id, design_version),
    FOREIGN KEY (project_id, design_id, design_version) REFERENCES apparel_designs(project_id, design_id, version) ON DELETE RESTRICT
);

CREATE TABLE apparel_decision_invalidations (
    invalidation_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    design_id TEXT NOT NULL,
    design_version INTEGER NOT NULL,
    gate_name TEXT NOT NULL,
    previous_artifact_sha256 TEXT,
    current_artifact_sha256 TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    FOREIGN KEY (project_id, design_id, design_version) REFERENCES apparel_designs(project_id, design_id, version) ON DELETE RESTRICT
);

CREATE INDEX idx_apparel_invalidations_target ON apparel_decision_invalidations(project_id, design_id, design_version, created_iso);
