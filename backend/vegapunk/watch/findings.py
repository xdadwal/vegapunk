"""Findings, their evidence, check settings and investigation history, in SQLite."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from vegapunk.db import transaction
from vegapunk.fixes import store as fixes_store
from vegapunk.fixes.store import FixDraft
from vegapunk.timefmt import z

MAX_TITLE = 120
MAX_DIAGNOSIS = 1_200
MAX_FIX = 600
MAX_EVIDENCE_LINES = 20
MAX_EVIDENCE_TEXT = 300

_COLUMNS = (
    "id, key, subject, title, diagnosis, suggested_fix, status, trigger, "
    "first_seen_at, last_seen_at, resolved_at, reviewed_at, agent_state, review_reason"
)


@dataclass(frozen=True)
class EvidenceLine:
    source: Literal["log", "metric"]
    text: str
    at: str | None


@dataclass(frozen=True)
class FindingDraft:
    subject: str
    title: str
    diagnosis: str
    suggested_fix: str
    evidence: tuple[EvidenceLine, ...]
    fix: FixDraft | None = None


@dataclass(frozen=True)
class CheckSettings:
    enabled: bool  # the daily check
    hour: int  # when it starts, in UTC
    watch_enabled: bool  # signal-triggered investigations
    minute: int = 0  # 0 or 30


def upsert_finding(
    conn: sqlite3.Connection,
    draft: FindingDraft,
    *,
    key: str,
    trigger: Literal["scheduled", "watch"],
    now: datetime,
    agent_state: str = "done",
) -> int:
    """Update the open finding with this key, or insert one. Returns its id."""
    with transaction(conn):
        return _upsert(conn, draft, key=key, trigger=trigger, now=now, agent_state=agent_state)


def store_findings(
    conn: sqlite3.Connection,
    items: list[tuple[str, FindingDraft]],
    *,
    trigger: Literal["scheduled", "watch"],
    now: datetime,
) -> list[int]:
    """Upsert several (key, draft) pairs in one transaction: all are stored or none."""
    with transaction(conn):
        return [_upsert(conn, d, key=k, trigger=trigger, now=now) for k, d in items]


def _upsert(
    conn: sqlite3.Connection,
    draft: FindingDraft,
    *,
    key: str,
    trigger: Literal["scheduled", "watch"],
    now: datetime,
    agent_state: str = "done",
) -> int:
    stamp = z(now)
    fields = (
        draft.subject,
        draft.title[:MAX_TITLE],
        draft.diagnosis[:MAX_DIAGNOSIS],
        draft.suggested_fix[:MAX_FIX],
    )
    row = conn.execute(
        "SELECT id FROM findings WHERE key = ? AND status = 'open'", (key,)
    ).fetchone()
    if row:
        finding_id = row["id"]
        conn.execute(
            "UPDATE findings SET subject = ?, title = ?, diagnosis = ?, suggested_fix = ?, "
            "trigger = ?, last_seen_at = ?, agent_state = ? WHERE id = ?",
            (*fields, trigger, stamp, agent_state, finding_id),
        )
        conn.execute("DELETE FROM finding_evidence WHERE finding_id = ?", (finding_id,))
    else:
        finding_id = conn.execute(
            "INSERT INTO findings (key, subject, title, diagnosis, suggested_fix, status, "
            "trigger, first_seen_at, last_seen_at, agent_state) "
            "VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)",
            (key, *fields, trigger, stamp, stamp, agent_state),
        ).lastrowid
    conn.executemany(
        "INSERT INTO finding_evidence (finding_id, position, source, text, at) "
        "VALUES (?, ?, ?, ?, ?)",
        [
            (finding_id, i, e.source, e.text[:MAX_EVIDENCE_TEXT], e.at)
            for i, e in enumerate(draft.evidence[:MAX_EVIDENCE_LINES])
        ],
    )
    return finding_id


PLACEHOLDER_STATES = ("waiting", "none", "failed", "off")


def set_placeholder(
    conn: sqlite3.Connection, key: str, state: str, text: str, now: datetime
) -> bool:
    """Change where the agent is on an open finding that has no investigation result yet.
    Never touches a finding whose agent_state is `done`. True if a row changed."""
    with transaction(conn):
        return _placeholder(conn, key, state, text, now)


def _placeholder(conn: sqlite3.Connection, key: str, state: str, text: str, now: datetime) -> bool:
    if state not in PLACEHOLDER_STATES:
        raise ValueError(f"Unknown agent state: {state}")
    cur = conn.execute(
        "UPDATE findings SET agent_state = ?, diagnosis = ?, last_seen_at = ? "
        "WHERE key = ? AND status = 'open' AND agent_state != 'done'",
        (state, text[:MAX_DIAGNOSIS], z(now), key),
    )
    return cur.rowcount > 0


LOOKED = ("done", "none")  # the agent has looked into the finding
CLEARED_UNSEEN = "It cleared before the agent looked into it."
REVIEWED_UNSEEN = "Reviewed before the agent looked into it."


def reopen_recent(
    conn: sqlite3.Connection,
    draft: FindingDraft,
    *,
    key: str,
    state: str,
    within: timedelta,
    now: datetime,
) -> int | None:
    """Reopen the key's newest finding if it was resolved within `within` of `now`, so a
    flapping signal keeps one finding. Its fact line (the draft's metric evidence) is
    refreshed; what the agent wrote (`done` or `none`) is kept, else the draft's title and
    diagnosis replace the old placeholder with `state`. A reviewed finding is never reopened.
    Returns its id, or None. Call it inside a transaction. An out-of-memory kill is never
    reopened: each kill has its own marker, finding and investigation."""
    if key.startswith("oom_kill:"):
        return None
    row = conn.execute(
        "SELECT id, status, resolved_at, agent_state FROM findings WHERE key = ? "
        "ORDER BY id DESC LIMIT 1",
        (key,),
    ).fetchone()
    if row is None or row["status"] != "resolved" or row["resolved_at"] is None:
        return None
    if now - datetime.fromisoformat(row["resolved_at"]) > within:
        return None
    finding_id = row["id"]
    conn.execute(
        "UPDATE findings SET status = 'open', resolved_at = NULL, last_seen_at = ? WHERE id = ?",
        (z(now), finding_id),
    )
    if row["agent_state"] not in LOOKED:
        if state not in PLACEHOLDER_STATES:
            raise ValueError(f"Unknown agent state: {state}")
        conn.execute(
            "UPDATE findings SET title = ?, diagnosis = ?, agent_state = ? WHERE id = ?",
            (draft.title[:MAX_TITLE], draft.diagnosis[:MAX_DIAGNOSIS], state, finding_id),
        )
    # The fact lines first, then the rest of the old evidence (the agent's log lines).
    facts = [e for e in draft.evidence if e.source == "metric"]
    kept = conn.execute(
        "SELECT source, text, at FROM finding_evidence WHERE finding_id = ? AND source = 'log' "
        "ORDER BY position",
        (finding_id,),
    ).fetchall()
    lines = [(e.source, e.text[:MAX_EVIDENCE_TEXT], e.at) for e in facts]
    lines += [(r["source"], r["text"], r["at"]) for r in kept]
    conn.execute("DELETE FROM finding_evidence WHERE finding_id = ?", (finding_id,))
    conn.executemany(
        "INSERT INTO finding_evidence (finding_id, position, source, text, at) "
        "VALUES (?, ?, ?, ?, ?)",
        [(finding_id, i, *line) for i, line in enumerate(lines[:MAX_EVIDENCE_LINES])],
    )
    return finding_id


def write_placeholders(
    conn: sqlite3.Connection,
    new: list[tuple[str, FindingDraft, str]],
    changes: list[tuple[str, str, str]],
    now: datetime,
    reopen_within: timedelta | None = None,
) -> None:
    """In one transaction: create rule findings, as (key, draft, agent_state), and change the
    placeholder of open ones, as (key, agent_state, text). A `done` finding is never touched.
    With `reopen_within`, a finding of the key resolved that recently is reopened instead of
    a new one being inserted (`reopen_recent`)."""
    if not new and not changes:
        return
    with transaction(conn):
        for key, draft, state in new:
            if state not in PLACEHOLDER_STATES:
                raise ValueError(f"Unknown agent state: {state}")
            if conn.execute(
                "SELECT 1 FROM findings WHERE key = ? AND status = 'open'", (key,)
            ).fetchone():
                continue  # one appeared since it was read: never overwrite it
            if reopen_within is not None and reopen_recent(
                conn, draft, key=key, state=state, within=reopen_within, now=now
            ):
                continue
            _upsert(conn, draft, key=key, trigger="watch", now=now, agent_state=state)
        for key, state, text in changes:
            _placeholder(conn, key, state, text, now)


def open_agent_state(conn: sqlite3.Connection, key: str) -> tuple[str, str] | None:
    """(agent_state, diagnosis) of the open finding with this key, or None."""
    row = conn.execute(
        "SELECT agent_state, diagnosis FROM findings WHERE key = ? AND status = 'open'", (key,)
    ).fetchone()
    return None if row is None else (row["agent_state"], row["diagnosis"])


def open_agent_states(conn: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """Open findings by key: (agent_state, diagnosis)."""
    rows = conn.execute("SELECT key, agent_state, diagnosis FROM findings WHERE status = 'open'")
    return {r["key"]: (r["agent_state"], r["diagnosis"]) for r in rows}


def list_findings(
    conn: sqlite3.Connection,
    *,
    status: str | None,
    query: str | None,
    subject: str | None = None,
    since: datetime | None = None,
) -> list[dict]:
    """Open findings first, then newest seen. `subject`: exactly this subject ("host" for the
    host); `since`: last seen at or after."""
    where, args = [], []
    if status:
        where.append("status = ?")
        args.append(status)
    if subject is not None:
        where.append("subject = ?")
        args.append(subject)
    if since is not None:
        where.append("last_seen_at >= ?")
        args.append(z(since))
    if query:
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("(title LIKE ? ESCAPE '\\' OR subject LIKE ? ESCAPE '\\')")
        args += [f"%{escaped}%"] * 2
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM findings {clause} "
        "ORDER BY (status = 'open') DESC, last_seen_at DESC, id DESC",
        args,
    ).fetchall()
    return [dict(r) for r in rows]


def get_finding(conn: sqlite3.Connection, finding_id: int) -> dict | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM findings WHERE id = ?", (finding_id,)).fetchone()
    if row is None:
        return None
    evidence = conn.execute(
        "SELECT source, text, at FROM finding_evidence WHERE finding_id = ? ORDER BY position",
        (finding_id,),
    ).fetchall()
    return {**dict(row), "evidence": [dict(e) for e in evidence]}


FIX_CLOSED_RESOLVED = fixes_store.CLOSED_RESOLVED
FIX_CLOSED_REVIEWED = fixes_store.CLOSED_REVIEWED

# A proposed fix goes with its finding; one already approved or running is left to finish.
_CLOSE_FIXES = (
    "UPDATE fixes SET status = 'rejected', report = ?, decided_at = ? "
    "WHERE status = 'proposed' AND finding_id IN "
    "(SELECT id FROM findings WHERE {where} AND status = 'open')"
)


# Closing a finding the agent has not looked into says so, in place of a placeholder that
# would otherwise keep saying the agent is about to look.
_UNSEEN = (
    "diagnosis = CASE WHEN agent_state IN (?, ?) THEN diagnosis ELSE ? END, "
    "agent_state = CASE WHEN agent_state IN (?, ?) THEN agent_state ELSE 'off' END"
)


def _unseen_args(text: str) -> tuple[str, ...]:
    return (*LOOKED, text, *LOOKED)


def review(
    conn: sqlite3.Connection, finding_id: int, now: datetime, reason: str | None = None
) -> bool:
    """Mark an open finding reviewed, with the administrator's reason if given (already
    clean). False if there is no such open finding."""
    with transaction(conn):
        conn.execute(_CLOSE_FIXES.format(where="id = ?"), (FIX_CLOSED_REVIEWED, z(now), finding_id))
        fixes_store.close_waiting(conn, "id = ?", (finding_id,), FIX_CLOSED_REVIEWED, now)
        cur = conn.execute(
            "UPDATE findings SET status = 'reviewed', reviewed_at = ?, review_reason = ?, "
            + _UNSEEN
            + " WHERE id = ? AND status = 'open'",
            (z(now), reason, *_unseen_args(REVIEWED_UNSEEN), finding_id),
        )
    return cur.rowcount > 0


def reviewed_since(conn: sqlite3.Connection, since: datetime) -> list[dict]:
    """Container findings reviewed since `since`, newest first (the host's are left out):
    subject, key, trigger, when, and the administrator's reason if they gave one."""
    rows = conn.execute(
        "SELECT subject, key, trigger, reviewed_at, review_reason FROM findings "
        "WHERE status = 'reviewed' AND reviewed_at >= ? AND subject != 'host' "
        "ORDER BY reviewed_at DESC, id DESC",
        (z(since),),
    ).fetchall()
    return [dict(r) for r in rows]


def resolve(conn: sqlite3.Connection, key: str, now: datetime) -> None:
    with transaction(conn):
        conn.execute(_CLOSE_FIXES.format(where="key = ?"), (FIX_CLOSED_RESOLVED, z(now), key))
        fixes_store.close_waiting(conn, "key = ?", (key,), FIX_CLOSED_RESOLVED, now)
        conn.execute(
            "UPDATE findings SET status = 'resolved', resolved_at = ?, " + _UNSEEN + " "
            "WHERE key = ? AND status = 'open'",
            (z(now), *_unseen_args(CLEARED_UNSEEN), key),
        )


def open_keys(conn: sqlite3.Connection) -> set[str]:
    return {r["key"] for r in conn.execute("SELECT key FROM findings WHERE status = 'open'")}


def open_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM findings WHERE status = 'open'").fetchone()[0]


def load_check_settings(conn: sqlite3.Connection) -> CheckSettings:
    row = conn.execute(
        "SELECT enabled, hour, minute, watch_enabled FROM check_settings WHERE id = 1"
    ).fetchone()
    return CheckSettings(
        enabled=bool(row["enabled"]),
        hour=row["hour"],
        watch_enabled=bool(row["watch_enabled"]),
        minute=row["minute"],
    )


def save_check_settings(
    conn: sqlite3.Connection,
    enabled: bool,
    hour: int,
    watch_enabled: bool = True,
    minute: int = 0,
) -> None:
    if isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23:
        raise ValueError("Hour must be a whole number from 0 to 23.")
    if isinstance(minute, bool) or minute not in (0, 30):
        raise ValueError("Minute must be 0 or 30.")
    if not isinstance(watch_enabled, bool):
        raise ValueError("The watch switch must be true or false.")
    with transaction(conn):
        conn.execute(
            "UPDATE check_settings SET enabled = ?, hour = ?, minute = ?, watch_enabled = ? "
            "WHERE id = 1",
            (int(enabled), hour, minute, int(watch_enabled)),
        )


def record_investigation(
    conn: sqlite3.Connection,
    key: str,
    trigger: str,
    now: datetime,
    outcome: Literal["finding", "nothing", "discarded", "failed"],
    error: str | None = None,
    marker: str | None = None,
) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO investigations (key, trigger, started_at, outcome, error, marker) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (key, trigger, z(now), outcome, error, marker),
        )


