"""The runner: one asyncio task that evaluates the rules every capture interval, resolves
findings whose signal has cleared, and starts investigations when they are due.

Every limit is counted from the `investigations` table, where each attempt is recorded
before the model is called, so a restart or a crash loop cannot reset them. Investigations
run one at a time on one lock; SQLite is only touched through `asyncio.to_thread`.
"""

import asyncio
import contextlib
import logging
import shutil
import sqlite3
import tempfile
import time
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from logpose import Agent

from vegapunk.ai import store
from vegapunk.ai.operator import Operator, default_make_agent
from vegapunk.ai.store import AiConfig
from vegapunk.capture.hosts import LOCAL_HOST_ID
from vegapunk.config import Settings
from vegapunk.db import connect
from vegapunk.fixes import store as fixes
from vegapunk.fixes.propose import propose_fix
from vegapunk.fixes.store import FixDraft
from vegapunk.github.access import RepoAccess
from vegapunk.host.docker import DockerHost
from vegapunk.timefmt import z
from vegapunk.watch import findings, rules
from vegapunk.watch.findings import EvidenceLine, FindingDraft
from vegapunk.watch.investigate import (
    SCRATCH_PREFIX,
    InvestigationError,
    investigate,
    investigation_agent_factory,
)
from vegapunk.watch.rules import Signal

log = logging.getLogger(__name__)

COOLDOWN = timedelta(hours=6)  # per key, after any attempt that did not fail
BACKOFF = timedelta(minutes=30)  # per key, after a failed attempt
REVIEW_QUIET = timedelta(hours=24)  # per key, after its finding was reviewed
DAILY_CAP = 20  # watch investigations in any 24 hours, across all keys
CLEAR_AFTER = timedelta(minutes=30)  # a signal silent this long has cleared
SCRATCH_MAX_AGE = timedelta(minutes=10)  # an older check scratch directory was left behind
CHECK_KEY = "scheduled:check"
SCHEDULED = "scheduled:"
HOST = "host"
PROBLEM = "The check hit a problem."

Investigator = Callable[
    [AiConfig, Signal | None, list[dict], Collection[str]], Awaitable[list[FindingDraft]]
]


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class _Provider:
    config: AiConfig | None
    skipped: str | None  # "off" | "key_rejected" | None
    updated_at: str | None


@dataclass(frozen=True)
class _Seen:
    signals: list[Signal]
    held: set[str]  # keys whose condition still holds though their rule no longer fires
    open_rule_keys: set[str]
    provider: _Provider
    watch_enabled: bool  # off: rules are still evaluated and findings resolved, nothing runs


def _provider(conn: sqlite3.Connection, crypto_key: bytes) -> _Provider:
    loaded = store.load_ai(conn, crypto_key)
    if loaded is None or not loaded.active:
        return _Provider(None, "off", None)
    row = conn.execute("SELECT updated_at FROM ai_settings WHERE id = 1").fetchone()
    updated = row["updated_at"] if row else None
    if loaded.key_rejected_at is not None:
        return _Provider(None, "key_rejected", updated)
    return _Provider(loaded.config, None, updated)


