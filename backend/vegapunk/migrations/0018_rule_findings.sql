-- Rule findings: the exit code of a stopped container, and where the agent is on a finding.
ALTER TABLE containers ADD COLUMN exit_code INTEGER;
ALTER TABLE findings ADD COLUMN agent_state TEXT NOT NULL DEFAULT 'done'
    CHECK (agent_state IN ('waiting', 'done', 'none', 'failed', 'off'));