def used_markers(conn: sqlite3.Connection, key: str) -> set[str]:
    rows = conn.execute(
        "SELECT marker FROM investigations WHERE key = ? AND marker IS NOT NULL", (key,)
    )
    return {r["marker"] for r in rows}


def investigation_counts(
    conn: sqlite3.Connection, key: str, now: datetime
) -> tuple[datetime | None, datetime | None, int]:
    """(last started, last failed, how many started in the last 24 hours) for a key."""
    last = conn.execute(
        "SELECT MAX(started_at) FROM investigations WHERE key = ?", (key,)
    ).fetchone()[0]
    failed = conn.execute(
        "SELECT MAX(started_at) FROM investigations WHERE key = ? AND outcome = 'failed'", (key,)
    ).fetchone()[0]
    count = conn.execute(
        "SELECT COUNT(*) FROM investigations WHERE key = ? AND started_at > ?",
        (key, z(now - timedelta(hours=24))),
    ).fetchone()[0]
    parse = lambda s: None if s is None else datetime.fromisoformat(s)  # noqa: E731
    return parse(last), parse(failed), count


INTERRUPTED = "The check was interrupted."


def begin_investigation(
    conn: sqlite3.Connection, key: str, trigger: str, now: datetime, marker: str | None = None
) -> int:
    """Record an attempt before the model is called, as failed until `finish_investigation`
    says otherwise, so a crash or a stop mid-run still counts toward the limits."""
    with transaction(conn):
        return conn.execute(
            "INSERT INTO investigations (key, trigger, started_at, outcome, error, marker) "
            "VALUES (?, ?, ?, 'failed', ?, ?)",
            (key, trigger, z(now), INTERRUPTED, marker),
        ).lastrowid


