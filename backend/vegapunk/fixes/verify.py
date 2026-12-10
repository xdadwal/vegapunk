"""Whether a fix held.

When a fix ends `done`, Vegapunk watches the rule that raised its finding:

- The finding came from a rule (its key is not a daily check's): the fix is `pending`.
  Once the rule is seen clear, it must stay clear for `VERIFY_WINDOW` (5 minutes by
  default) for the fix to be `verified`. If it fires again after it cleared, the fix is
  `not_verified`. A rule that never clears within the window plus the rule's own look-back
  (a restart loop counts restarts over `rules.restart_window`, high CPU or memory over
  `rules.sustain`, so a signal can outlast a fix that worked) is `not_verified` too.
- The finding came from the daily check (its key starts `scheduled:`) and is still open
  (decided 2026-12-10): the fix is `pending` and the next daily checks judge it. Each is
  shown the fixes awaiting a verdict (`ai/history.py` `awaiting_verdicts`) and may answer
  `verified` (the problem is gone) or `not_verified` (it came back), which settle it, or
  `not_seen`. After `VERIFY_CHECKS` scheduled checks that gave no settling verdict it ends
  `not_seen`; an on-demand check may settle it but never counts towards the three. A fix
  still pending `CHECKS_DEADLINE` after it ended (the daily check off, or failing) ends
  `not_seen` too, so a kept copy is never held for ever. If its finding is reviewed, or
  pruned, first, it ends `not_applicable` with a step saying so.
- Any other fix (one whose finding is gone, or was closed while the fix ran) is
  `not_applicable`: the administrator checks it.

Each verdict is recorded as a step of the fix, with the rule's fact line when it fired. The
runner calls `Verifier.tick` once per pass with the signals it evaluated, so nothing here
reads Docker or starts a thread. When the signal was first seen clear is kept in memory:
after a restart, the window starts again from the next clear tick.
"""

import sqlite3
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from vegapunk.fixes import store
from vegapunk.options import Options
from vegapunk.watch.rules import Signal

# How long a fixed problem must stay clear before the fix counts as verified.
VERIFY_WINDOW = timedelta(minutes=5)

SCHEDULED = "scheduled:"  # a daily check's finding keys start with this (watch/runner.py)
VERIFY_TOOL = "verify"

# How many daily checks may judge a fix on a daily check's finding before it ends not seen,
# and how long after the fix ended it may wait for them at most.
VERIFY_CHECKS = 3
CHECKS_DEADLINE = timedelta(days=VERIFY_CHECKS + 1)
VERDICTS = ("verified", "not_verified", "not_seen")  # what a daily check may answer
MAX_VERDICT_REASON = 300
NO_VERDICT = "the check gave no verdict for it"
NOT_SEEN = "Not seen: the problem didn't come up in 3 daily checks."
OVERDUE = "Not seen: no daily check judged this fix within 4 days."
CLOSED = "Not judged: the finding was closed before the daily checks judged this fix."


@dataclass(frozen=True)
class CheckVerdict:
    """What one daily check said of a fix it was shown, already checked and cleaned."""

    fix_id: int
    verdict: str  # one of VERDICTS
    reason: str


def check_verified_text(reason: str) -> str:
    return f"Verified by the daily check: {reason}".strip()


def check_not_verified_text(reason: str) -> str:
    return f"Not verified: the daily check saw the problem again. {reason}".strip()


def check_not_seen_text(count: int, reason: str) -> str:
    return f"Not seen in daily check {count} of {VERIFY_CHECKS}: {reason}".strip()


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


def _check_key(key: str | None) -> bool:
    return bool(key) and key.startswith(SCHEDULED)  # type: ignore[union-attr]


def begin(conn: sqlite3.Connection, fix_id: int, now: datetime) -> str:
    """After a fix ended done: `pending` when its finding is still open (watched through its
    rule's signal, or judged by the next daily checks when the daily check raised it), else
    `not_applicable`. Returns the verification set."""
    row = conn.execute(
        "SELECT findings.key, findings.status FROM fixes "
        "LEFT JOIN findings ON findings.id = fixes.finding_id "
        "WHERE fixes.id = ?",
        (fix_id,),
    ).fetchone()
    is_open = row is not None and row["status"] == "open"
    by_checks = is_open and _check_key(row["key"])
    watch = is_open and (_rule_key(row["key"]) or by_checks)
    verification = "pending" if watch else "not_applicable"
    store.set_verification(conn, fix_id, verification, now, by_checks=by_checks)  # type: ignore[arg-type]
    return verification


