-- One row per agent run (a check, an investigation, a fix proposal, a fix, a chat answer, a
-- title), created when the run starts (`outcome` NULL while it runs), with its token use.
CREATE TABLE agent_runs (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (
        kind IN ('check', 'investigation', 'proposal', 'fix', 'chat', 'title')
    ),
    finding_id INTEGER REFERENCES findings (id) ON DELETE SET NULL,
    fix_id INTEGER REFERENCES fixes (id) ON DELETE SET NULL,
    conversation_id TEXT,
    subject TEXT,
    model TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    outcome TEXT,
    error TEXT,
    requests INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX agent_runs_finding ON agent_runs (finding_id, started_at);
CREATE INDEX agent_runs_kind ON agent_runs (kind, started_at);
CREATE INDEX agent_runs_started ON agent_runs (started_at);
CREATE INDEX agent_runs_fix ON agent_runs (fix_id);
CREATE INDEX agent_runs_conversation ON agent_runs (conversation_id, started_at);

-- What happened in a run: tool calls and results, the agent's notes and answer, errors.
-- Every text is redacted and cut before it is stored.
CREATE TABLE agent_run_events (
    run_id INTEGER NOT NULL REFERENCES agent_runs (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (
        kind IN ('request', 'tool_call', 'tool_result', 'notes', 'answer', 'error')
    ),
    name TEXT,
    text TEXT NOT NULL,
    PRIMARY KEY (run_id, position)
);

-- Optional prices per million tokens, for the cost of runs (not secret).
ALTER TABLE ai_settings ADD COLUMN price_in REAL;
ALTER TABLE ai_settings ADD COLUMN price_out REAL;
