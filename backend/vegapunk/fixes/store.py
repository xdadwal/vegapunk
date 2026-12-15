"""Fixes and their steps, in SQLite."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from vegapunk.ai.redact import redact
from vegapunk.capture.hosts import LOCAL_HOST_ID
from vegapunk.db import transaction
from vegapunk.fixes.permissions import main_action, ran_actions
from vegapunk.timefmt import z

Kind = Literal["container", "host", "repository", "docker"]
Verification = Literal["pending", "verified", "not_verified", "not_seen", "not_applicable"]
ApprovedBy = Literal["you", "auto-fix"]
VERIFICATIONS = ("pending", "verified", "not_verified", "not_seen", "not_applicable")
SETTLED_AT = ("verified", "not_verified", "not_seen")  # the verdicts that set `verified_at`
APPROVERS = ("you", "auto-fix")
LIVE = ("proposed", "approved", "running", "waiting")
ROOT_TOOL = "root_command"  # the step of a command the administrator approved
COMMAND_TOOLS = ("host_command", ROOT_TOOL)  # the steps that say whether a command worked
REQUEST_KEEP = timedelta(hours=24)  # a pending command request waits this long for a decision
DOCKER_TARGET = "Docker"  # the target of a `docker` fix: Docker itself, not one container
HOST_TARGET = "Host"  # the target of a `host` fix: the host itself

MAX_SUMMARY = 400
MAX_REASON = 200
MAX_PROMPT = 4_000
MAX_REPORT = 1_200
MAX_AGENT_REASON = 300  # the agent's one-line reason for its outcome

# What a fix's agent says it achieved, asked once its run ends (`fixes.agent_outcome`).
AgentOutcome = Literal["applied", "partly", "not_applied"]
AGENT_OUTCOMES: tuple[str, ...] = ("applied", "partly", "not_applied")
NOT_APPLIED = ("partly", "not_applied")  # a fix with either is never done on its own steps
# The line a failed fix's report starts with, by what its agent said.
OUTCOME_LINES = {
    "not_applied": "The agent reports nothing was changed.",
    "partly": "The agent reports the fix was only partly applied.",
}
MAX_TITLE = 120
MAX_STEP_INPUT = 300
MAX_STEP_OUTPUT = 2_000
INTERRUPTED = "Interrupted: Vegapunk restarted while this fix ran."

LIVE_SQL = "(" + ", ".join(repr(s) for s in LIVE) + ")"
_COLUMNS = (
    "id, finding_id, finding_title, kind, target_id, target_name, summary, prompt, "
    "prompt_edited, status, report, created_at, decided_at, started_at, finished_at, "
    "verification, verified_at, approved_by, rollback_container, new_container_id, "
    "rollback_policy, reject_reason, agent_outcome, agent_reason, verify_checks"
)


def clean_reason(text: str | None) -> str | None:
    """The administrator's reason for a decision: one printable line of at most MAX_REASON
    characters, or None for none. Raises ValueError."""
    reason = (text or "").strip()
    if not reason:
        return None
    if len(reason) > MAX_REASON:
        raise ValueError(f"A reason can be up to {MAX_REASON} characters.")
    if not reason.isprintable():
        raise ValueError("A reason must be one line, with no control characters.")
    return reason


@dataclass(frozen=True)
class FixDraft:
    kind: Kind
    summary: str
    prompt: str


def _cut(text: str, limit: int) -> str:
    return redact(text)[:limit]


def propose(
    conn: sqlite3.Connection,
    finding_id: int,
    draft: FixDraft,
    *,
    target_id: str | None,
    target_name: str,
    now: datetime,
) -> int | None:
    """Store a proposed fix. None when the finding is gone or no longer open (it was resolved
    or reviewed while the agent worked: nothing would close a fix proposed now), or already
    has a live one. Checked in the same transaction as the insert."""
    with transaction(conn):
        row = conn.execute(
            "SELECT title, status FROM findings WHERE id = ?", (finding_id,)
        ).fetchone()
        if row is None or row["status"] != "open":
            return None
        live = conn.execute(
            f"SELECT 1 FROM fixes WHERE finding_id = ? AND status IN {LIVE_SQL}", (finding_id,)
        ).fetchone()
        if live:
            return None
        cur = conn.execute(
            "INSERT INTO fixes (finding_id, finding_title, kind, target_id, target_name, "
            "summary, prompt, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'proposed', ?)",
            (
                finding_id,
                _cut(row["title"], MAX_TITLE),
                draft.kind,
                target_id,
                _cut(target_name, MAX_TITLE),
                _cut(draft.summary, MAX_SUMMARY),
                _cut(draft.prompt, MAX_PROMPT),
                z(now),
            ),
        )
        return cur.lastrowid


def current_container_id(conn: sqlite3.Connection, name: str) -> str | None:
    """The id of the container now called `name` on this host: the one a container fix
    targets when proposed, and must still be when approved."""
    row = conn.execute(
        "SELECT id FROM containers WHERE host_id = ? AND name = ? AND removed_at IS NULL "
        "ORDER BY last_seen_at DESC, first_seen_at DESC, id DESC LIMIT 1",
        (LOCAL_HOST_ID, name),
    ).fetchone()
    return row["id"] if row else None


def get(conn: sqlite3.Connection, fix_id: int) -> dict | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM fixes WHERE id = ?", (fix_id,)).fetchone()
    return _payload(conn, row) if row else None


def latest_for(conn: sqlite3.Connection, finding_id: int) -> dict | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM fixes WHERE finding_id = ? ORDER BY id DESC LIMIT 1",
        (finding_id,),
    ).fetchone()
    return _payload(conn, row) if row else None


STATUSES = ("proposed", "approved", "running", "waiting", "done", "failed", "stopped", "rejected")
KINDS = ("container", "host", "repository", "docker")
_LIST_COLUMNS = (
    "id, finding_id, finding_title, kind, target_name, summary, status, created_at, "
    "decided_at, started_at, finished_at, verification, approved_by, reject_reason, "
    "agent_outcome, agent_reason"
)


def _fix_filters(
    *,
    status: str | None = None,
    kind: str | None = None,
    target: str | None = None,
    since: datetime | None = None,
) -> tuple[str, list]:
    where, args = [], []
    for column, value in (("status", status), ("kind", kind), ("target_name", target)):
        if value is not None:
            where.append(f"{column} = ?")
            args.append(value)
    if since is not None:
        where.append("created_at >= ?")
        args.append(z(since))
    return (f"WHERE {' AND '.join(where)}" if where else ""), args


def list_fixes(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    target: str | None = None,
    since: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    """Fixes across findings, newest first, without their prompt, steps or requests.
    `target`: the container's name, "Docker" or "Host"; `since`: proposed at or after."""
    clause, args = _fix_filters(status=status, kind=kind, target=target, since=since)
    rows = conn.execute(
        f"SELECT {_LIST_COLUMNS}, (SELECT count(*) FROM fix_steps s WHERE s.fix_id = fixes.id) "
        f"AS step_count FROM fixes {clause} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        (*args, limit, offset),
    ).fetchall()
    return [dict(r) for r in rows]


