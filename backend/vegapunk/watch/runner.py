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

from vegapunk.ai import history, store
from vegapunk.ai.operator import Operator, default_make_agent
from vegapunk.ai.prompts_store import load_prompts
from vegapunk.ai.store import AiConfig
from vegapunk.config import Settings
from vegapunk.db import connect
from vegapunk.fixes import permissions, verify
from vegapunk.fixes import store as fixes
from vegapunk.fixes.execute import folder_for
from vegapunk.fixes.propose import propose_fix
from vegapunk.fixes.store import FixDraft
from vegapunk.fixes.verify import Verifier
from vegapunk.github.access import RepoAccess
from vegapunk.github.store import load_token
from vegapunk.host.actions import is_helper, is_rollback_copy
from vegapunk.host.docker import DockerHost
from vegapunk.options import Options, OptionStore, capture_interval
from vegapunk.options import current as current_options
from vegapunk.runs import store as runs
from vegapunk.runs.recorder import RunRecorder, outcome_for
from vegapunk.timefmt import z
from vegapunk.trace.store import load_tracing
from vegapunk.watch import findings, rules
from vegapunk.watch.findings import EvidenceLine, FindingDraft
from vegapunk.watch.investigate import (
    SCRATCH_PREFIX,
    InvestigationError,
    investigate,
    investigation_agent_factory,
)
from vegapunk.watch.rules import Signal
from vegapunk.web.client import WebClient
from vegapunk.web.tools import load_web_run

# Wait after a failed investigation; quiet time before an open finding counts as resolved; and
# how long a reviewed finding's signal stays quiet before it raises a new one.
BACKOFF = timedelta(minutes=30)
CLEAR_AFTER = timedelta(minutes=30)
REVIEW_QUIET = timedelta(days=1)

log = logging.getLogger(__name__)

# The limits (`investigations.*` in the settings file) are read once per tick: the cooldown
# per key after an attempt that did not fail, the back-off after a failed one, the review
# quiet after its finding was reviewed, the daily cap across all keys, and how long a signal
# must be silent to have cleared.
SCRATCH_MAX_AGE = timedelta(minutes=10)  # an older check scratch directory was left behind
CHECK_KEY = "scheduled:check"
SCHEDULED = "scheduled:"
HOST = "host"
PROBLEM = "The check hit a problem."

# A rule finding's diagnosis until the agent has written one (`agent_state` in brackets).
WAITING = "The agent will look into this shortly."  # waiting
AGENT_OFF = "The agent is off or has no AI provider, so nothing has looked into this yet."  # off
WATCH_OFF = "Investigations are switched off in Settings, so nothing has looked into this yet."
CAP_OFF = (  # off, while `investigations.daily_cap` is 0
    "The daily limit of investigations is set to 0 in Settings, so nothing has looked into "
    "this yet."
)
FOUND_NOTHING = "The agent looked into this and found no cause."  # none
FAILED = "The agent couldn't look into this: "  # failed, + the investigation's error message


def capped(cap: int) -> str:
    """A rule finding's diagnosis (waiting) while the daily cap holds it back."""
    noun = "investigation" if cap == 1 else "investigations"
    return f"The agent will look into this when the daily limit of {cap} {noun} allows."


def held(until: datetime) -> str:
    """A rule finding's diagnosis (waiting) while the wait after the agent's last look at the
    same key holds it back (a second OOM kill soon after the first, say)."""
    at = until.astimezone(UTC)
    clock = at.strftime("%I:%M %p").lstrip("0")
    return (
        f"The agent will look into this after {clock} UTC on {at.day} {at.strftime('%b %Y')}, "
        "when the wait after its last look at the same problem ends."
    )


SETTLED = findings.LOOKED  # the agent has looked: not again while the finding is open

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
    agent: dict[str, tuple[str, str]]  # open rule findings: (agent_state, diagnosis)


def _provider(conn: sqlite3.Connection, crypto_key: bytes) -> _Provider:
    loaded = store.load_ai(conn, crypto_key)
    if loaded is None or not loaded.active:
        return _Provider(None, "off", None)
    row = conn.execute("SELECT updated_at FROM ai_settings WHERE id = 1").fetchone()
    updated = row["updated_at"] if row else None
    if loaded.key_rejected_at is not None:
        return _Provider(None, "key_rejected", updated)
    return _Provider(loaded.config, None, updated)


def _model(config: AiConfig) -> str:
    """The model a run's record names (a stand-in config in tests may have none)."""
    return str(getattr(config, "model", "") or "")


