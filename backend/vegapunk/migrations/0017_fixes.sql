CREATE TABLE fixes (
    id INTEGER PRIMARY KEY,
    finding_id INTEGER REFERENCES findings (id) ON DELETE SET NULL,
    finding_title TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('container', 'host', 'repository')),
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
    finished_at TEXT
);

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
