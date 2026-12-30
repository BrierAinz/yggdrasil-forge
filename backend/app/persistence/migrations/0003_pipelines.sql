CREATE TABLE pipeline_recipes (
    recipe_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    definition_json TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    PRIMARY KEY (recipe_id, version),
    UNIQUE (fingerprint)
);

CREATE TABLE pipeline_runs (
    run_id TEXT PRIMARY KEY,
    recipe_id TEXT NOT NULL,
    recipe_version INTEGER NOT NULL,
    recipe_fingerprint TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL,
    dedupe_key TEXT NOT NULL UNIQUE,
    inputs_json TEXT NOT NULL,
    workspace_rel TEXT NOT NULL,
    status TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    pause_requested INTEGER NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_iso TEXT NOT NULL,
    updated_iso TEXT NOT NULL,
    started_iso TEXT,
    finished_iso TEXT,
    rolled_back_iso TEXT,
    error_json TEXT,
    parent_run_id TEXT,
    FOREIGN KEY (recipe_id, recipe_version)
        REFERENCES pipeline_recipes(recipe_id, version),
    FOREIGN KEY (parent_run_id) REFERENCES pipeline_runs(run_id)
);

CREATE INDEX idx_pipeline_runs_status_priority
    ON pipeline_runs (status, priority DESC, created_iso);
CREATE INDEX idx_pipeline_runs_recipe
    ON pipeline_runs (recipe_id, recipe_version, created_iso DESC);

CREATE TABLE pipeline_stage_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    stage_id TEXT NOT NULL,
    operator_name TEXT NOT NULL,
    operator_version TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    status TEXT NOT NULL,
    inputs_json TEXT NOT NULL,
    outputs_json TEXT NOT NULL DEFAULT '{}',
    error_json TEXT,
    started_iso TEXT NOT NULL,
    finished_iso TEXT,
    UNIQUE (run_id, stage_id, attempt),
    FOREIGN KEY (run_id) REFERENCES pipeline_runs(run_id) ON DELETE CASCADE
);

CREATE INDEX idx_pipeline_stage_runs_run
    ON pipeline_stage_runs (run_id, stage_id, attempt DESC);

CREATE TABLE pipeline_stage_artifacts (
    stage_run_id INTEGER NOT NULL,
    artifact_digest TEXT NOT NULL,
    role TEXT NOT NULL,
    workspace_relative_path TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    PRIMARY KEY (stage_run_id, artifact_digest, role),
    FOREIGN KEY (stage_run_id) REFERENCES pipeline_stage_runs(id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_digest) REFERENCES artifacts(digest) ON DELETE RESTRICT
);

CREATE TABLE pipeline_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    stage_id TEXT,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_iso TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES pipeline_runs(run_id) ON DELETE CASCADE
);

CREATE INDEX idx_pipeline_events_run_sequence
    ON pipeline_events (run_id, sequence);