def count_fixes(conn: sqlite3.Connection, **filters) -> int:
    """How many fixes `list_fixes` with the same filters has in all."""
    clause, args = _fix_filters(**filters)
    return conn.execute(f"SELECT count(*) FROM fixes {clause}", args).fetchone()[0]


def _payload(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    out = dict(row)
    out["prompt_edited"] = bool(out["prompt_edited"])
    out["rollback_policy"] = _policy(out["rollback_policy"])
    out["steps"] = [
        {**dict(s), "ok": bool(s["ok"])}
        for s in conn.execute(
            "SELECT position, at, tool, input, output, ok FROM fix_steps "
            "WHERE fix_id = ? ORDER BY position",
            (out["id"],),
        )
    ]
    out["requests"] = requests(conn, out["id"])
    return out


def _policy(text: str | None) -> dict | None:
    try:
        value = json.loads(text) if text else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def edit_prompt(conn: sqlite3.Connection, fix_id: int, prompt: str) -> bool:
    with transaction(conn):
        cur = conn.execute(
            "UPDATE fixes SET prompt = ?, prompt_edited = 1 WHERE id = ? AND status = 'proposed'",
            (_cut(prompt, MAX_PROMPT), fix_id),
        )
        return cur.rowcount == 1


def decide(
    conn: sqlite3.Connection,
    fix_id: int,
    status: Literal["approved", "rejected"],
    now: datetime,
    approved_by: ApprovedBy | None = None,
    reason: str | None = None,
) -> bool:
    """True only for the caller that moved the fix out of proposed. `approved_by` (who
    approved it) is recorded with an approval, `reason` (already clean) with a rejection."""
    if approved_by is not None and approved_by not in APPROVERS:
        raise ValueError(f"Unknown approver: {approved_by!r}")
    by = approved_by if status == "approved" else None
    why = reason if status == "rejected" else None
    with transaction(conn):
        cur = conn.execute(
            "UPDATE fixes SET status = ?, decided_at = ?, approved_by = COALESCE(?, approved_by), "
            "reject_reason = ? WHERE id = ? AND status = 'proposed'",
            (status, z(now), by, why, fix_id),
        )
        return cur.rowcount == 1


def start(conn: sqlite3.Connection, fix_id: int, now: datetime) -> bool:
    with transaction(conn):
        cur = conn.execute(
            "UPDATE fixes SET status = 'running', started_at = ? "
            "WHERE id = ? AND status = 'approved'",
            (z(now), fix_id),
        )
        return cur.rowcount == 1


def add_step(
    conn: sqlite3.Connection,
    fix_id: int,
    *,
    tool: str,
    input: str,
    output: str,
    ok: bool,
    now: datetime,
    running_only: bool = True,
) -> int | None:
    """Record one step of a running fix and return its position. A fix that is no longer
    running gets none (None), unless `running_only` is false: a rollback, a discard or a
    command the administrator approved is a step of a fix that has ended."""
    with transaction(conn):
        status = "status = 'running'" if running_only else "1"
        if (
            conn.execute(f"SELECT 1 FROM fixes WHERE id = ? AND {status}", (fix_id,)).fetchone()
            is None
        ):
            return None
        position = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM fix_steps WHERE fix_id = ?", (fix_id,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO fix_steps (fix_id, position, at, tool, input, output, ok) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                fix_id,
                position,
                z(now),
                tool,
                _cut(input, MAX_STEP_INPUT),
                _cut(output, MAX_STEP_OUTPUT),
                int(ok),
            ),
        )
        return position


