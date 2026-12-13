-- Web search for the agent: whether it is on, the SearXNG address, and the sites whose
-- pages the agent may read freely. One row.
CREATE TABLE web_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    searxng_url TEXT,
    trusted_sites TEXT NOT NULL DEFAULT '[]'
);
INSERT INTO web_settings (id) VALUES (1);
