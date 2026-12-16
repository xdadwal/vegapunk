"""Sending finished traces to the chosen platform, on a schedule and on demand.

One background task (`TraceSender`), started with capture like the GitHub refresher. It
wakes every `TICK` seconds, or at once when "Send now" asks (`send_now`, an asyncio.Event).
A pass runs when trace export is on and configured and `interval_minutes` have passed since
the last one, or when asked: logpose's `send_traces` for `conversations.db`, then
`traces.db`, each with a cursor named after the destination, called again while it reports
more to send (at most `CALLS_PER_DB` times). Each pass records its outcome. Once an hour
traces older than `capture.run_keep` are deleted from both databases.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from logpose import Agent, LogposeError, send_traces
from logpose.store import manager

from vegapunk.config import Settings
from vegapunk.db import connect
from vegapunk.options import Options, OptionStore
from vegapunk.options import current as current_options
from vegapunk.trace.store import Destination, load_trace, record_pass, scrub

log = logging.getLogger(__name__)

TICK = 30.0  # seconds between looks at the schedule
CALLS_PER_DB = 5  # send_traces calls per database in one pass
PURGE_EVERY = 3600.0  # seconds between deletions of old traces

SendFn = Callable[..., Awaitable[Any]]
PurgeFn = Callable[[Path, timedelta], Awaitable[int]]


class _Holder:
    """The sender's own owner of each database's store (any object a weak set can hold)."""


class _NoProvider:
    """Lets an Agent open a trace database to purge it; never asked to answer."""

    name = "store-only"

    async def stream(self, req):  # pragma: no cover - never asked to answer
        raise RuntimeError("This agent only deletes old traces.")
        yield


async def purge_traces(path: Path, older_than: timedelta) -> int:
    """Delete the traces in `path` that started more than `older_than` ago (logpose's
    `purge_traces`, which uses the store's `purge_spans`). Returns the span count."""
    agent = Agent(_NoProvider(), model="none", db_path=str(path), tracing=None)
    try:
        return await agent.purge_traces(older_than)
    finally:
        await agent.aclose()


@dataclass(frozen=True)
class PassOutcome:
    sent: int
    dropped: int
    caught_up: bool
    error: str | None


class TraceSender:
    def __init__(
        self,
        settings: Settings,
        crypto_key: bytes,
        *,
        options: OptionStore | None = None,
        send: SendFn | None = None,
        purge: PurgeFn | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._crypto_key = crypto_key
        self._options = options
        self._send = send or send_traces
        self._purge = purge or purge_traces
        self._clock = clock
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._last_pass: float | None = None
        self._last_purge: float | None = None
        self._loop_ref: asyncio.AbstractEventLoop | None = None
        # Registered as an owner of each database's logpose store for as long as the sender
        # runs, so a run that ends (its agent the store's last other owner) can't close the
        # store while a send is still using it.
        self._holder = _Holder()

    # ---- the task
    def start(self) -> None:
        self._loop_ref = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.wait([self._task])
            self._task = None
        try:
            await manager.release_stores(self._holder)
        except Exception as exc:
            log.warning("Could not close the trace stores: %s", type(exc).__name__)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def send_now(self) -> None:
        """Ask for a pass at once, whatever the interval. Safe from any thread: the event is
        set on the sender's own loop."""
        loop = self._loop_ref
        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        if loop is None or loop is here:
            self._wake.set()
        else:
            loop.call_soon_threadsafe(self._wake.set)

    @property
    def asked(self) -> bool:
        return self._wake.is_set()

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), TICK)
            except TimeoutError:
                pass
            asked = self._wake.is_set()
            self._wake.clear()
            try:
                await self.tick(asked)
            except Exception as exc:  # by type only: never let the loop end
                log.warning("Trace export failed: %s", type(exc).__name__)

    # ---- one wake
    async def tick(self, asked: bool = False) -> PassOutcome | None:
        """Send if due (or `asked`), then delete old traces if an hour has passed. Returns the
        pass's outcome, or None when no pass ran."""
        outcome = None
        s = await asyncio.to_thread(self._read)
        target = s.target() if s.enabled else None
        now = self._clock()
        due = self._last_pass is None or now - self._last_pass >= s.interval_minutes * 60
        if target is not None and (asked or due):
            outcome = await self.run_pass(target, s.secrets())
        if self._last_purge is None or now - self._last_purge >= PURGE_EVERY:
            self._last_purge = now
            # In a worker thread: reading the settings file may stat or read it.
            await self.purge_old(await asyncio.to_thread(current_options, self._options))
        return outcome

    def _read(self):
        conn = connect(self._settings.db_path)
        try:
            return load_trace(conn, self._crypto_key)
        finally:
            conn.close()

    def _databases(self) -> list[Path]:
        return [
            p for p in (self._settings.conversations_path, self._settings.traces_path) if p.exists()
        ]

    async def run_pass(self, target: Destination, secrets: tuple[str, ...]) -> PassOutcome | None:
        """One pass to `target`, recorded. None when a pass is already running."""
        if self._lock.locked():
            return None
        async with self._lock:
            self._last_pass = self._clock()
            sent = dropped = 0
            caught_up = True
            error: str | None = None
            for path in self._databases():
                try:  # held for the sender's life: see `_holder`
                    await manager.get_store(owner=self._holder, path=path)
                except Exception as exc:
                    error = error or f"Couldn't open {path.name} ({type(exc).__name__})."
                    caught_up = False
                    continue
                for _ in range(CALLS_PER_DB):
                    try:
                        result = await self._send(
                            target.endpoint,
                            headers=target.headers,
                            name=target.name,
                            db_path=str(path),
                        )
                    except LogposeError as exc:  # its own messages quote no header
                        error = error or scrub(f"{type(exc).__name__}: {exc}", secrets)
                        caught_up = False
                        break
                    except Exception as exc:  # by type only: the text may quote a value
                        error = error or type(exc).__name__
                        caught_up = False
                        break
                    sent += result.sent
                    dropped += result.dropped
                    if result.error:
                        error = error or scrub(result.error, secrets)
                        caught_up = False
                        break
                    if result.skipped:
                        caught_up = False
                        break
                    if result.caught_up:
                        break
                else:
                    caught_up = False  # more left after the calls a pass allows
                # An error on one database never skips the other: each has its own cursor.
            outcome = PassOutcome(sent, dropped, caught_up, error)
            await asyncio.to_thread(self._record, outcome)
            return outcome

    def _record(self, outcome: PassOutcome) -> None:
        conn = connect(self._settings.db_path)
        try:
            record_pass(
                conn,
                datetime.now(UTC),
                sent=outcome.sent,
                dropped=outcome.dropped,
                caught_up=outcome.caught_up,
                error=outcome.error,
            )
        finally:
            conn.close()

    async def purge_old(self, options: Options) -> None:
        """Delete traces older than `capture.run_keep` from both databases."""
        for path in self._databases():
            try:
                await self._purge(path, options.capture.run_keep)
            except Exception as exc:
                log.warning("Could not delete old traces: %s", type(exc).__name__)