def finish(
    conn: sqlite3.Connection,
    fix_id: int,
    status: Literal["done", "failed", "stopped", "waiting"],
    report: str,
    now: datetime,
    *,
    ran_out: Literal["actions", "steps", "time"] | None = None,
    outcome: AgentOutcome | None = None,
    reason: str | None = None,
) -> bool:
    """End an approved or running fix. False when it had already ended (or never started),
    so a late result never overwrites a stopped fix. `ran_out` says why its agent stopped
    short, if it did (`fixes.ran_out`); `outcome` and `reason` are what its agent said it
    achieved (`fixes.agent_outcome`, `agent_reason`; None: not asked or no answer). `waiting`
    is not an end: the fix waits for the administrator's decision on its command requests, so
    it has no `finished_at` yet; any other ending skips requests still pending."""
    if outcome is not None and outcome not in AGENT_OUTCOMES:
        raise ValueError(f"Unknown agent outcome: {outcome!r}")
    with transaction(conn):
        waiting = status == "waiting"
        cur = conn.execute(
            "UPDATE fixes SET status = ?, report = ?, finished_at = ?, ran_out = ?, "
            "agent_outcome = ?, agent_reason = ? "
            "WHERE id = ? AND status IN ('approved', 'running')",
            (
                status,
                _cut(report, MAX_REPORT),
                None if waiting else z(now),
                ran_out,
                outcome,
                _cut(reason, MAX_AGENT_REASON) if outcome and reason else None,
                fix_id,
            ),
        )
        if cur.rowcount == 1 and not waiting:
            _skip(conn, fix_id, now)
        elif cur.rowcount == 1 and not _finding_open(conn, fix_id):
            # The finding closed while the fix ran: nothing is left to approve, and a closed
            # finding is never verified.
            _skip(conn, fix_id, now)
            _settle_one(conn, fix_id, None, now)
        return cur.rowcount == 1


def _finding_open(conn: sqlite3.Connection, fix_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM fixes JOIN findings ON findings.id = fixes.finding_id "
            "WHERE fixes.id = ? AND findings.status = 'open'",
            (fix_id,),
        ).fetchone()
        is not None
    )


