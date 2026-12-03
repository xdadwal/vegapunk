-- Fix actions: a `docker` kind (Docker itself, for clean-up), whether a fix was verified
-- after it ran, who approved it, the stopped copy an update keeps for rollback, and the
-- agent's permission level. `new_container_id` is the container an update made: a rollback
-- removes only that one.
--
-- SQLite cannot change a CHECK, so `fixes` is rebuilt. With foreign keys on, dropping the
-- old table would delete its steps (ON DELETE CASCADE) and clear `agent_runs.fix_id`
-- (ON DELETE SET NULL), so both are kept aside first and put back after.
CREATE TEMP TABLE fix_steps_keep AS SELECT * FROM fix_steps;
CREATE TEMP TABLE run_fix_keep AS SELECT id, fix_id FROM agent_runs WHERE fix_id IS NOT NULL;
DROP TABLE fix_steps;

CREATE TABLE fixes_new (
    id INTEGER PRIMARY KEY,
    finding_id INTEGER REFERENCES findings (id) ON DELETE SET NULL,
    finding_title TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('container', 'host', 'repository', 'docker')),
    target_id TEXT,
    target_name TEXT NOT NULL,
    summary TEXT NOT NULL,
    prompt TEXT NOT NULL,
    prompt_edited INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (
        status IN ('proposed', 'approved', 'running', 'done', 'failed', 'rejected', 'stopped')
    ),
    report TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    started_at TEXT,
    finished_at TEXT,
    verification TEXT NOT NULL DEFAULT 'not_applicable' CHECK (
        verification IN ('pending', 'verified', 'not_verified', 'not_applicable')
    ),
    verified_at TEXT,
    approved_by TEXT CHECK (approved_by IN ('you', 'auto-fix')),
    rollback_container TEXT,
    new_container_id TEXT
);
INSERT INTO fixes_new (
    id, finding_id, finding_title, kind, target_id, target_name, summary, prompt,
    prompt_edited, status, report, created_at, decided_at, started_at, finished_at
)
SELECT
    id, finding_id, finding_title, kind, target_id, target_name, summary, prompt,
    prompt_edited, status, report, created_at, decided_at, started_at, finished_at
FROM fixes;
-- A fix that was approved before this version was approved by the administrator.
UPDATE fixes_new SET approved_by = 'you' WHERE decided_at IS NOT NULL AND status <> 'rejected';
DROP TABLE fixes;
ALTER TABLE fixes_new RENAME TO fixes;

CREATE UNIQUE INDEX fixes_live ON fixes (finding_id)
    WHERE status IN ('proposed', 'approved', 'running');

CREATE TABLE fix_steps (
    fix_id INTEGER NOT NULL REFERENCES fixes (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    at TEXT NOT NULL,
    tool TEXT NOT NULL,
    input TEXT NOT NULL,
    output TEXT NOT NULL,
    ok INTEGER NOT NULL,
    PRIMARY KEY (fix_id, position)
);
INSERT INTO fix_steps (fix_id, position, at, tool, input, output, ok)
    SELECT fix_id, position, at, tool, input, output, ok FROM fix_steps_keep;
UPDATE agent_runs SET fix_id = (SELECT fix_id FROM run_fix_keep WHERE run_fix_keep.id = agent_runs.id)
    WHERE id IN (SELECT id FROM run_fix_keep);
DROP TABLE fix_steps_keep;
DROP TABLE run_fix_keep;

-- How much the agent may do on its own: one row.
CREATE TABLE agent_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    permission_level TEXT NOT NULL DEFAULT 'ask_first' CHECK (
        permission_level IN ('observe_only', 'ask_first', 'auto_fix')
    )
);
INSERT INTO agent_settings (id) VALUES (1);
