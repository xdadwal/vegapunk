"""Recording one agent run as it happens, without ever getting in its way.

A `RunRecorder` is made by the code that runs an agent. Used as an async context manager it
creates the run's row on entry and always ends it on exit: with the outcome the run set, or,
when the run was cancelled or raised, 'cancelled', 'timeout' or 'failed'. In between it
buffers events from the agent's stream and writes them in batches (`flush`), off the event
loop. Any failure to record is logged by its type only and the run goes on.
"""

import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from logpose import RunEnd, RunTimeoutError, ToolCall, ToolResult, TurnEnd
from logpose.messages import Usage

from vegapunk.ai.reasoning import describe
from vegapunk.db import connect
from vegapunk.runs import store
from vegapunk.runs.store import EventKind, RunEvent, RunKind, RunUsage

log = logging.getLogger(__name__)

CANCELLED = "The run was cancelled."
TIMED_OUT = "The run took too long."
PROBLEM = "The run hit a problem."
BUFFER_CAP = 65_536  # characters of an event's text held before it is redacted and cut


def usage_of(usage: Usage | None, requests: int = 0) -> RunUsage:
    """logpose's usage as a run's: cache writes count as input, cache reads as cached."""
    if usage is None:
        return RunUsage(requests=requests)
    return RunUsage(
        requests=requests,
        input_tokens=usage.input_tokens + usage.cache_creation_input_tokens,
        output_tokens=usage.output_tokens,
        cached_tokens=usage.cache_read_input_tokens,
        reasoning_tokens=usage.reasoning_tokens,
    )


def context_of(usage: Usage | None) -> int | None:
    """How full one request left the context: its whole input (cache reads and writes too)
    and its output. None when the provider reported nothing."""
    if usage is None:
        return None
    total = (
        usage.input_tokens
        + usage.cache_creation_input_tokens
        + usage.cache_read_input_tokens
        + usage.output_tokens
    )
    return total or None


def outcome_for(code: str) -> str:
    """The outcome of a run that ended with an investigation error code."""
    return "timeout" if code == "timeout" else "failed"


async def _settle(write: asyncio.Future) -> None:
    """Wait for `write` to finish even through cancellation (it is shielded, so a cancel
    cannot stop it halfway), then pass a cancellation on."""
    cancelled = False
    while not write.done():
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError


def _now() -> datetime:
    return datetime.now(UTC)


