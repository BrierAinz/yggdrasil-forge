CREATE TABLE apparel_physical_samples (
    sample_id TEXT PRIMARY KEY,
    canonical_sha256 TEXT NOT NULL UNIQUE,
    specification_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    design_id TEXT NOT NULL,
    design_version INTEGER NOT NULL,
    supplier_id TEXT NOT NULL,
    garment_model TEXT NOT NULL,
    printing_process TEXT NOT NULL,
    sample_date TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('pass', 'rejected')),
    issue_classification TEXT NOT NULL CHECK (
        issue_classification IN (
            'none', 'artwork', 'supplier_calibration', 'garment', 'print_process', 'other'
        )
    ),
    issues_json TEXT NOT NULL DEFAULT '[]',
    evidence_artifact_digest TEXT NOT NULL,
    notes TEXT,
    recorded_by TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    FOREIGN KEY (specification_id)
        REFERENCES apparel_manufacturing_specifications(specification_id) ON DELETE RESTRICT,
    FOREIGN KEY (project_id, design_id, design_version)
        REFERENCES apparel_designs(project_id, design_id, version) ON DELETE RESTRICT,
    FOREIGN KEY (supplier_id) REFERENCES apparel_suppliers(supplier_id) ON DELETE RESTRICT,
    FOREIGN KEY (evidence_artifact_digest) REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE TABLE apparel_physical_sample_photos (
    sample_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    artifact_digest TEXT NOT NULL,
    PRIMARY KEY (sample_id, ordinal),
    UNIQUE (sample_id, artifact_digest),
    FOREIGN KEY (sample_id) REFERENCES apparel_physical_samples(sample_id) ON DELETE RESTRICT,
    FOREIGN KEY (artifact_digest) REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE INDEX idx_apparel_physical_samples_design
    ON apparel_physical_samples (
        project_id, design_id, design_version, created_iso DESC
    );

CREATE TRIGGER apparel_physical_samples_append_only_update
BEFORE UPDATE ON apparel_physical_samples
BEGIN
    SELECT RAISE(ABORT, 'physical sample records are append-only');
END;

CREATE TRIGGER apparel_physical_samples_append_only_delete
BEFORE DELETE ON apparel_physical_samples
BEGIN
    SELECT RAISE(ABORT, 'physical sample records are append-only');
END;

CREATE TRIGGER apparel_physical_sample_photos_append_only_update
BEFORE UPDATE ON apparel_physical_sample_photos
BEGIN
    SELECT RAISE(ABORT, 'physical sample photos are append-only');
END;

CREATE TRIGGER apparel_physical_sample_photos_append_only_delete
BEFORE DELETE ON apparel_physical_sample_photos
BEGIN
    SELECT RAISE(ABORT, 'physical sample photos are append-only');
END;
