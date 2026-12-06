-- A container's network and disk traffic, in bytes a second over each capture interval:
-- received and sent over all of its interfaces, and read from and written to disk. NULL
-- where Docker gives no counters (host networking has no network counters), on a
-- container's first sample, and for samples recorded before this migration.
ALTER TABLE container_metrics ADD COLUMN net_rx REAL;
ALTER TABLE container_metrics ADD COLUMN net_tx REAL;
ALTER TABLE container_metrics ADD COLUMN disk_read REAL;
ALTER TABLE container_metrics ADD COLUMN disk_write REAL;