def _verify_step(conn: sqlite3.Connection, fix_id: int, text: str, ok: bool, now: datetime) -> None:
    store.add_step(
        conn, fix_id, tool=VERIFY_TOOL, input="", output=text, ok=ok, now=now, running_only=False
    )


def _settle_with(
    conn: sqlite3.Connection, fix_id: int, verification: str, text: str, now: datetime
) -> bool:
    """Settle a pending fix and record why; False when something else settled it first."""
    if not store.settle_pending(conn, fix_id, verification, now):  # type: ignore[arg-type]
        return False
    _verify_step(conn, fix_id, text, verification != "not_verified", now)
    return True


def judge(
    conn: sqlite3.Connection,
    offered: Collection[int],
    verdicts: Sequence[CheckVerdict],
    now: datetime,
    *,
    counts: bool = True,
) -> None:
    """Apply one daily check's verdicts on the fixes it was shown (`offered`; anything else
    is ignored, as is a second verdict on the same fix). `verified` and `not_verified`
    settle a fix. `not_seen`, or no verdict, counts one check (only when `counts`: a
    scheduled check, not one run on demand), and the `VERIFY_CHECKS`th ends it `not_seen`."""
    given: dict[int, CheckVerdict] = {}
    for v in verdicts:
        if v.fix_id in offered and v.verdict in VERDICTS:
            given.setdefault(v.fix_id, v)
    for fix_id in offered:
        said = given.get(fix_id)
        if said is not None and said.verdict == "verified":
            _settle_with(conn, fix_id, "verified", check_verified_text(said.reason), now)
            continue
        if said is not None and said.verdict == "not_verified":
            _settle_with(conn, fix_id, "not_verified", check_not_verified_text(said.reason), now)
            continue
        if not counts:
            continue
        count = store.count_check(conn, fix_id, VERIFY_CHECKS)
        if count is None:
            continue  # settled meanwhile
        reason = said.reason if said is not None and said.reason else NO_VERDICT
        if count >= VERIFY_CHECKS:
            _settle_with(conn, fix_id, "not_seen", f"{NOT_SEEN} Last: {reason}", now)
        else:
            _verify_step(conn, fix_id, check_not_seen_text(count, reason), True, now)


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
            "SELECT fixes.id, fixes.finished_at, fixes.verify_checks, findings.key, "
            "findings.status FROM fixes "
            "LEFT JOIN findings ON findings.id = fixes.finding_id "
            "WHERE fixes.verification = 'pending' ORDER BY fixes.id"
        ).fetchall()
        pending = set()
        for row in rows:
            fid, key = row["id"], row["key"]
            pending.add(fid)
            if row["verify_checks"] is not None:  # the daily checks judge it
                self._by_checks(conn, row, now)
                continue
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

    @staticmethod
    def _by_checks(conn: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> None:
        """A fix the daily checks judge: ended `not_applicable` once its finding is closed or
        gone, `not_seen` once it waited `CHECKS_DEADLINE`; otherwise left to the checks."""
        if row["status"] != "open":
            _settle_with(conn, row["id"], "not_applicable", CLOSED, now)
            return
        ended = row["finished_at"]
        if ended is None or now - datetime.fromisoformat(ended) >= CHECKS_DEADLINE:
            _settle_with(conn, row["id"], "not_seen", OVERDUE, now)

    def _settle(
        self, conn: sqlite3.Connection, fix_id: int, verification: str, text: str, now: datetime
    ) -> None:
        self._clear_since.pop(fix_id, None)
        if not store.settle_pending(conn, fix_id, verification, now):  # type: ignore[arg-type]
            return  # settled meanwhile (a rollback)
        _verify_step(conn, fix_id, text, verification == "verified", now)