def finish_investigation(
    conn: sqlite3.Connection,
    investigation_id: int,
    outcome: Literal["finding", "nothing", "discarded", "failed"],
    error: str | None = None,
) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE investigations SET outcome = ?, error = ? WHERE id = ?",
            (outcome, error, investigation_id),
        )


def watch_count(conn: sqlite3.Connection, now: datetime) -> int:
    """How many watch investigations started in the last 24 hours, across all keys."""
    return conn.execute(
        "SELECT COUNT(*) FROM investigations WHERE trigger = 'watch' AND started_at > ?",
        (z(now - timedelta(hours=24)),),
    ).fetchone()[0]


def last_reviewed_at(conn: sqlite3.Connection, key: str) -> datetime | None:
    value = conn.execute(
        "SELECT MAX(reviewed_at) FROM findings WHERE key = ? AND status = 'reviewed'", (key,)
    ).fetchone()[0]
    return None if value is None else datetime.fromisoformat(value)


@dataclass(frozen=True)
class CheckState:
    enabled: bool
    hour: int
    watch_enabled: bool
    last_run_at: datetime | None
    last_error: str | None
    minute: int = 0


def load_check_state(conn: sqlite3.Connection) -> CheckState:
    row = conn.execute(
        "SELECT enabled, hour, minute, watch_enabled, last_run_at, last_error "
        "FROM check_settings WHERE id = 1"
    ).fetchone()
    last = row["last_run_at"]
    return CheckState(
        enabled=bool(row["enabled"]),
        hour=row["hour"],
        watch_enabled=bool(row["watch_enabled"]),
        last_run_at=datetime.fromisoformat(last) if last else None,
        last_error=row["last_error"],
        minute=row["minute"],
    )


def set_check_last_run(conn: sqlite3.Connection, now: datetime) -> None:
    with transaction(conn):
        conn.execute("UPDATE check_settings SET last_run_at = ? WHERE id = 1", (z(now),))


def set_check_error(conn: sqlite3.Connection, error: str | None) -> None:
    with transaction(conn):
        conn.execute("UPDATE check_settings SET last_error = ? WHERE id = 1", (error,))
