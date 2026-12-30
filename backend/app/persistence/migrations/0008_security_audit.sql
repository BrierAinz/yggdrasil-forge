CREATE TABLE security_audit_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('succeeded', 'failed', 'denied')),
    request_id TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_iso TEXT NOT NULL
);

CREATE INDEX idx_security_audit_created
    ON security_audit_events (created_iso DESC);

CREATE INDEX idx_security_audit_type_outcome
    ON security_audit_events (event_type, outcome, created_iso DESC);
