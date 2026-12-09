"""Short-term detail, long-term history.

Raw samples (res 0) are kept for `RAW_KEEP` (a day). Five-minute averages
(res 300) are kept for `capture.rollup_keep` (thirty days). Every retention is read from the
settings file at each prune. Roll-ups are rewritten each cycle for the last few buckets, so
repeating them is harmless and the current, partial bucket stays up to date.
"""

import sqlite3
from datetime import datetime, timedelta

from vegapunk.access import tokens as access_tokens
from vegapunk.db import transaction
from vegapunk.fixes import store as fixes
from vegapunk.options import Options
from vegapunk.runs import store as runs
from vegapunk.timefmt import z

# Raw samples, restart records (only the restart-loop rule reads them, no further back than
# `rules.restart_window`, at most a day) and investigation bookkeeping are kept this long.
RAW_KEEP = timedelta(days=1)
RESTART_KEEP = timedelta(days=1)
INVESTIGATION_KEEP = timedelta(days=7)

BUCKET = 300
RECENT = 600  # roll up the buckets touching the last ten minutes


def rollup(conn: sqlite3.Connection, now: datetime) -> None:
    end = int(now.timestamp())
    start = (end - RECENT) // BUCKET * BUCKET
    with transaction(conn):
        conn.execute(
            "INSERT OR REPLACE INTO host_metrics "
            "(host_id, res, ts, cpu_pct, mem_used, mem_total, disk_used, disk_total) "
            "SELECT host_id, ?, ts / ? * ?, AVG(cpu_pct), CAST(ROUND(AVG(mem_used)) AS INTEGER), "
            "CAST(ROUND(AVG(mem_total)) AS INTEGER), CAST(ROUND(AVG(disk_used)) AS INTEGER), "
            "CAST(ROUND(AVG(disk_total)) AS INTEGER) "
            "FROM host_metrics WHERE res = 0 AND ts >= ? AND ts <= ? GROUP BY host_id, ts / ?",
            (BUCKET, BUCKET, BUCKET, start, end, BUCKET),
        )
        conn.execute(
            "INSERT OR REPLACE INTO host_series (host_id, metric, instance, res, ts, value) "
            "SELECT host_id, metric, instance, ?, ts / ? * ?, AVG(value) FROM host_series "
            "WHERE res = 0 AND ts >= ? AND ts <= ? GROUP BY host_id, metric, instance, ts / ?",
            (BUCKET, BUCKET, BUCKET, start, end, BUCKET),
        )
        conn.execute(
            "INSERT OR REPLACE INTO container_metrics "
            "(container_id, res, ts, cpu_pct, mem_used, mem_limit, net_rx, net_tx, disk_read, "
            "disk_write) "
            "SELECT container_id, ?, ts / ? * ?, AVG(cpu_pct), "
            "CAST(ROUND(AVG(mem_used)) AS INTEGER), CAST(ROUND(AVG(mem_limit)) AS INTEGER), "
            "AVG(net_rx), AVG(net_tx), AVG(disk_read), AVG(disk_write) "
            "FROM container_metrics WHERE res = 0 AND ts >= ? AND ts <= ? "
            "GROUP BY container_id, ts / ?",
            (BUCKET, BUCKET, BUCKET, start, end, BUCKET),
        )


def prune(conn: sqlite3.Connection, now: datetime, options: Options | None = None) -> None:
    """Delete what is past its retention (`capture.*_keep`; the defaults when `options` is
    None), measured from now. Newer rows are never touched, however long the gap since the
    previous sample."""
    keep = (options or Options.defaults()).capture
    raw_cutoff = int((now - RAW_KEEP).timestamp())
    rollup_cutoff = int((now - keep.rollup_keep).timestamp())
    removed_cutoff = (now - keep.rollup_keep).isoformat()
    with transaction(conn):
        for table in ("host_metrics", "container_metrics", "host_series"):
            conn.execute(f"DELETE FROM {table} WHERE res = 0 AND ts < ?", (raw_cutoff,))
            conn.execute(f"DELETE FROM {table} WHERE res = ? AND ts < ?", (BUCKET, rollup_cutoff))
        conn.execute(
            "DELETE FROM container_restarts WHERE ts < ?",
            (int((now - RESTART_KEEP).timestamp()),),
        )
        for table in ("container_metrics", "container_restarts"):
            conn.execute(
                f"DELETE FROM {table} WHERE container_id IN "
                "(SELECT id FROM containers WHERE removed_at IS NOT NULL AND removed_at < ?)",
                (removed_cutoff,),
            )
        # A used OOM marker is kept while a container still carries it, so a container that
        # stays OOM-exited does not fire again once its record's time is up.
        conn.execute(
            "DELETE FROM investigations WHERE started_at < ? AND (marker IS NULL OR NOT EXISTS "
            "(SELECT 1 FROM containers WHERE containers.exit_marker = investigations.marker))",
            (z(now - INVESTIGATION_KEEP),),
        )
        # Open findings are kept at any age; evidence goes by ON DELETE CASCADE.
        conn.execute(
            "DELETE FROM findings WHERE (status = 'resolved' AND resolved_at < ?) "
            "OR (status = 'reviewed' AND reviewed_at < ?)",
            (z(now - keep.finding_keep),) * 2,
        )
        # A live fix is never pruned; the rest go `fix_keep` (30 days by default) after they end.
        conn.execute(
            f"DELETE FROM fixes WHERE status NOT IN {fixes.LIVE_SQL} "
            "AND COALESCE(finished_at, decided_at, created_at) < ?",
            (z(now - keep.fix_keep),),
        )
        # A proposal whose finding is gone can never be approved: it goes at once.
        conn.execute("DELETE FROM fixes WHERE finding_id IS NULL AND status = 'proposed'")
        # A run's events go with it, by ON DELETE CASCADE.
        runs.prune(conn, now - keep.run_keep)
        # External agents' tool calls, and tokens revoked or expired, go with agent runs.
        access_tokens.prune(conn, now - keep.run_keep)
        conn.execute(
            "DELETE FROM containers WHERE removed_at IS NOT NULL AND removed_at < ?",
            (removed_cutoff,),
        )
