-- A conversation may be about one container (by Docker id, so a recreated container starts a
-- new one), and a container has at most one. The link goes when the container's row is pruned.
ALTER TABLE conversations ADD COLUMN container_id TEXT REFERENCES containers(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX conversations_container ON conversations (container_id) WHERE container_id IS NOT NULL;
