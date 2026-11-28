-- Captured data is keyed by host, so a second host can be added later without rewriting
-- storage. There is still exactly one: the host Vegapunk runs on, id 1, key 'local'.
CREATE TABLE hosts (
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  hostname TEXT,
  os TEXT,
  kernel TEXT,
  docker_version TEXT,
  cpu_count INTEGER,
  mem_total INTEGER,
  boot_time TEXT,
  cpu_model TEXT
);
INSERT INTO hosts (id, key) VALUES (1, 'local');
UPDATE hosts SET (hostname, os, kernel, docker_version, cpu_count, mem_total, boot_time) =
  (SELECT hostname, os, kernel, docker_version, cpu_count, mem_total, boot_time FROM host WHERE id = 1)
  WHERE id = 1 AND EXISTS (SELECT 1 FROM host WHERE id = 1);
DROP TABLE host;

CREATE TABLE host_metrics_new (
  host_id INTEGER NOT NULL DEFAULT 1,
  res INTEGER NOT NULL,
  ts INTEGER NOT NULL,
  cpu_pct REAL,
  mem_used INTEGER,
  mem_total INTEGER,
  disk_used INTEGER,
  disk_total INTEGER,
  PRIMARY KEY (host_id, res, ts)
) WITHOUT ROWID;
INSERT INTO host_metrics_new (host_id, res, ts, cpu_pct, mem_used, mem_total, disk_used, disk_total)
  SELECT 1, res, ts, cpu_pct, mem_used, mem_total, disk_used, disk_total FROM host_metrics;
DROP TABLE host_metrics;
ALTER TABLE host_metrics_new RENAME TO host_metrics;

CREATE TABLE capture_status_new (
  host_id INTEGER NOT NULL DEFAULT 1,
  source TEXT NOT NULL,
  last_attempt_at TEXT NOT NULL,
  last_success_at TEXT,
  last_error TEXT,
  PRIMARY KEY (host_id, source)
) WITHOUT ROWID;
INSERT INTO capture_status_new (host_id, source, last_attempt_at, last_success_at, last_error)
  SELECT 1, source, last_attempt_at, last_success_at, last_error FROM capture_status;
DROP TABLE capture_status;
ALTER TABLE capture_status_new RENAME TO capture_status;

ALTER TABLE containers ADD COLUMN host_id INTEGER NOT NULL DEFAULT 1;
CREATE INDEX containers_host ON containers (host_id, name);
