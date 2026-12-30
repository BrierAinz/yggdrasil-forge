ALTER TABLE pipeline_runs ADD COLUMN lease_token TEXT;
ALTER TABLE pipeline_runs ADD COLUMN lease_started_iso TEXT;

CREATE INDEX idx_pipeline_runs_lease
    ON pipeline_runs (lease_token)
    WHERE lease_token IS NOT NULL;
