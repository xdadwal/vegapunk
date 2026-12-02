-- The agent's prompts that differ from their default (ai/prompts_store.py). The host
-- instructions saved with the AI provider become the "about_host" prompt; the column stays,
-- unused.
CREATE TABLE agent_prompts (
    key TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

INSERT INTO agent_prompts (key, text, updated_at)
SELECT 'about_host', instructions, updated_at FROM ai_settings
WHERE id = 1 AND trim(instructions, ' ' || char(9, 10, 13)) <> '';