def _settled_status(conn: sqlite3.Connection, fix_id: int, outcome: str | None) -> str:
    """`done` if a command the administrator ran from a request exited 0 (the agent ended
    waiting on it: that is the change being made), or, when the agent did not say the fix was
    only partly applied or not applied (`outcome`), if any command step (as the user or as
    root) exited 0. Else `failed`."""
    requested = conn.execute(
        "SELECT 1 FROM command_requests r JOIN fix_steps s "
        "ON s.fix_id = r.fix_id AND s.position = r.step_position "
        "WHERE r.fix_id = ? AND r.state = 'ran' AND s.ok = 1 LIMIT 1",
        (fix_id,),
    ).fetchone()
    if requested:
        return "done"
    if outcome in NOT_APPLIED:
        return "failed"
    ok = conn.execute(
        "SELECT 1 FROM fix_steps WHERE fix_id = ? AND ok = 1 AND tool IN (?, ?) LIMIT 1",
        (fix_id, *COMMAND_TOOLS),
    ).fetchone()
    return "done" if ok else "failed"


def outcome_note(outcome: str | None, reason: str | None) -> str | None:
    """The line a fix's report starts with when its agent said it was only partly applied or
    not applied, with its reason; None otherwise."""
    line = OUTCOME_LINES.get(outcome or "")
    if line is None:
        return None
    return f"{line} {reason}" if reason else line


CLOSED_RESOLVED = "Closed: the finding was resolved."
CLOSED_REVIEWED = "Closed: the finding was reviewed."


def _settle_one(
    conn: sqlite3.Connection, fix_id: int, note: str | None, now: datetime
) -> str | None:
    row = conn.execute(
        "SELECT report, agent_outcome, agent_reason FROM fixes WHERE id = ? AND status = 'waiting'",
        (fix_id,),
    ).fetchone()
    if row is None:
        return None
    if _running(conn, fix_id):
        return None  # an approved command is still running: its end settles the fix
    status = _settled_status(conn, fix_id, row["agent_outcome"])
    if status == "failed" and (said := outcome_note(row["agent_outcome"], row["agent_reason"])):
        note = f"{note}\n\n{said}" if note else said
    # The finding may have been closed while a command ran: say so, after a note given.
    closed = conn.execute(
        "SELECT findings.status FROM fixes JOIN findings ON findings.id = fixes.finding_id "
        "WHERE fixes.id = ?",
        (fix_id,),
    ).fetchone()
    closed_note = {"resolved": CLOSED_RESOLVED, "reviewed": CLOSED_REVIEWED}.get(
        closed["status"] if closed else ""
    )
    if closed_note and note and not note.startswith("Closed:"):
        note = f"{note}\n\n{closed_note}"
    elif not note:
        note = closed_note
    report = f"{note}\n\n{row['report']}" if note and row["report"] else note or row["report"]
    conn.execute(
        "UPDATE fixes SET status = ?, report = ?, finished_at = ? WHERE id = ?",
        (status, _cut(report or "", MAX_REPORT), z(now), fix_id),
    )
    return status


def settle_waiting(
    conn: sqlite3.Connection, fix_id: int, now: datetime, note: str | None = None
) -> str | None:
    """End a waiting fix: `done` if any command step exited 0, else `failed`. `note` (why
    the rest was skipped) goes in front of the report. Returns the status, or None when the
    fix was not waiting (someone else settled it)."""
    with transaction(conn):
        return _settle_one(conn, fix_id, note, now)


def close_waiting(
    conn: sqlite3.Connection, where: str, args: tuple, note: str, now: datetime
) -> int:
    """Inside the caller's transaction: skip the pending requests of the waiting fixes of
    the open findings matching `where` and end those fixes (settled as above, with `note`
    first, so they are never verified). Returns how many."""
    ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM fixes WHERE status = 'waiting' AND finding_id IN "
            f"(SELECT id FROM findings WHERE {where} AND status = 'open')",
            args,
        )
    ]
    for fix_id in ids:
        _skip(conn, fix_id, now)  # only pending ones; a running command is left to finish
        _settle_one(conn, fix_id, note, now)
    return len(ids)


def set_request_step(conn: sqlite3.Connection, request_id: int, position: int | None) -> None:
    """Record which step a request's command became."""
    with transaction(conn):
        conn.execute(
            "UPDATE command_requests SET step_position = ? WHERE id = ?", (position, request_id)
        )


