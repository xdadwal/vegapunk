"""The record of every agent run: one row per run, its events, and its token use.

A run's row is created when it starts (`outcome` NULL while it runs) and finished once.
Every event text is redacted and then cut before it is stored, and a run keeps at most
`MAX_EVENTS` events: past that, one note counts the events that were not kept.
"""

import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from vegapunk.ai.reasoning import EFFORTS, THINKING
from vegapunk.ai.redact import redact
from vegapunk.db import transaction
from vegapunk.timefmt import z, z_fixed

RunKind = Literal["check", "investigation", "proposal", "fix", "chat", "title"]
EventKind = Literal["request", "tool_call", "tool_result", "notes", "answer", "error"]
KINDS: tuple[str, ...] = ("check", "investigation", "proposal", "fix", "chat", "title")
OUTCOMES: tuple[str, ...] = ("done", "failed", "timeout", "cancelled", "interrupted")

MAX_EVENTS = 200  # events kept per run; the rest are counted in one note
# The kinds that say how a run ended. The last `FINAL_ROOM` places are kept for them, so a long
# run's notes, answer and error survive the cap; other events stop at `STEPS_CAP`.
FINAL_KINDS = frozenset({"notes", "answer", "error"})
FINAL_ROOM = 10
STEPS_CAP = MAX_EVENTS - FINAL_ROOM


def event_limit(kind: str) -> int:
    """How many events a run may hold when an event of `kind` is added."""
    return MAX_EVENTS if kind in FINAL_KINDS else STEPS_CAP


RESULT_CAP = 4_000  # characters kept of a tool result
TEXT_CAP = 2_000  # characters kept of any other event text, and of a run's error
NAME_CAP = 100
SUBJECT_CAP = 200
MODEL_CAP = 200
OMITTED = "omitted"  # the name of the note that counts the events not kept
_OMITTED_COUNT = re.compile(r"^… (\d+) more events? not kept$")


@dataclass(frozen=True)
class RunEvent:
    kind: EventKind
    text: str
    at: datetime
    name: str | None = None


@dataclass(frozen=True)
class RunUsage:
    """Token use. `input_tokens` counts every prompt token not read from the cache (cache
    writes included); `cached_tokens` those read from it."""

    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0

    def __add__(self, other: "RunUsage") -> "RunUsage":
        return RunUsage(
            self.requests + other.requests,
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cached_tokens + other.cached_tokens,
            self.reasoning_tokens + other.reasoning_tokens,
        )


def _cut(text: str, limit: int) -> str:
    """`text` redacted as a whole (a private key spans lines), then cut to `limit`."""
    return redact(text)[:limit]


def _omitted(n: int) -> str:
    return f"… {n} more event{'' if n == 1 else 's'} not kept"


def start_run(
    conn: sqlite3.Connection,
    kind: RunKind,
    *,
    model: str,
    finding_id: int | None = None,
    fix_id: int | None = None,
    conversation_id: str | None = None,
    subject: str | None = None,
    now: datetime,
    thinking: str | None = None,
    effort: str | None = None,
    on_demand: bool = False,
) -> int:
    """`thinking` and `effort`: what the run's request fields asked for (`reasoning.describe`),
    None where the model's default was left. `on_demand`: a check the administrator started,
    not the daily schedule."""
    if kind not in KINDS:
        raise ValueError(f"unknown run kind: {kind}")
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO agent_runs (kind, finding_id, fix_id, conversation_id, subject, model, "
            "started_at, thinking, effort, on_demand) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                kind,
                finding_id,
                fix_id,
                conversation_id,
                _cut(subject, SUBJECT_CAP) if subject is not None else None,
                (model or "")[:MODEL_CAP],
                z(now),
                thinking if thinking in THINKING else None,
                effort if effort in EFFORTS else None,
                1 if on_demand and kind == "check" else 0,
            ),
        )
        return int(cur.lastrowid)  # type: ignore[arg-type]


def update_run_link(conn: sqlite3.Connection, run_id: int, finding_id: int) -> None:
    """Link a run to the finding it produced, once that finding is stored."""
    conn.execute("UPDATE agent_runs SET finding_id = ? WHERE id = ?", (finding_id, run_id))


