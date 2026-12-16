-- Trace export: whether agent runs are traced, where the traces go, and how the last send
-- went. One row. `secret_key` and `otlp_headers` (a JSON object of name to value, as a
-- whole) are encrypted with crypto.py. `secret_for` and `headers_for` are the endpoints the
-- secret key and the header values were saved for: a saved secret is only sent there.
CREATE TABLE trace_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    destination TEXT NOT NULL DEFAULT 'langfuse' CHECK (destination IN ('langfuse', 'otlp')),
    langfuse_region TEXT NOT NULL DEFAULT 'eu' CHECK (langfuse_region IN ('eu', 'us', 'self')),
    langfuse_url TEXT,
    public_key TEXT,
    secret_key TEXT,
    secret_for TEXT,
    otlp_url TEXT,
    otlp_headers TEXT,
    headers_for TEXT,
    capture_content INTEGER NOT NULL DEFAULT 1,
    interval_minutes INTEGER NOT NULL DEFAULT 5 CHECK (interval_minutes IN (1, 5, 15, 60)),
    last_at TEXT,
    last_sent INTEGER,
    last_dropped INTEGER,
    last_caught_up INTEGER,
    last_error TEXT
);
INSERT INTO trace_settings (id) VALUES (1);
