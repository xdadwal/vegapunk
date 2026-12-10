-- A fix on a daily check's finding is judged by the next daily checks (2026-12-10): it is
-- `pending` until one says the problem is gone (`verified`) or back (`not_verified`), and
-- after 3 that didn't see it either way it ends `not_seen`. `verify_checks` counts the daily
-- checks that judged it so far: NULL for a fix the daily checks don't judge (a rule's
-- finding is watched through its signal), 0 to 3 for one they do.
--
-- SQLite cannot change a CHECK, so `fixes` is rebuilt the way 0026 did it: with foreign keys
-- on, dropping the old table would delete its steps and command requests (ON DELETE CASCADE)
-- and clear `agent_runs.fix_id` (ON DELETE SET NULL), so all three are kept aside first and
-- put back.
CREATE TEMP TABLE fix_steps_keep AS SELECT * FROM fix_steps;
CREATE TEMP TABLE command_requests_keep AS SELECT * FROM command_requests;
CREATE TEMP TABLE run_fix_keep AS SELECT id, fix_id FROM agent_runs WHERE fix_id IS NOT NULL;
DROP TABLE fix_steps;
DROP TABLE command_requests;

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
        verification IN ('pending', 'verified', 'not_verified', 'not_seen', 'not_applicable')
    ),
    verified_at TEXT,
    approved_by TEXT CHECK (approved_by IN ('you', 'auto-fix')),
    rollback_container TEXT,
    new_container_id TEXT,
    rollback_policy TEXT,
    reject_reason TEXT,
    ran_out TEXT CHECK (ran_out IS NULL OR ran_out IN ('actions', 'steps', 'time')),
    agent_outcome TEXT
        CHECK (agent_outcome IS NULL OR agent_outcome IN ('applied', 'partly', 'not_applied')),
    agent_reason TEXT,
    verify_checks INTEGER CHECK (verify_checks IS NULL OR verify_checks BETWEEN 0 AND 3)
);
INSERT INTO fixes_new (
    id, finding_id, finding_title, kind, target_id, target_name, summary, prompt,
    prompt_edited, status, report, created_at, decided_at, started_at, finished_at,
    verification, verified_at, approved_by, rollback_container, new_container_id,
    rollback_policy, reject_reason, ran_out, agent_outcome, agent_reason
)
SELECT
    id, finding_id, finding_title, kind, target_id, target_name, summary, prompt,
    prompt_edited, status, report, created_at, decided_at, started_at, finished_at,
    verification, verified_at, approved_by, rollback_container, new_container_id,
    rollback_policy, reject_reason, ran_out, agent_outcome, agent_reason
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
INSERT INTO command_requests (
    id, fix_id, command, reason, as_root, source, state, created_at, decided_at,
    decided_command, timeout, step_position, skipped_by
)
SELECT
    id, fix_id, command, reason, as_root, source, state, created_at, decided_at,
    decided_command, timeout, step_position, skipped_by
FROM command_requests_keep;

UPDATE agent_runs SET fix_id = (SELECT fix_id FROM run_fix_keep WHERE run_fix_keep.id = agent_runs.id)
    WHERE id IN (SELECT id FROM run_fix_keep);
DROP TABLE fix_steps_keep;
DROP TABLE command_requests_keep;
DROP TABLE run_fix_keep;