def set_verification(
    conn: sqlite3.Connection,
    fix_id: int,
    verification: Verification,
    now: datetime,
    *,
    by_checks: bool = False,
) -> bool:
    """Record whether the fix held. `verified_at` is when it was settled: set for verified,
    not verified and not seen, cleared for pending and not applicable. `by_checks`: a pending
    fix the daily checks judge (`verify_checks` starts at 0); otherwise it is NULL."""
    if verification not in VERIFICATIONS:
        raise ValueError(f"Unknown verification: {verification!r}")
    settled = z(now) if verification in SETTLED_AT else None
    checks = 0 if by_checks and verification == "pending" else None
    with transaction(conn):
        cur = conn.execute(
            "UPDATE fixes SET verification = ?, verified_at = ?, verify_checks = ? WHERE id = ?",
            (verification, settled, checks, fix_id),
        )
        return cur.rowcount == 1


def settle_pending(
    conn: sqlite3.Connection, fix_id: int, verification: Verification, now: datetime
) -> bool:
    """Settle a fix that is still pending: True only for the caller that settled it, so a
    rollback, the verifier and a daily check never both decide."""
    if verification not in VERIFICATIONS or verification == "pending":
        raise ValueError(f"Not a settled verification: {verification!r}")
    settled = z(now) if verification in SETTLED_AT else None
    with transaction(conn):
        cur = conn.execute(
            "UPDATE fixes SET verification = ?, verified_at = ? "
            "WHERE id = ? AND verification = 'pending'",
            (verification, settled, fix_id),
        )
        return cur.rowcount == 1


