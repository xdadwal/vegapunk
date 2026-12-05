-- Command requests: a fix can ask for a command the administrator must decide, and while
-- any is pending the fix is `waiting` (a live status). Each request is stored here.
--
-- SQLite cannot change a CHECK, so `fixes` is rebuilt, the way 0021 did it: with foreign
-- keys on, dropping the old table would delete its steps (ON DELETE CASCADE) and clear
-- `agent_runs.fix_id` (ON DELETE SET NULL), so both are kept aside first and put back.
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
        status IN (
            'proposed', 'approved', 'running', 'waiting', 'done', 'failed', 'rejected', 'stopped'
        )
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
    new_container_id TEXT,
    rollback_policy TEXT,
    reject_reason TEXT
);
INSERT INTO fixes_new (
    id, finding_id, finding_title, kind, target_id, target_name, summary, prompt,
    prompt_edited, status, report, created_at, decided_at, started_at, finished_at,
    verification, verified_at, approved_by, rollback_container, new_container_id,
    rollback_policy, reject_reason
)
SELECT
    id, finding_id, finding_title, kind, target_id, target_name, summary, prompt,
    prompt_edited, status, report, created_at, decided_at, started_at, finished_at,
    verification, verified_at, approved_by, rollback_container, new_container_id,
    rollback_policy, reject_reason
FROM fixes;
DROP TABLE fixes;
ALTER TABLE fixes_new RENAME TO fixes;

CREATE UNIQUE INDEX fixes_live ON fixes (finding_id)
    WHERE status IN ('proposed', 'approved', 'running', 'waiting');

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

CREATE TABLE command_requests (
    id INTEGER PRIMARY KEY,
    fix_id INTEGER NOT NULL REFERENCES fixes (id) ON DELETE CASCADE,
    command TEXT NOT NULL,
    reason TEXT NOT NULL,
    as_root INTEGER NOT NULL CHECK (as_root IN (0, 1)),
    source TEXT NOT NULL CHECK (source IN ('agent', 'decision')),
    state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'running', 'ran', 'skipped')),
    created_at TEXT NOT NULL,
    decided_at TEXT,
    decided_command TEXT,
    timeout INTEGER CHECK (timeout IS NULL OR timeout IN (60, 120, 300, 600)),
    step_position INTEGER,
    skipped_by TEXT CHECK (skipped_by IN ('admin', 'auto'))
);
CREATE INDEX command_requests_fix ON command_requests (fix_id, id);
