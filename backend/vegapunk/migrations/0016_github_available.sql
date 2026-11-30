-- The repositories the saved GitHub token can read, as GitHub last listed them, so Settings
-- can offer them to pick from without asking again. Forgotten with the token.
CREATE TABLE github_available (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  repos TEXT NOT NULL,
  fetched_at TEXT NOT NULL
);