def count_check(conn: sqlite3.Connection, fix_id: int, most: int) -> int | None:
    """One more daily check judged a pending fix without a verdict: its new count (at most
    `most`), or None when the fix is no longer pending or the daily checks don't judge it."""
    with transaction(conn):
        cur = conn.execute(
            "UPDATE fixes SET verify_checks = MIN(verify_checks + 1, ?) "
            "WHERE id = ? AND verification = 'pending' AND verify_checks IS NOT NULL",
            (most, fix_id),
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute("SELECT verify_checks FROM fixes WHERE id = ?", (fix_id,)).fetchone()
        return int(row["verify_checks"])


def set_approved_by(conn: sqlite3.Connection, fix_id: int, approved_by: ApprovedBy) -> bool:
    if approved_by not in APPROVERS:
        raise ValueError(f"Unknown approver: {approved_by!r}")
    with transaction(conn):
        cur = conn.execute("UPDATE fixes SET approved_by = ? WHERE id = ?", (approved_by, fix_id))
        return cur.rowcount == 1


def set_rollback_container(
    conn: sqlite3.Connection,
    fix_id: int,
    name: str | None,
    new_container_id: str | None = None,
    restart_policy: dict | None = None,
) -> bool:
    """The stopped copy an update kept for rollback, by Docker name, the id of the
    container the update made (the only one a rollback may remove) and the restart policy
    the original had; None once it is gone."""
    policy = json.dumps(restart_policy) if name is not None and restart_policy else None
    with transaction(conn):
        cur = conn.execute(
            "UPDATE fixes SET rollback_container = ?, new_container_id = ?, rollback_policy = ? "
            "WHERE id = ?",
            (name, new_container_id, policy, fix_id),
        )
        return cur.rowcount == 1


def expired_rollbacks(
    conn: sqlite3.Connection, now: datetime, keep: timedelta
) -> list[tuple[int, str]]:
    """(fix id, kept copy) of the copies due to go: `keep` after a verified fix was
    verified (or one the daily checks never saw the problem come back for was settled not
    seen), or after a fix that cannot be verified ended. Pending and not verified fixes keep
    theirs until the administrator decides."""
    cutoff = z(now - keep)
    rows = conn.execute(
        "SELECT id, rollback_container FROM fixes WHERE rollback_container IS NOT NULL "
        f"AND kind = 'container' AND status NOT IN {LIVE_SQL} AND ("
        "(verification IN ('verified', 'not_seen') AND verified_at <= ?) OR "
        "(verification = 'not_applicable' AND COALESCE(finished_at, decided_at) <= ?)"
        ") ORDER BY id",
        (cutoff, cutoff),
    ).fetchall()
    return [(r["id"], r["rollback_container"]) for r in rows]


def interrupt_all(conn: sqlite3.Connection, now: datetime) -> int:
    """Running and approved fixes did not survive a restart: mark them failed, and skip
    their pending requests (nothing is left to decide for an ended fix)."""
    with transaction(conn):
        ids = [
            r["id"]
            for r in conn.execute("SELECT id FROM fixes WHERE status IN ('running', 'approved')")
        ]
        for fix_id in ids:
            conn.execute(
                "UPDATE fixes SET status = 'failed', report = ?, finished_at = ? WHERE id = ?",
                (INTERRUPTED, z(now), fix_id),
            )
            _skip(conn, fix_id, now)
        return len(ids)


INTERRUPTED_COMMAND = "Interrupted: Vegapunk stopped while this command ran."


def interrupt_requests(conn: sqlite3.Connection, now: datetime) -> list[int]:
    """At startup: a command that was running did not survive. Each `running` request becomes
    `ran`, with a failed step saying so. Returns the ids of the fixes affected (the caller
    settles those with nothing pending)."""
    rows = conn.execute(
        "SELECT id, fix_id, command, decided_command, as_root FROM command_requests "
        "WHERE state = 'running' ORDER BY id"
    ).fetchall()
    fixes: list[int] = []
    for r in rows:
        position = add_step(
            conn,
            r["fix_id"],
            tool=ROOT_TOOL if r["as_root"] else "host_command",
            input=redact(
                json.dumps({"command": r["decided_command"] or r["command"]}, separators=(",", ":"))
            ),
            output=INTERRUPTED_COMMAND,
            ok=False,
            now=now,
            running_only=False,
        )
        finish_request(conn, r["id"], position)
        if r["fix_id"] not in fixes:
            fixes.append(r["fix_id"])
    return fixes


def running_id(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM fixes WHERE status = 'running' LIMIT 1").fetchone()
    return row["id"] if row else None


def _bad_end(fix: dict) -> str | None:
    """How an earlier fix ended badly, or None when it did not (or was closed by its finding)."""
    if fix["status"] == "rejected":
        return None if str(fix["report"] or "").startswith("Closed:") else "rejected"
    if any(s["tool"] == "rollback" and s["ok"] for s in fix["steps"]):
        return "rolled_back"
    if fix["status"] in ("failed", "stopped"):
        return "failed"
    if fix["verification"] == "not_verified":
        return "not_verified"
    return None


def repeats(conn: sqlite3.Connection, fix: dict) -> dict | None:
    """The newest earlier fix of the same finding that failed, was stopped, was not
    verified, was rolled back or was rejected, and did what `fix` would do: the same kind, and
    `fix`'s main action (`permissions.main_action`) among the actions the earlier fix really
    tried, or, when it tried none, equal to its own main action. Restart and start are
    different actions. {fix_id, outcome, at}, or None. A guess that only informs: nothing here
    blocks approval."""
    if fix["kind"] == "host" or fix.get("finding_id") is None:
        return None
    wanted = main_action(fix)
    if wanted is None:
        return None
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM fixes WHERE finding_id = ? AND id < ? AND kind = ? "
        "ORDER BY id DESC",
        (fix["finding_id"], fix["id"], fix["kind"]),
    ).fetchall()
    for row in rows:
        earlier = _payload(conn, row)
        outcome = _bad_end(earlier)
        if outcome is None:
            continue
        tried = ran_actions(earlier["steps"])
        if (wanted in tried) if tried else (main_action(earlier) == wanted):
            at = earlier["finished_at"] or earlier["decided_at"] or earlier["created_at"]
            return {"fix_id": earlier["id"], "outcome": outcome, "at": at}
    return None


def ended_badly_since(conn: sqlite3.Connection, since: datetime) -> list[dict]:
    """Container and Docker fixes that ended badly since `since`, newest first: failed,
    stopped, rejected by the administrator, rolled back or not verified. Host fixes are left
    out. target_name, kind, actions, outcome, at and the administrator's reason."""
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM fixes WHERE kind IN ('container', 'docker') "
        "AND COALESCE(finished_at, decided_at) >= ? AND (status IN ('failed', 'stopped', "
        "'rejected', 'done') OR verification = 'not_verified') "
        "ORDER BY COALESCE(finished_at, decided_at) DESC, id DESC",
        (z(since),),
    ).fetchall()
    out = []
    for row in rows:
        fix = _payload(conn, row)
        outcome = _bad_end(fix)
        if outcome is None:
            continue
        if outcome == "failed" and fix["status"] == "stopped":
            outcome = "stopped"
        tried = ran_actions(fix["steps"])
        actions = tried or [a for a in [main_action(fix)] if a]
        out.append(
            {
                "target_name": fix["target_name"],
                "kind": fix["kind"],
                "actions": " ".join(actions),
                "outcome": outcome.replace("_", " "),
                "at": fix["finished_at"] or fix["decided_at"],
                "reason": fix["reject_reason"],
            }
        )
    return out


