ALTER TABLE pipeline_runs ADD COLUMN lease_heartbeat_iso TEXT;
ALTER TABLE pipeline_runs ADD COLUMN lease_expires_iso TEXT;

UPDATE pipeline_runs
SET lease_heartbeat_iso = COALESCE(lease_started_iso, updated_iso),
    lease_expires_iso = COALESCE(lease_started_iso, updated_iso)
WHERE lease_token IS NOT NULL;

CREATE INDEX idx_pipeline_runs_lease_expiry
    ON pipeline_runs (status, lease_expires_iso)
    WHERE lease_token IS NOT NULL;
