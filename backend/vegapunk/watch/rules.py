"""The watch rules: plain reads of stored data that say when something needs a look.

Rules never call the model and never read the clock; `now` is passed in. They return signals,
and the runner decides whether to investigate.
"""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from vegapunk.capture.hosts import LOCAL_HOST_ID
from vegapunk.host.actions import is_helper, is_rollback_copy
from vegapunk.options import Options
from vegapunk.watch.findings import used_markers

# Share of the expected samples needed before sustained high CPU or memory is trusted.
COVERAGE = 0.8
# Exit codes that count as a clean stop, not a crash: clean, Ctrl-C, killed, stopped.
CLEAN_EXIT_CODES = (0, 130, 137, 143)

# The thresholds are `rules.*` in the settings file, passed in by the runner each tick.
MAX_GAP_INTERVALS = 2  # largest allowed gap between samples, in capture intervals

Rule = Literal[
    "restart_loop",
    "oom_kill",
    "high_cpu",
    "high_memory",
    "disk_filling",
    "container_down",
    "container_unhealthy",
    "running_hot",
]


@dataclass(frozen=True)
class Signal:
    key: str
    rule: Rule
    subject: str
    summary: str
    marker: str | None = None  # set by oom_kill, so the runner can record it


# A rule finding's title until the agent writes its own. `{name}` is the subject.
RULE_TITLES: dict[Rule, str] = {
    "restart_loop": "{name} keeps restarting",
    "oom_kill": "{name} ran out of memory",
    "high_cpu": "Host CPU has been high",
    "high_memory": "{name} memory has been high",
    "disk_filling": "Storage is filling up",
    "container_down": "{name} stopped with an error",
    "container_unhealthy": "{name} is unhealthy",
    "running_hot": "Host is running hot",
}
HOST = "host"


def rule_title(signal: Signal) -> str:
    if signal.rule == "high_memory" and signal.subject == HOST:
        return "Host memory has been high"
    return RULE_TITLES[signal.rule].replace("{name}", signal.subject)


def _signal(rule: Rule, subject: str, summary: str, marker: str | None = None) -> Signal:
    return Signal(f"{rule}:{subject}", rule, subject, summary, marker)


def evaluate(
    conn: sqlite3.Connection,
    now: datetime,
    interval: int = 15,
    started_at: datetime | None = None,
    options: Options | None = None,
) -> list[Signal]:
    """The signals firing now. `started_at` is when this process started: an exit after it
    counts for `container_down` even before the container's first capture. `options` gives
    the thresholds (the defaults when None); `interval` is the capture interval in seconds."""
    r = (options or Options.defaults()).rules
    ts = int(now.timestamp())
    signals: list[Signal] = []
    signals += _restart_loops(conn, ts, r)
    signals += _oom_kills(conn)
    signals += _containers_down(conn, now, interval, started_at, r)
    signals += _containers_unhealthy(conn)
    signals += _host_sustained(conn, ts, interval, r)
    signals += _container_memory(conn, ts, interval, r)
    # One storage finding for the host: the measured disk first, else its fullest filesystem.
    signals += _disk(conn, ts, interval, r) or _filesystems(conn, ts, interval, r)
    signals += _running_hot(conn, ts, interval, r)
    return signals


def _minutes(span) -> str:
    return f"{max(1, round(span.total_seconds() / 60))} min"


