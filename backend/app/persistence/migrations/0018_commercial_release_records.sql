CREATE TABLE apparel_commercial_releases (
    release_id TEXT PRIMARY KEY,
    canonical_sha256 TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL,
    design_id TEXT NOT NULL,
    design_version INTEGER NOT NULL,
    supplier_id TEXT NOT NULL,
    specification_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    design_fingerprint TEXT NOT NULL,
    art_master_sha256 TEXT NOT NULL,
    decision_lineage_json TEXT NOT NULL,
    authority TEXT NOT NULL,
    notes TEXT,
    created_iso TEXT NOT NULL,
    FOREIGN KEY (project_id, design_id, design_version)
        REFERENCES apparel_designs(project_id, design_id, version) ON DELETE RESTRICT,
    FOREIGN KEY (supplier_id) REFERENCES apparel_suppliers(supplier_id) ON DELETE RESTRICT,
    FOREIGN KEY (specification_id)
        REFERENCES apparel_manufacturing_specifications(specification_id) ON DELETE RESTRICT,
    FOREIGN KEY (sample_id)
        REFERENCES apparel_physical_samples(sample_id) ON DELETE RESTRICT,
    FOREIGN KEY (art_master_sha256) REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE TABLE apparel_commercial_release_artifacts (
    release_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    role TEXT NOT NULL,
    artifact_digest TEXT NOT NULL,
    PRIMARY KEY (release_id, ordinal),
    UNIQUE (release_id, role),
    UNIQUE (release_id, artifact_digest),
    FOREIGN KEY (release_id)
        REFERENCES apparel_commercial_releases(release_id) ON DELETE RESTRICT,
    FOREIGN KEY (artifact_digest) REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE TABLE apparel_commercial_release_decisions (
    release_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    gate_name TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    PRIMARY KEY (release_id, ordinal),
    UNIQUE (release_id, gate_name),
    UNIQUE (release_id, approval_id),
    FOREIGN KEY (release_id)
        REFERENCES apparel_commercial_releases(release_id) ON DELETE RESTRICT,
    FOREIGN KEY (approval_id) REFERENCES apparel_approvals(approval_id) ON DELETE RESTRICT
);

CREATE INDEX idx_apparel_commercial_releases_design
    ON apparel_commercial_releases (
        project_id, design_id, design_version, created_iso DESC
    );

CREATE TRIGGER apparel_commercial_releases_append_only_update
BEFORE UPDATE ON apparel_commercial_releases
BEGIN
    SELECT RAISE(ABORT, 'commercial release records are append-only');
END;

CREATE TRIGGER apparel_commercial_releases_append_only_delete
BEFORE DELETE ON apparel_commercial_releases
BEGIN
    SELECT RAISE(ABORT, 'commercial release records are append-only');
END;

CREATE TRIGGER apparel_commercial_release_artifacts_append_only_update
BEFORE UPDATE ON apparel_commercial_release_artifacts
BEGIN
    SELECT RAISE(ABORT, 'commercial release artifacts are append-only');
END;

CREATE TRIGGER apparel_commercial_release_artifacts_append_only_delete
BEFORE DELETE ON apparel_commercial_release_artifacts
BEGIN
    SELECT RAISE(ABORT, 'commercial release artifacts are append-only');
END;

CREATE TRIGGER apparel_commercial_release_decisions_append_only_update
BEFORE UPDATE ON apparel_commercial_release_decisions
BEGIN
    SELECT RAISE(ABORT, 'commercial release decisions are append-only');
END;

CREATE TRIGGER apparel_commercial_release_decisions_append_only_delete
BEFORE DELETE ON apparel_commercial_release_decisions
BEGIN
    SELECT RAISE(ABORT, 'commercial release decisions are append-only');
END;
