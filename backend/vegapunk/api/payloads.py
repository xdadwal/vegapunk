"""What the API says about the host and its containers.

One place builds these, so the routes and the agent's tools can never disagree about
what the screens show.
"""

import re
import sqlite3
from datetime import UTC, datetime

from vegapunk.api.metrics import series
from vegapunk.api.queries import (
    STALE_AFTER_INTERVALS,
    container_row_by_name,
    from_ts,
    item,
    live_container_rows,
    restart_total,
    restarts_in_a_day,
    z,
)
from vegapunk.capture.collectors import DETAIL_SOURCE, SOURCES
from vegapunk.capture.hosts import LOCAL_HOST_ID, list_hosts

# Docker's own rule for container names. A "/" can never appear, which matters because an
# encoded slash is decoded before routing and could not be matched there anyway.
NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
_ORDER = {"offline": 0, "degraded": 1, "unknown": 2, "online": 3}


def _sources(
    conn: sqlite3.Connection, host_id: int, *, interval: int, started_at: datetime, now: datetime
) -> dict:
    found = conn.execute("SELECT * FROM capture_status WHERE host_id = ?", (host_id,))
    rows = {r["source"]: r for r in found}
    out = {}
    for name in SOURCES:
        row = rows.get(name)
        ok = row is not None and row["last_error"] is None
        last_success = row["last_success_at"] if row else None
        since = datetime.fromisoformat(last_success) if last_success else started_at
        out[name] = {
            "ok": ok,
            "stale": (now - since).total_seconds() > STALE_AFTER_INTERVALS * interval,
            "last_success_at": z(last_success),
            "error": row["last_error"] if row is not None and not ok else None,
        }
    return out


def hosts_payload(conn: sqlite3.Connection) -> dict:
    """The hosts there are. One today; the list is what a screen for several would read."""
    return {
        "items": [
            {"key": row["key"], "name": row["name"], "hostname": row["hostname"], "os": row["os"]}
            for row in list_hosts(conn)
        ]
    }


def host_payload(
    conn: sqlite3.Connection,
    *,
    interval: int,
    started_at: datetime,
    now: datetime,
    host_id: int = LOCAL_HOST_ID,
) -> dict:
    facts = conn.execute("SELECT * FROM hosts WHERE id = ?", (host_id,)).fetchone()
    latest = conn.execute(
        "SELECT * FROM host_metrics WHERE host_id = ? AND res = 0 ORDER BY ts DESC LIMIT 1",
        (host_id,),
    ).fetchone()
    statuses = [
        item(r, now=now, interval=interval)["status"] for r in live_container_rows(conn, host_id)
    ]
    return {
        "key": facts["key"] if facts else None,
        # The administrator's own name for the host, shown instead of `hostname` when set.
        "name": facts["name"] if facts else None,
        # The server's clock, so "4s ago" and uptime are right whatever the browser's says.
        "now": z(now),
        "hostname": facts["hostname"] if facts else None,
        "os": facts["os"] if facts else None,
        "kernel": facts["kernel"] if facts else None,
        "docker_version": facts["docker_version"] if facts else None,
        "cpu_count": facts["cpu_count"] if facts else None,
        "boot_time": z(facts["boot_time"]) if facts else None,
        "latest": None
        if latest is None
        else {
            "observed_at": from_ts(latest["ts"]),
            "cpu_pct": latest["cpu_pct"],
            "mem_used": latest["mem_used"],
            "mem_total": latest["mem_total"],
            "disk_used": latest["disk_used"],
            "disk_total": latest["disk_total"],
        },
        "containers": {
            "total": len(statuses),
            "running": statuses.count("online"),
            "needs_attention": statuses.count("degraded") + statuses.count("offline"),
        },
        "capture": {
            "interval_seconds": interval,
            "sources": _sources(conn, host_id, interval=interval, started_at=started_at, now=now),
        },
    }


def _pct(used, total) -> float | None:
    if used is None or not total:
        return None
    return round(used / total * 100, 1)


def host_metrics_payload(
    conn: sqlite3.Connection, *, range_: str, interval: int, host_id: int = LOCAL_HOST_ID
) -> dict:
    resolution, rows = series(
        conn,
        table="host_metrics",
        key_sql="host_id = ?",
        key_params=(host_id,),
        columns=("cpu_pct", "mem_used", "mem_total", "disk_used", "disk_total"),
        range_=range_,
        raw_interval=interval,
    )
    return {
        "range": range_,
        "resolution_seconds": resolution,
        "points": [
            {
                "ts": r["ts"],
                "cpu_pct": None if r["cpu_pct"] is None else round(r["cpu_pct"], 1),
                "mem_pct": _pct(r["mem_used"], r["mem_total"]),
                "disk_pct": _pct(r["disk_used"], r["disk_total"]),
            }
            for r in rows
        ],
    }


MAX_SERIES_INSTANCES = 16


def _named(values: dict, *metrics: str) -> list[dict]:
    """Rows of per-instance readings: [{"name": instance, metric: value, ...}], by name."""
    names = sorted({name for metric in metrics for name in values.get(metric, {})})
    return [{"name": n, **{m: values.get(m, {}).get(n) for m in metrics}} for n in names]


def _whole(value: float | None) -> int | None:
    """Bytes are stored as REAL like every reading, and shown as whole numbers."""
    return None if value is None else int(value)