class RunRecorder:
    def __init__(
        self,
        db_path: Path,
        kind: RunKind,
        *,
        model: str,
        finding_id: int | None = None,
        fix_id: int | None = None,
        conversation_id: str | None = None,
        subject: str | None = None,
        keep_events: bool = True,
        fields: dict | None = None,
        on_demand: bool = False,
    ) -> None:
        self._db_path = db_path
        # What the run's thinking fields ask for, recorded with it.
        self._thinking, self._effort = describe(fields or {})
        self._kind: RunKind = kind
        self._model = model
        self._finding_id = finding_id
        self._fix_id = fix_id
        self._conversation_id = conversation_id
        self._subject = subject
        self._on_demand = on_demand  # a check started with "Run check now"
        self._keep_events = keep_events  # chat and titles keep their usage only
        self.run_id: int | None = None
        self._buffer: list[RunEvent] = []
        self._added = 0  # events buffered so far, up to what a run keeps
        self._omitted = 0  # events past that, not yet counted in the store
        self._usage = RunUsage()  # from the phases that ended (their RunEnd)
        self._turns = RunUsage()  # from the turns of the phase still going
        self._context: int | None = None  # how full the context was at the last request
        self._outcome: tuple[str, str | None] | None = None
        self._finished = False
        self._calls: dict[str, str] = {}  # tool call id -> name, for results without one

    @property
    def kind(self) -> RunKind:
        return self._kind

    # ---- the database, off the event loop
    def _write(self, fn) -> Any:
        conn = connect(self._db_path)
        try:
            return fn(conn)
        finally:
            conn.close()

    async def _db(self, what: str, fn) -> Any:
        try:
            return await asyncio.to_thread(self._write, fn)
        except Exception as exc:
            log.warning("Could not record an agent run (%s: %s)", what, type(exc).__name__)
            return None

    # ---- the run's life
    async def start(self) -> None:
        """Insert the run. Shielded: a cancellation during the insert still sets `run_id`,
        so the run is then finished as cancelled instead of being left unrecorded."""
        write = asyncio.ensure_future(self._insert())
        cancelled = False
        while not write.done():
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            # `__aexit__` never runs when `__aenter__` is cancelled: end the run here.
            await self.finish("cancelled", CANCELLED)
            raise asyncio.CancelledError

    async def _insert(self) -> None:
        now = _now()
        self.run_id = await self._db(
            "start",
            lambda c: store.start_run(
                c,
                self._kind,
                model=self._model,
                finding_id=self._finding_id,
                fix_id=self._fix_id,
                conversation_id=self._conversation_id,
                subject=self._subject,
                now=now,
                thinking=self._thinking,
                effort=self._effort,
                on_demand=self._on_demand,
            ),
        )

    async def __aenter__(self) -> "RunRecorder":
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc is None:
            outcome, error = self._outcome or ("done", None)
        elif self._outcome is not None:
            outcome, error = self._outcome
        elif isinstance(exc, asyncio.CancelledError | GeneratorExit):
            outcome, error = "cancelled", CANCELLED
        elif isinstance(exc, TimeoutError | RunTimeoutError):
            outcome, error = "timeout", TIMED_OUT
        else:
            outcome, error = "failed", PROBLEM
        await self.finish(outcome, error)
        return False

    def set_outcome(self, outcome: str, error: str | None = None) -> None:
        """How the run ended, written when the recorder exits. `error` must be safe to show."""
        self._outcome = (outcome, error)

    @property
    def usage(self) -> RunUsage:
        return self._usage + self._turns

    async def finish(self, outcome: str, error: str | None = None) -> None:
        """Write what is buffered and end the run. Only the first call does anything. The
        writes are shielded: a cancellation, even a second one, cannot leave the run open."""
        if self._finished:
            return
        self._finished = True
        await _settle(asyncio.ensure_future(self._flush_and_finish(outcome, error)))

    async def _flush_and_finish(self, outcome: str, error: str | None) -> None:
        await self.flush()
        run_id = self.run_id
        if run_id is None:
            return
        usage, context = self.usage, self._context
        now = _now()
        await self._db(
            "finish",
            lambda c: store.finish_run(
                c,
                run_id,
                outcome=outcome,
                error=error,
                usage=usage,
                now=now,
                context_tokens=context,
            ),
        )

    async def flush(self) -> None:
        run_id = self.run_id
        if (not self._buffer and not self._omitted) or run_id is None:
            self._buffer.clear()
            return
        events, self._buffer = self._buffer, []
        omitted, self._omitted = self._omitted, 0
        # Settled even if the run is cancelled meanwhile: the write is already under way in a
        # thread, and the next one (the end of the run) must come after it, in order.
        await _settle(
            asyncio.ensure_future(
                self._db("events", lambda c: store.add_events(c, run_id, events, omitted=omitted))
            )
        )

    # ---- what the run did
    def add(
        self, kind: EventKind, text: str, name: str | None = None, *, final: bool = True
    ) -> None:
        """Buffer one event. Past what a run can keep, events are only counted (the last few
        places are kept for its notes, answer and error, `store.FINAL_ROOM`); a text is
        held to `BUFFER_CAP` characters, far above what is stored, so redaction still sees
        a whole secret (a private key) before the stored text is cut. `final` False is a note
        written on the way (a fix's), which leaves the last places to how the run ended."""
        if not self._keep_events:
            return
        limit = store.event_limit(kind) if final else store.STEPS_CAP
        if self._added >= limit:  # room is kept for how the run ended
            self._omitted += 1
            return
        self._added += 1
        self._buffer.append(RunEvent(kind, text[:BUFFER_CAP], _now(), name))

    def add_usage(self, usage: Usage | None, requests: int = 0) -> None:
        """Usage of a whole run that was not streamed (a title)."""
        self._usage = self._usage + usage_of(usage, requests)

    def observe(self, event: Any, *, final_text: EventKind | None = None) -> None:
        """Record one event of the agent's stream. `final_text` is how the text of the
        phase's RunEnd is kept ('notes' or 'answer'); None keeps no text."""
        try:
            if isinstance(event, ToolCall):
                self._calls[event.id] = event.name
                args = json.dumps(event.input, separators=(",", ":"), sort_keys=True, default=str)
                self.add("tool_call", args, event.name)
            elif isinstance(event, ToolResult):
                name = event.name or self._calls.get(event.id)
                content = event.content if isinstance(event.content, str) else str(event.content)
                self.add("tool_result", f"Failed: {content}" if event.is_error else content, name)
            elif isinstance(event, TurnEnd):
                self._turns = self._turns + usage_of(event.usage, 1)
                self._context = context_of(event.usage) or self._context
            elif isinstance(event, RunEnd):
                # The run's own total covers more than its turns (compaction, guards).
                requests = self._turns.requests
                self._turns = RunUsage()
                self._usage = self._usage + usage_of(event.result.usage, requests)
                text = event.result.text
                if final_text is not None and isinstance(text, str) and text.strip():
                    self.add(final_text, text.strip())
        except Exception as exc:
            log.warning("Could not record an agent run event (%s)", type(exc).__name__)