_REQUEST_COLUMNS = (
    "id, fix_id, command, reason, as_root, source, state, created_at, decided_at, "
    "decided_command, timeout, step_position, skipped_by"
)


def _request(row: sqlite3.Row) -> dict:
    out = dict(row)
    out["as_root"] = bool(out["as_root"])
    return out


def add_request(
    conn: sqlite3.Connection,
    fix_id: int,
    command: str,
    reason: str,
    *,
    as_root: bool,
    source: Literal["agent", "decision"],
    now: datetime,
) -> int | None:
    """Store a pending command request for a fix that is running; returns its id, or None
    when the fix is no longer running (a late request after Stop leaves nothing pending)."""
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO command_requests (fix_id, command, reason, as_root, source, state, "
            "created_at) SELECT ?, ?, ?, ?, ?, 'pending', ? "
            "WHERE EXISTS (SELECT 1 FROM fixes WHERE id = ? AND status = 'running')",
            (fix_id, command, reason, int(as_root), source, z(now), fix_id),
        )
        return cur.lastrowid if cur.rowcount == 1 else None


def requests(conn: sqlite3.Connection, fix_id: int) -> list[dict]:
    """A fix's command requests, oldest first."""
    return [
        _request(r)
        for r in conn.execute(
            f"SELECT {_REQUEST_COLUMNS} FROM command_requests WHERE fix_id = ? ORDER BY id",
            (fix_id,),
        )
    ]


# A request runs in the order the agent asked: only while no earlier request of its fix is
# pending or running. Part of the statement that claims it, so two decisions can't race.
_IN_TURN = (
    "AND NOT EXISTS (SELECT 1 FROM command_requests e WHERE e.fix_id = command_requests.fix_id "
    "AND e.id < command_requests.id AND e.state IN ('pending', 'running'))"
)


def blocker(conn: sqlite3.Connection, request_id: int) -> tuple[int, str] | None:
    """The earliest request of the same fix asked before `request_id` and not decided yet:
    (its 1-based position in the fix, its state), or None when `request_id` is next."""
    row = conn.execute(
        "SELECT e.id, e.state, (SELECT count(*) FROM command_requests p "
        "WHERE p.fix_id = e.fix_id AND p.id <= e.id) AS position "
        "FROM command_requests r JOIN command_requests e ON e.fix_id = r.fix_id "
        "WHERE r.id = ? AND e.id < r.id AND e.state IN ('pending', 'running') "
        "ORDER BY e.id LIMIT 1",
        (request_id,),
    ).fetchone()
    return None if row is None else (row["position"], row["state"])


def out_of_turn(position: int, state: str) -> str:
    """Why a request can't be decided yet, from its `blocker`."""
    if state == "running":
        return f"Command {position} is still running."
    return f"Run or skip command {position} first."