def host_detail_payload(
    conn: sqlite3.Connection,
    *,
    interval: int,
    now: datetime,
    configured: bool,
    host_id: int = LOCAL_HOST_ID,
) -> dict:
    """The newest deeper readings of a host: load, swap, each core, filesystem, disk,
    interface and sensor. `configured` says whether this Vegapunk was given the host's
    mounts at all; `available` whether there are recent readings to show."""
    facts = conn.execute("SELECT cpu_model FROM hosts WHERE id = ?", (host_id,)).fetchone()
    status = conn.execute(
        "SELECT last_error FROM capture_status WHERE host_id = ? AND source = ?",
        (host_id, DETAIL_SOURCE),
    ).fetchone()
    newest = conn.execute(
        "SELECT MAX(ts) FROM host_series WHERE host_id = ? AND res = 0", (host_id,)
    ).fetchone()[0]
    fresh = newest is not None and newest >= now.timestamp() - STALE_AFTER_INTERVALS * interval
    values: dict[str, dict[str, float]] = {}
    if fresh:
        rows = conn.execute(
            "SELECT metric, instance, value FROM host_series "
            "WHERE host_id = ? AND res = 0 AND ts = ?",
            (host_id, newest),
        )
        for row in rows:
            values.setdefault(row["metric"], {})[row["instance"]] = row["value"]

    def whole(metric: str) -> float | None:
        return values.get(metric, {}).get("")

    kinds = {
        r["mount"]: r
        for r in conn.execute("SELECT * FROM host_filesystems WHERE host_id = ?", (host_id,))
    }
    filesystems = [
        {
            "mount": row["name"],
            "device": kinds[row["name"]]["device"] if row["name"] in kinds else None,
            "fstype": kinds[row["name"]]["fstype"] if row["name"] in kinds else None,
            "used": _whole(row["fs_used"]),
            "total": _whole(row["fs_total"]),
        }
        for row in _named(values, "fs_used", "fs_total")
    ]
    cores = sorted(values.get("cpu_core", {}).items(), key=lambda i: (len(i[0]), i[0]))
    return {
        "configured": configured,
        "available": fresh,
        "error": status["last_error"] if status is not None else None,
        "observed_at": from_ts(newest) if fresh else None,
        "cpu_model": facts["cpu_model"] if facts else None,
        "load": None
        if whole("load1") is None
        else {"1": whole("load1"), "5": whole("load5"), "15": whole("load15")},
        "swap": None
        if whole("swap_total") is None
        else {"used": _whole(whole("swap_used")), "total": _whole(whole("swap_total"))},
        "cores": [{"name": name, "pct": pct} for name, pct in cores],
        "filesystems": filesystems,
        "disks": _named(values, "disk_read", "disk_write"),
        "interfaces": _named(values, "net_rx", "net_tx"),
        "temperatures": [
            t for t in _named(values, "temp", "temp_high", "temp_crit") if t["temp"] is not None
        ],
    }


def host_series_payload(
    conn: sqlite3.Connection,
    *,
    metric: str,
    range_: str,
    interval: int,
    host_id: int = LOCAL_HOST_ID,
) -> dict:
    """One metric's history, a series per instance. At most MAX_SERIES_INSTANCES series:
    the instances with the highest recent values, so a host with many of something still
    gets a chart it can read. `metric` must already be one of `records.METRICS`."""
    newest = conn.execute(
        "SELECT MAX(ts) FROM host_series WHERE host_id = ? AND metric = ? AND res = 0",
        (host_id, metric),
    ).fetchone()[0]
    ranked = conn.execute(
        "SELECT instance FROM host_series WHERE host_id = ? AND metric = ? AND res = 0 "
        "AND ts = ? ORDER BY value DESC, instance LIMIT ?",
        (host_id, metric, newest, MAX_SERIES_INSTANCES),
    ).fetchall()
    resolution = interval
    instances = []
    for row in ranked:
        resolution, rows = series(
            conn,
            table="host_series",
            key_sql="host_id = ? AND metric = ? AND instance = ?",
            key_params=(host_id, metric, row["instance"]),
            columns=("value",),
            range_=range_,
            raw_interval=interval,
        )
        points = [
            {"ts": r["ts"], "value": None if r["value"] is None else round(r["value"], 2)}
            for r in rows
        ]
        instances.append({"instance": row["instance"], "points": points})
    instances.sort(key=lambda i: (len(i["instance"]), i["instance"]))
    return {
        "metric": metric,
        "range": range_,
        "resolution_seconds": resolution,
        "instances": instances,
    }


def containers_payload(conn: sqlite3.Connection, *, interval: int, now: datetime) -> dict:
    items = [item(r, now=now, interval=interval) for r in live_container_rows(conn)]
    items.sort(key=lambda i: (_ORDER[i["status"]], i["name"]))
    return {"total": len(items), "items": items}


def container_payload(
    conn: sqlite3.Connection, name: str, *, range_: str, interval: int, now: datetime
) -> dict | None:
    """One container with its history, or None if the name is invalid or unknown."""
    found = container_row_by_name(conn, name) if NAME.match(name) else None
    if found is None:
        return None
    row, removed = found
    resolution, points = series(
        conn,
        table="container_metrics",
        key_sql="container_id = ?",
        key_params=(row["id"],),
        columns=(
            "cpu_pct",
            "mem_used",
            "mem_limit",
            "net_rx",
            "net_tx",
            "disk_read",
            "disk_write",
        ),
        range_=range_,
        raw_interval=interval,
    )
    return {
        **item(row, now=now, interval=interval, removed=removed),
        "now": z(now),  # the server's clock, for "started 3 h ago" and uptime
        # The last listing that had it, for the page's "last sync".
        "seen_at": z(row["last_seen_at"]),
        # The restarts of the last 24 hours, which say more than Docker's lifetime count.
        "restarts_24h": restart_total(restarts_in_a_day(conn, row["id"], now)),
        "metrics": {"range": range_, "resolution_seconds": resolution, "points": points},
    }


def utcnow() -> datetime:
    return datetime.now(UTC)
