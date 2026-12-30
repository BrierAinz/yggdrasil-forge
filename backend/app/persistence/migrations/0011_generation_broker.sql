CREATE TABLE generation_jobs (
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    workflow_json TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    external_prompt_id TEXT,
    result_json TEXT,
    error_json TEXT,
    timeout_seconds REAL NOT NULL,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    attempt INTEGER NOT NULL DEFAULT 0,
    claim_owner TEXT,
    claim_token TEXT,
    claim_fence INTEGER NOT NULL DEFAULT 0,
    claim_expires_iso TEXT,
    heartbeat_iso TEXT,
    created_iso TEXT NOT NULL,
    updated_iso TEXT NOT NULL,
    started_iso TEXT,
    submitted_iso TEXT,
    finished_iso TEXT
);

CREATE INDEX idx_generation_jobs_queue
    ON generation_jobs (status, priority DESC, created_iso, job_id);

CREATE INDEX idx_generation_jobs_claim
    ON generation_jobs (status, claim_expires_iso)
    WHERE claim_token IS NOT NULL;

CREATE UNIQUE INDEX idx_generation_jobs_external_prompt
    ON generation_jobs (external_prompt_id)
    WHERE external_prompt_id IS NOT NULL;

CREATE TABLE generation_job_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_iso TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES generation_jobs(job_id) ON DELETE CASCADE
);

CREATE INDEX idx_generation_job_events_job
    ON generation_job_events (job_id, event_id);

CREATE TABLE gpu_resource_leases (
    resource_name TEXT PRIMARY KEY,
    owner_kind TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    lease_token TEXT NOT NULL,
    fencing_token INTEGER NOT NULL,
    acquired_iso TEXT NOT NULL,
    heartbeat_iso TEXT NOT NULL,
    expires_iso TEXT NOT NULL,
    released_iso TEXT
);

CREATE INDEX idx_gpu_resource_leases_active
    ON gpu_resource_leases (expires_iso)
    WHERE released_iso IS NULL;
