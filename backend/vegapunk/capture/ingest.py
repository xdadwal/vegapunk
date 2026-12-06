"""The one place captured data enters the database.

It depends only on the normalized records, never on how they were captured, and it is
safe to repeat: the same records at the same time leave the same rows.
"""

import sqlite3
from collections.abc import Iterable
from datetime import datetime

from vegapunk.capture.hosts import LOCAL_HOST_ID
from vegapunk.capture.records import (
    METRICS,
    ContainerList,
    ContainerSample,
    HostFacts,
    HostInventory,
    HostReadings,
    HostSample,
    Record,
)
from vegapunk.db import transaction


def _store_facts(conn: sqlite3.Connection, host_id: int, r: HostFacts) -> None:
    conn.execute(
        "UPDATE hosts SET hostname = ?, os = ?, kernel = ?, docker_version = ?, cpu_count = ?, "
        "mem_total = ? WHERE id = ?",
        (r.hostname, r.os, r.kernel, r.docker_version, r.cpu_count, r.mem_total, host_id),
    )


def _store_host_sample(conn: sqlite3.Connection, host_id: int, ts: int, r: HostSample) -> None:
    conn.execute("UPDATE hosts SET boot_time = ? WHERE id = ?", (r.boot_time.isoformat(), host_id))
    conn.execute(
        "INSERT OR REPLACE INTO host_metrics "
        "(host_id, res, ts, cpu_pct, mem_used, mem_total, disk_used, disk_total) "
        "VALUES (?, 0, ?, ?, ?, ?, ?, ?)",
        (host_id, ts, r.cpu_pct, r.mem_used, r.mem_total, r.disk_used, r.disk_total),
    )


def _store_container_list(
    conn: sqlite3.Connection, host_id: int, ts: int, at: str, r: ContainerList
) -> None:
    for c in r.items:
        stored = conn.execute(
            "SELECT restart_count FROM containers WHERE id = ?", (c.id,)
        ).fetchone()
        if stored is not None and stored["restart_count"] != c.restart_count:
            conn.execute(
                "INSERT OR REPLACE INTO container_restarts "
                "(container_id, ts, restart_count, previous_count) VALUES (?, ?, ?, ?)",
                (c.id, ts, c.restart_count, stored["restart_count"]),
            )
        conn.execute(
            "INSERT INTO containers (id, name, image, state, health, restart_count, started_at, "
            "oom_killed, exit_marker, exit_code, first_seen_at, last_seen_at, removed_at, host_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?) "
            "ON CONFLICT (id) DO UPDATE SET name = excluded.name, image = excluded.image, "
            "state = excluded.state, health = excluded.health, "
            "restart_count = excluded.restart_count, started_at = excluded.started_at, "
            "oom_killed = excluded.oom_killed, exit_marker = excluded.exit_marker, "
            "exit_code = excluded.exit_code, "
            "last_seen_at = excluded.last_seen_at, removed_at = NULL",
            (
                c.id,
                c.name,
                c.image,
                c.state,
                c.health,
                c.restart_count,
                c.started_at.isoformat() if c.started_at else None,
                int(c.oom_killed),
                c.exit_marker,
                c.exit_code,
                at,
                at,
                host_id,
            ),
        )
    ids = [c.id for c in r.items]
    marks = ",".join("?" * len(ids))
    # A complete listing of this host's containers says nothing about another host's.
    conn.execute(
        "UPDATE containers SET removed_at = ? WHERE host_id = ? AND removed_at IS NULL "
        f"AND id NOT IN ({marks})",
        (at, host_id, *ids),
    )


def _store_container_sample(conn: sqlite3.Connection, ts: int, r: ContainerSample) -> None:
    # A sample for a container we have never listed is dropped rather than orphaned.
    conn.execute(
        "INSERT OR REPLACE INTO container_metrics "
        "(container_id, res, ts, cpu_pct, mem_used, mem_limit, net_rx, net_tx, disk_read, "
        "disk_write) SELECT ?, 0, ?, ?, ?, ?, ?, ?, ?, ? "
        "WHERE EXISTS (SELECT 1 FROM containers WHERE id = ?)",
        (
            r.container_id,
            ts,
            r.cpu_pct,
            r.mem_used,
            r.mem_limit,
            r.net_rx,
            r.net_tx,
            r.disk_read,
            r.disk_write,
            r.container_id,
        ),
    )


def _store_readings(conn: sqlite3.Connection, host_id: int, ts: int, r: HostReadings) -> None:
    for reading in r.values:
        if reading.metric not in METRICS:
            raise ValueError(f"Unknown metric: {reading.metric}")
    conn.executemany(
        "INSERT OR REPLACE INTO host_series (host_id, metric, instance, res, ts, value) "
        "VALUES (?, ?, ?, 0, ?, ?)",
        [(host_id, v.metric, v.instance, ts, float(v.value)) for v in r.values],
    )


def _store_inventory(conn: sqlite3.Connection, host_id: int, at: str, r: HostInventory) -> None:
    conn.execute(
        "UPDATE hosts SET cpu_model = ? WHERE id = ?",
        (r.cpu_model, host_id),
    )
    conn.execute("DELETE FROM host_filesystems WHERE host_id = ?", (host_id,))
    conn.executemany(
        "INSERT OR REPLACE INTO host_filesystems (host_id, mount, device, fstype, last_seen_at) "
        "VALUES (?, ?, ?, ?, ?)",
        [(host_id, f.mount, f.device, f.fstype, at) for f in r.filesystems],
    )


def ingest(
    conn: sqlite3.Connection,
    observed_at: datetime,
    records: Iterable[Record],
    *,
    host_id: int = LOCAL_HOST_ID,
) -> None:
    """Store what was observed on one host. Records never say which host they are from: the
    caller, who knows where it read them, does."""
    ts = int(observed_at.timestamp())
    at = observed_at.isoformat()
    # Samples go last so they can refer to containers listed in the same call.
    ordered = sorted(records, key=lambda r: isinstance(r, ContainerSample))
    with transaction(conn):
        if conn.execute("SELECT 1 FROM hosts WHERE id = ?", (host_id,)).fetchone() is None:
            raise ValueError(f"Unknown host: {host_id}")
        for record in ordered:
            match record:
                case HostFacts():
                    _store_facts(conn, host_id, record)
                case HostSample():
                    _store_host_sample(conn, host_id, ts, record)
                case ContainerList():
                    _store_container_list(conn, host_id, ts, at, record)
                case ContainerSample():
                    _store_container_sample(conn, ts, record)
                case HostReadings():
                    _store_readings(conn, host_id, ts, record)
                case HostInventory():
                    _store_inventory(conn, host_id, at, record)
                case _:
                    raise TypeError(f"Unknown record type: {type(record).__name__}")
