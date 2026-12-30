ALTER TABLE apparel_approvals ADD COLUMN assurance_level TEXT NOT NULL DEFAULT 'unverified';
ALTER TABLE apparel_approvals ADD COLUMN authentication_method TEXT;
ALTER TABLE apparel_approvals ADD COLUMN attestation_provider TEXT;
ALTER TABLE apparel_approvals ADD COLUMN attestation_id TEXT;

CREATE UNIQUE INDEX idx_apparel_approvals_attestation_id
    ON apparel_approvals (attestation_id)
    WHERE attestation_id IS NOT NULL;

CREATE TABLE apparel_human_challenges (
    challenge_id TEXT PRIMARY KEY,
    nonce TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL,
    design_id TEXT NOT NULL,
    design_version INTEGER NOT NULL,
    gate_name TEXT NOT NULL,
    decision TEXT NOT NULL,
    artifact_digest TEXT NOT NULL,
    comment_sha256 TEXT NOT NULL,
    pipeline_run_id TEXT,
    action TEXT NOT NULL UNIQUE,
    reason TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    transport_actor_id TEXT NOT NULL,
    created_iso TEXT NOT NULL,
    expires_iso TEXT NOT NULL,
    consumed_iso TEXT,
    relay_run_id TEXT,
    relay_approval_id TEXT UNIQUE,
    approval_id TEXT UNIQUE,
    FOREIGN KEY (project_id, design_id, design_version)
        REFERENCES apparel_designs(project_id, design_id, version) ON DELETE RESTRICT,
    FOREIGN KEY (artifact_digest) REFERENCES artifacts(digest) ON DELETE RESTRICT,
    FOREIGN KEY (approval_id) REFERENCES apparel_approvals(approval_id) ON DELETE RESTRICT
);

CREATE INDEX idx_apparel_human_challenges_pending
    ON apparel_human_challenges (expires_iso, consumed_iso);
