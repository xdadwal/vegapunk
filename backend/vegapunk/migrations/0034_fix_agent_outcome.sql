-- What a fix's agent said it achieved, asked once its run ended normally: 'applied' (the change
-- the fix describes was made and is in place), 'partly' (some of it) or 'not_applied' (nothing
-- changed, or every change was undone). NULL when it was not asked (the run failed, timed out
-- or was stopped), its answer couldn't be read, and for fixes recorded before this migration.
-- `agent_reason` is its one-line reason.
ALTER TABLE fixes ADD COLUMN agent_outcome TEXT
    CHECK (agent_outcome IS NULL OR agent_outcome IN ('applied', 'partly', 'not_applied'));
ALTER TABLE fixes ADD COLUMN agent_reason TEXT;
