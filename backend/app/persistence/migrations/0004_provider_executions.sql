CREATE TABLE provider_executions (
    execution_id TEXT PRIMARY KEY,
    provider_name TEXT NOT NULL,
    operation TEXT NOT NULL,
    status TEXT NOT NULL,
    request_json TEXT NOT NULL,
    response_json TEXT NOT NULL DEFAULT '{}',
    error_json TEXT,
    external_id TEXT,
    workspace_rel TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    started_iso TEXT NOT NULL,
    finished_iso TEXT
);

CREATE INDEX idx_provider_executions_provider_created
    ON provider_executions (provider_name, created_iso DESC);
CREATE INDEX idx_provider_executions_status_created
    ON provider_executions (status, created_iso DESC);

CREATE TABLE provider_execution_artifacts (
    execution_id TEXT NOT NULL,
    artifact_digest TEXT NOT NULL,
    role TEXT NOT NULL,
    workspace_relative_path TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (execution_id, artifact_digest, role),
    FOREIGN KEY (execution_id) REFERENCES provider_executions(execution_id)
        ON DELETE CASCADE,
    FOREIGN KEY (artifact_digest) REFERENCES artifacts(digest) ON DELETE RESTRICT
);
