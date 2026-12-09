-- Access tokens for external agents (Claude Code, Codex, ...) reading Vegapunk over MCP at
-- /mcp. A token is shown once and stored only as the SHA-256 of the whole token (`vp_` and 32
-- random bytes: high entropy, so no salt is needed). `scopes` is a space-separated set; the
-- only scope today is `read`, so writing can be added later as a new scope. `expires_at` NULL
-- never expires; `revoked_at` is set by Revoke, and the row is kept until it is pruned.
CREATE TABLE access_tokens (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    scopes TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    last_used_at TEXT,
    revoked_at TEXT
);

-- One row per tool call made with a token, pruned with agent runs (`capture.run_keep`).
CREATE TABLE access_token_uses (
    id INTEGER PRIMARY KEY,
    token_id INTEGER NOT NULL REFERENCES access_tokens (id) ON DELETE CASCADE,
    tool TEXT NOT NULL,
    at TEXT NOT NULL
);

CREATE INDEX access_token_uses_at ON access_token_uses (at);
CREATE INDEX access_token_uses_token ON access_token_uses (token_id, at);
