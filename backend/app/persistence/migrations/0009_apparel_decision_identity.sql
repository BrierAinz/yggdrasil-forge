ALTER TABLE apparel_approvals ADD COLUMN decision_id TEXT;
ALTER TABLE apparel_approvals ADD COLUMN actor_id TEXT;
ALTER TABLE apparel_approvals ADD COLUMN actor_type TEXT;

CREATE UNIQUE INDEX idx_apparel_approvals_decision_id
    ON apparel_approvals (decision_id)
    WHERE decision_id IS NOT NULL;