def _subjects(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT DISTINCT name FROM containers WHERE removed_at IS NULL")
    # Not a rollback copy Vegapunk kept: a draft about one is dropped as about an unknown name.
    return sorted(
        {r["name"] for r in rows if not is_rollback_copy(r["name"]) and not is_helper(r["name"])}
        | {HOST}
    )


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
        options: OptionStore | None = None,
        maintain: Callable[[datetime, Options], Awaitable[None]] | None = None,
        on_proposed: Callable[[int], Awaitable[None]] | None = None,
        host_line: Callable[[str | None], str] | None = None,
        make_web: Callable[[], WebClient] | None = None,
    ) -> None:
        self._make_web = make_web  # the web client, for web search while it is on
        # The line about the host's tools for a proposal (the executor's), given the folder
        # commands would start in; none in most tests.
        self._host_line = host_line
        # Told of each fix a run stores, after it is stored: Auto-fix may approve it.
        self._on_proposed = on_proposed
        self._repos = repos
        # Work for the end of each tick that acts on Docker (removing the copies updates
        # kept, once their time is up): the executor's, which holds the one action lock.
        self._maintain = maintain
        self._verifier = Verifier()  # whether fixes held, from the signals each tick sees
        self._options = options  # the settings file; each run reads it once, when it starts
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
        self._run_options: Options | None = None  # the options of the run in progress
        self._run_recorder: RunRecorder | None = None  # the record of the run in progress
        self._run_sections: dict[str, str] = {}  # the history the run in progress is shown
        self._run_finding: int | None = None  # the finding the run in progress looks into
        # A daily check's fixes awaiting a verdict (their ids), and what it said of them.
        self._run_offered: list[int] = []
        self._run_verdicts: list[verify.CheckVerdict] = []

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
            await asyncio.sleep(capture_interval(current_options(self._options)))

    # ---- one pass
    def _evaluate(self, conn: sqlite3.Connection, now: datetime, opts: Options) -> list[Signal]:
        return rules.evaluate(
            conn, now, capture_interval(opts), started_at=self._started_at, options=opts
        )

    def _see(
        self, conn: sqlite3.Connection, now: datetime, first: bool, opts: Options
    ) -> tuple[_Seen, AiConfig | None]:
        """Evaluate the rules, resolve what has cleared, and give each firing rule its
        finding, all in one database visit. Returns what was seen and the usable provider."""
        signals = self._evaluate(conn, now, opts)
        self._verifier.tick(conn, signals, now, opts)
        agent = {
            k: v for k, v in findings.open_agent_states(conn).items() if not k.startswith(SCHEDULED)
        }
        check = findings.load_check_state(conn)
        if check.last_run_at is None:
            # A fresh install: wait for the next check hour, so nothing runs before data.
            findings.set_check_last_run(conn, now)
        held = rules.active_oom_keys(conn)
        provider = _provider(conn, self._crypto_key)
        seen = _Seen(signals, held, set(agent), provider, check.watch_enabled, agent)
        for key in self._note_firing(seen, now, first, CLEAR_AFTER):
            if key in agent:
                findings.resolve(conn, key, now)
                del agent[key]
        config = self._usable(provider)
        self._open_rule_findings(conn, signals, seen, now, config, opts)
        return seen, config

    def _open_rule_findings(
        self,
        conn: sqlite3.Connection,
        signals: list[Signal],
        seen: _Seen,
        now: datetime,
        config: AiConfig | None,
        opts: Options,
    ) -> None:
        """Create (or reopen, if it was resolved within the cooldown) the finding of each firing
        rule that has none (unless its key is quiet after a review), and keep the placeholders
        of the others in step with whether the agent can look. A placeholder that already
        says the right thing is left alone."""
        if config is None:
            state, text = "off", AGENT_OFF
        elif not seen.watch_enabled:
            state, text = "off", WATCH_OFF
        elif opts.investigations.daily_cap == 0:
            state, text = "off", CAP_OFF
        else:
            state, text = "waiting", WAITING
        new: dict[str, tuple[str, FindingDraft, str]] = {}
        for s in signals:
            if s.key in seen.agent or s.key in new or self._quiet(conn, s.key, now, opts):
                continue
            fact = EvidenceLine("metric", s.summary, None)
            draft = FindingDraft(s.subject, rules.rule_title(s), text, "", (fact,))
            new[s.key] = (s.key, draft, state)
        firing = {s.key for s in signals}
        changes = []
        for key, (current, diagnosis) in seen.agent.items():
            if current == "waiting" and state == "off":
                changes.append((key, state, text))  # the agent cannot look after all
            elif current == "off" and diagnosis != text and (state == "off" or key in firing):
                changes.append((key, state, text))  # why it cannot look changed, or it can
        # A key that cleared and came back within the cooldown reopens its last finding, so
        # a flapping signal keeps one finding (and the agent's answer, if it has looked).
        cooldown = opts.investigations.cooldown
        findings.write_placeholders(conn, list(new.values()), changes, now, cooldown)

    async def tick(self) -> None:
        now = self._clock()
        first = self._first_tick is None
        if first:
            self._first_tick = now
        opts = current_options(self._options)  # once per tick
        seen, config = await self._db(lambda c: self._see(c, now, first, opts))
        if self._maintain is not None:
            try:
                await self._maintain(now, opts)
            except Exception as exc:
                log.error("Clean-up after fixes hit a problem: %s", type(exc).__name__)
        if config is None or self._lock.locked():
            return
        async with self._lock:
            ran = False
            watching = seen.watch_enabled and opts.investigations.daily_cap > 0
            for signal in seen.signals if watching else ():
                if seen.agent.get(signal.key, ("",))[0] in SETTLED:
                    continue
                fresh = await self._db(lambda c, s=signal, r=ran: self._still_due(c, s, r, opts))
                if fresh is None:
                    continue
                ran = True
                if not await self._run(config, fresh, opts):
                    return  # the provider cannot be used: stop until it changes
            # Read again under the lock: a "run now" may have finished since the tick began.
            check = await self._db(findings.load_check_state)
            if self._check_due(check, self._clock()):
                await self._run(config, None, opts)

    def _still_due(
        self, conn: sqlite3.Connection, signal: Signal, recheck: bool, opts: Options
    ) -> Signal | None:
        """The signal to investigate now, or None. After an earlier run in the same tick
        (which can take minutes), the rules are evaluated again so a signal that has gone
        away never spends a call."""
        now = self._clock()
        if recheck:
            current = self._evaluate(conn, now, opts)
            signal = next((s for s in current if s.key == signal.key), None)
            if signal is None:
                return None
        agent = findings.open_agent_state(conn, signal.key)
        if agent is None or agent[0] in SETTLED:
            return None  # quiet after a review, or the agent has already looked
        # An open rule finding is only made once the key is not quiet after a review, so
        # its review quiet is not asked again (after a restart `_cleared_at` is empty).
        blocked = self._blocked(conn, signal.key, now, opts, quiet=False)
        text = None
        if blocked == "cap":
            text = capped(opts.investigations.daily_cap)
        elif blocked == "wait" and agent[0] == "waiting":
            until = self._wait_until(conn, signal.key, now, opts)
            text = held(until) if until is not None else None
        if text is not None and agent != ("waiting", text):
            findings.set_placeholder(conn, signal.key, "waiting", text, now)
        return signal if blocked is None else None

    def _note_firing(
        self, seen: _Seen, now: datetime, first: bool, clear_after: timedelta
    ) -> list[str]:
        """Update what is firing; return the keys whose absence has lasted `clear_after`. A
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
            if now - since >= clear_after:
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

    def _blocked(
        self, conn: sqlite3.Connection, key: str, now: datetime, opts: Options, *, quiet=True
    ) -> str | None:
        """Why a key may not be investigated now ("wait", "quiet" or "cap"), or None. The
        cap is checked last, so "cap" means it is the only reason. `quiet=False` leaves out
        the review quiet."""
        limits = opts.investigations
        until = self._wait_until(conn, key, now, opts)
        if until is not None and now < until:
            return "wait"
        if quiet and self._quiet(conn, key, now, opts):
            return "quiet"
        return "cap" if findings.watch_count(conn, now) >= limits.daily_cap else None

    @staticmethod
    def _wait_until(
        conn: sqlite3.Connection, key: str, now: datetime, opts: Options
    ) -> datetime | None:
        """When the wait after the key's last investigation ends (the back-off after a failed
        one, else the cooldown), or None if it was never investigated."""
        last, failed, _ = findings.investigation_counts(conn, key, now)
        if last is None:
            return None
        failed_last = failed is not None and failed >= last
        return last + (BACKOFF if failed_last else opts.investigations.cooldown)

    def _quiet(self, conn: sqlite3.Connection, key: str, now: datetime, opts: Options) -> bool:
        """A rule key whose finding was reviewed stays quiet, with no new finding and no
        investigation, for the review quiet and until it has cleared since the review."""
        reviewed = findings.last_reviewed_at(conn, key)
        if reviewed is None:
            return False
        if now - reviewed < REVIEW_QUIET:
            return True
        return self._cleared_at.get(key, reviewed) <= reviewed  # not cleared since the review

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
    async def _run(
        self,
        config: AiConfig,
        focus: Signal | None,
        opts: Options | None = None,
        *,
        on_demand: bool = False,
    ) -> bool:
        """Run one investigation and store what it found. False when the provider turned
        out to be unusable (rejected key, no structured answers). `opts` are the tick's
        options; None (a check run now) reads the settings file. `on_demand`: a check the
        administrator started, recorded so it is not taken for the daily one."""
        key, trigger = (focus.key, "watch") if focus else (CHECK_KEY, "scheduled")
        now = self._clock()
        opts = opts if opts is not None else current_options(self._options)
        # For `_investigate`, whose signature is the investigator's; runs hold the lock, so
        # only one is ever set (the options, and the run's record).
        self._run_options = opts

        # Asked of Docker here, so a Docker call never holds the database closure below.
        cwd = None
        if self._host_line is not None:
            cwd = await asyncio.to_thread(
                folder_for, self._docker, focus.subject if focus else None
            )

        def begin(conn):
            if focus is None:
                findings.set_check_last_run(conn, now)
                # Until it finishes: a stop or crash mid-run must not look like a success.
                findings.set_check_error(conn, findings.INTERRUPTED)
            run_id = findings.begin_investigation(
                conn, key, trigger, now, focus.marker if focus else None
            )
            open_now = findings.list_findings(conn, status="open", query=None)
            about = None
            sections: dict[str, str] = {}
            offered: list[int] = []
            if focus is None:
                secret = getattr(config, "api_key", None)
                sections = {
                    "history": history.daily_summary(conn, now=now, secret=secret),
                    "approvable": history.approvability(permissions.load_level(conn)),
                }
                awaiting, offered = history.awaiting_verdicts(conn, secret=secret)
                if awaiting:
                    sections["awaiting"] = awaiting
            if focus is not None:
                row = conn.execute(
                    "SELECT id, agent_state FROM findings WHERE key = ? AND status = 'open'",
                    (focus.key,),
                ).fetchone()
                about = row["id"] if row else None
                # Only findings the agent has diagnosed: a placeholder has no diagnosis to say
                # "what changed since" about. Never the focus's own: it is not another one.
                open_now = [f for f in open_now if f["agent_state"] == "done" and f["id"] != about]
                sections = self._history_for(
                    conn, focus, row, now, getattr(config, "api_key", None)
                )
            if self._host_line is not None:  # a check or investigation may propose a host fix
                line = self._host_line(cwd)
                if line:
                    sections["host_tools"] = line
            return run_id, open_now, _subjects(conn), about, sections, offered

        run_id, open_now, subjects, about, sections, offered = await self._db(begin)
        self._run_sections = sections
        self._run_finding = about
        self._run_offered = offered
        self._run_verdicts = []
        recorder = RunRecorder(
            self._settings.db_path,
            "investigation" if focus else "check",
            model=_model(config),
            finding_id=about,
            subject=focus.subject if focus else None,
            fields=getattr(config, "fields", None),
            on_demand=on_demand and focus is None,
        )
        self._run_recorder = recorder
        try:
            async with recorder:
                return await self._investigate_and_store(
                    config,
                    focus,
                    opts,
                    recorder,
                    run_id,
                    open_now,
                    subjects,
                    now,
                    trigger,
                    on_demand=on_demand,
                )
        finally:
            self._run_recorder = None
            self._run_sections = {}
            self._run_finding = None
            self._run_offered = []
            self._run_verdicts = []

    @staticmethod
    def _history_for(conn, focus: Signal, row, now: datetime, secret) -> dict[str, str]:
        """What a rule investigation is shown of the past: the container's history (none for
        the host), what a failed investigation of this finding left when this is its retry,
        and what the permission level allows. Read once, with the run's start."""
        about = row["id"] if row else None
        retry = ""
        if row is not None and row["agent_state"] == "failed":
            found = findings.get_finding(conn, row["id"])
            retry = history.retry_text(conn, found, secret=secret) if found else ""
        if not history.is_container(focus.subject):  # the host: the retry's notes, no history
            out = {"approvable": history.approvable_text(conn, focus.subject)}
            return {**out, "fixes": retry} if retry else out
        return {
            "history": history.container_text(
                conn, focus.subject, now=now, secret=secret, exclude_finding_id=about
            ),
            "fixes": retry,
            "approvable": history.approvable_text(conn, focus.subject),
        }

    async def _investigate_and_store(
        self,
        config: AiConfig,
        focus: Signal | None,
        opts: Options,
        recorder: RunRecorder,
        run_id: int,
        open_now: list[dict],
        subjects: list[str],
        now: datetime,
        trigger: str,
        *,
        on_demand: bool = False,
    ) -> bool:
        review_quiet = REVIEW_QUIET
        try:
            drafts = await self._investigator(config, focus, open_now, subjects)
        except InvestigationError as exc:
            recorder.set_outcome(outcome_for(exc.code), exc.message)
            await self._failed(run_id, focus, exc.code, exc.message)
            return exc.code not in ("key_rejected", "unsupported")
        except Exception as exc:
            # By type only: an exception's text or traceback may hold container log text.
            log.error("A check hit a problem: %s", type(exc).__name__)
            recorder.set_outcome("failed", PROBLEM)
            await self._failed(run_id, focus, "error", PROBLEM)
            return True

        keyed = self._keyed(drafts, focus)
        done = self._clock()
        proposed: list[int] = []
        offered, verdicts = list(self._run_offered), list(self._run_verdicts)

        def finish(conn):
            # A scheduled key stays quiet for a day after its finding was reviewed, as rule
            # keys do; a draft skipped for that is neither a finding nor discarded.
            items = [
                (k, d) for k, d in keyed if not self._review_quiet(conn, k, done, review_quiet)
            ]
            if focus is not None:
                # Reviewed while the run went on: the administrator closed it; do not reopen.
                reviewed = findings.last_reviewed_at(conn, focus.key)
                if reviewed is not None and reviewed >= now:
                    items = [(k, d) for k, d in items if k != focus.key]
            outcome = "finding" if items else "discarded" if len(keyed) < len(drafts) else "nothing"
            if items:
                ids = findings.store_findings(conn, items, trigger=trigger, now=done)
                for finding_id, (k, _) in zip(ids, items, strict=True):
                    if focus is not None and k == focus.key and recorder.run_id is not None:
                        try:
                            runs.update_run_link(conn, recorder.run_id, finding_id)
                        except Exception as exc:
                            log.warning("Could not link a run (%s)", type(exc).__name__)
                for finding_id, (_, d) in zip(ids, items, strict=True):
                    # One fix per finding from investigations: after it is rejected or ends,
                    # another comes only when the administrator asks ("Propose a fix").
                    if d.fix is not None and fixes.latest_for(conn, finding_id) is None:
                        try:
                            fix_id = self._propose(conn, finding_id, d.subject, d.fix, done)
                            if fix_id is not None:
                                proposed.append(fix_id)
                        except Exception as exc:
                            # By type only: the message may hold container text.
                            log.error("A fix could not be stored: %s", type(exc).__name__)
            findings.finish_investigation(conn, run_id, outcome)
            if focus is None:
                findings.set_check_error(conn, None)
                if offered:
                    try:  # what the check said of the fixes it was shown
                        verify.judge(conn, offered, verdicts, done, counts=not on_demand)
                    except Exception as exc:
                        log.error("Could not record fix verdicts: %s", type(exc).__name__)
            elif all(k != focus.key for k, _ in items):
                findings.set_placeholder(conn, focus.key, "none", FOUND_NOTHING, done)

        await self._db(finish)
        self._watch_error = None
        await self._proposed(proposed)
        return True

    async def _proposed(self, fix_ids: list[int]) -> None:
        """Hand each stored fix to `on_proposed`; a failure there never fails the run."""
        if self._on_proposed is None:
            return
        for fix_id in fix_ids:
            try:
                await self._on_proposed(fix_id)
            except Exception as exc:
                log.error("A proposed fix could not be passed on: %s", type(exc).__name__)

    @staticmethod
    def _propose(
        conn: sqlite3.Connection, finding_id: int, subject: str, fix: FixDraft, now: datetime
    ) -> int | None:
        """Store a fix for a finding about `subject`; a container (or repository) fix needs
        the live container. A Docker fix is about Docker itself, whatever the subject."""
        target_id = None
        target_name = subject
        if fix.kind == "docker":
            target_name = fixes.DOCKER_TARGET
        elif fix.kind == "host":
            target_name = fixes.HOST_TARGET
        else:
            target_id = fixes.current_container_id(conn, subject)
            if target_id is None:
                return None  # no container to act on
        return fixes.propose(
            conn, finding_id, fix, target_id=target_id, target_name=target_name, now=now
        )

    @staticmethod
    def _review_quiet(conn: sqlite3.Connection, key: str, now: datetime, quiet: timedelta) -> bool:
        if not key.startswith(SCHEDULED):
            return False  # rule keys are gated before the run, in `_blocked`
        reviewed = findings.last_reviewed_at(conn, key)
        return reviewed is not None and now - reviewed < quiet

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
            if code == "thinking_refused":
                store.mark_thinking_refused(conn, now)
            if focus is not None:
                if code in ("key_rejected", "unsupported"):
                    findings.set_placeholder(conn, focus.key, "off", AGENT_OFF, now)
                else:
                    findings.set_placeholder(conn, focus.key, "failed", FAILED + message, now)
            return _provider(conn, self._crypto_key).updated_at

        updated_at = await self._db(write)
        self._watch_error = message
        if code == "key_rejected":
            self._skipped = "key_rejected"
        elif code == "unsupported":
            self._unsupported_for = updated_at
            self._skipped = "unsupported"

    async def _factory(self, config: AiConfig, opts: Options | None = None):
        """The check's agent factory, with `opts` (None reads the settings file) and the
        prompts as they are now: one factory per run, so a run reads its prompts once."""
        host, prompts, web, token, tracing = await self._db(
            lambda c: (
                Operator._host_facts(c),
                load_prompts(c),
                load_web_run(c, self._make_web),
                load_token(c, self._crypto_key),
                load_tracing(c),
            )
        )
        return investigation_agent_factory(
            config=config,
            settings=self._settings,
            docker=self._docker,
            started_at=self._started_at,
            host=host,
            make_agent=self._make_agent,
            repos=self._repos,
            options=opts if opts is not None else current_options(self._options),
            prompts=prompts,
            web=web,
            github_token=token,
            tracing=tracing,
        )

    async def _investigate(
        self,
        config: AiConfig,
        focus: Signal | None,
        open_findings: list[dict],
        subjects: Collection[str],
    ) -> list[FindingDraft]:
        factory = await self._factory(config, self._run_options)
        return await investigate(
            factory,
            focus=focus,
            open_findings=open_findings,
            subjects=subjects,
            recorder=self._run_recorder,
            finding_id=self._run_finding,
            offered=self._run_offered,
            verdicts=self._run_verdicts,
            **self._run_sections,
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
                await self._run(config, None, on_demand=True)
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
            if live and live["status"] in fixes.LIVE:
                return None
            subject, secret, at = (
                found.get("subject"),
                getattr(config, "api_key", None),
                self._clock(),
            )
            return found, {
                "fixes": history.fixes_text(conn, finding_id, subject, secret=secret),
                "history": history.container_text(
                    conn, subject, now=at, secret=secret, exclude_finding_id=finding_id
                ),
                "approvable": history.approvable_text(conn, subject),
            }

        wanted_now = await self._db(wanted)
        if wanted_now is None:
            return  # it closed, or got a fix, since it was asked for
        finding, sections = wanted_now
        if self._host_line is not None:  # any finding may be given a host fix
            cwd = await asyncio.to_thread(folder_for, self._docker, finding.get("subject"))
            sections["host_tools"] = self._host_line(cwd)
        recorder = RunRecorder(
            self._settings.db_path,
            "proposal",
            model=_model(config),
            finding_id=finding_id,
            subject=str(finding.get("subject") or "") or None,
            fields=getattr(config, "fields", None),
        )
        async with recorder:
            try:
                draft = await propose_fix(
                    await self._factory(config, None),
                    finding,
                    recorder=recorder,
                    **sections,
                )
            except InvestigationError as exc:
                recorder.set_outcome(outcome_for(exc.code), exc.message)
                raise
        if draft is None:
            return
        done = self._clock()
        fix_id = await self._db(
            lambda c: self._propose(c, finding_id, finding["subject"], draft, done)
        )
        if fix_id is not None:
            await self._proposed([fix_id])

    async def _provider_failed(self, code: str) -> None:
        """A rejected key or a provider without structured answers stops checks too."""
        now = self._clock()

        def write(conn):
            if code == "key_rejected":
                store.mark_key_rejected(conn, now)
            if code == "thinking_refused":
                store.mark_thinking_refused(conn, now)
            return _provider(conn, self._crypto_key).updated_at

        if code == "thinking_refused":
            await self._db(write)
            return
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
