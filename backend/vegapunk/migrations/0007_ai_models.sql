-- The models the AI provider last listed, kept so Settings can offer them without asking again.
-- A list belongs to the base URL it was fetched from.
CREATE TABLE ai_models (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  base_url TEXT NOT NULL,
  models TEXT NOT NULL,
  fetched_at TEXT NOT NULL
);
