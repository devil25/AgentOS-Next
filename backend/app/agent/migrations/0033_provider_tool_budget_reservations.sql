-- Persist provider-issued tool-call budget reservations before TurnLoop dispatch.
-- A reserved call remains charged after a crash, even if no operation row was
-- written yet, preventing a resumed run from exceeding its task-wide budget.
CREATE TABLE run_tool_budget_reservations (
    run_id TEXT NOT NULL,
    reservation_id TEXT NOT NULL,
    requested_calls INTEGER NOT NULL CHECK (requested_calls >= 1),
    baseline_operation_count INTEGER NOT NULL CHECK (baseline_operation_count >= 0),
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, reservation_id),
    FOREIGN KEY (run_id) REFERENCES agent_runs(run_id) ON DELETE CASCADE
);

CREATE INDEX idx_run_tool_budget_reservations_run
ON run_tool_budget_reservations(run_id);
