CREATE TABLE apparel_suppliers (
    supplier_id TEXT PRIMARY KEY,
    canonical_sha256 TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    recorded_by TEXT NOT NULL,
    created_iso TEXT NOT NULL
);

CREATE TABLE apparel_manufacturing_specifications (
    specification_id TEXT PRIMARY KEY,
    canonical_sha256 TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL,
    design_id TEXT NOT NULL,
    design_version INTEGER NOT NULL,
    supplier_id TEXT NOT NULL,
    design_fingerprint TEXT NOT NULL,
    art_master_sha256 TEXT NOT NULL,
    garment_model TEXT NOT NULL,
    fabric TEXT NOT NULL,
    garment_color TEXT NOT NULL,
    printing_process TEXT NOT NULL,
    print_area_json TEXT NOT NULL,
    ink_profile TEXT NOT NULL,
    required_dpi INTEGER NOT NULL CHECK (required_dpi BETWEEN 72 AND 2400),
    evidence_artifact_digest TEXT NOT NULL,
    notes TEXT,
    recorded_by TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    FOREIGN KEY (project_id, design_id, design_version)
        REFERENCES apparel_designs(project_id, design_id, version) ON DELETE RESTRICT,
    FOREIGN KEY (supplier_id) REFERENCES apparel_suppliers(supplier_id) ON DELETE RESTRICT,
    FOREIGN KEY (evidence_artifact_digest) REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE INDEX idx_apparel_manufacturing_design
    ON apparel_manufacturing_specifications (
        project_id, design_id, design_version, created_iso DESC
    );

CREATE TRIGGER apparel_suppliers_append_only_update
BEFORE UPDATE ON apparel_suppliers
BEGIN
    SELECT RAISE(ABORT, 'apparel suppliers are append-only');
END;

CREATE TRIGGER apparel_suppliers_append_only_delete
BEFORE DELETE ON apparel_suppliers
BEGIN
    SELECT RAISE(ABORT, 'apparel suppliers are append-only');
END;

CREATE TRIGGER apparel_manufacturing_append_only_update
BEFORE UPDATE ON apparel_manufacturing_specifications
BEGIN
    SELECT RAISE(ABORT, 'manufacturing specifications are append-only');
END;

CREATE TRIGGER apparel_manufacturing_append_only_delete
BEFORE DELETE ON apparel_manufacturing_specifications
BEGIN
    SELECT RAISE(ABORT, 'manufacturing specifications are append-only');
END;
