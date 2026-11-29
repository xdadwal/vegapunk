-- The agent can be switched off without forgetting its provider: the settings and the key
-- stay, and nothing is sent to the provider until it is switched on again.
ALTER TABLE ai_settings ADD COLUMN active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1));
