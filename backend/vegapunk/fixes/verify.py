"""Whether a fix held.

When a fix ends `done`, Vegapunk watches the rule that raised its finding:

- The finding came from a rule (its key is not a daily check's): the fix is `pending`.
  Once the rule is seen clear, it must stay clear for `VERIFY_WINDOW` (5 minutes by
  default) for the fix to be `verified`. If it fires again after it cleared, the fix is
  `not_verified`. A rule that never clears within the window plus the rule's own look-back
  (a restart loop counts restarts over `rules.restart_window`, high CPU or memory over
  `rules.sustain`, so a signal can outlast a fix that worked) is `not_verified` too.
- Any other fix (a daily-check finding, or one whose finding is gone) is `not_applicable`:
  the administrator checks it.

Each verdict is recorded as a step of the fix, with the rule's fact line when it fired. The
runner calls `Verifier.tick` once per pass with the signals it evaluated, so nothing here
reads Docker or starts a thread. When the signal was first seen clear is kept in memory:
after a restart, the window starts again from the next clear tick.
"""

import sqlite3
from datetime import datetime, timedelta

from vegapunk.fixes import store
from vegapunk.options import Options
from vegapunk.watch.rules import Signal

# How long a fixed problem must stay clear before the fix counts as verified.
VERIFY_WINDOW = timedelta(minutes=5)

SCHEDULED = "scheduled:"  # a daily check's finding keys start with this (watch/runner.py)
VERIFY_TOOL = "verify"


def minutes(span: timedelta) -> str:
    total = int(span.total_seconds() // 60)
    return "1 minute" if total == 1 else f"{total} minutes"


def verified_text(window: timedelta) -> str:
    return f"Verified: the signal stayed clear for {minutes(window)}."


def fired_again_text(summary: str) -> str:
    return f"Not verified: the signal fired again. {summary}".strip()


def still_firing_text(waited: timedelta, summary: str) -> str:
    head = f"Not verified: the signal was still firing {minutes(waited)} after the fix."
    return f"{head} {summary}".strip()


def expiry_text(keep: timedelta) -> str:
    span = keep.total_seconds()
    when = f"{int(span // 3600)} hours" if span % 3600 == 0 and span >= 7200 else minutes(keep)
    if span == 3600:
        when = "1 hour"
    return f"Removed automatically {when} after the fix:"


def _rule_key(key: str | None) -> bool:
    return bool(key) and not key.startswith(SCHEDULED)  # type: ignore[union-attr]


def lookback(key: str, opts: Options) -> timedelta:
    """How long the key's rule looks back: a signal can outlast a fix by this much."""
    rule = key.split(":", 1)[0]
    if rule == "restart_loop":
        return opts.rules.restart_window
    if rule in ("high_cpu", "high_memory", "running_hot"):
        return opts.rules.sustain
    return timedelta(0)


def begin(conn: sqlite3.Connection, fix_id: int, now: datetime) -> str:
    """After a fix ended done: `pending` when its finding came from a rule, else
    `not_applicable`. Returns the verification set."""
    row = conn.execute(
        "SELECT findings.key, findings.status FROM fixes "
        "LEFT JOIN findings ON findings.id = fixes.finding_id "
        "WHERE fixes.id = ?",
        (fix_id,),
    ).fetchone()
    watch = row is not None and _rule_key(row["key"]) and row["status"] == "open"
    verification = "pending" if watch else "not_applicable"
    store.set_verification(conn, fix_id, verification, now)  # type: ignore[arg-type]
    return verification


def settle_interrupted(conn: sqlite3.Connection, now: datetime) -> list[int]:
    """At startup, after commands that were running are marked interrupted: settle each
    affected waiting fix that has no request left pending (verification begins as for any
    settled fix whose finding is still open). Returns the ids settled."""
    settled = []
    for fix_id in store.interrupt_requests(conn, now):
        if store.pending_count(conn, fix_id):
            continue
        if store.settle_waiting(conn, fix_id, now) == "done":
            begin(conn, fix_id, now)
        settled.append(fix_id)
    return settled


class Verifier:
    def __init__(self) -> None:
        self._clear_since: dict[int, datetime] = {}  # fix id -> first tick its signal was clear

    def tick(
        self, conn: sqlite3.Connection, signals: list[Signal], now: datetime, opts: Options
    ) -> None:
        """Settle what can be settled among the pending fixes."""
        firing = {s.key: s.summary for s in signals}
        window = VERIFY_WINDOW
        rows = conn.execute(
            "SELECT fixes.id, fixes.finished_at, findings.key FROM fixes "
            "LEFT JOIN findings ON findings.id = fixes.finding_id "
            "WHERE fixes.verification = 'pending' ORDER BY fixes.id"
        ).fetchall()
        pending = set()
        for row in rows:
            fid, key = row["id"], row["key"]
            pending.add(fid)
            if not _rule_key(key) or row["finished_at"] is None:
                store.settle_pending(conn, fid, "not_applicable", now)
                continue
            clear_since = self._clear_since.get(fid)
            if key in firing:
                if clear_since is not None:
                    self._settle(conn, fid, "not_verified", fired_again_text(firing[key]), now)
                    continue
                waited = now - datetime.fromisoformat(row["finished_at"])
                if waited >= window + lookback(key, opts):
                    text = still_firing_text(waited, firing[key])
                    self._settle(conn, fid, "not_verified", text, now)
                continue
            if clear_since is None:
                self._clear_since[fid] = clear_since = now
            if now - clear_since >= window:
                self._settle(conn, fid, "verified", verified_text(window), now)
        # Forget fixes that were settled elsewhere (a rollback) or pruned.
        for fid in list(self._clear_since):
            if fid not in pending:
                del self._clear_since[fid]

    def _settle(
        self, conn: sqlite3.Connection, fix_id: int, verification: str, text: str, now: datetime
    ) -> None:
        self._clear_since.pop(fix_id, None)
        if not store.settle_pending(conn, fix_id, verification, now):  # type: ignore[arg-type]
            return  # settled meanwhile (a rollback)
        store.add_step(
            conn,
            fix_id,
            tool=VERIFY_TOOL,
            input="",
            output=text,
            ok=verification == "verified",
            now=now,
            running_only=False,
        )
