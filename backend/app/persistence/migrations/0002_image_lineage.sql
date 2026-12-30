CREATE TABLE image_lineage (
    filename TEXT PRIMARY KEY,
    history_entry_id INTEGER,
    artifact_digest TEXT,
    classification TEXT NOT NULL CHECK (classification IN ('run', 'legacy')),
    size_bytes INTEGER NOT NULL,
    modified_ns INTEGER NOT NULL,
    discovered_iso TEXT NOT NULL,
    updated_iso TEXT NOT NULL,
    deleted_iso TEXT,
    FOREIGN KEY (history_entry_id) REFERENCES history_entries(id) ON DELETE SET NULL,
    FOREIGN KEY (artifact_digest) REFERENCES artifacts(digest) ON DELETE SET NULL
);

CREATE INDEX idx_image_lineage_history ON image_lineage (history_entry_id);
CREATE INDEX idx_image_lineage_artifact ON image_lineage (artifact_digest);