def add_events(
    conn: sqlite3.Connection, run_id: int, events: list[RunEvent], *, omitted: int = 0
) -> None:
    """Append `events` to the run, redacted and cut, within the run's cap. `omitted` counts
    events the caller already left out, added to the note that counts those not kept."""
    if not events and not omitted:
        return
    # Cleaned before the transaction, so redaction never holds the write lock. At most a
    # run's worth: the recorder buffers no more than that.
    cleaned = [
        (
            event.at,
            event.kind,
            _cut(event.name, NAME_CAP) if event.name is not None else None,
            _cut(event.text, RESULT_CAP if event.kind == "tool_result" else TEXT_CAP),
        )
        for event in events[:MAX_EVENTS]
    ]
    with transaction(conn):
        row = conn.execute(
            "SELECT count(*) AS n FROM agent_run_events WHERE run_id = ? AND position < ?",
            (run_id, MAX_EVENTS),
        ).fetchone()
        kept = row["n"]
        over = omitted + len(events) - len(cleaned)
        for at, kind, name, text in cleaned:
            if kept >= event_limit(kind):  # the last places are kept for how the run ended
                over += 1
                continue
            conn.execute(
                "INSERT INTO agent_run_events (run_id, position, at, kind, name, text) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, kept, z(at), kind, name, text),
            )
            kept += 1
        if over <= 0:
            return
        at = z(events[-1].at) if events else z(datetime.now(UTC))
        note = conn.execute(
            "SELECT text FROM agent_run_events WHERE run_id = ? AND position = ?",
            (run_id, MAX_EVENTS),
        ).fetchone()
        if note is None:
            conn.execute(
                "INSERT INTO agent_run_events (run_id, position, at, kind, name, text) "
                "VALUES (?, ?, ?, 'notes', ?, ?)",
                (run_id, MAX_EVENTS, at, OMITTED, _omitted(over)),
            )
        else:
            match = _OMITTED_COUNT.match(note["text"])
            before = int(match.group(1)) if match else 0
            conn.execute(
                "UPDATE agent_run_events SET text = ?, at = ? WHERE run_id = ? AND position = ?",
                (_omitted(before + over), at, run_id, MAX_EVENTS),
            )


def finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    outcome: str,
    error: str | None = None,
    usage: RunUsage,
    now: datetime,
    context_tokens: int | None = None,
) -> bool:
    """End a run. Only the first call counts: False when it had already ended.
    `context_tokens`: how full the context was at its last request (input and output)."""
    with transaction(conn):
        cur = conn.execute(
            "UPDATE agent_runs SET finished_at = ?, outcome = ?, error = ?, requests = ?, "
            "input_tokens = ?, output_tokens = ?, cached_tokens = ?, reasoning_tokens = ?, "
            "context_tokens = ? WHERE id = ? AND finished_at IS NULL",
            (
                z(now),
                outcome,
                _cut(error, TEXT_CAP) if error else None,
                usage.requests,
                usage.input_tokens,
                usage.output_tokens,
                usage.cached_tokens,
                usage.reasoning_tokens,
                context_tokens,
                run_id,
            ),
        )
        return cur.rowcount == 1


INTERRUPTED = "Vegapunk restarted while this run went on."


def interrupt_all(conn: sqlite3.Connection, now: datetime) -> int:
    """Runs still open at startup did not survive the restart: end them as interrupted."""
    with transaction(conn):
        cur = conn.execute(
            "UPDATE agent_runs SET finished_at = ?, outcome = 'interrupted', error = ? "
            "WHERE finished_at IS NULL",
            (z(now), INTERRUPTED),
        )
        return cur.rowcount


_COLUMNS = (
    "r.id, r.kind, r.finding_id, r.fix_id, r.conversation_id, r.subject, r.model, "
    "r.started_at, r.finished_at, r.outcome, r.error, r.requests, r.input_tokens, "
    "r.output_tokens, r.cached_tokens, r.reasoning_tokens, r.context_tokens, r.thinking, "
    "r.effort, r.on_demand, "
    "(SELECT count(*) FROM agent_run_events e WHERE e.run_id = r.id "
    "AND e.kind = 'tool_call') AS tool_calls"
)


