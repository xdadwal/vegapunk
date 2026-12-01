"""The executor: carries out one approved fix with an agent, one fix at a time.

The agent has the read tools and one action tool, `container_action`, closed over the fix's
own container. Each action it takes is stored as a step; reads are not. The run happens in a
background task that outlives the request that started it: only `stop` (the administrator)
or `shutdown` cancels it. Like a check, the agent keeps no session: logpose's database is a
temporary directory deleted when the run ends.
"""

import asyncio
import contextlib
import json
import logging
import tempfile
from collections.abc import Callable
from contextlib import aclosing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from logpose import (
    Agent,
    AuthError,
    MaxIterationsError,
    OutputRefusalError,
    OutputValidationError,
    ProviderError,
    RunEnd,
    RunTimeoutError,
    StructuredOutputUnsupportedError,
    ToolCall,
    ToolResult,
)
from pydantic import BaseModel

from vegapunk.ai import store as ai_store
from vegapunk.ai.gate import make_split_gate
from vegapunk.ai.operator import RECALL_TOOL, Operator, build_agent, default_make_agent
from vegapunk.ai.prompt import build_fix_prompt
from vegapunk.ai.redact import scrub_secret
from vegapunk.ai.store import AiConfig
from vegapunk.ai.tools import TOOL_NAMES, build_tools
from vegapunk.config import Settings
from vegapunk.db import connect
from vegapunk.fixes import store
from vegapunk.fixes.tools import ACTION_TOOL_NAMES, build_action_tools
from vegapunk.github.access import RepoAccess
from vegapunk.host.actions import SUCCESS_SENTENCES, ContainerActions
from vegapunk.host.docker import DockerHost
from vegapunk.watch.findings import get_finding

log = logging.getLogger(__name__)

SCRATCH_PREFIX = "vegapunk-check-fix-"  # under the runner's sweep prefix
MAX_ITERATIONS = 30
MAX_TOKENS = 4_096
RUN_TIMEOUT = 600
MAX_READS = 20
MAX_ACTS = 15
STOP_WAIT = 5.0  # seconds `stop` waits for the run to finish its cleanup
REQUEST = "Carry out the fix now."

STOPPED = "Stopped by the administrator."
KEY_REJECTED = "The AI provider rejected the API key."
UNSUPPORTED = "The AI provider couldn't give an answer in the shape fixes need."
TIMEOUT = "The fix took too long."
TOO_MANY_STEPS = "The fix needed too many steps."
PROBLEM = "The fix hit a problem."
NO_REPORT = "The fix ended without a report."
NO_ACTION = "The agent said it worked, but it didn't carry out any action."
NOT_SUPPORTED = "Only fixes to a container can be carried out."
OWN_CONTAINER = "Vegapunk can't stop or restart its own container."


class FixReport(BaseModel):
    worked: bool
    report: str


class ExecutorBusy(Exception):
    """Another fix is running: one runs at a time."""


