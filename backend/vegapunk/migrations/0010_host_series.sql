-- Host readings beyond the three totals in host_metrics: one row per metric and instance
-- (a core, a filesystem, a disk, an interface, a sensor). A long table, so a new metric is
-- a new collector and not a migration. res 0 is raw, 300 a 5-minute average; ts is Unix
-- seconds; instance is '' for a reading about the whole host.
CREATE TABLE host_series (
  host_id INTEGER NOT NULL DEFAULT 1,
  metric TEXT NOT NULL,
  instance TEXT NOT NULL DEFAULT '',
  res INTEGER NOT NULL,
  ts INTEGER NOT NULL,
  value REAL NOT NULL,
  PRIMARY KEY (host_id, metric, instance, res, ts)
) WITHOUT ROWID;
CREATE INDEX host_series_latest ON host_series (host_id, res, ts);

-- The filesystems last seen on a host: what each mount point is, for the screens.
CREATE TABLE host_filesystems (
  host_id INTEGER NOT NULL DEFAULT 1,
  mount TEXT NOT NULL,
  device TEXT NOT NULL,
  fstype TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  PRIMARY KEY (host_id, mount)
) WITHOUT ROWID;