def _run_filters(
    *,
    finding_id: int | None = None,
    fix_id: int | None = None,
    kind: str | None = None,
    conversation_id: str | None = None,
    outcome: str | None = None,
    since: datetime | None = None,
) -> tuple[str, list]:
    where, args = [], []
    if finding_id is not None:
        where.append("r.finding_id = ?")
        args.append(finding_id)
    if fix_id is not None:
        where.append("r.fix_id = ?")
        args.append(fix_id)
    if kind is not None:
        where.append("r.kind = ?")
        args.append(kind)
    if conversation_id is not None:
        where.append("r.conversation_id = ?")
        args.append(conversation_id)
    if outcome == "running":
        where.append("r.finished_at IS NULL")
    elif outcome is not None:
        where.append("r.outcome = ?")
        args.append(outcome)
    if since is not None:
        where.append("r.started_at >= ?")
        args.append(z(since))
    return (" WHERE " + " AND ".join(where)) if where else "", args


def list_runs(
    conn: sqlite3.Connection,
    *,
    finding_id: int | None = None,
    fix_id: int | None = None,
    kind: str | None = None,
    conversation_id: str | None = None,
    limit: int = 50,
    outcome: str | None = None,
    since: datetime | None = None,
    offset: int = 0,
) -> list[dict]:
    """Runs, newest first, without their events. `outcome` "running" is a run not ended yet;
    `since`: started at or after."""
    clause, args = _run_filters(
        finding_id=finding_id,
        fix_id=fix_id,
        kind=kind,
        conversation_id=conversation_id,
        outcome=outcome,
        since=since,
    )
    sql = f"SELECT {_COLUMNS} FROM agent_runs r{clause}"
    sql += " ORDER BY r.started_at DESC, r.id DESC LIMIT ? OFFSET ?"
    return [
        {**dict(r), "on_demand": bool(r["on_demand"])}
        for r in conn.execute(sql, (*args, limit, offset))
    ]


def count_runs(conn: sqlite3.Connection, **filters) -> int:
    """How many runs `list_runs` with the same filters has in all."""
    clause, args = _run_filters(**filters)
    return conn.execute(f"SELECT count(*) FROM agent_runs r{clause}", args).fetchone()[0]


def get_run(conn: sqlite3.Connection, run_id: int) -> dict | None:
    """One run with its events, in order."""
    row = conn.execute(f"SELECT {_COLUMNS} FROM agent_runs r WHERE r.id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    run = dict(row)
    run["on_demand"] = bool(run["on_demand"])
    run["events"] = [
        dict(e)
        for e in conn.execute(
            "SELECT position, at, kind, name, text FROM agent_run_events WHERE run_id = ? "
            "ORDER BY position",
            (run_id,),
        )
    ]
    return run


def usage_totals(conn: sqlite3.Connection, since: datetime) -> dict[str, dict[str, int]]:
    """Runs and token use of the runs started at or after `since`, by kind."""
    rows = conn.execute(
        "SELECT kind, count(*) AS runs, sum(requests) AS requests, "
        "sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens, "
        "sum(cached_tokens) AS cached_tokens, sum(reasoning_tokens) AS reasoning_tokens "
        "FROM agent_runs WHERE started_at >= ? GROUP BY kind",
        (z_fixed(since),),
    )
    return {r["kind"]: {k: int(r[k] or 0) for k in r.keys() if k != "kind"} for r in rows}


# An open finding keeps its fix runs and this many of its newest other runs, however old: a
# finding whose investigation keeps failing is retried every 30 minutes.
KEEP_OPEN = 20


def prune(conn: sqlite3.Connection, before: datetime) -> int:
    """Delete the runs started before `before`, except the runs of a finding that is still
    open (its fix runs and its newest KEEP_OPEN others) and of a finding closed since
    `before`, so an issue keeps its record until it is resolved or reviewed and for as long
    again after. Their events go by ON DELETE CASCADE."""
    cutoff = z(before)
    cur = conn.execute(
        "DELETE FROM agent_runs WHERE started_at < ? AND NOT EXISTS ("
        " SELECT 1 FROM findings f WHERE f.id = agent_runs.finding_id AND ("
        "  (f.status = 'open' AND (agent_runs.kind = 'fix' OR agent_runs.id IN ("
        "   SELECT r.id FROM agent_runs r WHERE r.finding_id = f.id AND r.kind != 'fix'"
        "   ORDER BY r.started_at DESC, r.id DESC LIMIT ?)))"
        "  OR (f.status != 'open'"
        "   AND MAX(COALESCE(f.resolved_at, ''), COALESCE(f.reviewed_at, '')) >= ?)))",
        (cutoff, KEEP_OPEN, cutoff),
    )
    return cur.rowcount
