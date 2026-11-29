-- A name the administrator gives a host, shown instead of the name the host reports (on
-- Docker Desktop that is always "docker-desktop", the name of Docker's own VM).
ALTER TABLE hosts ADD COLUMN name TEXT;

-- A conversation may be about one host, and a host has at most one.
ALTER TABLE conversations ADD COLUMN host_id INTEGER REFERENCES hosts(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX conversations_host ON conversations (host_id) WHERE host_id IS NOT NULL;