class Executor:
    def __init__(
        self,
        settings: Settings,
        docker: DockerHost,
        actions: ContainerActions,
        crypto_key: bytes,
        started_at: datetime,
        make_agent: Callable[..., Agent] | None = None,
        repos: RepoAccess | None = None,
    ) -> None:
        self._settings = settings
        self._docker = docker
        self._actions = actions
        self._crypto_key = crypto_key
        self._started_at = started_at
        self._make_agent = make_agent or default_make_agent
        self._repos = repos
        self.own_id: str | None = None  # the container Vegapunk runs in, read at startup
        self._warned_own_id = False
        self._task: asyncio.Task | None = None
        self._fix_id: int | None = None
        self._starting = False
        self._stopping = False
        # The running fix's tool calls that have no result yet. An action among them may
        # still be changing the container when the fix is stopped: its worker thread runs on.
        self._pending: list[tuple[str, str, dict]] = []
        self._acted = 0  # this run's actions that returned a success sentence

    # ---- database access from async code
    def _with_db(self, fn):
        conn = connect(self._settings.db_path)
        try:
            return fn(conn)
        finally:
            conn.close()

    async def _db(self, fn):
        return await asyncio.to_thread(self._with_db, fn)

    async def _finish(self, fix_id: int, status: str, report: str) -> bool:
        now = datetime.now(UTC)
        return await self._db(lambda c: store.finish(c, fix_id, status, report, now))  # type: ignore[arg-type]

    def _cut_short(self, report: str) -> str:
        """`report`, plus a sentence for each action the fix was stopped in the middle of."""
        notes = [
            f"A `{args.get('action')}` was in progress and may have completed."
            for _, name, args in self._pending
            if name in ACTION_TOOL_NAMES
        ]
        return " ".join([report, *notes])

    async def refresh_own_id(self) -> str | None:
        """The container Vegapunk runs in, read again when it is not known yet (Docker may have
        been unreachable at startup). Still unknown, it warns once and lets fixes go on: the
        shipped compose file sets no hostname, so it is usually found."""
        if self.own_id is None:
            with contextlib.suppress(Exception):
                self.own_id = await asyncio.to_thread(self._actions.own_id)
        if self.own_id is None and not self._warned_own_id:
            self._warned_own_id = True
            log.warning(
                "Vegapunk couldn't find its own container id; a fix could stop or restart "
                "Vegapunk's own container."
            )
        return self.own_id

    # ---- the one running fix
    def busy(self) -> bool:
        return self._starting or (self._task is not None and not self._task.done())

    async def start(self, fix_id: int, config: AiConfig) -> None:
        """Mark an approved fix running and carry it out in the background. Does nothing
        when the fix is not approved; raises ExecutorBusy while another fix runs."""
        if self.busy():
            raise ExecutorBusy
        self._starting = True  # held across the await, so a second start cannot slip in
        try:
            now = datetime.now(UTC)
            if not await self._db(lambda c: store.start(c, fix_id, now)):
                return
            self._fix_id = fix_id
            self._stopping = False
            self._pending = []
            self._acted = 0
            self._task = asyncio.create_task(self._run(fix_id, config))
        finally:
            self._starting = False

    async def stop(self, fix_id: int) -> bool:
        """Stop the fix if it is the one running here. False when it is not, or when it
        ended on its own before the stop could be recorded."""
        task = self._task
        if self._fix_id != fix_id or task is None or task.done():
            return False
        self._stopping = True
        report = self._cut_short(STOPPED)
        task.cancel()
        # Recorded here, not only by the task, so it holds even if the cleanup is slow.
        stopped = await self._finish(fix_id, "stopped", report)
        with contextlib.suppress(TimeoutError, asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(task), STOP_WAIT)
        return stopped

    async def shutdown(self) -> None:
        """Cancel the running fix, if any, and wait for its cleanup. It is marked failed as
        interrupted, as startup would have marked it."""
        task = self._task
        if task is None or task.done():
            return
        task.cancel()
        await asyncio.wait([task])

    async def _run(self, fix_id: int, config: AiConfig) -> None:
        try:
            status, report = await self._execute(fix_id, config)
        except asyncio.CancelledError:
            if not self._stopping:
                with contextlib.suppress(Exception):
                    await self._finish(fix_id, "failed", self._cut_short(store.INTERRUPTED))
            raise
        except Exception as exc:
            # By type only: an exception's text may hold container log text.
            log.error("A fix hit a problem: %s", type(exc).__name__)
            status, report = "failed", PROBLEM
        try:
            await self._finish(fix_id, status, report)
        except Exception as exc:
            log.error("Could not record the end of a fix: %s", type(exc).__name__)

    def _context(self, conn, fix_id: int) -> tuple[dict | None, dict | None, dict]:
        fix = store.get(conn, fix_id)
        if fix is None:
            return None, None, {}
        finding = get_finding(conn, fix["finding_id"]) if fix["finding_id"] else None
        if finding is None:  # pruned: the fix keeps the finding's title
            finding = {"title": fix["finding_title"], "subject": fix["target_name"]}
        return fix, Operator._host_facts(conn), finding

    async def _execute(self, fix_id: int, config: AiConfig) -> tuple[str, str]:
        fix, host, finding = await self._db(lambda c: self._context(c, fix_id))
        if fix is None or fix["kind"] != "container" or not fix["target_id"]:
            return "failed", NOT_SUPPORTED
        own_id = await self.refresh_own_id()
        if own_id is not None and fix["target_id"] == own_id:
            return "failed", OWN_CONTAINER
        output: Any = None
        with tempfile.TemporaryDirectory(prefix=SCRATCH_PREFIX) as scratch:
            agent: Agent | None = None
            try:
                agent = self._agent(config, host, finding, fix, Path(scratch) / "logpose.db")
                pending = self._pending
                stream = agent.stream(REQUEST, output_type=FixReport)
                async with aclosing(stream) as events:
                    async for event in events:
                        if isinstance(event, ToolCall):
                            args = event.input if isinstance(event.input, dict) else {}
                            pending.append((event.id, event.name, args))
                        elif isinstance(event, ToolResult):
                            # Kept pending until its step is stored, so a stop meanwhile
                            # still says the action may have completed.
                            at = _find(pending, event.id)
                            call = pending[at] if at is not None else None
                            if call is not None and call[1] in ACTION_TOOL_NAMES:
                                await self._step(fix_id, call[1], call[2], event)
                            if at is not None:
                                del pending[at]
                        elif isinstance(event, RunEnd):
                            output = event.result.output
            except AuthError:
                now = datetime.now(UTC)
                await self._db(lambda c: ai_store.mark_key_rejected(c, now))
                return "failed", KEY_REJECTED
            except (StructuredOutputUnsupportedError, OutputValidationError, OutputRefusalError):
                return "failed", UNSUPPORTED
            except ProviderError as exc:
                detail = scrub_secret(exc.message, config.api_key)
                return "failed", f"The AI provider couldn't answer: {detail}"
            except RunTimeoutError:
                return "failed", TIMEOUT
            except MaxIterationsError:
                return "failed", TOO_MANY_STEPS
            finally:
                if agent is not None:
                    with contextlib.suppress(Exception):
                        await agent.aclose()
        if not isinstance(output, FixReport) or not output.report.strip():
            return "failed", NO_REPORT
        if output.worked and self._acted == 0:
            # What the model writes is not evidence: only an action that succeeded is.
            return "failed", f"{NO_ACTION}\n\n{output.report.strip()}"
        return ("done" if output.worked else "failed"), output.report.strip()

    def _agent(self, config: AiConfig, host, finding: dict, fix: dict, db_path: Path) -> Agent:
        reads = build_tools(
            self._settings.db_path,
            self._docker,
            interval=self._settings.capture_interval,
            started_at=self._started_at,
            host_mounted=self._settings.host_root is not None,
            repos=self._repos,
        )
        acts = build_action_tools(self._actions, container_id=fix["target_id"])
        return build_agent(
            self._make_agent,
            config=config,
            system=build_fix_prompt(host, config.instructions, finding, fix),
            tools=[*reads, *acts],
            on_tool_call=make_split_gate(
                (*TOOL_NAMES, RECALL_TOOL),
                ACTION_TOOL_NAMES,
                max_reads=MAX_READS,
                max_acts=MAX_ACTS,
            ),
            max_iterations=MAX_ITERATIONS,
            max_tokens=MAX_TOKENS,
            run_timeout=RUN_TIMEOUT,
            db_path=db_path,
            session_ttl=None,
        )

    async def _step(self, fix_id: int, name: str, args: dict, event: ToolResult) -> None:
        content = event.content if isinstance(event.content, str) else json.dumps(event.content)
        text = json.dumps(args, separators=(",", ":"), sort_keys=True, default=str)
        if not event.is_error and content in SUCCESS_SENTENCES:
            self._acted += 1
        now = datetime.now(UTC)
        await self._db(
            lambda c: store.add_step(
                c, fix_id, tool=name, input=text, output=content, ok=not event.is_error, now=now
            )
        )


def _find(pending: list[tuple[str, str, dict]], id: str) -> int | None:
    """Where the call a result answers is in `pending`: the oldest with its id, else the
    oldest of all (as `watch.investigate._take` picks, without removing it)."""
    for i, call in enumerate(pending):
        if call[0] == id:
            return i
    return 0 if pending else None
