"""Reads shared by the API routes."""

import re
import sqlite3
from datetime import datetime

from vegapunk.capture.hosts import LOCAL_HOST_ID
from vegapunk.capture.status import container_status
from vegapunk.timefmt import from_ts, z  # noqa: F401  (re-exported)

STALE_AFTER_INTERVALS = 3

# Newest raw sample per container, joined on.
_WITH_LATEST_SAMPLE = (
    "SELECT c.*, m.cpu_pct AS m_cpu, m.mem_used AS m_mem, m.mem_limit AS m_limit, m.ts AS m_ts "
    "FROM containers c LEFT JOIN container_metrics m ON m.container_id = c.id AND m.res = 0 "
    "AND m.ts = (SELECT MAX(ts) FROM container_metrics WHERE container_id = c.id AND res = 0) "
)

# A name can briefly belong to two live rows (an old container and its replacement). Only the
# most recently seen one counts.
_LIVE = (
    "WHERE c.host_id = ? AND c.removed_at IS NULL AND c.id = (SELECT c2.id FROM containers c2 "
    "WHERE c2.host_id = c.host_id AND c2.name = c.name AND c2.removed_at IS NULL "
    "ORDER BY c2.last_seen_at DESC, c2.first_seen_at DESC, c2.id DESC LIMIT 1)"
)


def item(row: sqlite3.Row, *, now: datetime, interval: int, removed: bool = False) -> dict:
    """One container as the API returns it. Current values are shown only while the newest
    sample is recent, and never for a removed container."""
    fresh = (
        not removed
        and row["m_ts"] is not None
        and row["m_ts"] >= now.timestamp() - STALE_AFTER_INTERVALS * interval
    )
    stopped = not removed and row["state"] in ("exited", "dead")
    return {
        "id": row["id"],
        "name": row["name"],
        "image": row["image"],
        "state": row["state"],
        "health": row["health"],
        "status": "offline" if removed else container_status(row["state"], row["health"]),
        "removed": removed,
        "restart_count": row["restart_count"],
        "started_at": z(row["started_at"]),
        "cpu_pct": row["m_cpu"] if fresh else None,
        "mem_used": row["m_mem"] if fresh else None,
        "mem_limit": row["m_limit"] if fresh else None,
        # When a stopped container stopped, and how: only while it is stopped, so the exit of
        # a container started again since is not shown as news.
        "stopped_at": _stop_time(row["exit_marker"]) if stopped else None,
        "exit_code": row["exit_code"] if stopped else None,
    }


def _stop_time(marker: str | None) -> str | None:
    """Docker's FinishedAt as an ISO time with a Z. Docker writes nanoseconds, which Python
    reads only up to microseconds, so the fraction is cut to six digits; anything else that
    doesn't read as a time is None."""
    if not marker:
        return None
    try:
        return z(re.sub(r"(\.\d{6})\d+", r"\1", marker))
    except ValueError:
        return None


def restarts_in_a_day(conn: sqlite3.Connection, container_id: str, now: datetime) -> list:
    """The restarts Vegapunk recorded for this Docker id in the 24 hours before `now`, newest
    first: rows of `ts`, `restart_count` and `previous_count`. Keyed by Docker id, so a
    recreated container starts from zero."""
    return conn.execute(
        "SELECT ts, restart_count, previous_count FROM container_restarts "
        "WHERE container_id = ? AND ts >= ? ORDER BY ts DESC",
        (container_id, int(now.timestamp()) - 86_400),
    ).fetchall()


def restart_total(rows: list) -> int:
    """How many restarts those rows add up to (one record can cover several)."""
    return sum(max(0, r["restart_count"] - r["previous_count"]) for r in rows)


def live_container_rows(
    conn: sqlite3.Connection, host_id: int = LOCAL_HOST_ID
) -> list[sqlite3.Row]:
    return conn.execute(_WITH_LATEST_SAMPLE + _LIVE, (host_id,)).fetchall()


def container_row_by_name(
    conn: sqlite3.Connection, name: str, host_id: int = LOCAL_HOST_ID
) -> tuple[sqlite3.Row, bool] | None:
    """The host's live container with this name, else its most recently seen removed one."""
    live = conn.execute(
        _WITH_LATEST_SAMPLE + "WHERE c.host_id = ? AND c.name = ? AND c.removed_at IS NULL "
        "ORDER BY c.last_seen_at DESC, c.first_seen_at DESC, c.id DESC LIMIT 1",
        (host_id, name),
    ).fetchone()
    if live is not None:
        return live, False
    gone = conn.execute(
        _WITH_LATEST_SAMPLE + "WHERE c.host_id = ? AND c.name = ? AND c.removed_at IS NOT NULL "
        "ORDER BY c.last_seen_at DESC, c.id DESC LIMIT 1",
        (host_id, name),
    ).fetchone()
    return (gone, True) if gone is not None else None