def claim_request(
    conn: sqlite3.Connection,
    request_id: int,
    *,
    state: Literal["skipped"],
    command: str | None,
    timeout: int | None,
    now: datetime,
) -> dict | None:
    """Skip a pending request. Atomic: only the caller that moves it out of pending gets
    it back (with the new state); a second decision gets None. A request runs only through
    `start_request` and `finish_request`, so a command in flight is always marked. Unlike a
    run, a skip needn't wait its turn: it runs nothing, so the administrator can take any
    command out of the list before running the rest."""
    if state != "skipped":
        raise ValueError("A request runs through start_request and finish_request.")
    with transaction(conn):
        cur = conn.execute(
            "UPDATE command_requests SET state = ?, decided_at = ?, decided_command = ?, "
            "timeout = ?, skipped_by = 'admin' WHERE id = ? AND state = 'pending'",
            (state, z(now), command, timeout, request_id),
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute(
            f"SELECT {_REQUEST_COLUMNS} FROM command_requests WHERE id = ?", (request_id,)
        ).fetchone()
        return _request(row)


def _running(conn: sqlite3.Connection, fix_id: int) -> int:
    return conn.execute(
        "SELECT count(*) FROM command_requests WHERE fix_id = ? AND state = 'running'",
        (fix_id,),
    ).fetchone()[0]


def start_request(
    conn: sqlite3.Connection,
    request_id: int,
    *,
    command: str | None,
    timeout: int | None,
    now: datetime,
) -> dict | None:
    """Claim a pending request to run its command: pending to `running`, which no expiry,
    close or settle touches until `finish_request`. Only one caller gets it."""
    with transaction(conn):
        cur = conn.execute(
            "UPDATE command_requests SET state = 'running', decided_at = ?, decided_command = ?, "
            "timeout = ? WHERE id = ? AND state = 'pending' "
            "AND fix_id IN (SELECT id FROM fixes WHERE status = 'waiting') " + _IN_TURN,
            (z(now), command, timeout, request_id),
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute(
            f"SELECT {_REQUEST_COLUMNS} FROM command_requests WHERE id = ?", (request_id,)
        ).fetchone()
        return _request(row)


def finish_request(conn: sqlite3.Connection, request_id: int, position: int | None) -> None:
    """A running request's command ended: `ran`, with the step it produced."""
    with transaction(conn):
        conn.execute(
            "UPDATE command_requests SET state = 'ran', step_position = ? "
            "WHERE id = ? AND state = 'running'",
            (position, request_id),
        )


def pending_count(conn: sqlite3.Connection, fix_id: int) -> int:
    return conn.execute(
        "SELECT count(*) FROM command_requests WHERE fix_id = ? AND state = 'pending'",
        (fix_id,),
    ).fetchone()[0]


def _skip(conn: sqlite3.Connection, fix_id: int, now: datetime) -> int:
    cur = conn.execute(
        "UPDATE command_requests SET state = 'skipped', decided_at = ?, decided_command = NULL, "
        "skipped_by = 'auto' WHERE fix_id = ? AND state = 'pending'",
        (z(now), fix_id),
    )
    return cur.rowcount


def skip_rest(conn: sqlite3.Connection, fix_id: int, now: datetime) -> int:
    """The administrator skips every pending request of a waiting fix at once; returns how
    many (0 when the fix isn't waiting). A command already running is left to finish."""
    with transaction(conn):
        cur = conn.execute(
            "UPDATE command_requests SET state = 'skipped', decided_at = ?, "
            "decided_command = NULL, skipped_by = 'admin' WHERE fix_id = ? AND state = 'pending' "
            "AND fix_id IN (SELECT id FROM fixes WHERE status = 'waiting')",
            (z(now), fix_id),
        )
        return cur.rowcount


def skip_pending(conn: sqlite3.Connection, fix_id: int, now: datetime) -> int:
    """Skip every pending request of a fix; returns how many. Why is for the caller to put in
    the fix's report: requests keep no text of their own for it."""
    with transaction(conn):
        return _skip(conn, fix_id, now)


def stuck_waiting(conn: sqlite3.Connection) -> list[int]:
    """Ids of waiting fixes with no request pending or running: nothing is left to decide,
    so nothing would ever settle them (a settle that failed part way)."""
    rows = conn.execute(
        "SELECT id FROM fixes WHERE status = 'waiting' AND NOT EXISTS ("
        "SELECT 1 FROM command_requests r WHERE r.fix_id = fixes.id "
        "AND r.state IN ('pending', 'running')) ORDER BY id"
    ).fetchall()
    return [r["id"] for r in rows]


def append_report(conn: sqlite3.Connection, fix_id: int, text: str) -> None:
    """Add a sentence after a fix's report (the report is cut, not the sentence)."""
    with transaction(conn):
        row = conn.execute("SELECT report FROM fixes WHERE id = ?", (fix_id,)).fetchone()
        if row is None:
            return
        head = _cut(row["report"] or "", MAX_REPORT - len(text) - 2)
        report = f"{head}\n\n{text}" if head else text
        conn.execute("UPDATE fixes SET report = ? WHERE id = ?", (report, fix_id))


def expired_waiting(conn: sqlite3.Connection, now: datetime) -> list[int]:
    """Ids of waiting fixes whose oldest pending request is `REQUEST_KEEP` old or older."""
    cutoff = z(now - REQUEST_KEEP)
    rows = conn.execute(
        "SELECT f.id FROM fixes f JOIN command_requests r ON r.fix_id = f.id "
        "WHERE f.status = 'waiting' AND r.state = 'pending' "
        "GROUP BY f.id HAVING min(r.created_at) <= ? ORDER BY f.id",
        (cutoff,),
    ).fetchall()
    return [r["id"] for r in rows]