def _current_containers(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """One row per name: the most recently seen row that is not removed (an old container and
    its replacement can share a name)."""
    rows = conn.execute(
        "SELECT * FROM containers WHERE host_id = ? AND removed_at IS NULL "
        "ORDER BY name, last_seen_at, id",
        (LOCAL_HOST_ID,),
    ).fetchall()
    latest = {r["name"]: r for r in rows}  # later rows overwrite earlier ones
    # A rollback copy Vegapunk kept is stopped on purpose, and a host-command helper is
    # short-lived: no rule is about either.
    return [
        r for r in latest.values() if not is_rollback_copy(r["name"]) and not is_helper(r["name"])
    ]


def _restart_loops(conn: sqlite3.Connection, now: int, r: Any) -> list[Signal]:
    since = now - int(r.restart_window.total_seconds())
    out = []
    for c in _current_containers(conn):
        rows = conn.execute(
            "SELECT ts, restart_count, previous_count FROM container_restarts "
            "WHERE container_id = ? AND ts >= ? AND ts <= ? ORDER BY ts",
            (c["id"], since, now),
        ).fetchall()
        n = sum(max(0, w["restart_count"] - w["previous_count"]) for w in rows)
        if n >= r.restarts:
            minutes = max(1, round((now - rows[0]["ts"]) / 60))
            out.append(_signal("restart_loop", c["name"], f"Restarted {n} times in {minutes} min."))
    return out


def _oom_kills(conn: sqlite3.Connection) -> list[Signal]:
    out = []
    for c in _current_containers(conn):
        if not c["oom_killed"] or c["exit_marker"] is None:
            continue
        key = f"oom_kill:{c['name']}"
        if c["exit_marker"] not in used_markers(conn, key):
            out.append(
                _signal(
                    "oom_kill", c["name"], "Killed for running out of memory.", c["exit_marker"]
                )
            )
    return out


def _finished_at(marker: str | None) -> datetime | None:
    """Docker's FinishedAt as an aware UTC time, or None if it cannot be read."""
    if not marker:
        return None
    try:
        at = datetime.fromisoformat(marker)
    except ValueError:
        return None
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


def _clock(at: datetime) -> str:
    return f"{at.hour % 12 or 12}:{at.minute:02d} {'AM' if at.hour < 12 else 'PM'}"


def _when(at: datetime, now: datetime) -> str:
    """The time of an exit, with its date ("Dec 1") when it was not today (UTC)."""
    if at.date() == now.astimezone(UTC).date():
        return f"{_clock(at)} UTC"
    return f"{_clock(at)} UTC on {at.strftime('%b')} {at.day}"


def _containers_down(
    conn: sqlite3.Connection,
    now: datetime,
    interval: int,
    started_at: datetime | None,
    r: Any,
) -> list[Signal]:
    clean = set(CLEAN_EXIT_CODES)
    out = []
    for c in _current_containers(conn):
        # exit_code keeps the previous exit while running, so only read it once stopped.
        if c["state"] not in ("exited", "dead"):
            continue
        code = c["exit_code"]
        if code is None or code in clean:
            continue
        at = _finished_at(c["exit_marker"])
        if at is None or (now - at).total_seconds() < 2 * interval:
            continue
        # Only an exit Vegapunk saw happen: after the container's first capture, or after this
        # process started (a container that crashes at once can exit before its first
        # capture). An old one found on install or upgrade is history.
        seen = _finished_at(c["first_seen_at"])
        after_seen = seen is not None and at > seen
        if not after_seen and (started_at is None or at <= started_at):
            continue
        out.append(
            _signal(
                "container_down",
                c["name"],
                f"Stopped with exit code {code} at {_when(at, now)}.",
            )
        )
    return out


def _containers_unhealthy(conn: sqlite3.Connection) -> list[Signal]:
    return [
        _signal("container_unhealthy", c["name"], "Its health check reports unhealthy.")
        for c in _current_containers(conn)
        if c["state"] == "running" and c["health"] == "unhealthy"
    ]


def active_oom_keys(conn: sqlite3.Connection) -> set[str]:
    """The oom_kill keys whose container (the newest row for the name) is still marked as
    killed for running out of memory. Once its marker is used the rule stops firing, but the
    kill still holds until the container restarts or goes: the runner counts these as firing
    for resolution only."""
    return {f"oom_kill:{c['name']}" for c in _current_containers(conn) if c["oom_killed"]}


def _sustained(
    samples: list[tuple[int, float | None]],
    now: int,
    interval: int,
    r: Any,
    high: float | None = None,
) -> float | None:
    """The latest value if every sample over the last `sustain` is at least `high` (by default
    `high_percent`), with enough coverage and no large gap; otherwise None. `samples` are
    (ts, value), oldest first."""
    line = r.high_percent if high is None else high
    start = now - int(r.sustain.total_seconds())
    window = [(t, v) for t, v in samples if start <= t <= now]
    if len(window) < COVERAGE * (r.sustain.total_seconds() / interval):
        return None
    if any(v is None or v < line for _, v in window):
        return None
    max_gap = MAX_GAP_INTERVALS * interval
    edges = [start] + [t for t, _ in window] + [now]
    if any(b - a > max_gap for a, b in zip(edges, edges[1:], strict=False)):
        return None
    return window[-1][1]


def _pct(used: int | None, total: int | None) -> float | None:
    if used is None or not total:
        return None
    return used * 100 / total


def _host_sustained(conn: sqlite3.Connection, now: int, interval: int, r: Any) -> list[Signal]:
    since = now - int(r.sustain.total_seconds())
    rows = conn.execute(
        "SELECT ts, cpu_pct, mem_used, mem_total FROM host_metrics "
        "WHERE host_id = ? AND res = 0 AND ts >= ? AND ts <= ? ORDER BY ts",
        (LOCAL_HOST_ID, since, now),
    ).fetchall()
    out = []
    span = _minutes(r.sustain)
    cpu = _sustained([(w["ts"], w["cpu_pct"]) for w in rows], now, interval, r)
    if cpu is not None:
        out.append(_signal("high_cpu", "host", f"CPU at {cpu:.0f}% for {span}."))
    mem = _sustained(
        [(w["ts"], _pct(w["mem_used"], w["mem_total"])) for w in rows], now, interval, r
    )
    if mem is not None:
        out.append(_signal("high_memory", "host", f"Memory at {mem:.0f}% for {span}."))
    return out


def _container_memory(conn: sqlite3.Connection, now: int, interval: int, r: Any) -> list[Signal]:
    since = now - int(r.sustain.total_seconds())
    out = []
    for c in _current_containers(conn):
        if c["state"] != "running":
            continue
        rows = conn.execute(
            "SELECT ts, mem_used, mem_limit FROM container_metrics "
            "WHERE container_id = ? AND res = 0 AND ts >= ? AND ts <= ? ORDER BY ts",
            (c["id"], since, now),
        ).fetchall()
        if not rows or not rows[-1]["mem_limit"]:
            continue
        mem = _sustained(
            [(w["ts"], _pct(w["mem_used"], w["mem_limit"])) for w in rows], now, interval, r
        )
        if mem is not None:
            limit = rows[-1]["mem_limit"] // (1024 * 1024)
            out.append(
                _signal(
                    "high_memory",
                    c["name"],
                    f"Memory at {mem:.0f}% of its {limit} MiB limit for {_minutes(r.sustain)}.",
                )
            )
    return out


def _filesystems(conn: sqlite3.Connection, now: int, interval: int, r: Any) -> list[Signal]:
    """A real filesystem of the host at `disk_high_percent` or more, from its newest readings. Only
    recent readings count, so a filesystem that is no longer captured stops firing."""
    newest = conn.execute(
        "SELECT MAX(ts) FROM host_series WHERE host_id = ? AND metric = 'fs_pct' AND res = 0 "
        "AND ts <= ? AND ts >= ?",
        (LOCAL_HOST_ID, now, now - (MAX_GAP_INTERVALS + 1) * interval),
    ).fetchone()[0]
    if newest is None:
        return []
    full = conn.execute(
        "SELECT instance, value FROM host_series WHERE host_id = ? AND metric = 'fs_pct' "
        "AND res = 0 AND ts = ? AND value >= ? ORDER BY value DESC, instance",
        (LOCAL_HOST_ID, newest, r.disk_high_percent),
    ).fetchall()
    if not full:
        return []
    worst = full[0]
    more = len(full) - 1
    verb = "is" if more == 1 else "are"
    others = f" {more} more {verb} at {r.disk_high_percent}% or more." if more else ""
    return [
        _signal(
            "disk_filling",
            "host",
            f"Filesystem {worst['instance'][:80]} at {worst['value']:.0f}% used.{others}",
        )
    ]


def _disk(conn: sqlite3.Connection, now: int, interval: int, r: Any) -> list[Signal]:
    """The measured disk at `disk_high_percent` or more, from its newest reading. Only a
    recent reading counts (as for `_filesystems`), so a disk that is no longer measured, or
    was freed while capture was stopped, stops firing."""
    latest = conn.execute(
        "SELECT disk_used, disk_total FROM host_metrics WHERE host_id = ? AND res = 0 "
        "AND ts <= ? AND ts >= ? AND disk_used IS NOT NULL AND disk_total > 0 "
        "ORDER BY ts DESC LIMIT 1",
        (LOCAL_HOST_ID, now, now - (MAX_GAP_INTERVALS + 1) * interval),
    ).fetchone()
    if latest:
        pct = latest["disk_used"] * 100 / latest["disk_total"]
        if pct >= r.disk_high_percent:
            return [_signal("disk_filling", "host", f"Storage at {pct:.0f}% used.")]
    return []


def _running_hot(conn: sqlite3.Connection, now: int, interval: int, r: Any) -> list[Signal]:
    """One signal for the host when a temperature sensor has stayed at or above its own limit
    (its high limit, else its critical one) for `sustain`. A sensor that reports no limit
    never fires: there is no number of our own to guess with."""
    since = now - int(r.sustain.total_seconds())
    rows = conn.execute(
        "SELECT metric, instance, ts, value FROM host_series WHERE host_id = ? AND res = 0 "
        "AND metric IN ('temp', 'temp_high', 'temp_crit') AND ts >= ? AND ts <= ? "
        "ORDER BY ts",
        (LOCAL_HOST_ID, since, now),
    ).fetchall()
    temps: dict[str, list[tuple[int, float | None]]] = {}
    limits: dict[str, dict[str, float]] = {}
    for row in rows:
        if row["metric"] == "temp":
            temps.setdefault(row["instance"], []).append((row["ts"], row["value"]))
        else:  # the newest limit wins
            limits.setdefault(row["instance"], {})[row["metric"]] = row["value"]
    hot: list[tuple[float, str, float, float, str]] = []
    for name, samples in temps.items():
        own = limits.get(name, {})
        kind = "high" if "temp_high" in own else "critical" if "temp_crit" in own else None
        if kind is None:
            continue
        limit = own["temp_high"] if kind == "high" else own["temp_crit"]
        temp = _sustained(samples, now, interval, r, high=limit)
        if temp is not None:
            hot.append((temp - limit, name, temp, limit, kind))
    if not hot:
        return []
    hot.sort(key=lambda h: (-h[0], h[1]))
    _, name, temp, limit, kind = hot[0]
    more = len(hot) - 1
    others = f" {more} more {'is' if more == 1 else 'are'} at or above its limit." if more else ""
    return [
        _signal(
            "running_hot",
            HOST,
            f"Sensor {name[:80]} at {temp:.1f} °C, at or above its {kind} limit of "
            f"{limit:.1f} °C for {_minutes(r.sustain)}.{others}",
        )
    ]
