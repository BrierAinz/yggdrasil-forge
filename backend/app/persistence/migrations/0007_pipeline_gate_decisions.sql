CREATE TABLE pipeline_gate_decisions (
    decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    gate_name TEXT NOT NULL,
    decision INTEGER NOT NULL CHECK (decision IN (0, 1)),
    authority TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    created_iso TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES pipeline_runs(run_id) ON DELETE CASCADE
);

CREATE INDEX idx_pipeline_gate_decisions_run_gate
    ON pipeline_gate_decisions (run_id, gate_name, decision_id DESC);
