-- GitHub repositories the administrator linked, with what was last read about each (its
-- description, default branch and latest release), so screens never wait for GitHub.
CREATE TABLE github_repos (
  id INTEGER PRIMARY KEY,
  owner TEXT NOT NULL,
  name TEXT NOT NULL,
  key TEXT NOT NULL UNIQUE,  -- "owner/name" in lower case: GitHub names ignore case
  added_at TEXT NOT NULL,
  description TEXT,
  default_branch TEXT,
  private INTEGER NOT NULL DEFAULT 0,
  latest_tag TEXT,
  latest_name TEXT,
  latest_at TEXT,
  latest_url TEXT,
  checked_at TEXT,
  error TEXT
);

-- A container's repository when the administrator chose it. No row means "match it
-- automatically"; a row with no repo means "none". Kept by container name, so it survives
-- the container being recreated.
CREATE TABLE container_repos (
  host_id INTEGER NOT NULL DEFAULT 1,
  container TEXT NOT NULL,
  repo_id INTEGER REFERENCES github_repos(id) ON DELETE CASCADE,
  PRIMARY KEY (host_id, container)
) WITHOUT ROWID;

-- An optional GitHub token, encrypted like the AI provider's key.
CREATE TABLE github_settings (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  token_encrypted TEXT,
  token_hint TEXT
);
