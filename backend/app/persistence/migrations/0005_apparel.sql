CREATE TABLE apparel_projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_manifest TEXT,
    policy_json TEXT NOT NULL DEFAULT '{}',
    created_iso TEXT NOT NULL,
    updated_iso TEXT NOT NULL
);

CREATE TABLE apparel_collections (
    project_id TEXT NOT NULL,
    collection_id TEXT NOT NULL,
    name TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_iso TEXT NOT NULL,
    PRIMARY KEY (project_id, collection_id),
    FOREIGN KEY (project_id) REFERENCES apparel_projects(project_id) ON DELETE CASCADE
);

CREATE TABLE apparel_designs (
    project_id TEXT NOT NULL,
    design_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    collection_id TEXT NOT NULL,
    name TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    PRIMARY KEY (project_id, design_id, version),
    UNIQUE (fingerprint),
    FOREIGN KEY (project_id, collection_id)
        REFERENCES apparel_collections(project_id, collection_id) ON DELETE RESTRICT
);

CREATE INDEX idx_apparel_designs_collection
    ON apparel_designs (project_id, collection_id, design_id, version DESC);

CREATE TABLE apparel_approvals (
    approval_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    design_id TEXT NOT NULL,
    design_version INTEGER NOT NULL,
    gate_name TEXT NOT NULL,
    decision TEXT NOT NULL,
    authority TEXT NOT NULL,
    artifact_digest TEXT,
    comment TEXT,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    created_iso TEXT NOT NULL,
    FOREIGN KEY (project_id, design_id, design_version)
        REFERENCES apparel_designs(project_id, design_id, version) ON DELETE RESTRICT,
    FOREIGN KEY (artifact_digest) REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE INDEX idx_apparel_approvals_design_gate
    ON apparel_approvals (project_id, design_id, design_version, gate_name, created_iso DESC);
