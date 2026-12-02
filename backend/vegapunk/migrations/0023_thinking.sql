-- Thinking and effort (docs/plans/2026-12-02-thinking-and-effort.md).
-- What a model was measured to support, per server and model. No secret is kept here.
CREATE TABLE ai_capabilities (
    base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    switch TEXT CHECK (switch IN ('thinking', 'template')),
    effort INTEGER NOT NULL DEFAULT 0,
    reasoned INTEGER NOT NULL DEFAULT 0,
    measured_at TEXT NOT NULL,
    PRIMARY KEY (base_url, model)
);
-- The administrator's choice, one for every run. NULL is the model's default.
ALTER TABLE ai_settings ADD COLUMN thinking TEXT CHECK (thinking IN ('on', 'off'));
ALTER TABLE ai_settings ADD COLUMN effort TEXT CHECK (effort IN ('low', 'medium', 'high'));
-- When a run's provider refused the thinking fields (400 or 422 with fields sent).
ALTER TABLE ai_settings ADD COLUMN thinking_refused_at TEXT;
-- What each run actually sent. NULL: the model's default (nothing sent for it).
ALTER TABLE agent_runs ADD COLUMN thinking TEXT;
ALTER TABLE agent_runs ADD COLUMN effort TEXT;