def _subjects(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT DISTINCT name FROM containers WHERE removed_at IS NULL")
    return sorted({r["name"] for r in rows} | {HOST})


class Runner:
    def __init__(
        self,
        settings: Settings,
        docker: DockerHost,
        crypto_key: bytes,
        started_at: datetime,
        make_agent: Callable[..., Agent] | None = None,
        clock: Callable[[], datetime] = utcnow,
        investigator: Investigator | None = None,
        start: bool = True,
        repos: RepoAccess | None = None,
    ) -> None:
        self._repos = repos
        self._settings = settings
        self._docker = docker
        self._crypto_key = crypto_key
        self._started_at = started_at
        self._make_agent = make_agent or default_make_agent
        self._clock = clock
        self._investigator = investigator or self._investigate
        self._autostart = start
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._check_task: asyncio.Task | None = None
        self._propose_task: asyncio.Task | None = None
        self._first_tick: datetime | None = None
        self._known: set[str] = set()  # keys seen firing, or with an open finding
        # When a tick first saw a known key not firing; gone again once it fires. Absence is
        # measured from ticks that saw it, so a long batch of investigations (no ticks for
        # a while) never counts as absence.
        self._absent_since: dict[str, datetime] = {}
        self._cleared_at: dict[str, datetime] = {}
        self._watch_error: str | None = None
        self._unsupported_for: str | None = None  # the provider settings' updated_at
        self._skipped: str | None = None

    # ---- database access from async code
    def _with_db(self, fn):
        conn = connect(self._settings.db_path)
        try:
            return fn(conn)
        finally:
            conn.close()

    async def _db(self, fn):
        return await asyncio.to_thread(self._with_db, fn)

    # ---- the loop
    def start(self) -> None:
        self.sweep_temp()
        if not self._autostart or self._task is not None:
            return
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="vegapunk-watch")

    @staticmethod
    def sweep_temp() -> None:
        """Delete check scratch directories (they hold redacted logs) left by a process that
        was killed mid-run. Only ones older than any run could take are touched."""
        root = Path(tempfile.gettempdir())
        cutoff = time.time() - SCRATCH_MAX_AGE.total_seconds()
        try:
            entries = list(root.iterdir())
        except OSError:
            return
        for entry in entries:
            try:
                if (
                    entry.name.startswith(SCRATCH_PREFIX)
                    and entry.is_dir()
                    and not entry.is_symlink()
                    and entry.stat().st_mtime < cutoff
                ):
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                continue

    @property
    def loop_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def stop(self) -> None:
        tasks = [t for t in (self._task, self._check_task, self._propose_task) if t is not None]
        self._task = self._check_task = self._propose_task = None
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("The watch hit a problem")
            await asyncio.sleep(self._settings.capture_interval)

    # ---- one pass
    def _see(self, conn: sqlite3.Connection, now: datetime) -> _Seen:
        signals = rules.evaluate(conn, now, self._settings.capture_interval)
        open_rule = {k for k in findings.open_keys(conn) if not k.startswith(SCHEDULED)}
        check = findings.load_check_state(conn)
        if check.last_run_at is None:
            # A fresh install: wait for the next check hour, so nothing runs before data.
            findings.set_check_last_run(conn, now)
        held = rules.active_oom_keys(conn)
        provider = _provider(conn, self._crypto_key)
        return _Seen(signals, held, open_rule, provider, check.watch_enabled)

    async def tick(self) -> None:
        now = self._clock()
        seen = await self._db(lambda c: self._see(c, now))
        first = self._first_tick is None
        if first:
            self._first_tick = now
        cleared = self._note_firing(seen, now, first)
        to_resolve = [k for k in cleared if k in seen.open_rule_keys]
        if to_resolve:
            await self._db(lambda c: [findings.resolve(c, k, now) for k in to_resolve])

        config = self._usable(seen.provider)
        if config is None or self._lock.locked():
            return
        async with self._lock:
            ran = False
            for signal in seen.signals if seen.watch_enabled else ():
                if signal.key in seen.open_rule_keys:
                    continue
                fresh = await self._db(lambda c, s=signal, r=ran: self._still_due(c, s, r))
                if fresh is None:
                    continue
                ran = True
                if not await self._run(config, fresh):
                    return  # the provider cannot be used: stop until it changes
            # Read again under the lock: a "run now" may have finished since the tick began.
            check = await self._db(findings.load_check_state)
            if self._check_due(check, self._clock()):
                await self._run(config, None)

    def _still_due(self, conn: sqlite3.Connection, signal: Signal, recheck: bool) -> Signal | None:
        """The signal to investigate now, or None. After an earlier run in the same tick
        (which can take minutes), the rules are evaluated again so a signal that has gone
        away never spends a call."""
        now = self._clock()
        if recheck:
            current = rules.evaluate(conn, now, self._settings.capture_interval)
            signal = next((s for s in current if s.key == signal.key), None)
            if signal is None:
                return None
        return signal if self._due(conn, signal.key, now) else None

    def _note_firing(self, seen: _Seen, now: datetime, first: bool) -> list[str]:
        """Update what is firing; return the keys whose absence has lasted CLEAR_AFTER. A
        held key (an OOM kill whose marker is used) counts as firing here, though it starts
        no investigation."""
        fired = {s.key for s in seen.signals} | seen.held
        for key in fired:
            if not first and key not in self._known:
                self._cleared_at[key] = now  # it was not firing before: it returns now
            self._known.add(key)
            self._absent_since.pop(key, None)
        # After a restart, an open finding's absence is counted from the ticks of this process.
        self._known |= seen.open_rule_keys
        cleared = []
        for key in self._known - fired:
            since = self._absent_since.setdefault(key, now)
            if now - since >= CLEAR_AFTER:
                self._cleared_at[key] = now
                cleared.append(key)
        return cleared

    def _usable(self, provider: _Provider) -> AiConfig | None:
        """The provider config, or None with `_skipped` saying why."""
        if provider.skipped is not None:
            self._skipped = provider.skipped
            return None
        if self._unsupported_for is not None:
            if provider.updated_at == self._unsupported_for:
                self._skipped = "unsupported"
                return None
            self._unsupported_for = None
        self._skipped = None
        return provider.config

    def _due(self, conn: sqlite3.Connection, key: str, now: datetime) -> bool:
        last, failed, _ = findings.investigation_counts(conn, key, now)
        if last is not None:
            wait = BACKOFF if failed is not None and failed >= last else COOLDOWN
            if now - last < wait:
                return False
        reviewed = findings.last_reviewed_at(conn, key)
        if reviewed is not None:
            if now - reviewed < REVIEW_QUIET:
                return False
            if self._cleared_at.get(key, reviewed) <= reviewed:
                return False  # it has not cleared since the review
        return findings.watch_count(conn, now) < DAILY_CAP

    def _check_due(self, check: findings.CheckState, now: datetime) -> bool:
        if not check.enabled or check.last_run_at is None:
            return False
        if now - check.last_run_at > timedelta(hours=24):
            return True  # the server was down at the hour: catch up once
        mark = now.replace(hour=check.hour, minute=check.minute, second=0, microsecond=0)
        # Only when this process was up at the hour; a later start waits for the catch-up.
        first = self._first_tick or now
        return first <= mark <= now and check.last_run_at < mark

    # ---- one investigation
    async def _run(self, config: AiConfig, focus: Signal | None) -> bool:
        """Run one investigation and store what it found. False when the provider turned
        out to be unusable (rejected key, no structured answers)."""
        key, trigger = (focus.key, "watch") if focus else (CHECK_KEY, "scheduled")
        now = self._clock()

        def begin(conn):
            if focus is None:
                findings.set_check_last_run(conn, now)
                # Until it finishes: a stop or crash mid-run must not look like a success.
                findings.set_check_error(conn, findings.INTERRUPTED)
            run_id = findings.begin_investigation(
                conn, key, trigger, now, focus.marker if focus else None
            )
            return (
                run_id,
                findings.list_findings(conn, status="open", query=None),
                _subjects(conn),
            )

        run_id, open_now, subjects = await self._db(begin)
        try:
            drafts = await self._investigator(config, focus, open_now, subjects)
        except InvestigationError as exc:
            await self._failed(run_id, focus, exc.code, exc.message)
            return exc.code not in ("key_rejected", "unsupported")
        except Exception as exc:
            # By type only: an exception's text or traceback may hold container log text.
            log.error("A check hit a problem: %s", type(exc).__name__)
            await self._failed(run_id, focus, "error", PROBLEM)
            return True

        keyed = self._keyed(drafts, focus)
        done = self._clock()

        def finish(conn):
            # A scheduled key stays quiet for a day after its finding was reviewed, as rule
            # keys do; a draft skipped for that is neither a finding nor discarded.
            items = [(k, d) for k, d in keyed if not self._review_quiet(conn, k, done)]
            outcome = "finding" if items else "discarded" if len(keyed) < len(drafts) else "nothing"
            if items:
                ids = findings.store_findings(conn, items, trigger=trigger, now=done)
                for finding_id, (_, d) in zip(ids, items, strict=True):
                    if d.fix is not None:
                        try:
                            self._propose(conn, finding_id, d.subject, d.fix, done)
                        except Exception as exc:
                            # By type only: the message may hold container text.
                            log.error("A fix could not be stored: %s", type(exc).__name__)
            findings.finish_investigation(conn, run_id, outcome)
            if focus is None:
                findings.set_check_error(conn, None)

        await self._db(finish)
        self._watch_error = None
        return True

    @staticmethod
    def _propose(
        conn: sqlite3.Connection, finding_id: int, subject: str, fix: FixDraft, now: datetime
    ) -> None:
        """Store a fix for a finding about `subject`; a container fix needs the live container."""
        target_id = None
        if fix.kind != "host":
            row = conn.execute(
                "SELECT id FROM containers WHERE host_id = ? AND name = ? AND removed_at IS NULL "
                "ORDER BY last_seen_at DESC, first_seen_at DESC, id DESC LIMIT 1",
                (LOCAL_HOST_ID, subject),
            ).fetchone()
            if row is None:
                return  # no container to act on
            target_id = row["id"]
        fixes.propose(conn, finding_id, fix, target_id=target_id, target_name=subject, now=now)

    @staticmethod
    def _review_quiet(conn: sqlite3.Connection, key: str, now: datetime) -> bool:
        if not key.startswith(SCHEDULED):
            return False  # rule keys are gated before the run, in `_due`
        reviewed = findings.last_reviewed_at(conn, key)
        return reviewed is not None and now - reviewed < REVIEW_QUIET

    @staticmethod
    def _keyed(drafts: list[FindingDraft], focus: Signal | None) -> list[tuple[str, FindingDraft]]:
        items = []
        for draft in drafts:
            if focus is not None and draft.subject == focus.subject:
                fact = EvidenceLine("metric", focus.summary, None)
                items.append((focus.key, replace(draft, evidence=(fact, *draft.evidence))))
            elif draft.evidence:
                items.append((f"{SCHEDULED}{draft.subject}", draft))
        return items

    async def _failed(self, run_id: int, focus: Signal | None, code: str, message: str) -> None:
        now = self._clock()

        def write(conn):
            findings.finish_investigation(conn, run_id, "failed", message)
            if focus is None:
                findings.set_check_error(conn, message)
            if code == "key_rejected":
                store.mark_key_rejected(conn, now)
            return _provider(conn, self._crypto_key).updated_at

        updated_at = await self._db(write)
        self._watch_error = message
        if code == "key_rejected":
            self._skipped = "key_rejected"
        elif code == "unsupported":
            self._unsupported_for = updated_at
            self._skipped = "unsupported"

    async def _factory(self, config: AiConfig):
        host = await self._db(Operator._host_facts)
        return investigation_agent_factory(
            config=config,
            settings=self._settings,
            docker=self._docker,
            started_at=self._started_at,
            host=host,
            make_agent=self._make_agent,
            repos=self._repos,
        )

    async def _investigate(
        self,
        config: AiConfig,
        focus: Signal | None,
        open_findings: list[dict],
        subjects: Collection[str],
    ) -> list[FindingDraft]:
        factory = await self._factory(config)
        return await investigate(
            factory, focus=focus, open_findings=open_findings, subjects=subjects
        )

    # ---- for the API
    async def run_check_now(self) -> bool:
        """Start the daily check now, in the background. False when an investigation is
        already running or the provider cannot be used (`status()` says why)."""
        if self._lock.locked():
            return False
        provider = await self._db(lambda c: _provider(c, self._crypto_key))
        config = self._usable(provider)
        if config is None or self._lock.locked():
            return False
        await self._lock.acquire()  # free and unawaited above: taken at once

        async def check():
            try:
                await self._run(config, None)
            except Exception:
                log.exception("The check hit a problem")
            finally:
                self._lock.release()

        self._check_task = asyncio.get_running_loop().create_task(check())
        return True

    async def propose_fix_now(self, finding_id: int) -> bool:
        """Ask the agent for a fix to an open finding that has none, in the background. False
        when an investigation is already running or the provider cannot be used. It shares
        the runner's lock, but not the cooldowns or the daily cap."""
        if self._lock.locked():
            return False
        provider = await self._db(lambda c: _provider(c, self._crypto_key))
        config = self._usable(provider)
        if config is None or self._lock.locked():
            return False
        await self._lock.acquire()  # free and unawaited above: taken at once

        async def propose():
            try:
                await self._propose_now(config, finding_id)
            except InvestigationError as exc:
                log.error("A fix could not be proposed: %s", exc.code)
                await self._provider_failed(exc.code)
            except Exception as exc:
                # By type only: an exception's text or traceback may hold container log text.
                log.error("A fix could not be proposed: %s", type(exc).__name__)
            finally:
                self._lock.release()

        self._propose_task = asyncio.get_running_loop().create_task(propose())
        return True

    async def _propose_now(self, config: AiConfig, finding_id: int) -> None:
        def wanted(conn):
            found = findings.get_finding(conn, finding_id)
            if found is None or found["status"] != "open":
                return None
            live = fixes.latest_for(conn, finding_id)
            return None if live and live["status"] in fixes.LIVE else found

        finding = await self._db(wanted)
        if finding is None:
            return  # it closed, or got a fix, since it was asked for
        draft = await propose_fix(await self._factory(config), finding)
        if draft is None:
            return
        done = self._clock()
        await self._db(lambda c: self._propose(c, finding_id, finding["subject"], draft, done))

    async def _provider_failed(self, code: str) -> None:
        """A rejected key or a provider without structured answers stops checks too."""
        now = self._clock()

        def write(conn):
            if code == "key_rejected":
                store.mark_key_rejected(conn, now)
            return _provider(conn, self._crypto_key).updated_at

        if code not in ("key_rejected", "unsupported"):
            return
        updated_at = await self._db(write)
        if code == "key_rejected":
            self._skipped = "key_rejected"
        else:
            self._unsupported_for = updated_at
            self._skipped = "unsupported"

    async def status(self) -> dict:
        def read(conn):
            return findings.load_check_state(conn), _provider(conn, self._crypto_key)

        check, provider = await self._db(read)
        self._usable(provider)
        return {
            "running": self._lock.locked(),
            "last_run_at": z(check.last_run_at),
            "last_error": self._watch_error or check.last_error,
            "skipped": self._skipped,
        }
